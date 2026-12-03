"""Project a verified archived comparison input without changing the old release."""

from __future__ import annotations

import argparse
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import tempfile

try:
    from .maintenance_baseline import baseline_boundary, verified_timestamp
    from .new_content_index_release import _load_previous_state
    from .release_contract import finalize_release_contract, schema_fingerprint
    from .release_effect_schema import remove_structured_pet_effects
except ImportError:
    from maintenance_baseline import baseline_boundary, verified_timestamp
    from new_content_index_release import _load_previous_state
    from release_contract import finalize_release_contract, schema_fingerprint
    from release_effect_schema import remove_structured_pet_effects


def _sha256(path: Path) -> str:
    digest = sha256()
    with path.open('rb') as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def project_weekly_input(
    source: Path, target: Path, expected_sha: str, source_contract: str
) -> None:
    """Create a temporary v4 comparison input, never a release or an active database."""
    if source_contract not in {'2', '3'}:
        raise ValueError('unsupported archived input contract')
    if target.exists() or _sha256(source) != expected_sha:
        raise ValueError('archived checksum mismatch or target already exists')

    with tempfile.TemporaryDirectory(dir=target.parent) as directory:
        projected = Path(directory) / 'comparison.sqlite'
        shutil.copyfile(source, projected)
        if _sha256(projected) != expected_sha:
            raise ValueError('archived checksum changed during copy')
        before = _load_previous_state(projected)
        if before is None or not before.baseline_established or not before.source_items:
            raise ValueError('archive has no established weekly comparison')
        with closing(sqlite3.connect(projected)) as connection, connection:
            _project_tables(connection, source_contract)
        finalize_release_contract(projected)
        if _load_previous_state(projected) != before or _sha256(source) != expected_sha:
            raise ValueError('archived comparison state changed during projection')
        target.hardlink_to(projected)


def _project_tables(connection: sqlite3.Connection, source_contract: str) -> None:
    metadata = dict(connection.execute('SELECT key, value FROM seerapi_metadata'))
    tables = tuple(
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    )
    if (
        metadata.get('seerapi_schema_contract_version') != source_contract
        or metadata.get('update_cycle_status') != 'ready'
        or sorted(json.loads(metadata.get('seerapi_schema_tables', '[]')))
        != list(tables)
        or schema_fingerprint(connection, tables)
        != metadata.get('seerapi_schema_fingerprint')
    ):
        raise ValueError('archived schema manifest does not match its SQLite tables')
    remove_structured_pet_effects(connection)
    connection.execute(
        "UPDATE seerapi_metadata SET value='4' WHERE key='seerapi_schema_contract_version'"
    )


def _declared_sha(source: Path) -> str:
    parts = Path(str(source) + '.sha256').read_text(encoding='ascii').split()
    if (
        len(parts) != 2
        or not re.fullmatch('[a-f0-9]{64}', parts[0])
        or parts[1] != source.name
    ):
        raise ValueError('legacy checksum does not identify its downloaded snapshot')
    return parts[0]


def stage_legacy(directory: Path, previous: Path, baseline: Path, cycle: str) -> None:
    cutoff = baseline_boundary(cycle)
    key = cutoff.date().isoformat()
    old_current = directory / 'seerapi-data.sqlite'
    old_baseline = directory / f'maintenance-{key}.sqlite'
    binding_path = directory / f'maintenance-{key}.json'
    binding = json.loads(binding_path.read_text(encoding='utf-8'))
    old_baseline_sha = _declared_sha(old_baseline)
    if (
        binding.get('update_cycle_id') != key
        or binding.get('cutoff') != cutoff.isoformat()
        or binding.get('asset') != old_baseline.name
        or binding.get('sha256') != old_baseline_sha
        or _sha256(old_baseline) != old_baseline_sha
    ):
        raise ValueError(
            'legacy baseline does not match its verified maintenance binding'
        )
    with closing(
        sqlite3.connect(f'{old_baseline.resolve().as_uri()}?mode=ro', uri=True)
    ) as connection:
        version = connection.execute(
            "SELECT value FROM seerapi_metadata WHERE key='seerapi_schema_contract_version'"
        ).fetchone()
    if version is None:
        raise ValueError('legacy baseline has no declared contract')
    project_weekly_input(old_current, previous, _declared_sha(old_current), '3')
    project_weekly_input(old_baseline, baseline, old_baseline_sha, version[0])
    checksum = Path(str(baseline) + '.sha256')
    with checksum.open('x', encoding='ascii') as stream:
        stream.write(f'{_sha256(baseline)}  {baseline.name}\n')
    observed = verified_timestamp(baseline, checksum, cycle)
    if observed is None or binding.get('generated_at') != observed.isoformat():
        raise ValueError(
            'legacy baseline is not confirmed before the maintenance cutoff'
        )


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    if sys.argv[1:2] == ['stage']:
        parser.add_argument('directory', type=Path)
        parser.add_argument('previous', type=Path)
        parser.add_argument('baseline', type=Path)
        parser.add_argument('cycle')
        args = parser.parse_args(sys.argv[2:])
        stage_legacy(args.directory, args.previous, args.baseline, args.cycle)
        sys.exit(0)
    parser.add_argument('source', type=Path)
    parser.add_argument('target', type=Path)
    parser.add_argument('sha256')
    parser.add_argument('source_contract', choices=('2', '3'))
    args = parser.parse_args()
    project_weekly_input(args.source, args.target, args.sha256, args.source_contract)
