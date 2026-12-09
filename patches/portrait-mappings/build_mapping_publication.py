"""Build a mapping-only publication in a new directory from verified inputs."""

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import sys

from mapping_registry import hex_digest, load_output_hashes
from verify_mapping_publication import database_sha256, verify

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
from release_contract import finalize_release_contract


def project_mapping(payload: bytes, snapshot: dict) -> bytes:
    """Publish only mappings actually materialized on the current official tree."""
    manifest = json.loads(payload)
    entries = snapshot['entries']
    if snapshot.get('format') != 'seer-portrait-assets/1' or not isinstance(
        entries, dict
    ):
        raise ValueError('Invalid portrait snapshot')
    rows = [row for row in manifest['rows'] if str(row['display_id']) in entries]
    if len(rows) != len(entries):
        raise ValueError('Snapshot contains unknown display IDs')
    for row in rows:
        ident = row['display_id']
        entry = entries[str(ident)]
        expected = row['expected']
        if (
            entry['pixels_sha256'] != expected['decoded_rgba_pixels_sha256']
            or entry['donor']['id'] != row['donor']['source_id']
            or entry['rule'] != row['donor']['type']
        ):
            raise ValueError(f'Snapshot output mismatch: {ident}')
        # Unity extraction and the distributed PNG can encode the same RGBA differently.
        row['materialized'] = {
            'png_bytes_sha256': hex_digest(entry['sha256'], 64),
            'decoded_rgba_pixels_sha256': entry['pixels_sha256'],
            'blob_sha1': hex_digest(entry['blob_sha1'], 40),
        }
    manifest['rows'] = rows
    return (json.dumps(manifest, ensure_ascii=False, indent=2) + '\n').encode()


def build(
    source: Path,
    mapping: Path,
    expected_digest: str,
    output: Path,
    *,
    retain_legacy: bool = False,
    snapshot_manifest: Path | None = None,
) -> None:
    payload = mapping.read_bytes()
    output_hashes = load_output_hashes(payload, expected_digest)
    snapshot = None
    if snapshot_manifest is not None:
        snapshot = json.loads(snapshot_manifest.read_bytes())
        payload = project_mapping(payload, snapshot)
        expected_digest = hashlib.sha256(payload).hexdigest()
    rows = json.loads(payload)['rows']
    output.mkdir()
    database = output / 'seerapi-data.sqlite'
    shutil.copyfile(source, database)
    with sqlite3.connect(database) as db:
        db.execute('BEGIN IMMEDIATE')
        if snapshot is not None:
            meta = dict(db.execute('SELECT key, value FROM seerapi_metadata'))
            for key, expected in (
                ('config_package_version', snapshot['source']['config']),
                ('portrait_asset_base_revision', snapshot['source']['base_revision']),
                ('portrait_asset_config', snapshot['source']['config']),
                ('portrait_asset_revision', snapshot['snapshot']['revision']),
            ):
                if not expected or meta.get(key) != expected:
                    raise ValueError(f'Database portrait snapshot mismatch: {key}')
            bindings = json.loads(meta['render_asset_fallback_urls']).get(
                'pet_body', {}
            )
            expected_bindings = {
                ident: entry['fallback_urls']
                for ident, entry in snapshot['entries'].items()
            }
            if bindings != expected_bindings or not all(expected_bindings.values()):
                raise ValueError(
                    'Database portrait bindings differ from active snapshot'
                )
            for ident, entry in snapshot['entries'].items():
                row = db.execute(
                    'SELECT sha256, available, source FROM render_asset_manifest '
                    "WHERE asset_kind='pet_body' AND asset_key=?",
                    (ident,),
                ).fetchone()
                source_ref = (
                    f'{snapshot["snapshot"]["repository"]}@{snapshot["snapshot"]["revision"]}:'
                    f'{entry["path"]}#blob:{entry["blob_sha1"]}'
                )
                if row != (entry['sha256'], 1, source_ref):
                    raise ValueError(f'Database portrait asset mismatch: {ident}')
        legacy = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='pet_portrait_correction'"
        ).fetchone()
        if legacy:
            old = dict(
                db.execute(
                    'SELECT display_id, replacement_sha256 FROM pet_portrait_correction'
                )
            )
            if old != output_hashes:
                raise ValueError(
                    'Replacement rules do not cover the verified legacy rows'
                )
            if not retain_legacy:
                db.execute('DROP TABLE pet_portrait_correction')
        elif retain_legacy:
            raise ValueError('Transition publication requires the verified legacy rows')
        db.execute(
            'CREATE TABLE pet_portrait_mapping('
            'display_id INTEGER PRIMARY KEY, rule_json TEXT NOT NULL)'
        )
        db.executemany(
            'INSERT INTO pet_portrait_mapping VALUES (?, ?)',
            [(row['display_id'], json.dumps(row, sort_keys=True)) for row in rows],
        )
        if not retain_legacy:
            db.execute(
                'DELETE FROM seerapi_metadata WHERE key IN '
                "('portrait_correction_revision', 'portrait_correction_manifest_sha256')"
            )
        db.execute(
            "INSERT INTO seerapi_metadata VALUES ('portrait_mapping_sha256', ?)",
            (expected_digest,),
        )
        version = db.execute(
            "SELECT value FROM seerapi_metadata WHERE key='config_package_version'"
        ).fetchone()[0]
        db.commit()
        db.execute('VACUUM')
        if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
            raise ValueError('Candidate database failed integrity check')
        if db.execute('PRAGMA foreign_key_check').fetchone() is not None:
            raise ValueError('Candidate database failed foreign key check')
    finalize_release_contract(database)
    index = {
        'format': 'seer-portrait-mapping-index',
        'version': 1,
        'publication': {
            'database_sha256': database_sha256(database),
            'config_package_version': version,
        },
        'mapping': {
            'asset': 'portrait-mappings.json',
            'sha256': expected_digest,
            'row_count': len(rows),
        },
    }
    (output / 'portrait-mappings.json').write_bytes(payload)
    (output / 'portrait-mapping-index.json').write_bytes(
        (json.dumps(index, indent=2) + '\n').encode('ascii')
    )
    verify(database, output)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('mapping', type=Path)
    parser.add_argument('expected_digest')
    parser.add_argument('output', type=Path)
    parser.add_argument('--retain-legacy', action='store_true')
    parser.add_argument('--snapshot-manifest', type=Path)
    args = parser.parse_args()
    build(
        args.source,
        args.mapping,
        args.expected_digest,
        args.output,
        retain_legacy=args.retain_legacy,
        snapshot_manifest=args.snapshot_manifest,
    )
