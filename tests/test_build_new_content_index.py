from dataclasses import replace
from datetime import datetime
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys

import pytest

SCRIPT_PATH = (
    Path(__file__).resolve().parents[1] / 'scripts' / 'build_new_content_index.py'
)
SCRIPT_DIRECTORY = str(SCRIPT_PATH.parent)
if SCRIPT_DIRECTORY not in sys.path:
    sys.path.insert(0, SCRIPT_DIRECTORY)
SPEC = importlib.util.spec_from_file_location('build_new_content_index', SCRIPT_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError
indexer = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = indexer
SPEC.loader.exec_module(indexer)


def test_legacy_source_date_does_not_infer_friday_cycle() -> None:
    assert indexer._source_cycle_date('20260806222000') == '2026-08-07'
    assert indexer._source_cycle_date('20260807090000') == '2026-08-07'


def test_maintenance_index_remains_ready_after_preview_expired(tmp_path, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromisoformat('2026-10-09T18:00:00+08:00').astimezone(tz)

    monkeypatch.setattr(indexer, 'datetime', Clock)
    baseline = tmp_path / 'baseline.sqlite'
    current = tmp_path / 'current.sqlite'
    _create_database(baseline, version='20261008204457', pet_ids=(1,))
    state = indexer.build_release_state(baseline, None, 'baseline')
    indexer.write_release_state(baseline, state, None)
    _create_database(current, version='20261009153137', pet_ids=(1, 2))
    monkeypatch.setattr(
        sys,
        'argv',
        [
            'index',
            '--current',
            str(current),
            '--baseline',
            str(baseline),
            '--current-git-sha',
            'test',
            '--maintenance-mode',
            '--maintenance-start',
            '2026-10-09T10:00:00+08:00',
            '--maintenance-end',
            '2026-10-09T15:00:00+08:00',
            '--cycle-start',
            '2026-09-24T10:00:00+08:00',
            '--cycle-end',
            '2026-10-02T00:00:00+08:00',
        ],
    )
    indexer.main()
    with sqlite3.connect(current) as conn:
        metadata = dict(conn.execute('SELECT key,value FROM seerapi_metadata'))
        assert metadata['update_cycle_status'] == 'ready'
        assert metadata['update_cycle_start'] == '2026-10-09T10:00:00+08:00'
        assert metadata['preview_cycle_end'] == '2026-10-02T00:00:00+08:00'
        assert conn.execute(
            "SELECT 1 FROM new_content_item WHERE category='pet' AND entity_id=2"
        ).fetchone()


def test_empty_official_cycle_is_ready_only_after_source_sync() -> None:
    cycle = '2026-09-24T10:00:00+08:00'
    assert not indexer._source_has_reached_cycle('20260924010000', cycle)
    assert indexer._source_has_reached_cycle('20260924020000', cycle)
    assert indexer._source_has_reached_cycle('20260925010000', cycle)
    assert not indexer._source_has_reached_cycle('unknown', cycle)


def test_preview_cycle_recomputes_against_fixed_pre_window_baseline(
    tmp_path: Path,
) -> None:
    baseline = tmp_path / 'baseline.sqlite'
    current = tmp_path / 'current.sqlite'
    reverted = tmp_path / 'reverted.sqlite'
    _create_database(baseline, version='20260924010000', pet_ids=(1,))
    first = indexer.build_release_state(baseline, None, 'before-window')
    indexer.write_release_state(baseline, first, None)
    _create_database(current, version='20260925010000', pet_ids=(1, 2))
    cycle = '2026-09-24T10:00:00+08:00'
    changed = indexer.build_release_state(
        current, baseline, 'changed', cycle_start=cycle, baseline_path=baseline
    )
    assert changed.weekly_cycle == cycle
    assert {(item.category, item.entity_id) for item in changed.items} >= {('pet', 2)}
    _create_database(reverted, version='20260926010000', pet_ids=(1,))
    restored = indexer.build_release_state(
        reverted, current, 'reverted', cycle_start=cycle, baseline_path=baseline
    )
    assert not any(
        item.category == 'pet' and item.entity_id == 2 for item in restored.items
    )


def test_new_maintenance_batch_drops_items_from_stale_published_cycle(
    tmp_path: Path,
) -> None:
    old = tmp_path / 'before-old-maintenance.sqlite'
    baseline = tmp_path / 'last-update.sqlite'
    current = tmp_path / 'current.sqlite'
    _create_database(old, version='20261008204457', pet_ids=(1,))
    _create_database(baseline, version='20261016152146', pet_ids=(1, 2))
    _create_database(current, version='20261023135840', pet_ids=(1, 2, 3))
    stale = indexer.build_release_state(
        current,
        old,
        'stale',
        cycle_start='2026-10-09T10:00:00+08:00',
        baseline_path=old,
    )
    indexer.write_release_state(current, stale, None)
    assert {item.entity_id for item in stale.items if item.category == 'pet'} == {2, 3}

    refreshed = indexer.build_release_state(
        current,
        current,
        'fixed',
        cycle_start='2026-10-23T11:07:40+08:00',
        baseline_path=baseline,
    )
    assert refreshed.weekly_cycle == '2026-10-23T11:07:40+08:00'
    assert {item.entity_id for item in refreshed.items if item.category == 'pet'} == {3}
    indexer.write_release_state(current, refreshed, stale)
    repeated = indexer.build_release_state(
        current,
        current,
        'repeat',
        cycle_start=refreshed.weekly_cycle,
        baseline_path=baseline,
    )
    assert repeated.items == refreshed.items


def _create_database(path: Path, *, version: str, pet_ids: tuple[int, ...]) -> None:
    with sqlite3.connect(path) as conn:
        conn.executescript(
            """
            CREATE TABLE seerapi_metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE achievement (
                id INTEGER PRIMARY KEY, name TEXT, point INTEGER, desc TEXT, is_hide INTEGER
            );
            CREATE TABLE title_part (
                id INTEGER PRIMARY KEY, name TEXT, original_name TEXT,
                ability_desc TEXT, achievement_id INTEGER
            );
            CREATE TABLE peak_pool (
                id INTEGER PRIMARY KEY, count INTEGER NOT NULL,
                start_time TEXT NOT NULL, end_time TEXT NOT NULL
            );
            CREATE TABLE peak_cost_pool (
                id INTEGER PRIMARY KEY, cost INTEGER NOT NULL,
                name TEXT NOT NULL, start_time TEXT NOT NULL, end_time TEXT NOT NULL
            );
            CREATE TABLE pet (
                id INTEGER PRIMARY KEY, name TEXT,
                peak_pool_id INTEGER, peak_expert_pool_id INTEGER,
                peak_cost_pool_id INTEGER
            );
            CREATE TABLE skill (id INTEGER PRIMARY KEY, name TEXT, info TEXT);
            CREATE TABLE pet_skin (
                id INTEGER PRIMARY KEY, name TEXT, resource_id INTEGER, pet_id INTEGER
            );
            CREATE TABLE mintmark (id INTEGER PRIMARY KEY, name TEXT, desc TEXT);
            CREATE TABLE mintmark_quality (
                mintmark_id INTEGER PRIMARY KEY,
                quality INTEGER NOT NULL
            );
            CREATE TABLE suit (id INTEGER PRIMARY KEY, name TEXT, suit_desc TEXT);
            CREATE TABLE equip (
                id INTEGER PRIMARY KEY, name TEXT, part_type_id INTEGER, suit_id INTEGER
            );
            """
        )
        conn.execute(
            "INSERT INTO seerapi_metadata (key, value) VALUES ('config_package_version', ?)",
            (version,),
        )
        conn.execute(
            "INSERT INTO achievement VALUES (6086031, '不动明王护法', 0, '礼包获得', 0)"
        )
        conn.execute(
            "INSERT INTO title_part VALUES (177, '不动明王护法', '', '', 6086031)"
        )
        conn.executemany(
            'INSERT INTO pet VALUES (?, ?, NULL, NULL, NULL)',
            [(item, f'精灵{item}') for item in pet_ids],
        )
        conn.executemany(
            'INSERT INTO peak_pool VALUES (?, ?, ?, ?)',
            (
                (0, 0, '2026-07-17 10:00:00', '2026-08-14 10:00:00'),
                (2, 2, '2026-07-17 10:00:00', '2026-08-14 10:00:00'),
                (3, 3, '2026-07-17 10:00:00', '2026-08-14 10:00:00'),
            ),
        )
        conn.executemany(
            'INSERT INTO peak_cost_pool VALUES (?, ?, ?, ?, ?)',
            (
                (6, 6, '6点', '2026-07-17 10:00:00', '2026-08-14 10:00:00'),
                (20, 20, '20点', '2026-07-17 10:00:00', '2026-08-14 10:00:00'),
                (35, 35, '35点', '2026-07-17 10:00:00', '2026-08-14 10:00:00'),
            ),
        )
        conn.execute("INSERT INTO skill VALUES (9000, '基础技能', '基础效果')")
        conn.execute("INSERT INTO pet_skin VALUES (100, '皮肤', 100, ?)", (pet_ids[0],))
        conn.execute("INSERT INTO mintmark VALUES (200, '刻印', '刻印描述')")
        conn.execute('INSERT INTO mintmark_quality VALUES (200, 5)')
        conn.execute("INSERT INTO suit VALUES (300, '套装', '套装描述')")
        conn.execute("INSERT INTO equip VALUES (400, '部件', 0, 300)")
        conn.execute("INSERT INTO equip VALUES (401, '座驾', 6, 300)")
        conn.execute(
            'ALTER TABLE mintmark ADD COLUMN type_id INTEGER NOT NULL DEFAULT 1'
        )
        conn.execute(
            'ALTER TABLE mintmark ADD COLUMN rarity_id INTEGER NOT NULL DEFAULT 4'
        )


def _add_equip_bonus(
    path: Path,
    *,
    equip_id: int,
    bonus_id: int,
    atk: int,
) -> None:
    with sqlite3.connect(path) as conn:
        conn.executescript(
            """
            ALTER TABLE equip ADD COLUMN bonus_id INTEGER;
            CREATE TABLE equip_bonus_attr (
                id INTEGER PRIMARY KEY,
                atk INTEGER NOT NULL,
                hp INTEGER NOT NULL,
                percent INTEGER NOT NULL
            );
            CREATE TABLE equip_bonus (
                id INTEGER PRIMARY KEY,
                desc TEXT NOT NULL,
                effect_in_use_id INTEGER,
                newse_id INTEGER,
                attribute_id INTEGER,
                hit_rate INTEGER,
                dodge_rate INTEGER,
                crit_rate INTEGER
            );
            """
        )
        conn.execute(
            'INSERT INTO equip_bonus_attr VALUES (?, ?, 0, 0)',
            (bonus_id, atk),
        )
        conn.execute(
            "INSERT INTO equip_bonus VALUES (?, '攻击加成', NULL, NULL, ?, NULL, NULL, NULL)",
            (bonus_id, bonus_id),
        )
        conn.execute(
            'UPDATE equip SET bonus_id = ? WHERE id = ?',
            (bonus_id, equip_id),
        )


def test_reviewed_restoration_is_not_reported_as_a_new_game_release(tmp_path):
    old = tmp_path / 'old.sqlite'
    current = tmp_path / 'current.sqlite'
    _create_database(old, version='20260724090000', pet_ids=(1,))
    _create_database(current, version='20260731090000', pet_ids=(1, 2, 4543))
    with sqlite3.connect(current) as conn:
        conn.execute("UPDATE pet SET name='九青' WHERE id=4543")
        conn.execute("INSERT INTO skill VALUES (36798,'生尘眷盼','restored')")
        conn.execute("INSERT INTO skill VALUES (99999,'本周新技能','new')")
    state = indexer.build_release_state(
        current,
        old,
        'restoration',
        (
            indexer.SourceHistoryAddition('pet', 4543),
            indexer.SourceHistoryAddition('skill', 36798),
        ),
    )
    keys = {(r.category, r.entity_id) for r in state.items}
    assert keys == {('pet', 2), ('skill', 99999)}
    assert ('pet', 4543) in {(r.category, r.entity_id) for r in state.source_items}
    assert ('skill', 36798) in {(r.category, r.entity_id) for r in state.source_items}
    indexer.write_release_state(current, state, None)
    rebuilt = indexer.build_release_state(current, current, 'rebuild')
    assert {(r.category, r.entity_id) for r in rebuilt.items} == keys


def test_restored_skill_can_still_report_a_later_official_modification(tmp_path):
    old = tmp_path / 'old.sqlite'
    current = tmp_path / 'current.sqlite'
    for path, version, text in (
        (old, '20260724090000', 'old'),
        (current, '20260731090000', 'new'),
    ):
        _create_database(path, version=version, pet_ids=(1, 4543))
        with sqlite3.connect(path) as conn:
            conn.execute("INSERT INTO skill VALUES (36798,'生尘眷盼',?)", (text,))
    state = indexer.build_release_state(current, old, 'updated')
    assert [(r.category, r.entity_id, r.change_kind) for r in state.items] == [
        ('skill', 36798, 'modified'),
    ]


def test_new_week_records_only_new_rows_and_zero_point_achievement(
    tmp_path: Path,
) -> None:
    previous_path = tmp_path / 'previous.sqlite'
    current_path = tmp_path / 'current.sqlite'
    _create_database(previous_path, version='20260724090000', pet_ids=(1,))
    _create_database(current_path, version='20260731090000', pet_ids=(1, 2))

    state = indexer.build_release_state(current_path, previous_path, 'current-sha')

    assert state.baseline_established is True
    assert [(item.category, item.entity_id) for item in state.items] == [('pet', 2)]

    # Achievements compare by id and include zero-point rows when they are new.
    with sqlite3.connect(previous_path) as conn:
        conn.execute('DELETE FROM achievement WHERE id = 6086031')
        conn.execute('DELETE FROM title_part WHERE achievement_id = 6086031')
    state = indexer.build_release_state(current_path, previous_path, 'current-sha')
    achievement = next(item for item in state.items if item.category == 'achievement')
    assert achievement.entity_id == 6086031
    assert achievement.payload['point'] == 0
    assert achievement.payload['titles'] == [
        {'id': 177, 'name': '不动明王护法', 'original_name': '', 'ability_desc': ''}
    ]


def test_same_version_rebuild_preserves_existing_index_and_removed_rows_drop(
    tmp_path: Path,
) -> None:
    previous_path = tmp_path / 'previous.sqlite'
    current_path = tmp_path / 'current.sqlite'
    _create_database(previous_path, version='20260731090000', pet_ids=(1, 2))
    first = indexer.build_release_state(
        current_path=previous_path, previous_path=None, current_git_sha='old'
    )
    # Simulate an already-published weekly index rather than a first baseline.
    first = indexer.ReleaseState(
        first.config_version,
        'old',
        first.weekly_cycle,
        True,
        (
            next(
                item
                for item in indexer.load_current_items(sqlite3.connect(previous_path))
                if item.category == 'pet' and item.entity_id == 2
            ),
        ),
    )
    indexer.write_release_state(previous_path, first, None)
    _create_database(current_path, version='20260731090000', pet_ids=(1,))

    state = indexer.build_release_state(current_path, previous_path, 'new')

    assert state.baseline_established is True
    assert state.items == ()


def test_same_version_source_change_is_still_indexed(tmp_path: Path) -> None:
    previous_path = tmp_path / 'previous.sqlite'
    current_path = tmp_path / 'current.sqlite'
    _create_database(previous_path, version='20260731090000', pet_ids=(1,))
    _create_database(current_path, version='20260731090000', pet_ids=(1, 2))

    state = indexer.build_release_state(current_path, previous_path, 'current-sha')

    assert [(item.category, item.entity_id) for item in state.items] == [('pet', 2)]
    assert all(
        category.comparison_ready
        for category in state.category_states
        if category.category == 'pet'
    )


def test_renumbered_item_with_same_semantic_content_is_not_new(tmp_path: Path) -> None:
    previous_path = tmp_path / 'previous.sqlite'
    current_path = tmp_path / 'current.sqlite'
    _create_database(previous_path, version='20260731090000', pet_ids=(1,))
    _create_database(current_path, version='20260731090000', pet_ids=(2,))
    with sqlite3.connect(current_path) as conn:
        conn.execute("UPDATE pet SET name = '精灵1' WHERE id = 2")

    state = indexer.build_release_state(current_path, previous_path, 'current-sha')

    assert all(item.category != 'pet' for item in state.items)


def test_pet_semantic_digest_ignores_weekly_pool_and_skill_definition_noise() -> None:
    before = indexer.ContentItem(
        'pet',
        1,
        '测试精灵',
        1,
        {
            'stats': {
                'type_id': 1,
                'peak_pool_id': 1,
                'peak_expert_pool_id': 2,
                'peak_pool_vote_id': 3,
            },
            'skills': [
                {
                    'id': 100,
                    'learning_level': 1,
                    'is_special': False,
                    'is_advanced': False,
                    'is_fifth': False,
                    'info': '待添加',
                }
            ],
        },
    )
    after = indexer.ContentItem(
        'pet',
        1,
        '测试精灵',
        1,
        {
            'stats': {
                'type_id': 1,
                'peak_pool_id': 0,
                'peak_expert_pool_id': 0,
                'peak_pool_vote_id': 0,
            },
            'skills': [
                {
                    'id': 100,
                    'learning_level': 1,
                    'is_special': False,
                    'is_advanced': False,
                    'is_fifth': False,
                    'info': '正式技能说明',
                }
            ],
        },
    )

    assert before.semantic_digest == after.semantic_digest

    changed_relation = replace(
        after,
        payload={
            **after.payload,
            'skills': [{**after.payload['skills'][0], 'learning_level': 5}],
        },
    )
    assert before.semantic_digest != changed_relation.semantic_digest


def test_peak_pool_changes_keep_zero_distinct_from_unlimited(tmp_path: Path) -> None:
    previous_path = tmp_path / 'previous.sqlite'
    current_path = tmp_path / 'current.sqlite'
    _create_database(previous_path, version='20260807100000', pet_ids=(1, 2, 3))
    _create_database(current_path, version='20260814100000', pet_ids=(1, 2, 3))
    with sqlite3.connect(previous_path) as conn:
        conn.executemany(
            'UPDATE pet SET peak_pool_id = ? WHERE id = ?',
            ((2, 1), (3, 2), (0, 3)),
        )
    with sqlite3.connect(current_path) as conn:
        conn.executemany(
            'UPDATE pet SET peak_pool_id = ? WHERE id = ?',
            ((0, 1), (None, 2), (2, 3)),
        )

    state = indexer.build_release_state(current_path, previous_path, 'current-sha')

    changes = {
        item.entity_id: item.payload
        for item in state.items
        if item.category == 'peak_pool'
    }
    assert changes == {
        1: {'previous_limit': 2, 'current_limit': 0},
        2: {'previous_limit': 3, 'current_limit': None},
        3: {'previous_limit': 0, 'current_limit': 2},
    }
    assert all(
        item.change_kind == 'modified'
        for item in state.items
        if item.category == 'peak_pool'
    )


def test_peak_expert_pool_tracks_both_change_directions(tmp_path: Path) -> None:
    previous_path = tmp_path / 'previous.sqlite'
    current_path = tmp_path / 'current.sqlite'
    _create_database(previous_path, version='20260807100000', pet_ids=(1, 2, 3))
    _create_database(current_path, version='20260814100000', pet_ids=(1, 2, 3))
    with sqlite3.connect(previous_path) as conn:
        conn.executemany(
            'UPDATE pet SET peak_expert_pool_id = ? WHERE id = ?',
            ((None, 1), (0, 2), (0, 3)),
        )
    with sqlite3.connect(current_path) as conn:
        conn.executemany(
            'UPDATE pet SET peak_expert_pool_id = ? WHERE id = ?',
            ((0, 1), (None, 2), (0, 3)),
        )

    state = indexer.build_release_state(current_path, previous_path, 'current-sha')

    changes = {
        item.entity_id: item.payload
        for item in state.items
        if item.category == 'peak_expert_pool'
    }
    assert changes == {
        1: {'previous_limit': None, 'current_limit': 0},
        2: {'previous_limit': 0, 'current_limit': None},
    }


def test_same_week_pool_changes_keep_origin_and_drop_reverts(tmp_path: Path) -> None:
    baseline_path = tmp_path / 'baseline.sqlite'
    previous_path = tmp_path / 'previous.sqlite'
    current_path = tmp_path / 'current.sqlite'
    _create_database(baseline_path, version='20260807100000', pet_ids=(1, 2))
    _create_database(previous_path, version='20260814100000', pet_ids=(1, 2))
    _create_database(current_path, version='20260815100000', pet_ids=(1, 2))
    with sqlite3.connect(baseline_path) as conn:
        conn.executemany(
            'UPDATE pet SET peak_pool_id = ? WHERE id = ?',
            ((3, 1), (3, 2)),
        )
    with sqlite3.connect(previous_path) as conn:
        conn.executemany(
            'UPDATE pet SET peak_pool_id = ? WHERE id = ?',
            ((2, 1), (2, 2)),
        )
    cycle = '2026-08-14T10:00:00+08:00'
    first = indexer.build_release_state(
        previous_path,
        baseline_path,
        'first-sha',
        cycle_start=cycle,
        baseline_path=baseline_path,
    )
    indexer.write_release_state(previous_path, first, None)
    with sqlite3.connect(current_path) as conn:
        conn.executemany(
            'UPDATE pet SET peak_pool_id = ? WHERE id = ?',
            ((0, 1), (3, 2)),
        )

    state = indexer.build_release_state(
        current_path,
        previous_path,
        'second-sha',
        cycle_start=cycle,
        baseline_path=baseline_path,
    )

    changes = {
        item.entity_id: item.payload
        for item in state.items
        if item.category == 'peak_pool'
    }
    assert changes == {
        1: {'previous_limit': 3, 'current_limit': 0},
    }


def test_master_pool_uses_existing_pet_cost_relation(tmp_path: Path) -> None:
    previous_path = tmp_path / 'previous.sqlite'
    current_path = tmp_path / 'current.sqlite'
    _create_database(previous_path, version='20260828100000', pet_ids=(1, 2, 3))
    _create_database(current_path, version='20260904100000', pet_ids=(1, 2, 3, 4))
    with sqlite3.connect(previous_path) as conn:
        conn.executemany(
            'UPDATE pet SET peak_cost_pool_id = ? WHERE id = ?',
            ((20, 1), (6, 2)),
        )
    with sqlite3.connect(current_path) as conn:
        conn.executemany(
            'UPDATE pet SET peak_cost_pool_id = ? WHERE id = ?',
            ((6, 1), (None, 2), (35, 3), (20, 4)),
        )

    state = indexer.build_release_state(current_path, previous_path, 'current-sha')

    changes = {
        item.entity_id: item.payload
        for item in state.items
        if item.category == 'peak_master_pool'
    }
    assert changes == {
        1: {'previous_limit': 20, 'current_limit': 6},
        2: {'previous_limit': 6, 'current_limit': None},
        3: {'previous_limit': None, 'current_limit': 35},
        4: {'previous_limit': None, 'current_limit': 20},
    }


def test_master_pool_first_observation_does_not_invent_changes(tmp_path: Path) -> None:
    previous_path = tmp_path / 'previous.sqlite'
    current_path = tmp_path / 'current.sqlite'
    _create_database(previous_path, version='20260828100000', pet_ids=(1,))
    _create_database(current_path, version='20260904100000', pet_ids=(1,))
    with sqlite3.connect(previous_path) as conn:
        conn.execute('DROP TABLE peak_cost_pool')
    with sqlite3.connect(current_path) as conn:
        conn.execute('UPDATE pet SET peak_cost_pool_id = 35 WHERE id = 1')

    state = indexer.build_release_state(current_path, previous_path, 'current-sha')

    assert not [item for item in state.items if item.category == 'peak_master_pool']
    category_state = next(
        state for state in state.category_states if state.category == 'peak_master_pool'
    )
    assert (category_state.comparison_ready, category_state.reason) == (
        False,
        'first_observation',
    )


def test_master_pool_same_week_keeps_origin_and_drops_reverts(tmp_path: Path) -> None:
    baseline_path = tmp_path / 'baseline.sqlite'
    previous_path = tmp_path / 'previous.sqlite'
    current_path = tmp_path / 'current.sqlite'
    _create_database(baseline_path, version='20260828100000', pet_ids=(1, 2))
    _create_database(previous_path, version='20260904100000', pet_ids=(1, 2))
    _create_database(current_path, version='20260905100000', pet_ids=(1, 2))
    with sqlite3.connect(baseline_path) as conn:
        conn.executemany(
            'UPDATE pet SET peak_cost_pool_id = ? WHERE id = ?',
            ((20, 1), (20, 2)),
        )
    with sqlite3.connect(previous_path) as conn:
        conn.executemany(
            'UPDATE pet SET peak_cost_pool_id = ? WHERE id = ?',
            ((10, 1), (10, 2)),
        )
    cycle = '2026-09-04T10:00:00+08:00'
    first = indexer.build_release_state(
        previous_path,
        baseline_path,
        'first-sha',
        cycle_start=cycle,
        baseline_path=baseline_path,
    )
    indexer.write_release_state(previous_path, first, None)
    with sqlite3.connect(current_path) as conn:
        conn.executemany(
            'UPDATE pet SET peak_cost_pool_id = ? WHERE id = ?',
            ((6, 1), (20, 2)),
        )

    state = indexer.build_release_state(
        current_path,
        previous_path,
        'second-sha',
        cycle_start=cycle,
        baseline_path=baseline_path,
    )

    changes = {
        item.entity_id: item.payload
        for item in state.items
        if item.category == 'peak_master_pool'
    }
    assert changes == {1: {'previous_limit': 20, 'current_limit': 6}}


def test_skill_semantic_digest_ignores_linked_pet_list() -> None:
    before = indexer.ContentItem(
        'skill',
        100,
        '测试技能',
        100,
        {'power': 100, 'info': '技能说明', 'pets': [{'id': 1}]},
    )
    after = indexer.ContentItem(
        'skill',
        100,
        '测试技能',
        100,
        {'power': 100, 'info': '技能说明', 'pets': [{'id': 2}]},
    )

    assert before.semantic_digest == after.semantic_digest
    assert (
        before.semantic_digest
        != replace(
            after,
            payload={**after.payload, 'info': '修正后的技能说明'},
        ).semantic_digest
    )


def test_mintmark_semantic_digest_ignores_rarity_but_tracks_quality() -> None:
    before = indexer.ContentItem(
        'mintmark',
        200,
        '测试刻印',
        200,
        {'desc': '官方描述', 'type_id': 1, 'rarity_id': 4, 'quality': 5},
    )

    rarity_corrected = replace(
        before,
        payload={**before.payload, 'rarity_id': 1},
    )
    quality_changed = replace(
        before,
        payload={**before.payload, 'quality': 4},
    )
    description_changed = replace(
        before,
        payload={**before.payload, 'desc': '修正后的官方描述'},
    )
    type_changed = replace(
        before,
        payload={**before.payload, 'type_id': 2},
    )

    assert before.semantic_digest == rarity_corrected.semantic_digest
    assert before.semantic_digest != quality_changed.semantic_digest
    assert before.semantic_digest != description_changed.semantic_digest
    assert before.semantic_digest != type_changed.semantic_digest


def test_equip_bonus_row_renumbering_is_not_a_content_change(tmp_path: Path) -> None:
    previous_path = tmp_path / 'previous.sqlite'
    current_path = tmp_path / 'current.sqlite'
    _create_database(previous_path, version='20260724090000', pet_ids=(1,))
    _create_database(current_path, version='20260731090000', pet_ids=(1,))
    _add_equip_bonus(previous_path, equip_id=400, bonus_id=4, atk=10)
    _add_equip_bonus(current_path, equip_id=400, bonus_id=7, atk=10)

    state = indexer.build_release_state(current_path, previous_path, 'current-sha')

    assert not {
        (item.category, item.entity_id)
        for item in state.items
        if item.category == 'equip'
    }

    with sqlite3.connect(current_path) as conn:
        conn.execute('UPDATE equip_bonus_attr SET atk = 11 WHERE id = 7')
    changed = indexer.build_release_state(
        current_path,
        previous_path,
        'current-sha',
    )
    assert ('equip', 400, 'modified') in {
        (item.category, item.entity_id, item.change_kind) for item in changed.items
    }


def test_semantic_schema_upgrade_prunes_legacy_noise_in_same_week(
    tmp_path: Path,
) -> None:
    previous_path = tmp_path / 'previous.sqlite'
    current_path = tmp_path / 'current.sqlite'
    _create_database(previous_path, version='20260731090000', pet_ids=(1,))
    _create_database(current_path, version='20260731090000', pet_ids=(1,))
    _add_equip_bonus(previous_path, equip_id=400, bonus_id=4, atk=10)
    _add_equip_bonus(current_path, equip_id=400, bonus_id=7, atk=10)
    baseline = indexer.build_release_state(previous_path, None, 'old-sha')
    equip = next(
        item
        for item in indexer.load_current_items(sqlite3.connect(previous_path))
        if item.category == 'equip' and item.entity_id == 400
    )
    legacy = replace(
        baseline,
        baseline_established=True,
        items=(equip.with_change_kind('modified'),),
        semantic_schema_version=1,
    )
    indexer.write_release_state(previous_path, legacy, None)

    state = indexer.build_release_state(current_path, previous_path, 'current-sha')

    assert all(item.category != 'equip' for item in state.items)


def test_semantic_v3_migration_prunes_rarity_only_mintmarks_and_keeps_additions(
    tmp_path: Path,
) -> None:
    previous_path = tmp_path / 'previous.sqlite'
    current_path = tmp_path / 'current.sqlite'
    _create_database(previous_path, version='20260731090000', pet_ids=(1,))
    _create_database(current_path, version='20260731090000', pet_ids=(1,))
    with sqlite3.connect(current_path) as conn:
        conn.execute('UPDATE mintmark SET rarity_id = 1 WHERE id = 200')
        conn.execute(
            """
            INSERT INTO mintmark (id, name, desc, type_id, rarity_id)
            VALUES (201, '新增刻印', '新增刻印描述', 2, 1)
            """
        )
        conn.execute('INSERT INTO mintmark_quality VALUES (201, 5)')

    baseline = indexer.build_release_state(previous_path, None, 'old-sha')
    legacy_mintmark = next(
        item
        for item in indexer.load_current_items(sqlite3.connect(previous_path))
        if item.category == 'mintmark' and item.entity_id == 200
    )
    legacy = replace(
        baseline,
        baseline_established=True,
        items=(legacy_mintmark.with_change_kind('modified'),),
        semantic_schema_version=2,
    )
    indexer.write_release_state(previous_path, legacy, None)

    state = indexer.build_release_state(
        current_path,
        previous_path,
        'current-sha',
        (indexer.SourceHistoryAddition('mintmark', 201),),
    )

    assert [
        (item.category, item.entity_id, item.change_kind) for item in state.items
    ] == [('mintmark', 201, 'added')]
    assert state.items[0].payload == {
        'desc': '新增刻印描述',
        'type_id': 2,
        'rarity_id': 1,
        'quality': 5,
    }


def test_semantic_v3_migration_keeps_real_skill_changes_from_v2_snapshot(
    tmp_path: Path,
) -> None:
    previous_path = tmp_path / 'previous.sqlite'
    current_path = tmp_path / 'current.sqlite'
    _create_database(previous_path, version='20260731090000', pet_ids=(1,))
    _create_database(current_path, version='20260731090000', pet_ids=(1,))
    with sqlite3.connect(current_path) as conn:
        conn.execute("UPDATE skill SET info = '正式技能说明' WHERE id = 9000")

    baseline = indexer.build_release_state(previous_path, None, 'old-sha')
    legacy = replace(
        baseline,
        baseline_established=True,
        semantic_schema_version=2,
    )
    indexer.write_release_state(previous_path, legacy, None)

    state = indexer.build_release_state(current_path, previous_path, 'current-sha')

    assert ('skill', 9000, 'modified') in {
        (item.category, item.entity_id, item.change_kind) for item in state.items
    }


def test_same_week_accumulates_incremental_rows(tmp_path: Path) -> None:
    prior_raw = tmp_path / 'prior-raw.sqlite'
    previous_path = tmp_path / 'previous.sqlite'
    current_path = tmp_path / 'current.sqlite'
    _create_database(prior_raw, version='20260725090000', pet_ids=(1,))
    _create_database(previous_path, version='20260729090000', pet_ids=(1, 2))
    cycle = '2026-07-28T10:00:00+08:00'
    prior_state = indexer.build_release_state(
        previous_path,
        prior_raw,
        'old',
        cycle_start=cycle,
        baseline_path=prior_raw,
    )
    indexer.write_release_state(previous_path, prior_state, None)
    _create_database(current_path, version='20260730090000', pet_ids=(1, 2, 3))

    state = indexer.build_release_state(
        current_path,
        previous_path,
        'new',
        cycle_start=cycle,
        baseline_path=prior_raw,
    )

    assert [(item.category, item.entity_id) for item in state.items] == [
        ('pet', 2),
        ('pet', 3),
    ]


def test_existing_entity_content_changes_are_marked_modified(tmp_path: Path) -> None:
    previous_path = tmp_path / 'previous.sqlite'
    current_path = tmp_path / 'current.sqlite'
    _create_database(previous_path, version='20260724090000', pet_ids=(1,))
    _create_database(current_path, version='20260731090000', pet_ids=(1,))
    with sqlite3.connect(current_path) as conn:
        conn.execute("UPDATE pet SET name = '调整后的精灵' WHERE id = 1")

    state = indexer.build_release_state(current_path, previous_path, 'current-sha')

    assert ('pet', 1, 'modified') in {
        (item.category, item.entity_id, item.change_kind) for item in state.items
    }
    assert all(item.category != 'pet_skin' for item in state.items)


def test_new_skills_include_their_available_payload(tmp_path: Path) -> None:
    previous_path = tmp_path / 'previous.sqlite'
    current_path = tmp_path / 'current.sqlite'
    _create_database(previous_path, version='20260724090000', pet_ids=(1,))
    _create_database(current_path, version='20260731090000', pet_ids=(1,))
    with sqlite3.connect(current_path) as conn:
        conn.execute("INSERT INTO skill VALUES (9001, '新增技能', '新增技能效果')")

    state = indexer.build_release_state(current_path, previous_path, 'current-sha')

    skill = next(item for item in state.items if item.category == 'skill')
    assert skill.entity_id == 9001
    assert skill.name == '新增技能'
    assert skill.payload['info'] == '新增技能效果'


def test_new_category_uses_previous_raw_table_as_its_source_snapshot(
    tmp_path: Path,
) -> None:
    previous_path = tmp_path / 'previous.sqlite'
    current_path = tmp_path / 'current.sqlite'
    _create_database(previous_path, version='20260724090000', pet_ids=(1,))
    baseline = indexer.build_release_state(previous_path, None, 'old')
    indexer.write_release_state(previous_path, baseline, None)
    with sqlite3.connect(previous_path) as conn:
        conn.execute("DELETE FROM new_content_source_snapshot WHERE category = 'skill'")
        conn.execute("DELETE FROM new_content_source_category WHERE category = 'skill'")
    _create_database(current_path, version='20260731090000', pet_ids=(1,))
    with sqlite3.connect(current_path) as conn:
        conn.execute("INSERT INTO skill VALUES (9001, '新增技能', '新增技能效果')")

    state = indexer.build_release_state(current_path, previous_path, 'current-sha')

    categories = {item.category: item for item in state.category_states}
    assert categories['skill'].comparison_ready is True
    assert ('skill', 9001) in {(item.category, item.entity_id) for item in state.items}


def test_source_history_additions_repair_an_overwritten_same_version_baseline(
    tmp_path: Path,
) -> None:
    previous_path = tmp_path / 'previous.sqlite'
    current_path = tmp_path / 'current.sqlite'
    additions_path = tmp_path / 'additions.json'
    _create_database(previous_path, version='20260730210447', pet_ids=(1, 2))
    baseline = indexer.build_release_state(previous_path, None, 'old')
    indexer.write_release_state(previous_path, baseline, None)
    _create_database(current_path, version='20260730210447', pet_ids=(1, 2))
    additions_path.write_text(
        '{"additions": [{"category": "pet", "entity_id": 2}]}',
        encoding='utf-8',
    )

    state = indexer.build_release_state(
        current_path,
        previous_path,
        'current-sha',
        indexer.load_source_history_additions(additions_path),
    )

    assert [
        (item.category, item.entity_id, item.change_kind) for item in state.items
    ] == [('pet', 2, 'added')]


def test_source_history_addition_is_deduplicated_from_new_cycle_diff(
    tmp_path: Path,
) -> None:
    previous_path = tmp_path / 'previous.sqlite'
    current_path = tmp_path / 'current.sqlite'
    _create_database(previous_path, version='20260724090000', pet_ids=(1,))
    _create_database(current_path, version='20260731090000', pet_ids=(1, 2))

    state = indexer.build_release_state(
        current_path,
        previous_path,
        'current-sha',
        (indexer.SourceHistoryAddition('pet', 2),),
    )

    assert [
        (item.category, item.entity_id, item.change_kind) for item in state.items
    ] == [('pet', 2, 'added')]


def test_source_history_additions_route_equip_mounts_to_the_runtime_category(
    tmp_path: Path,
) -> None:
    database = tmp_path / 'current.sqlite'
    _create_database(database, version='20260730210447', pet_ids=(1,))
    with sqlite3.connect(database) as conn:
        current = indexer.load_current_items(conn)

    items = indexer._source_history_items(
        current,
        (indexer.SourceHistoryAddition('equip', 401),),
    )

    assert [(item.category, item.entity_id, item.change_kind) for item in items] == [
        ('mount', 401, 'added')
    ]


def test_first_autocard_tables_are_not_reported_as_new(tmp_path: Path) -> None:
    previous_path = tmp_path / 'previous.sqlite'
    current_path = tmp_path / 'current.sqlite'
    _create_database(previous_path, version='20260724090000', pet_ids=(1,))
    _create_database(current_path, version='20260731090000', pet_ids=(1,))
    with sqlite3.connect(current_path) as conn:
        conn.executescript(
            """
            CREATE TABLE autocard_card (id INTEGER PRIMARY KEY, name TEXT, raw_json TEXT);
            CREATE TABLE autocard_role (
                id INTEGER PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL
            );
            CREATE TABLE autocard_role_raw (
                role_id INTEGER PRIMARY KEY, raw_json TEXT NOT NULL
            );
            INSERT INTO autocard_card VALUES (1, '卡牌一号', '{"id": 1, "cardTxt": "原效果"}');
            INSERT INTO autocard_role VALUES (1, '角色一号', '角色描述');
            INSERT INTO autocard_role_raw VALUES (1, '{"id": 1, "skillTxt": "原技能"}');
            """
        )

    state = indexer.build_release_state(current_path, previous_path, 'current-sha')

    assert not {
        (item.category, item.entity_id)
        for item in state.items
        if item.category in {'autocard_card', 'autocard_role'}
    }
    states = {item.category: item for item in state.category_states}
    assert states['autocard_card'].reason == 'first_observation'
    assert states['autocard_role'].reason == 'first_observation'


def test_autocard_cards_and_roles_keep_separate_id_spaces(tmp_path: Path) -> None:
    previous_path = tmp_path / 'previous.sqlite'
    current_path = tmp_path / 'current.sqlite'
    _create_database(previous_path, version='20260724090000', pet_ids=(1,))
    _create_database(current_path, version='20260731090000', pet_ids=(1,))
    for path, card_name, role_name in (
        (previous_path, '旧卡牌', '旧角色'),
        (current_path, '新卡牌', '新角色'),
    ):
        with sqlite3.connect(path) as conn:
            conn.executescript(
                """
                CREATE TABLE autocard_card (id INTEGER PRIMARY KEY, name TEXT, raw_json TEXT);
                CREATE TABLE autocard_role (
                    id INTEGER PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL
                );
                CREATE TABLE autocard_role_raw (
                    role_id INTEGER PRIMARY KEY, raw_json TEXT NOT NULL
                );
                """
            )
            conn.execute(
                'INSERT INTO autocard_card VALUES (1, ?, ?)',
                (card_name, f'{{"id": 1, "cardTxt": "{card_name}"}}'),
            )
            conn.execute('INSERT INTO autocard_role VALUES (1, ?, ?)', (role_name, ''))
            conn.execute(
                'INSERT INTO autocard_role_raw VALUES (1, ?)',
                (f'{{"id": 1, "skillTxt": "{role_name}"}}',),
            )

    state = indexer.build_release_state(current_path, previous_path, 'current-sha')

    assert {(item.category, item.entity_id) for item in state.items} >= {
        ('autocard_card', 1),
        ('autocard_role', 1),
    }


@pytest.mark.parametrize(
    ('field', 'before', 'after'),
    [
        ('skillTxt', '原技能', '新技能'),
        ('skillName', '原技能名', '新技能名'),
        ('skillUpgrade', '原祝印', '新祝印'),
        ('picID', 7, 8),
        ('desc', '原描述', '新描述'),
    ],
)
def test_official_autocard_role_sidecar_changes_are_marked_modified(
    tmp_path: Path,
    field: str,
    before: object,
    after: object,
) -> None:
    previous_path = tmp_path / 'previous.sqlite'
    current_path = tmp_path / 'current.sqlite'
    _create_database(previous_path, version='20260724090000', pet_ids=(1,))
    _create_database(current_path, version='20260731090000', pet_ids=(1,))
    base_role = {
        'id': 1,
        'name': '测试角色',
        'skillTxt': '原技能',
        'skillName': '原技能名',
        'skillUpgrade': '原祝印',
        'picID': 7,
        'desc': '原描述',
    }
    for path, value in ((previous_path, before), (current_path, after)):
        role = {**base_role, field: value}
        with sqlite3.connect(path) as conn:
            conn.executescript(
                """
                CREATE TABLE autocard_role (
                    id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL
                );
                CREATE TABLE autocard_role_raw (
                    role_id INTEGER PRIMARY KEY,
                    raw_json TEXT NOT NULL
                );
                """
            )
            conn.execute(
                'INSERT INTO autocard_role VALUES (?, ?, ?)',
                (1, '测试角色', str(role['desc'])),
            )
            conn.execute(
                'INSERT INTO autocard_role_raw VALUES (?, ?)',
                (1, json.dumps(role, ensure_ascii=False)),
            )

    state = indexer.build_release_state(current_path, previous_path, 'current-sha')

    assert ('autocard_role', 1, 'modified') in {
        (item.category, item.entity_id, item.change_kind) for item in state.items
    }


def test_autocard_effect_change_is_marked_modified(tmp_path: Path) -> None:
    previous_path = tmp_path / 'previous.sqlite'
    current_path = tmp_path / 'current.sqlite'
    _create_database(previous_path, version='20260724090000', pet_ids=(1,))
    _create_database(current_path, version='20260731090000', pet_ids=(1,))
    for path, effect in ((previous_path, '旧效果'), (current_path, '新效果')):
        with sqlite3.connect(path) as conn:
            conn.executescript(
                'CREATE TABLE autocard_card (id INTEGER PRIMARY KEY, name TEXT, raw_json TEXT);'
            )
            conn.execute(
                "INSERT INTO autocard_card VALUES (1, '测试卡牌', ?)",
                (f'{{"id": 1, "cardTxt": "{effect}"}}',),
            )

    state = indexer.build_release_state(current_path, previous_path, 'current-sha')

    assert ('autocard_card', 1, 'modified') in {
        (item.category, item.entity_id, item.change_kind) for item in state.items
    }


def _add_autocard_sanctuary_effects(path: Path, *, effect: str) -> None:
    with sqlite3.connect(path) as conn:
        conn.executescript(
            f"""
            CREATE TABLE autocard_season_effect (
                id INTEGER PRIMARY KEY, sanctuary_id INTEGER, name TEXT,
                description TEXT, buff_id TEXT, buff_param TEXT,
                count_buff_id TEXT, count_type INTEGER, count_num INTEGER,
                unlock_round INTEGER, pic_id INTEGER, season_id INTEGER,
                stage INTEGER
            );
            INSERT INTO autocard_season_effect VALUES
                (8, 2, '沧岚', '基础圣域', '', '', '', 0, 0, 0, 3105, 1, 0),
                (9, 2, '潮涌', '{effect}', '50041', '1', '', 0, 0, 5, 0, 1, 1);
            """
        )
        conn.execute("UPDATE pet SET name = '沧岚之王' WHERE id = 1")
        conn.execute('UPDATE autocard_season_effect SET pic_id = 1 WHERE id = 8')


def test_first_sanctuary_effect_table_establishes_its_own_baseline(
    tmp_path: Path,
) -> None:
    previous_path = tmp_path / 'previous.sqlite'
    current_path = tmp_path / 'current.sqlite'
    _create_database(previous_path, version='20260724090000', pet_ids=(1,))
    _create_database(current_path, version='20260731090000', pet_ids=(1,))
    _add_autocard_sanctuary_effects(current_path, effect='潮涌效果')

    state = indexer.build_release_state(current_path, previous_path, 'current-sha')

    assert all(item.category != 'autocard_sanctuary_effect' for item in state.items)
    sanctuary = next(
        category
        for category in state.category_states
        if category.category == 'autocard_sanctuary_effect'
    )
    assert sanctuary.comparison_ready is False
    assert sanctuary.reason == 'first_observation'


def test_source_snapshot_is_reused_when_previous_index_is_rebuilt(
    tmp_path: Path,
) -> None:
    previous_path = tmp_path / 'previous.sqlite'
    current_path = tmp_path / 'current.sqlite'
    _create_database(previous_path, version='20260724090000', pet_ids=(1,))
    first = indexer.build_release_state(previous_path, None, 'old-sha')
    indexer.write_release_state(previous_path, first, None)
    _create_database(current_path, version='20260731090000', pet_ids=(1, 2))

    state = indexer.build_release_state(current_path, previous_path, 'current-sha')

    assert [(item.category, item.entity_id) for item in state.items] == [('pet', 2)]
    assert len(state.source_items) == len(
        indexer.load_current_items(sqlite3.connect(current_path))
    )


def test_sanctuary_effect_changes_are_indexed_with_sanctuary_context(
    tmp_path: Path,
) -> None:
    previous_path = tmp_path / 'previous.sqlite'
    current_path = tmp_path / 'current.sqlite'
    _create_database(previous_path, version='20260724090000', pet_ids=(1,))
    _create_database(current_path, version='20260731090000', pet_ids=(1,))
    _add_autocard_sanctuary_effects(previous_path, effect='旧效果')
    _add_autocard_sanctuary_effects(current_path, effect='新效果')

    state = indexer.build_release_state(current_path, previous_path, 'current-sha')

    item = next(
        item
        for item in state.items
        if item.category == 'autocard_sanctuary_effect' and item.entity_id == 9
    )
    assert item.change_kind == 'modified'
    assert item.payload['sanctuary_name'] == '沧岚'
    assert item.payload['sanctuary_pet_name'] == '沧岚之王'


def test_modified_item_includes_compact_field_change_summary() -> None:
    previous = indexer.ContentItem(
        'skill',
        9000,
        '测试技能',
        9000,
        {'power': 120, 'info': '旧效果', 'pets': [{'id': 1}]},
    )
    current = indexer.ContentItem(
        'skill',
        9000,
        '测试技能',
        9000,
        {'power': 130, 'info': '新效果', 'pets': [{'id': 2}]},
    )

    [changed] = indexer._modified_items(
        (current,),
        (indexer.SourceSnapshotItem.from_content(previous),),
        (previous,),
        {'skill'},
    )

    assert changed.payload['change_summary'] == [
        '技能说明：旧效果 → 新效果',
        '威力：120 → 130',
    ]


def test_same_week_added_skill_stays_added_after_field_correction(
    tmp_path: Path,
) -> None:
    prior_raw = tmp_path / 'prior-raw.sqlite'
    first_path = tmp_path / 'first.sqlite'
    current_path = tmp_path / 'current.sqlite'
    _create_database(prior_raw, version='20260724090000', pet_ids=(1,))
    _create_database(first_path, version='20260731090000', pet_ids=(1,))
    with sqlite3.connect(first_path) as conn:
        conn.execute("INSERT INTO skill VALUES (9001, '本周新增技能', '命中率 95')")
    first = indexer.build_release_state(first_path, prior_raw, 'first-sha')
    indexer.write_release_state(first_path, first, None)

    _create_database(current_path, version='20260731100000', pet_ids=(1,))
    with sqlite3.connect(current_path) as conn:
        conn.execute("INSERT INTO skill VALUES (9001, '本周新增技能', '命中率 100')")

    state = indexer.build_release_state(current_path, first_path, 'second-sha')
    skill = next(item for item in state.items if item.entity_id == 9001)
    assert skill.change_kind == 'added'
    assert skill.payload['info'] == '命中率 100'
    assert 'change_summary' not in skill.payload


def test_schema_six_recovers_expert_pool_from_previous_raw_database(
    tmp_path: Path,
) -> None:
    previous_path = tmp_path / 'previous.sqlite'
    current_path = tmp_path / 'current.sqlite'
    _create_database(previous_path, version='20260807100000', pet_ids=(1,))
    baseline = indexer.build_release_state(previous_path, None, 'old-sha')
    legacy = replace(
        baseline,
        baseline_established=True,
        source_items=tuple(
            item
            for item in baseline.source_items
            if item.category != 'peak_expert_pool'
        ),
        source_categories=frozenset(
            category
            for category in baseline.source_categories
            if category != 'peak_expert_pool'
        ),
        category_states=tuple(
            state
            for state in baseline.category_states
            if state.category != 'peak_expert_pool'
        ),
        semantic_schema_version=5,
    )
    indexer.write_release_state(previous_path, legacy, None)
    _create_database(current_path, version='20260814100000', pet_ids=(1,))
    with sqlite3.connect(current_path) as conn:
        conn.execute('UPDATE pet SET peak_expert_pool_id = 0 WHERE id = 1')

    state = indexer.build_release_state(current_path, previous_path, 'new-sha')
    change = next(item for item in state.items if item.category == 'peak_expert_pool')
    assert change.payload == {'previous_limit': None, 'current_limit': 0}
    assert state.semantic_schema_version == indexer.SEMANTIC_SCHEMA_VERSION
