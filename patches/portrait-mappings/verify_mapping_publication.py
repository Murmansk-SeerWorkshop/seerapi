"""Verify the mapping publication index against the database and manifest."""

import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3


def database_sha256(database: Path) -> str:
    digest = hashlib.sha256()
    with database.open('rb') as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def mapping_index_bytes(database: Path, payload: bytes) -> bytes:
    with closing(
        sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)
    ) as db:
        version = db.execute(
            "SELECT value FROM seerapi_metadata WHERE key='config_package_version'"
        ).fetchone()[0]
    index = {
        'format': 'seer-portrait-mapping-index',
        'version': 1,
        'publication': {
            'database_sha256': database_sha256(database),
            'config_package_version': version,
        },
        'mapping': {
            'asset': 'portrait-mappings.json',
            'sha256': hashlib.sha256(payload).hexdigest(),
            'row_count': len(json.loads(payload)['rows']),
        },
    }
    return (json.dumps(index, indent=2) + '\n').encode('ascii')


def verify(database: Path, directory: Path) -> None:
    def sha(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()

    index = json.loads((directory / 'portrait-mapping-index.json').read_bytes())
    payload = (directory / 'portrait-mappings.json').read_bytes()
    manifest = json.loads(payload)
    rules = {row['display_id']: row for row in manifest['rows']}
    mapping = index['mapping']
    publication = index['publication']
    if (
        index['format'] != 'seer-portrait-mapping-index'
        or index['version'] != 1
        or mapping['asset'] != 'portrait-mappings.json'
        or len(rules) != len(manifest['rows'])
        or mapping['row_count'] != len(rules)
        or mapping['sha256'] != sha(payload)
        or publication['database_sha256'] != database_sha256(database)
    ):
        raise ValueError('Portrait mapping publication assets do not match')
    with closing(
        sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)
    ) as db:
        meta = dict(db.execute('SELECT key, value FROM seerapi_metadata'))
        stored = {
            ident: json.loads(rule)
            for ident, rule in db.execute(
                'SELECT display_id, rule_json FROM pet_portrait_mapping'
            )
        }
    if (
        meta.get('portrait_mapping_sha256') != mapping['sha256']
        or meta.get('config_package_version') != publication['config_package_version']
        or stored != rules
    ):
        raise ValueError('Portrait mapping SQLite rules do not match publication')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('database', type=Path)
    parser.add_argument('directory', type=Path)
    args = parser.parse_args()
    verify(args.database, args.directory)
