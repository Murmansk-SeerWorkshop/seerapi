import json
import sqlite3

import pytest

from solaris.analyze.output.pet_effect_reactive_panel_artwork import (
    reactive_panel_artwork_matches,
)
from solaris.analyze.output.pet_special_effect_types import (
    EffectResolutionIssue,
    EffectSource,
    SpecialEffectFactAccumulator,
)


def fixture():
    db = sqlite3.connect(':memory:')
    db.executescript("""
        CREATE TABLE pet_effect_panel(id,pet_id,effecticonid,description,config_version);
        CREATE TABLE pet(id,name);
        CREATE TABLE soulmark(id,desc);
        CREATE TABLE petsoulmarklink(pet_id,soulmark_id);
        CREATE TABLE glossary_entry(id,name,desc);
        CREATE TABLE special_effect_status_config(status_id,config_json,config_version);
        CREATE TABLE render_asset_manifest(asset_kind,asset_key,release_revision,available);
        INSERT INTO petsoulmarklink VALUES(1,2);
        INSERT INTO pet VALUES(1,'佩洛瑟斯');
        INSERT INTO glossary_entry VALUES(3,'窥目','处于窥目的精灵在佩洛瑟斯的专属特性结算中视为龙系，下场保留');
        INSERT INTO render_asset_manifest VALUES('sign_buff','4','v',1);
    """)
    panel = (
        '<indent=0><sprite=0><indent=16>常驻效果：\n'
        '<indent=16><sprite=3><indent=32>对手使用攻击技能时若对手的系别中带有龙系则本次攻击伤害不计算克制倍数与本系加成\n'
        '<indent=16><sprite=3><indent=32>对手使用属性技能时若对手的系别中带有龙系则当回合自身免疫异常状态\n'
        '<indent=16><sprite=3><indent=32>对手拥有窥目时在上述效果中视为龙系\n'
        '<indent=0><sprite=0><indent=16>触发效果：\n'
        '<indent=16><sprite=3><indent=32>自身每次使用、受到攻击技能后：\n'
        '<indent=32><sprite=4><indent=48>若对手没有窥目则附加给对手窥目并吸取对手300点体力\n'
        '<indent=32><sprite=4><indent=48>若对手拥有窥目则解放窥目并将对手所处的所有异常状态转化为诅咒\n'
        '<indent=32><sprite=4><sprite=4><indent=64>对手不处于异常状态时100%令对手害怕'
    )
    soul = (
        '对手使用攻击技能时，若对手的系别中带有龙系则本次攻击伤害不计算克制倍数与本系加成，对手使用属性技能时若对手的系别中带有龙系则当回合自身免疫异常状态|'
        '自身每次使用、受到攻击技能后，若对手没有窥目则附加窥目并吸取对手300点体力，若对手拥有窥目则解放窥目并将对手所处的所有异常状态转化为诅咒，对手不处于异常状态时100%令对手害怕|（boss无效）'
    )
    cfg = {
        'dec': '窥目',
        'des': '佩洛瑟斯每次使用、受到攻击技能后，自身所处的异常状态将会转化为诅咒，自身不处于异常状态时100%害怕',
        'class_name': '*',
        'sp_icon': [],
        'sp_des': [],
        'sp_tips': [],
        'frame': [],
        'show_monster': [],
    }
    db.execute('insert into pet_effect_panel values(5,1,2,?,?)', (panel, 'v'))
    db.execute('insert into soulmark values(2,?)', (soul,))
    db.execute(
        'insert into special_effect_status_config values(4,?,?)',
        (json.dumps(cfg, ensure_ascii=False), 'v'),
    )
    acc = SpecialEffectFactAccumulator()
    fact = acc.add(
        pet_id=1,
        name='窥目',
        description='处于窥目的精灵在佩洛瑟斯的专属特性结算中视为龙系，下场保留',
        glossary_id=3,
        source=EffectSource('pet_glossary', 3, 'direct_pet_glossary'),
    )
    return db, acc.facts, fact


def test_matching_reaction_only_offers_art():
    db, facts, fact = fixture()
    before = (fact.status_id, fact.effect_key, fact.primary_rule, set(fact.sources))
    result = reactive_panel_artwork_matches(db, facts, [])
    assert len(result) == 1
    assert (result[0].icon.kind, result[0].icon.key, result[0].icon.status_id) == (
        'sign_buff',
        '4',
        None,
    )
    assert before == (fact.status_id, fact.effect_key, fact.primary_rule, fact.sources)


def test_actor_must_be_complete_name_or_final_segment():
    db, facts, _ = fixture()
    db.execute("update pet set name='形态·佩洛瑟斯'")
    assert len(reactive_panel_artwork_matches(db, facts, [])) == 1
    db.execute("update pet set name='佩洛瑟斯·其他'")
    assert reactive_panel_artwork_matches(db, facts, []) == []


@pytest.mark.parametrize(
    'case',
    [
        'owner',
        'trigger',
        'condition',
        'result',
        'element',
        'actor',
        'threshold',
        'branch',
        'version',
        'missing',
        'duplicate',
        'conflict',
        'identity',
        'candidate',
        'schema',
        'structure',
        'pet_name',
        'bad_tag',
    ],
)
def test_incomplete_or_conflicting_reaction_rejected(case):
    db, facts, fact = fixture()
    issues = []
    if case == 'owner':
        db.execute('update petsoulmarklink set pet_id=9')
    elif case == 'trigger':
        db.execute("update soulmark set desc=replace(desc,'使用、受到','使用')")
    elif case == 'condition':
        db.execute(
            "update pet_effect_panel set description=replace(description,'若对手拥有','若对手没有')"
        )
    elif case == 'result':
        db.execute(
            "update soulmark set desc=replace(desc,'100%令对手害怕','50%令对手害怕')"
        )
    elif case == 'element':
        db.execute(
            "update pet_effect_panel set description=replace(description,'视为龙系','视为火系')"
        )
    elif case == 'actor':
        db.execute(
            "update special_effect_status_config set config_json=replace(config_json,'佩洛瑟斯','他人')"
        )
    elif case == 'pet_name':
        db.execute("update pet set name='他人'")
    elif case == 'bad_tag':
        db.execute(
            "update pet_effect_panel set description=replace(description,'常驻效果','<unknown>常驻效果</unknown>')"
        )
    elif case == 'threshold':
        db.execute(
            "update pet_effect_panel set description=replace(description,'300点','301点')"
        )
    elif case == 'branch':
        cfg = json.loads(
            db.execute(
                'select config_json from special_effect_status_config'
            ).fetchone()[0]
        )
        cfg['frame'] = ['1_1']
        db.execute(
            'update special_effect_status_config set config_json=?', (json.dumps(cfg),)
        )
    elif case == 'version':
        db.execute("update special_effect_status_config set config_version='x'")
    elif case == 'missing':
        db.execute('update render_asset_manifest set available=0')
    elif case == 'duplicate':
        db.execute(
            'insert into special_effect_status_config select 6,config_json,config_version from special_effect_status_config'
        )
    elif case == 'conflict':
        issues.append(
            EffectResolutionIssue(
                1, 'x', 'status', 1, 'panel_conflicting_existing_term', None
            )
        )
    elif case == 'identity':
        fact.status_id = 9
    elif case == 'candidate':
        fact.icon_candidates[9] = '9'
    elif case == 'schema':
        db.execute('alter table render_asset_manifest drop column release_revision')
    else:
        db.execute(
            "update pet_effect_panel set description=replace(description,'<sprite=4><sprite=4>','<sprite=4>')"
        )
    assert reactive_panel_artwork_matches(db, facts, issues) == []
