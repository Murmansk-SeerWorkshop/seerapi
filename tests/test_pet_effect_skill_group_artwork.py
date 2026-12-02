import json
import sqlite3

import pytest

from solaris.analyze.output.pet_effect_skill_group_artwork import (
    skill_group_artwork_matches,
)
from solaris.analyze.output.pet_special_effect_types import (
    EffectIcon,
    EffectSource,
    SpecialEffectFact,
)


@pytest.fixture
def group():
    db = sqlite3.connect(':memory:')
    for sql in (
        'CREATE TABLE glossary_entry (id INTEGER, name TEXT, "desc" TEXT)',
        'CREATE TABLE glossaryentrylink (source_id INTEGER, target_id INTEGER)',
        'CREATE TABLE petglossaryentrylink (pet_id INTEGER, glossary_entry_id INTEGER)',
        'CREATE TABLE special_effect_status_config (status_id INTEGER, config_json TEXT)',
        'CREATE TABLE render_asset_manifest (asset_kind TEXT, asset_key TEXT, available INTEGER)',
        'CREATE TABLE skill (id INTEGER, name TEXT)',
        'CREATE TABLE skillinpetorm (skill_id INTEGER, pet_id INTEGER)',
    ):
        db.execute(sql)
    soul = EffectSource('soulmark', 20, 'soulmark_highlight_exact')
    parent = SpecialEffectFact(
        1, 'g:10', 'group', 'group', 10, None, 'direct_pet_glossary', 0, sources={soul}
    )
    db.execute('INSERT INTO petglossaryentrylink VALUES (1,10)')
    facts = [parent]
    lineage = []
    for n in range(3):
        gid, sid, skill_id = 11 + n, 21 + n, 31 + n
        name, skill = f'term{n}', f'skill{n}'
        first = f'己方{skill}的选择使用不受PP值限制'
        current = first + '；current wording'
        historical = first + '；historical wording'
        cfg = {
            'id': sid,
            'dec': name,
            'des': historical,
            'class_name': '*',
            'frame': [],
            'show_monster': [],
            'sp_tips': [],
            'sp_icon': [],
            'sp_des': [],
        }
        db.execute('INSERT INTO glossary_entry VALUES (?,?,?)', (gid, name, current))
        db.execute('INSERT INTO glossaryentrylink VALUES (?,?)', (10, gid))
        db.execute('INSERT INTO petglossaryentrylink VALUES (?,?)', (1, gid))
        db.execute(
            'INSERT INTO special_effect_status_config VALUES (?,?)',
            (sid, json.dumps(cfg)),
        )
        db.execute(
            'INSERT INTO render_asset_manifest VALUES (?,?,1)', ('sign_buff', str(sid))
        )
        db.execute('INSERT INTO skill VALUES (?,?)', (skill_id, skill))
        db.execute('INSERT INTO skillinpetorm VALUES (?,1)', (skill_id,))
        facts.append(
            SpecialEffectFact(
                1,
                f'g:{gid}',
                name,
                current,
                gid,
                None,
                'direct_pet_glossary',
                n + 1,
                sources={
                    soul,
                    EffectSource('pet_glossary', gid, 'direct_pet_glossary'),
                },
            )
        )
        lineage.append(
            {
                'glossary_id': gid,
                'pet_id': 1,
                'status_id': sid,
                'name': name,
                'definition': historical,
            }
        )
    yield db, facts, lineage
    db.close()


def test_complete_group_only_offers_artwork(group):
    db, facts, lineage = group
    matches = skill_group_artwork_matches(db, facts, lineage)
    assert [m.icon for m in matches] == [
        EffectIcon('sign_buff', str(i)) for i in (21, 22, 23)
    ]
    assert all(m.fact.status_id is None and not m.fact.icons for m in matches)
    assert facts[1].description.endswith('current wording')
    source = matches[0].source
    assert source is not None
    assert source.detail is not None
    assert json.loads(source.detail)['skill_id'] == 31


@pytest.mark.parametrize(
    'table',
    [
        'glossary_entry',
        'glossaryentrylink',
        'petglossaryentrylink',
        'special_effect_status_config',
        'render_asset_manifest',
        'skill',
        'skillinpetorm',
    ],
)
def test_missing_required_table_returns_no_matches(group, table):
    db, facts, lineage = group
    db.execute(f'DROP TABLE {table}')
    assert skill_group_artwork_matches(db, facts, lineage) == []


def test_empty_database_returns_no_matches():
    with sqlite3.connect(':memory:') as db:
        assert skill_group_artwork_matches(db, [], []) == []


@pytest.mark.parametrize(
    'case',
    [
        'missing_lineage',
        'duplicate_lineage',
        'changed_history',
        'changed_title',
        'duplicate_status',
        'foreign_scope',
        'foreign_skill',
        'duplicate_skill_name',
        'missing_asset',
        'branch',
        'changed_first_clause',
        'existing_icon',
        'existing_status',
        'candidate',
        'missing_fact',
        'missing_soul',
        'short_group',
    ],
)
def test_any_conflict_rejects_entire_group(group, case):
    db, facts, lineage = group
    if case == 'missing_lineage':
        lineage.pop()
    elif case == 'duplicate_lineage':
        lineage.append(lineage[0].copy())
    elif case == 'changed_history':
        lineage[0]['definition'] += '!'
    elif case == 'changed_title':
        lineage[0]['name'] += '!'
    elif case == 'duplicate_status':
        lineage[1]['status_id'] = lineage[0]['status_id']
    elif case == 'foreign_scope':
        db.execute('INSERT INTO petglossaryentrylink VALUES (2,11)')
    elif case == 'foreign_skill':
        db.execute('INSERT INTO skillinpetorm VALUES (31,2)')
    elif case == 'duplicate_skill_name':
        db.execute("INSERT INTO skill VALUES (99,'skill0')")
    elif case == 'missing_asset':
        db.execute("DELETE FROM render_asset_manifest WHERE asset_key='21'")
    elif case == 'branch':
        cfg = json.loads(
            db.execute(
                'SELECT config_json FROM special_effect_status_config WHERE status_id=21'
            ).fetchone()[0]
        )
        cfg['sp_icon'] = ['1_21']
        db.execute(
            'UPDATE special_effect_status_config SET config_json=? WHERE status_id=21',
            (json.dumps(cfg),),
        )
    elif case == 'changed_first_clause':
        facts[1].description += '!'
    elif case == 'existing_icon':
        facts[1].icons.append(EffectIcon('sign_buff', '9'))
    elif case == 'existing_status':
        facts[1].status_id = 21
    elif case == 'candidate':
        facts[1].icon_candidates[99] = '99'
    elif case == 'missing_fact':
        facts.pop()
    elif case == 'missing_soul':
        facts[1].sources = {EffectSource('pet_glossary', 11, 'direct_pet_glossary')}
    elif case == 'short_group':
        db.execute('DELETE FROM glossaryentrylink WHERE target_id=13')
    assert skill_group_artwork_matches(db, facts, lineage) == []
