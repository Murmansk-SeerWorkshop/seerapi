from pathlib import Path
import sqlite3
import subprocess

import pytest

from scripts import release_current_state
from scripts import release_v4_state as state
from scripts.release_effect_schema import remove_structured_pet_effects


def test_producer_input_keeps_ordinary_status_and_glossary() -> None:
    with sqlite3.connect(':memory:') as conn:
        conn.executescript("""
            CREATE TABLE pet_special_effect(id);
            CREATE TABLE pet_special_effect_icon(id);
            CREATE TABLE pet_effect_panel(id);
            CREATE TABLE special_effect_status(id);
            CREATE TABLE glossary_entry(id);
            CREATE TABLE seerapi_metadata(key, value);
            INSERT INTO special_effect_status VALUES (101);
            INSERT INTO glossary_entry VALUES (102);
            INSERT INTO seerapi_metadata VALUES
              ('config_package_version', 'fixture'),
              ('pet_effect_association_contract', '3');
        """)
        remove_structured_pet_effects(conn)
        remove_structured_pet_effects(conn)
        tables = {row[0] for row in conn.execute('SELECT name FROM sqlite_master')}
        assert tables == {'special_effect_status', 'glossary_entry', 'seerapi_metadata'}
        assert conn.execute('SELECT id FROM special_effect_status').fetchone() == (101,)
        assert conn.execute('SELECT id FROM glossary_entry').fetchone() == (102,)
        assert conn.execute('SELECT key,value FROM seerapi_metadata').fetchall() == [
            ('config_package_version', 'fixture')
        ]


def test_checkpoint_namespace_preserves_legacy(tmp_path: Path) -> None:
    root, saved = tmp_path / 'state', tmp_path / 'saved'
    root.mkdir()
    (root / 'legacy').write_text('untouched')
    (root / 'maintenance-cycle.json').write_text('verified notice history')
    release_current_state.select(root, saved)
    assert not (root / 'legacy').exists()
    assert (root / 'maintenance-cycle.json').read_text() == 'verified notice history'
    (root / 'checkpoint').write_text('current')
    release_current_state.merge(root, saved)
    assert (root / 'legacy').read_text() == 'untouched'
    release_current_state.select(root, saved)
    assert (root / 'checkpoint').read_text() == 'current'
    release_current_state.merge(root, saved)


@pytest.mark.parametrize(
    ('version', 'valid'), [('3', False), ('4', True), (None, False)]
)
def test_snapshot_contract(tmp_path: Path, version: str | None, valid: bool) -> None:
    path = tmp_path / 'db.sqlite'
    with sqlite3.connect(path) as conn:
        conn.execute('CREATE TABLE seerapi_metadata (key TEXT, value TEXT)')
        if version:
            conn.execute(
                'INSERT INTO seerapi_metadata VALUES (?, ?)',
                ('seerapi_schema_contract_version', version),
            )
    if valid:
        state.verify(path)
    else:
        with pytest.raises(ValueError, match='incompatible snapshot contract'):
            state.verify(path)


def test_workflow_has_no_legacy_database_release_paths() -> None:
    workflow = Path('.github/workflows/build-seerapi-data-db.yml').read_text(
        encoding='utf-8'
    )
    assert 'scripts/release_v4_state.py download' not in workflow
    assert 'tag_name: seerapi-data-latest' in workflow
    assert 'release-tag: seerapi-data-latest' in workflow
    assert 'seerapi-data-v5-history' in workflow
    assert workflow.index('id: verify_release') < workflow.index(
        'Advertise verified database digest'
    )
    publish_marker = workflow.split('Advertise verified database digest', 1)[1]
    assert "if: steps.verify_release.outcome == 'success'" in publish_marker
    assert (
        'gh release upload seerapi-data-latest seerapi-data-verified.sha256'
        in publish_marker
    )


def test_publication_is_blocked_without_comparison_history() -> None:
    workflow = Path('.github/workflows/build-seerapi-data-db.yml').read_text(
        encoding='utf-8'
    )
    step = workflow.split('name: Download previous published database', 1)[1].split(
        'name: Pin a verified pre-maintenance content baseline', 1
    )[0]
    assert 'Publication blocked: seed the current release' in step
    assert 'exit 1' in step.split('else', 1)[1]
    assert workflow.index(
        'name: Download previous published database'
    ) < workflow.index('name: Build new content release index')


def test_first_v4_import_rejects_an_unbound_archival_snapshot(tmp_path: Path) -> None:
    from scripts.release_v4_weekly_bootstrap import stage_legacy

    (tmp_path / 'maintenance-2026-11-27.sqlite.sha256').write_text(
        'a' * 64 + '  maintenance-2026-11-27.sqlite\n', encoding='ascii'
    )
    (tmp_path / 'maintenance-2026-11-27.json').write_text('{}', encoding='utf-8')
    previous = tmp_path / 'previous.sqlite'
    baseline = tmp_path / 'baseline.sqlite'
    with pytest.raises(ValueError, match='verified maintenance binding'):
        stage_legacy(tmp_path, previous, baseline, '2026-11-27T10:00:00+08:00')
    assert not previous.exists()
    assert not baseline.exists()


def test_bootstrap_requires_missing_release_not_missing_asset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / 'previous.sqlite'
    monkeypatch.setattr(
        release_current_state.subprocess,
        'run',
        lambda *a, **k: subprocess.CompletedProcess(a, 1, '', 'HTTP 404'),
    )
    release_current_state.download_previous(target, 'owner/repo')
    assert not target.exists()
    monkeypatch.setattr(
        release_current_state.subprocess,
        'run',
        lambda *a, **k: subprocess.CompletedProcess(a, 0, '{"assets": []}', ''),
    )
    with pytest.raises(ValueError, match='missing'):
        release_current_state.download_previous(target, 'owner/repo')
    monkeypatch.setattr(
        release_current_state.subprocess,
        'run',
        lambda *a, **k: subprocess.CompletedProcess(
            a,
            0,
            '{"assets": [{"name": "seerapi-data.sqlite"},'
            ' {"name": "seerapi-data.sqlite.sha256"}]}',
            '',
        ),
    )
    with pytest.raises(ValueError, match='verification is missing'):
        release_current_state.download_previous(target, 'owner/repo')
    monkeypatch.setattr(
        release_current_state.subprocess,
        'run',
        lambda *a, **k: subprocess.CompletedProcess(a, 1, '', 'HTTP 403'),
    )
    with pytest.raises(RuntimeError):
        release_current_state.download_previous(target, 'owner/repo')
