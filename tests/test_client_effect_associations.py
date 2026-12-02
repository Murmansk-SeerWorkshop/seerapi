from __future__ import annotations

import json
import sqlite3
import struct

import pytest
from test_pet_special_effect_facts import _connection

from scripts.client_effect_predicates import direct_dispatch_references
from scripts.client_effect_sources import (
    ClientEffectData,
    replace_client_effect_tables,
)
from scripts.effect_metadata_sources import parse_special_effect_statuses
from solaris.analyze.output.pet_effect_panels import (
    PetEffectPanel,
    panel_headings,
    replace_panel_table,
)
from solaris.analyze.output.pet_special_effect_facts import (
    replace_pet_special_effect_facts,
)
from solaris.analyze.output.pet_special_effect_types import (
    EffectSource,
    SpecialEffectFactAccumulator,
)
from solaris.parse.parsers.effect_des import EffectDesParser
from solaris.parse.parsers.pet_effect_icon import PetEffectIconParser
from solaris.parse.parsers.sign_icon_fight import SignIconFightParser


def heading(name: str) -> str:
    return f'<indent=0><sprite=5><indent=15>{name}：'


@pytest.mark.parametrize(
    ('text', 'expected'),
    [
        (heading('星盘（下场保留）'), '星盘'),
        (heading('神耀能量（上限6层，下场保留）'), '神耀能量'),
        (heading('永昌玺（上限6方）'), '永昌玺'),
        (heading('灭神之箭（上限5支，下场保留）').removesuffix('：'), '灭神之箭'),
        (heading('战意(限 20 层, 下场保留)'), '战意'),
        (heading('光辉能量（上限为自身最大体力）'), '光辉能量'),
        (heading('圣剑（上限3柄，另一形态）'), '圣剑（上限3柄，另一形态）'),
        (heading('算力限制'), '算力限制'),
        (heading('算力（未知条件）'), '算力（未知条件）'),
    ],
)
def test_only_complete_structured_headings(text, expected):
    assert panel_headings(text)[0][0] == expected
    assert panel_headings(text + '\n' + text) == panel_headings(text)
    assert not panel_headings('正文包含' + text)
    assert not panel_headings('<indent=16><sprite=3>谧夜之幕：')


def test_panel_prefers_literal_client_state_name():
    c = _connection()
    c.execute("INSERT INTO pet VALUES (1,'test')")
    c.executemany(
        'INSERT INTO special_effect_status VALUES (?,?,?,0)',
        [(10, '星盘', 'A'), (11, '星盘（上限6方）', 'B')],
    )
    replace_panel_table(
        c, (PetEffectPanel(2, 1, 3, heading('星盘（上限6方）'), False, 'v'),)
    )
    replace_pet_special_effect_facts(c, now=1)
    assert c.execute('SELECT status_id FROM pet_special_effect').fetchall() == [(11,)]
    detail = c.execute('SELECT source_detail FROM pet_special_effect_source').fetchone()
    assert json.loads(detail[0])['raw_heading'] == '星盘（上限6方）：'


@pytest.mark.parametrize(
    ('status_text', 'expected'), [('A，B-1%', 23), ('A，B+1%', None)]
)
def test_direct_term_requires_corroboration_not_frame_target(status_text, expected):
    c = _connection()
    c.executemany('INSERT INTO pet VALUES (?,?)', [(1, 'owner'), (2, 'frame')])
    c.execute("INSERT INTO glossary_entry VALUES (9,'word','A、B-1%')")
    c.execute("INSERT INTO effect_description VALUES (9,'word','A、B-1%')")
    c.execute('INSERT INTO petglossaryentrylink VALUES (1,9)')
    c.execute(
        "INSERT INTO soulmark VALUES (3,'','[color=#f35555]word[/color]','',0,0,NULL)"
    )
    c.execute('INSERT INTO petsoulmarklink VALUES (1,3)')
    cfg = json.dumps({'dec': 'word', 'des': status_text, 'show_monster': ['0_2_0_1']})
    replace_client_effect_tables(c, ClientEffectData((), (), [], [], 'v', ((23, cfg),)))
    replace_pet_special_effect_facts(c, now=1)
    assert list(
        c.execute('select pet_id,glossary_id,status_id from pet_special_effect')
    ) == [(1, 9, expected)]


_VERIFIED_DLL_SHA = '4a587564ada47dc92e2f2a23aa1d0cde87334aaae66d2efd6b19986c3552136d'


def test_predicate_reads_switch_position_and_pet_operand_not_method_suffix():
    manager = 'module.battle.buffview.NewBuffViewManager'
    names = {
        11: 'core.config.signIcon_fight.IItemItem.get_id',
        12: manager + '.UnrelatedName',
        13: 'module.battle.BaseFighterModel.get_info',
        14: 'core.model.FightPetInfo.get_petID',
    }
    prefix = (
        bytes.fromhex('022c06032c03052d02162a026f')
        + struct.pack('<I', 11)
        + bytes.fromhex('0a06175945')
    )
    dispatch = (
        prefix
        + struct.pack('<Iii', 2, 0, 2)
        + bytes.fromhex('162a0528')
        + struct.pack('<I', 12)
        + b'\x2a'
    )
    method = (
        b'\x02\x6f'
        + struct.pack('<I', 13)
        + b'\x6f'
        + struct.pack('<I', 14)
        + b'\x20'
        + struct.pack('<i', 12345)
        + b'\xfe\x01\x2a'
    )
    assert direct_dispatch_references(
        dispatch, names.__getitem__, lambda _: method
    ) == ((2, 12345, 'SignBuffView_2', manager + '.UnrelatedName', '0x0000000c'),)
    assert not direct_dispatch_references(
        dispatch, names.__getitem__, lambda _: method[:-1]
    )
    names[14] = 'other.get_petID'
    assert not direct_dispatch_references(dispatch, names.__getitem__, lambda _: method)


def test_existing_different_term_is_not_fuzzy_merged_or_duplicated():
    c = _connection()
    c.execute("INSERT INTO pet VALUES (1,'test')")
    c.execute("INSERT INTO glossary_entry VALUES (234,'圣诰','old')")
    c.execute('INSERT INTO petglossaryentrylink VALUES (1,234)')
    c.execute("INSERT INTO special_effect_status VALUES (70,'圣告','',0)")
    c.execute("INSERT INTO effect_description VALUES (234,'圣诰','old')")
    c.execute(
        "INSERT INTO soulmark VALUES (3,'','[color=#f35555]圣诰[/color]','',0,0,NULL)"
    )
    c.execute('INSERT INTO petsoulmarklink VALUES (1,3)')
    replace_panel_table(
        c, (PetEffectPanel(2, 1, 3, heading('圣告'), False, '20261127104733'),)
    )
    replace_pet_special_effect_facts(c, now=1)
    assert c.execute(
        'SELECT glossary_id,status_id,name FROM pet_special_effect'
    ).fetchall() == [(234, None, '圣诰')]
    assert c.execute('SELECT reason FROM pet_special_effect_issue').fetchall() == [
        ('panel_conflicting_existing_term',)
    ]


def test_panel_attaches_to_exact_existing_fact_without_duplicate():
    c = _connection()
    c.execute("INSERT INTO pet VALUES (1,'test')")
    c.execute("INSERT INTO glossary_entry VALUES (234,'星盘','old')")
    c.execute('INSERT INTO petglossaryentrylink VALUES (1,234)')
    c.execute("INSERT INTO special_effect_status VALUES (70,'星盘','',0)")
    replace_panel_table(
        c, (PetEffectPanel(2, 1, 3, heading('星盘'), False, '20261127104733'),)
    )
    replace_pet_special_effect_facts(c, now=1)
    assert c.execute(
        'SELECT glossary_id,status_id FROM pet_special_effect'
    ).fetchall() == [(234, 70)]
    assert c.execute('SELECT COUNT(*) FROM pet_special_effect_source').fetchone() == (
        2,
    )


def test_distinct_explicit_ids_do_not_merge_by_identical_text():
    facts = SpecialEffectFactAccumulator()
    for status_id in (203, 219):
        facts.add(
            pet_id=1,
            name='不武',
            description='same',
            status_id=status_id,
            source=EffectSource('status', status_id, 'direct_status_show_monster'),
        )
    assert len(facts.facts) == 2
    assert {f.effect_key for f in facts.facts} == {'s:203', 's:219'}


@pytest.mark.parametrize(
    ('mapping', 'expected'), [(None, '94'), ('1_0', '94'), ('1_2', '94_2')]
)
def test_client_icon_mapping_and_display_rules(mapping, expected):
    row = {
        'id': 94,
        'dec': '星执',
        'sp_tips': ['1_麻痹'],
        'sp_icon': [] if mapping is None else [mapping],
        'show_monster': ['1_4620_0_1'],
    }
    statuses = parse_special_effect_statuses(
        json.dumps({'config': {'item': [row]}}).encode()
    )
    assert statuses[0].variants[0].icon_key == expected
    assert statuses[0].show_monster_id == 0
    c = sqlite3.connect(':memory:')
    replace_client_effect_tables(
        c, ClientEffectData((), (), [], statuses, '20261127104733')
    )
    assert c.execute(
        'SELECT raw_rule,state_value,pet_id,show_icon,show_frame FROM special_effect_status_display_rule'
    ).fetchall() == [('1_4620_0_1', 1, 4620, 0, 1)]


def test_invalid_icon_mapping_rejects_publication():
    with pytest.raises(ValueError, match='invalid literal'):
        parse_special_effect_statuses(
            json.dumps(
                {
                    'config': {
                        'item': [
                            {
                                'id': 1,
                                'dec': 'x',
                                'sp_tips': ['1_x'],
                                'sp_icon': ['1_../../bad'],
                            }
                        ]
                    }
                }
            ).encode()
        )


def test_display_conditions_are_not_unconditional_ownership():
    c = _connection()
    c.execute("INSERT INTO pet VALUES (1,'test')")
    raw = {'id': 10, 'dec': '状态', 'des': 'line1\\nline2', 'show_monster': ['2_1_1_1']}
    replace_client_effect_tables(
        c, ClientEffectData((), (), [], [], '20261127104733', ((10, json.dumps(raw)),))
    )
    replace_pet_special_effect_facts(c, now=1)
    assert c.execute(
        'SELECT primary_rule,description FROM pet_special_effect'
    ).fetchone() == ('client_conditional_display', 'line1\nline2')
    source = c.execute(
        'SELECT source_kind,source_detail FROM pet_special_effect_source'
    ).fetchone()
    assert source[0] == 'client_status_display'
    assert json.loads(source[1])['show_monster'] == raw['show_monster']


@pytest.mark.parametrize(
    ('parser', 'prefix'),
    [
        (EffectDesParser, b'\x01\x01'),
        (SignIconFightParser, b'\x01\x01'),
        (PetEffectIconParser, b'\x01'),
    ],
)
def test_frozen_client_sources_reject_truncation_and_trailing_bytes(parser, prefix):
    valid = prefix + struct.pack('<i', 0)
    parser().parse(valid)
    with pytest.raises(ValueError, match='Unconsumed'):
        parser().parse(valid + b'garbage')
    with pytest.raises(IndexError, match='exceeds buffer'):
        parser().parse(valid[:-1])


def test_variant_does_not_ignore_a_different_pet_at_its_display_threshold():
    c = _connection()
    c.execute("INSERT INTO pet VALUES (1,'test')")
    c.execute("INSERT INTO glossary_entry VALUES (10,'分支','description')")
    c.execute('INSERT INTO petglossaryentrylink VALUES (1,10)')
    c.execute(
        "INSERT INTO special_effect_status_variant VALUES (151,3,'分支','','151_3')"
    )
    raw = {'id': 151, 'dec': '状态', 'show_monster': ['2_1_0_1', '3_2_0_1']}
    replace_client_effect_tables(
        c, ClientEffectData((), (), [], [], '20261127104733', ((151, json.dumps(raw)),))
    )
    replace_pet_special_effect_facts(c, now=1)
    assert (
        c.execute(
            "SELECT icon_asset_key FROM pet_special_effect_icon WHERE effect_key='g:10'"
        ).fetchone()
        is None
    )
