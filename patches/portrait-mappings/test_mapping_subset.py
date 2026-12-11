"""Offline publication checks against the checked-in mapping evidence."""

import hashlib
import json
from pathlib import Path
import sqlite3

import build_mapping_publication as publication
import pytest
from verify_mapping_publication import verify


@pytest.mark.parametrize('count', [0, 2])
def test_subset_index_manifest_and_database(tmp_path, monkeypatch, count):
    mapping = Path(__file__).with_name('candidate.json')
    payload = mapping.read_bytes()
    rows = json.loads(payload)['rows'][:count]
    snapshot = {
        'format': 'seer-portrait-assets/1',
        'source': {'config': '20261211', 'base_revision': 'b' * 40},
        'snapshot': {'revision': 'c' * 40, 'repository': 'test/assets'},
        'entries': {},
    }
    source = tmp_path / 'source.sqlite'
    with sqlite3.connect(source) as db:
        db.execute('CREATE TABLE seerapi_metadata(key TEXT PRIMARY KEY,value TEXT)')
        db.executemany(
            'INSERT INTO seerapi_metadata VALUES(?,?)',
            [
                ('config_package_version', '20261211'),
                ('portrait_asset_config', '20261211'),
                ('portrait_asset_base_revision', 'b' * 40),
                ('portrait_asset_revision', 'c' * 40),
            ],
        )
        db.execute(
            'CREATE TABLE render_asset_manifest(asset_kind,asset_key,sha256,available,source)'
        )
        for row in rows:
            ident = str(row['display_id'])
            entry = {
                'path': f'body/{ident}.png',
                'blob_sha1': 'e' * 40,
                'sha256': 'd' * 64,
                'pixels_sha256': row['expected']['decoded_rgba_pixels_sha256'],
                'donor': {'id': row['donor']['source_id']},
                'rule': row['donor']['type'],
                'fallback_urls': [f'https://example.invalid/{ident}.png'],
            }
            snapshot['entries'][ident] = entry
            db.execute(
                'INSERT INTO render_asset_manifest VALUES(?,?,?,?,?)',
                (
                    'pet_body',
                    ident,
                    entry['sha256'],
                    1,
                    f'test/assets@{"c" * 40}:{entry["path"]}#blob:{entry["blob_sha1"]}',
                ),
            )
        db.execute(
            'INSERT INTO seerapi_metadata VALUES(?,?)',
            (
                'render_asset_fallback_urls',
                json.dumps(
                    {
                        'pet_body': {
                            k: v['fallback_urls']
                            for k, v in snapshot['entries'].items()
                        }
                    }
                ),
            ),
        )
    stamped = tmp_path / 'stamped.json'
    stamped.write_text(json.dumps(snapshot))
    out = tmp_path / 'out'
    monkeypatch.setattr(publication, 'finalize_release_contract', lambda _: None)
    publication.build(
        source,
        mapping,
        hashlib.sha256(payload).hexdigest(),
        out,
        snapshot_manifest=stamped,
    )
    verify(out / 'seerapi-data.sqlite', out)
    published = json.loads((out / 'portrait-mappings.json').read_bytes())['rows']
    assert [r['display_id'] for r in published] == [r['display_id'] for r in rows]
    assert all(r['materialized']['png_bytes_sha256'] == 'd' * 64 for r in published)
    if rows:
        snapshot['entries'][str(rows[-1]['display_id'])]['pixels_sha256'] = '0' * 64
        with pytest.raises(ValueError, match='Snapshot output mismatch'):
            publication.project_mapping(payload, snapshot)
        snapshot['entries'] = {}
        stamped.write_text(json.dumps(snapshot))
        with pytest.raises(ValueError, match='bindings differ'):
            publication.build(
                source,
                mapping,
                hashlib.sha256(payload).hexdigest(),
                tmp_path / 'bad',
                snapshot_manifest=stamped,
            )
