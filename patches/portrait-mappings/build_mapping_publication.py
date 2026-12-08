"""Build a mapping-only publication in a new directory from verified inputs."""

import argparse
import json
from pathlib import Path
import shutil
import sqlite3
import sys

from mapping_registry import load_output_hashes
from verify_mapping_publication import database_sha256, verify

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
from release_contract import finalize_release_contract


def build(
    source: Path,
    mapping: Path,
    expected_digest: str,
    output: Path,
    *,
    retain_legacy: bool = False,
) -> None:
    payload = mapping.read_bytes()
    output_hashes = load_output_hashes(payload, expected_digest)
    rows = json.loads(payload)['rows']
    output.mkdir()
    database = output / 'seerapi-data.sqlite'
    shutil.copyfile(source, database)
    with sqlite3.connect(database) as db:
        db.execute('BEGIN IMMEDIATE')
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
    args = parser.parse_args()
    build(
        args.source,
        args.mapping,
        args.expected_digest,
        args.output,
        retain_legacy=args.retain_legacy,
    )
