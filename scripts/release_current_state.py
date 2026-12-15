"""Keep the current checkpoint separate and reject incompatible release snapshots."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile


def verify(path: Path) -> None:
    if not path.is_file():
        raise ValueError('snapshot is missing')
    with sqlite3.connect(f'{path.resolve().as_uri()}?mode=ro', uri=True) as conn:
        if conn.execute('PRAGMA quick_check').fetchone() != ('ok',):
            raise ValueError('invalid snapshot')
        metadata = dict(conn.execute('SELECT key, value FROM seerapi_metadata'))
        tables = tuple(
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        )
        try:
            from .release_contract import required_release_tables, schema_fingerprint
        except ImportError:
            from release_contract import required_release_tables, schema_fingerprint

        # Only the input snapshot can predate the master vote projection.
        # release_contract still requires the full schema for publication.
        required = required_release_tables()
        if 'peak_master_vote_source' not in metadata:
            required = required - {'peak_master_vote'}
        if (
            not required <= set(tables)
            or json.loads(metadata.get('seerapi_schema_tables', '[]')) != list(tables)
            or metadata.get('seerapi_schema_fingerprint')
            != schema_fingerprint(conn, tables)
        ):
            raise ValueError('snapshot schema manifest mismatch')
        required_columns = {
            'pet_special_effect': {'pet_id', 'effect_key', 'display_in_pet_info'},
            'pet_special_effect_icon': {
                'pet_id',
                'effect_key',
                'icon_kind',
                'icon_asset_key',
            },
            'pet_special_effect_source': {
                'pet_id',
                'effect_key',
                'source_kind',
                'resolution_rule',
            },
        }
        for table, required in required_columns.items():
            columns = {
                column[1] for column in conn.execute(f'PRAGMA table_info({table})')
            }
            if not required <= columns:
                raise ValueError(f'snapshot missing required columns: {table}')


def select(root: Path, saved: Path) -> None:
    if saved.exists():
        raise ValueError('checkpoint already selected')
    root.mkdir(exist_ok=True)
    root.rename(saved)
    namespace = saved / 'current'
    if namespace.exists() and not namespace.is_dir():
        raise ValueError('invalid current checkpoint namespace')
    if namespace.is_dir():
        shutil.copytree(namespace, root)
    else:
        root.mkdir()
        # Carry official notice history, not the legacy data publication checkpoint.
        maintenance = saved / 'maintenance-cycle.json'
        if maintenance.is_file():
            shutil.copyfile(maintenance, root / maintenance.name)


def merge(root: Path, saved: Path) -> None:
    if not saved.is_dir() or (root / 'current').exists():
        raise ValueError('invalid selected checkpoint')
    namespace = saved / 'current'
    if namespace.exists():
        shutil.rmtree(namespace)
    root.rename(namespace)
    saved.rename(root)


def download_previous(path: Path, repository: str) -> None:
    tag = 'seerapi-data-latest'
    result = subprocess.run(
        ['gh', 'api', f'repos/{repository}/releases/tags/{tag}'],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        if 'HTTP 404' in result.stderr:
            path.unlink(missing_ok=True)
            return
        raise RuntimeError(f'cannot inspect current release: {result.stderr}')
    names = {item['name'] for item in json.loads(result.stdout)['assets']}
    required = {
        'seerapi-data.sqlite',
        'seerapi-data.sqlite.sha256',
        'seerapi-data-verified.sha256',
    }
    if not required <= names:
        raise ValueError(
            'current release exists but its data, checksum or verification is missing'
        )
    with tempfile.TemporaryDirectory() as directory:
        subprocess.run(
            [
                'gh',
                'release',
                'download',
                tag,
                '--repo',
                repository,
                '--pattern',
                'seerapi-data.sqlite*',
                '--pattern',
                'seerapi-data-verified.sha256',
                '--dir',
                directory,
            ],
            check=True,
        )
        database = Path(directory) / 'seerapi-data.sqlite'
        manifest = (Path(directory) / 'seerapi-data.sqlite.sha256').read_bytes()
        verified = (Path(directory) / 'seerapi-data-verified.sha256').read_bytes()
        if manifest != verified:
            raise ValueError('published database is not the last verified release')
        checksum = manifest.decode('ascii').split()
        digest = hashlib.sha256(database.read_bytes()).hexdigest()
        if len(checksum) != 2 or checksum != [digest, 'seerapi-data.sqlite']:
            raise ValueError('current release checksum mismatch')
        verify(database)
        shutil.copyfile(database, path)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('operation', choices=('select', 'merge', 'verify', 'download'))
    parser.add_argument('snapshot', nargs='?', type=Path)
    args = parser.parse_args()
    if args.operation in {'verify', 'download'}:
        if args.snapshot is None:
            parser.error('operation requires a snapshot')
        if args.operation == 'verify':
            verify(args.snapshot)
        else:
            download_previous(args.snapshot, os.environ['GITHUB_REPOSITORY'])
    else:
        root = Path('.build-state')
        saved = Path(os.environ['RUNNER_TEMP']) / 'seerapi-current-checkpoint'
        (select if args.operation == 'select' else merge)(root, saved)


if __name__ == '__main__':
    main()
