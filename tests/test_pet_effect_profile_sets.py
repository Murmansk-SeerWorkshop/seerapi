from itertools import product
import json
import sqlite3

import pytest

from solaris.analyze.output.pet_effect_artwork import accept_artwork
from solaris.analyze.output.pet_effect_profile_sets import complete_profile_set_matches
from solaris.analyze.output.pet_special_effect_types import (
    EffectIcon,
    EffectSource,
    SpecialEffectFactAccumulator,
)


@pytest.mark.parametrize(
    'mutation',
    [
        'valid',
        'asset_missing',
        'duplicate_definition',
        'duplicate_value',
        'extra_branch',
        'missing_child',
        'child_already_illustrated',
        'numeric_damage_change',
        'no_official_child',
    ],
)
def test_complete_group_is_bijective_and_does_not_replace_child_art(mutation):
    db = sqlite3.connect(':memory:')
    db.executescript("""
        CREATE TABLE glossary_entry(id,name,desc);
        CREATE TABLE special_effect_status_config(status_id,config_json,config_version);
        CREATE TABLE render_asset_manifest(asset_kind,asset_key,available,release_revision);
        INSERT INTO render_asset_manifest VALUES('sign_buff','100_5',1,'v'),
          ('sign_buff','100_6',1,'v'),('sign_buff','100_7',1,'v');
    """)
    terms = [
        ('集合', '甲类、乙类、丙类、等不同类型的总称'),
        ('甲类', '对手恢复14点体力'),
        ('乙类', '己方精灵登场时，2回合内抵挡受到的致命一击'),
        ('丙类', '自身失去能力提升'),
    ]
    facts = SpecialEffectFactAccumulator()
    for gid, (name, desc) in enumerate(terms, 1):
        db.execute('INSERT INTO glossary_entry VALUES(?,?,?)', (gid, name, desc))
        if gid == 2 and mutation == 'missing_child':
            continue
        f = facts.add(
            pet_id=1,
            glossary_id=gid,
            name=name,
            description=desc,
            source=EffectSource(
                'skill'
                if gid == 2 and mutation == 'no_official_child'
                else 'pet_glossary',
                gid,
                'skill_highlight_exact'
                if gid == 2 and mutation == 'no_official_child'
                else 'direct_pet_glossary',
            ),
        )
        if gid == 2 and mutation == 'child_already_illustrated':
            f.icons.append(EffectIcon('sign_buff', '4'))
    cfg = {
        'dec': '集合',
        'des': '',
        'class_name': '*',
        'frame': [],
        'show_monster': [],
        'sp_tips': [],
        'sp_des': [
            '7_自身失去能力提升',
            '5_对手恢复14点体力',
            '6_己方精灵登场时，1回合内抵挡受到的致命一击',
        ],
        'sp_icon': ['6_7', '7_5', '5_6'],
    }
    if mutation == 'asset_missing':
        db.execute("DELETE FROM render_asset_manifest WHERE asset_key='100_7'")
    if mutation == 'duplicate_value':
        cfg['sp_icon'].append('6_5')
    if mutation == 'extra_branch':
        cfg['sp_icon'].append('8_8')
        cfg['sp_des'].append('8_效果')
    if mutation == 'numeric_damage_change':
        cfg['sp_des'][1] = '5_对手恢复15点体力'
    db.execute(
        'INSERT INTO special_effect_status_config VALUES(100,?,?)',
        (json.dumps(cfg), 'v'),
    )
    if mutation == 'duplicate_definition':
        db.execute(
            'INSERT INTO special_effect_status_config VALUES(101,?,?)',
            (json.dumps({'dec': '别处', 'sp_des': ['1_对手恢复14点体力']}), 'v'),
        )
    accept_artwork(
        complete_profile_set_matches(db, facts.facts), [], independent_editions=True
    )
    parent = facts.facts[0]
    assert [i.key for i in parent.icons] == (
        ['100_6', '100_7', '100_5'] if mutation == 'valid' else []
    )
    assert parent.status_id is None


@pytest.mark.parametrize(
    'mutation',
    [
        'valid',
        'incomplete',
        'duplicate_sequence',
        'unknown_member',
        'mixed_suffix',
        'repeated_suffix',
        'unavailable_picture',
        'unmarked',
    ],
)
def test_permutations_form_static_groups_by_size_without_selecting_state(mutation):
    db = sqlite3.connect(':memory:')
    db.executescript("""
        CREATE TABLE glossary_entry(id,name,desc);
        CREATE TABLE special_effect_status_config(status_id,config_json,config_version);
        CREATE TABLE render_asset_manifest(asset_kind,asset_key,available,release_revision);
        INSERT INTO render_asset_manifest VALUES('sign_buff','50_7',1,'v'),('sign_buff','50_2',1,'v');
    """)
    facts = SpecialEffectFactAccumulator()
    terms = [
        ('符号', '甲、乙、丙的总称，最多2分'),
        ('甲', '词条一'),
        ('乙', '词条二'),
        ('丙', '词条三'),
    ]
    for gid, (name, desc) in enumerate(terms, 1):
        db.execute('INSERT INTO glossary_entry VALUES (?,?,?)', (gid, name, desc))
        fact = facts.add(
            pet_id=1,
            glossary_id=gid,
            name=name,
            description=desc,
            source=EffectSource('pet_glossary', gid, 'direct_pet_glossary'),
        )
        if gid == 1 and mutation != 'unmarked':
            fact.sources.add(EffectSource('skill', 1, 'skill_highlight_exact'))
    options = [items for n in (1, 2) for items in product('甲乙丙', repeat=n)]
    if mutation == 'incomplete':
        options.pop()
    if mutation == 'duplicate_sequence':
        options[-1] = options[-2]
    if mutation == 'unknown_member':
        options[-1] = ('丙', '丁')
    values = [
        (i * 17 + 20, items, '7' if len(items) == 1 else '2')
        for i, items in enumerate(options)
    ]
    if mutation == 'mixed_suffix':
        value, items, _ = values[-1]
        values[-1] = (value, items, '7')
    if mutation == 'repeated_suffix':
        values = [(value, items, '7') for value, items, _ in values]
    if mutation == 'unavailable_picture':
        db.execute(
            "UPDATE render_asset_manifest SET available=0 WHERE asset_key='50_2'"
        )
    cfg = {
        'dec': '符号',
        'des': '',
        'class_name': '*',
        'frame': [],
        'show_monster': [],
        'sp_tips': [],
        'sp_des': [
            f'{value}_已获得符号：\\n{"、".join(items)}'
            for value, items, _ in reversed(values)
        ],
        'sp_icon': [f'{value}_{suffix}' for value, _, suffix in values],
    }
    db.execute(
        'INSERT INTO special_effect_status_config VALUES (50,?,?)',
        (json.dumps(cfg), 'v'),
    )
    result = complete_profile_set_matches(db, facts.facts)
    accept_artwork(result, [], independent_editions=True)
    assert [(i.key, i.status_id) for i in facts.facts[0].icons] == (
        [('50_7', None), ('50_2', None)] if mutation == 'valid' else []
    )
