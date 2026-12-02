import json
import sqlite3

import pytest

from solaris.analyze.output.pet_effect_panel_artwork import (
    panel_artwork_matches,
    structural_headings,
)
from solaris.analyze.output.pet_special_effect_types import (
    EffectResolutionIssue,
    EffectSource,
    SpecialEffectFactAccumulator,
)


def _fixture():
    db = sqlite3.connect(':memory:')
    db.executescript("""
        CREATE TABLE pet_effect_panel(id,pet_id,effecticonid,description,is_adv,config_version);
        CREATE TABLE glossary_entry(id,name,desc);
        CREATE TABLE special_effect_status_config(status_id,config_json);
        CREATE TABLE render_asset_manifest(asset_kind,asset_key,available);
        INSERT INTO glossary_entry VALUES(285,'神羽','term');
        INSERT INTO render_asset_manifest VALUES('sign_buff','114',1);
    """)
    cfg = {'dec': '神羽', 'class_name': '*', 'sp_icon': [], 'show_monster': []}
    db.execute(
        'INSERT INTO special_effect_status_config VALUES(114,?)', (json.dumps(cfg),)
    )
    db.execute(
        'INSERT INTO pet_effect_panel VALUES(1105,4732,1,?,0,?)',
        (
            '<indent=0><sprite=5><indent=16>神羽（上限7片，下场保留）\n<indent=16><sprite=6><indent=32>正文',
            'v',
        ),
    )
    facts = SpecialEffectFactAccumulator()
    fact = facts.add(
        pet_id=4732,
        name='神羽',
        description='term',
        glossary_id=285,
        source=EffectSource('skill', 1, 'skill_highlight_exact'),
    )
    return db, fact, facts


def test_exact_heading_adds_only_artwork_offer():
    db, fact, facts = _fixture()
    before = (
        fact.effect_key,
        fact.status_id,
        fact.primary_rule,
        fact.discovery_index,
        set(fact.sources),
    )
    matches = panel_artwork_matches(db, facts.facts, [])
    assert len(matches) == 1
    assert (matches[0].icon.kind, matches[0].icon.key, matches[0].icon.status_id) == (
        'sign_buff',
        '114',
        None,
    )
    assert matches[0].source is not None
    assert matches[0].source.kind == 'pet_effect_panel_artwork'
    assert (
        fact.effect_key,
        fact.status_id,
        fact.primary_rule,
        fact.discovery_index,
        fact.sources,
    ) == before


@pytest.mark.parametrize(
    'mutation',
    [
        'valid',
        'wrong_pet',
        'wrong_soulmark',
        'panel_cap',
        'term_cap',
        'damage',
        'floor',
        'wrong_target',
        'wrong_branch',
    ],
)
def test_counted_release_requires_matching_panel_soulmark_and_state(mutation):
    db, _, _ = _fixture()
    db.executescript("""
        CREATE TABLE soulmark(id,desc);
        CREATE TABLE petsoulmarklink(pet_id,soulmark_id);
        DELETE FROM pet_effect_panel;
        DELETE FROM glossary_entry;
        DELETE FROM special_effect_status_config;
    """)
    cap = 9 if mutation == 'term_cap' else 10
    term = f'示例进入战斗时会携带{cap}支，每回合开始时释放1支扣除对手场下满体力的首位精灵100点体力，释放完毕后示例的作战能力将得到额外加强'
    db.execute("INSERT INTO glossary_entry VALUES(5,'浮矢',?)", (term,))
    source = (
        '回合开始时释放1支浮矢攻击对手场下满体力的首位精灵，直接扣除其100点体力；|其他条款|'
        '（浮矢每场战斗中最多可释放10支，若对手场下无满体力精灵则该效果不触发，'
        '对方精灵因浮矢效果死亡时会残留1点体力，所有特效boss无效）'
    )
    db.execute('INSERT INTO soulmark VALUES (7,?)', (source,))
    db.execute(
        'INSERT INTO petsoulmarklink VALUES (?,7)',
        (3 if mutation == 'wrong_pet' else 2,),
    )
    cap = 9 if mutation == 'panel_cap' else 10
    floor = 2 if mutation == 'floor' else 1
    panel = (
        f'<indent=0><sprite=0><indent=16>限定效果（每场战斗限{cap}次）：\n'
        '<indent=16><sprite=3><indent=32>回合开始时若对手场下存在满体力的精灵则对其中的首位精灵释放1支浮矢：'
        f'直接扣除其100点体力，致其体力归0时<color=#64F9FA>保留</color>{floor}点<b>体力</b>'
    )
    db.execute(
        'INSERT INTO pet_effect_panel VALUES (8,2,?, ?,0,?)',
        (9 if mutation == 'wrong_soulmark' else 7, panel, 'v'),
    )
    desc = '回合开始时释放1支，攻击对手场下满体力的首位精灵，直接扣除其100点体力'
    if mutation == 'damage':
        desc = desc.replace('100', '101')
    elif mutation == 'wrong_target':
        desc = desc.replace('对手', '己方')
    cfg = {
        'dec': '浮矢',
        'des': desc,
        'class_name': '*',
        'is_show_num': 1,
        'num_des': '剩余支数',
        'sp_icon': ['1_3'] if mutation == 'wrong_branch' else [],
        'sp_des': [],
        'sp_tips': [],
        'frame': [],
        'show_monster': [],
    }
    db.execute(
        'INSERT INTO special_effect_status_config VALUES (114,?)', (json.dumps(cfg),)
    )
    facts = SpecialEffectFactAccumulator()
    fact = facts.add(
        pet_id=2,
        name='浮矢',
        description=term,
        glossary_id=5,
        source=EffectSource('pet_glossary', 5, 'direct_pet_glossary'),
    )
    matches = panel_artwork_matches(db, facts.facts, [])
    assert [(x.icon.key, x.icon.status_id, x.rule) for x in matches] == (
        [('114', None, 'panel_scoped_release_artwork')] if mutation == 'valid' else []
    )
    assert fact.status_id is None


@pytest.mark.parametrize(
    'mutation',
    [
        'ambiguous_glossary',
        'ambiguous_status',
        'missing_asset',
        'variant',
        'scoped',
        'bound',
        'candidate',
        'conflict',
        'duplicate_fact',
    ],
)
def test_ambiguous_or_existing_evidence_is_not_overridden(mutation):
    db, fact, facts = _fixture()
    issues = []
    if mutation == 'ambiguous_glossary':
        db.execute("INSERT INTO glossary_entry VALUES(286,'神羽','other')")
    elif mutation == 'ambiguous_status':
        db.execute(
            'INSERT INTO special_effect_status_config SELECT 115,config_json FROM special_effect_status_config'
        )
    elif mutation == 'missing_asset':
        db.execute('UPDATE render_asset_manifest SET available=0')
    elif mutation in ('variant', 'scoped'):
        cfg = {
            'dec': '神羽',
            'class_name': '*',
            'sp_icon': ['1_1'] if mutation == 'variant' else [],
            'show_monster': ['0_1_0_1'] if mutation == 'scoped' else [],
        }
        db.execute(
            'UPDATE special_effect_status_config SET config_json=?', (json.dumps(cfg),)
        )
    elif mutation == 'bound':
        fact.status_id = 217
    elif mutation == 'candidate':
        fact.icon_candidates[217] = '217'
    elif mutation == 'conflict':
        issues.append(
            EffectResolutionIssue(
                4732, 'other', 'status', 1, 'panel_conflicting_existing_term', None
            )
        )
    else:
        other = SpecialEffectFactAccumulator()
        facts.facts.append(
            other.add(
                pet_id=4732,
                name='神羽',
                description='other',
                glossary_id=286,
                source=EffectSource('skill', 2, 'skill_highlight_exact'),
            )
        )
    assert panel_artwork_matches(db, facts.facts, issues) == []


def test_structure_and_parentheses_are_strict():
    child = '\n<indent=16><sprite=6><indent=32>正文'
    assert structural_headings('<indent=0><sprite=5><indent=16>苍茫树海' + child) == (
        ('苍茫树海', '苍茫树海'),
    )
    assert structural_headings(
        '<indent=0><sprite=5><indent=16>神羽（未知注记）' + child
    ) == (('神羽（未知注记）', '神羽（未知注记）'),)
    assert not structural_headings('<indent=0><sprite=5><indent=16>神羽：' + child)
    assert not structural_headings(
        '<indent=0><sprite=5><indent=16>神羽\n<indent=16><sprite=3><indent=32>正文'
    )
    assert not structural_headings(
        '<indent=0><sprite=5><indent=16>神羽\n<indent=16><sprite=6><indent=32><b></b>'
    )
    assert not structural_headings('<indent=0><sprite=5><indent=15>神羽' + child)
