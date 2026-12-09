import hashlib
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace

import pytest

from scripts import release_current_state, release_v5_bootstrap
from scripts.release_contract import schema_fingerprint
from scripts.release_v5_bootstrap import verify_baseline


@pytest.mark.parametrize('version', ['3', '4'])
def test_v5_snapshot_rejects_older_contracts(tmp_path: Path, version: str) -> None:
    path = tmp_path / 'snapshot.sqlite'
    with sqlite3.connect(path) as conn:
        conn.execute('CREATE TABLE seerapi_metadata(key TEXT, value TEXT)')
        conn.execute(
            'INSERT INTO seerapi_metadata VALUES (?, ?)',
            ('seerapi_schema_contract_version', version),
        )
    with pytest.raises(ValueError, match='schema manifest mismatch'):
        release_current_state.verify(path)


def test_v5_snapshot_rejects_unsealed_schema(tmp_path: Path) -> None:
    path = tmp_path / 'snapshot.sqlite'
    with sqlite3.connect(path) as conn:
        conn.execute('CREATE TABLE seerapi_metadata(key TEXT, value TEXT)')
        conn.execute(
            'INSERT INTO seerapi_metadata VALUES (?, ?)',
            ('seerapi_schema_contract_version', '5'),
        )
    with pytest.raises(ValueError, match='schema manifest mismatch'):
        release_current_state.verify(path)


def test_v4_baseline_rejects_unbound_input(tmp_path: Path) -> None:
    db = tmp_path / 'maintenance-2026-11-27.sqlite'
    db.write_bytes(b'not a snapshot')
    checksum = tmp_path / 'sum'
    checksum.write_text('0' * 64 + '  ' + db.name)
    binding = tmp_path / 'binding.json'
    binding.write_text('{}')
    with pytest.raises(ValueError, match='binding mismatch'):
        verify_baseline(db, checksum, binding, '2026-11-27T10:00:00+08:00')


def test_v4_bound_baseline_is_readonly_comparison(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / 'maintenance-2026-11-27.sqlite'
    with sqlite3.connect(path) as conn:
        conn.executescript("""
            CREATE TABLE seerapi_metadata(key TEXT, value TEXT);
            INSERT INTO seerapi_metadata VALUES
              ('seerapi_schema_contract_version', '4'), ('update_cycle_status', 'ready');
            CREATE TABLE new_content_release(id INTEGER, generated_at TEXT);
            INSERT INTO new_content_release VALUES (1, '2026-11-26T23:00:00+08:00');
        """)
        tables = ('new_content_release', 'seerapi_metadata')
        conn.executemany(
            'INSERT INTO seerapi_metadata VALUES (?, ?)',
            [
                ('seerapi_schema_tables', json.dumps(tables)),
                ('seerapi_schema_fingerprint', schema_fingerprint(conn, tables)),
            ],
        )
    monkeypatch.setattr(
        release_v5_bootstrap,
        '_load_previous_state',
        lambda path: SimpleNamespace(baseline_established=True, source_items=[1]),
    )
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    checksum = tmp_path / 'checksum'
    checksum.write_text(f'{sha}  {path.name}')
    binding = tmp_path / 'binding.json'
    binding.write_text(
        json.dumps(
            {
                'update_cycle_id': '2026-11-27',
                'cutoff': '2026-11-27T00:00:00+08:00',
                'asset': path.name,
                'sha256': sha,
                'generated_at': '2026-11-26T23:00:00+08:00',
            }
        )
    )
    verify_baseline(path, checksum, binding, '2026-11-27T10:00:00+08:00')
    assert hashlib.sha256(path.read_bytes()).hexdigest() == sha
    binding.write_text(binding.read_text().replace(sha, '0' * 64))
    with pytest.raises(ValueError, match='binding mismatch'):
        verify_baseline(path, checksum, binding, '2026-11-27T10:00:00+08:00')


def test_workflow_uses_only_current_release_and_keeps_history_readonly() -> None:
    workflow = Path('.github/workflows/build-seerapi-data-db.yml').read_text()
    assert 'tag_name: seerapi-data-latest' in workflow
    assert (
        'gh release upload seerapi-data-latest seerapi-data-verified.sha256' in workflow
    )
    assert 'gh release upload seerapi-data-v4' not in workflow
    assert 'scripts/release_v4_state.py download' not in workflow
    assert 'seerapi-data-v5"' not in workflow
    followup = workflow.split(
        'name: Pin a verified pre-maintenance content baseline', 1
    )[1]
    followup = followup.split('name: Collect API data source-history additions', 1)[0]
    assert followup.index('scripts/maintenance_baseline.py') < followup.index(
        'v4-weekly-pin-readonly'
    )
    assert 'from release_v5_bootstrap import verify_baseline' in followup
    assert '::error::No verified maintenance baseline' in followup
    assert 'options+=(--bootstrap-projection' not in workflow
    assert 'if: ${{ false }}' not in workflow
