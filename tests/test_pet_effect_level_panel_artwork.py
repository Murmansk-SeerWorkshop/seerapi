import json
import sqlite3

import pytest

from solaris.analyze.output.pet_effect_level_panel_artwork import (
    level_panel_artwork_matches,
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
        CREATE TABLE soulmark(id,desc);
        CREATE TABLE petsoulmarklink(pet_id,soulmark_id);
        CREATE TABLE glossary_entry(id,name);
        CREATE TABLE special_effect_status_config(status_id,config_json,config_version);
        CREATE TABLE render_asset_manifest(asset_kind,asset_key,release_revision,available);
        INSERT INTO glossary_entry VALUES(183,'天雷银椋');
        INSERT INTO petsoulmarklink VALUES(4438,1656);
        INSERT INTO render_asset_manifest VALUES('sign_buff','26','v',1);
    """)
    text = '当回合自身造成或受到的攻击伤害高于300则升级；初始为1级，最高可升至3级，下场后保留等级'
    soul = (
        text + '|1级天雷银椋：效果一300|2级天雷银椋：效果二300|3级天雷银椋：效果三400'
    )
    panel = (
        '<indent=0><sprite=0><indent=16>说明\n'
        '<indent=16><sprite=3><indent=32>当回合自身造成或受到的攻击伤害高于300则升级\n'
        '<indent=0><sprite=5><indent=15>银雷椋翼（上限3级，下场保留）：\n'
        '<indent=16><sprite=6><indent=32>初始为1级，满足特定的条件可以升级\n'
        '<indent=16><sprite=6><indent=32>根据当前的等级，触发<color=#fff>对应</color>的效果：\n'
        '<indent=32><sprite=4><indent=48>1级：效果一300\n'
        '<indent=32><sprite=4><indent=48>2级：效果二300\n'
        '<indent=32><sprite=4><indent=48>3级：效果三400'
    )
    cfg = {
        'dec': '天雷银椋',
        'des': text,
        'class_name': '*',
        'show_monster': [],
        'sp_icon': [],
        'frame': [],
        'sp_tips': [],
        'sp_des': ['1_效果一300', '2_效果二300', '3_效果三400'],
    }
    db.execute('INSERT INTO soulmark VALUES(1656,?)', (soul,))
    db.execute('INSERT INTO pet_effect_panel VALUES(865,4438,1656,?,?)', (panel, 'v'))
    db.execute(
        'INSERT INTO special_effect_status_config VALUES(26,?,?)',
        (json.dumps(cfg), 'v'),
    )
    facts = SpecialEffectFactAccumulator()
    fact = facts.add(
        pet_id=4438,
        name='天雷银椋',
        description='term',
        glossary_id=183,
        source=EffectSource('pet_glossary', 183, 'direct_pet_glossary'),
    )
    return db, facts, fact


def test_exact_three_way_offer_has_no_status_identity():
    db, facts, fact = fixture()
    before = (
        fact.effect_key,
        fact.status_id,
        fact.primary_rule,
        fact.discovery_index,
        set(fact.sources),
    )
    matches = level_panel_artwork_matches(db, facts.facts, [])
    assert len(matches) == 1
    assert (matches[0].icon.kind, matches[0].icon.key, matches[0].icon.status_id) == (
        'sign_buff',
        '26',
        None,
    )
    assert before == (
        fact.effect_key,
        fact.status_id,
        fact.primary_rule,
        fact.discovery_index,
        fact.sources,
    )


@pytest.mark.parametrize(
    'case',
    [
        'level_text',
        'level_number',
        'threshold',
        'version',
        'asset_version',
        'branch',
        'duplicate_status',
        'duplicate_level',
        'missing_asset',
        'bound',
        'candidate',
        'conflict',
        'duplicate_panel',
        'wrong_soul',
        'ordinary_body',
        'wrong_owner',
        'frame',
        'sp_tips',
        'huge_maximum',
    ],
)
def test_reject_incomplete_or_conflicting_evidence(case):
    db, facts, fact = fixture()
    issues = []
    if case == 'level_text':
        db.execute(
            "UPDATE pet_effect_panel SET description=replace(description,'效果三400','效果三401')"
        )
    elif case == 'level_number':
        db.execute(
            "UPDATE pet_effect_panel SET description=replace(description,'3级：效果三','4级：效果三')"
        )
    elif case == 'threshold':
        db.execute("UPDATE soulmark SET desc=replace(desc,'高于300','高于301')")
    elif case == 'version':
        db.execute("UPDATE special_effect_status_config SET config_version='other'")
    elif case == 'asset_version':
        db.execute("UPDATE render_asset_manifest SET release_revision='other'")
    elif case in ('branch', 'frame', 'sp_tips'):
        cfg = json.loads(
            db.execute(
                'SELECT config_json FROM special_effect_status_config'
            ).fetchone()[0]
        )
        cfg['sp_icon' if case == 'branch' else case] = ['1_1']
        db.execute(
            'UPDATE special_effect_status_config SET config_json=?', (json.dumps(cfg),)
        )
    elif case == 'duplicate_status':
        db.execute(
            'INSERT INTO special_effect_status_config SELECT 27,config_json,config_version FROM special_effect_status_config'
        )
    elif case == 'duplicate_level':
        db.execute("UPDATE soulmark SET desc=desc||'|1级天雷银椋：效果一300'")
    elif case == 'missing_asset':
        db.execute('UPDATE render_asset_manifest SET available=0')
    elif case == 'bound':
        fact.status_id = 217
    elif case == 'candidate':
        fact.icon_candidates[217] = '217'
    elif case == 'conflict':
        issues.append(
            EffectResolutionIssue(
                4438, 'x', 'status', 1, 'panel_conflicting_existing_term', None
            )
        )
    elif case == 'duplicate_panel':
        db.execute(
            'INSERT INTO pet_effect_panel SELECT 866,pet_id,effecticonid,description,config_version FROM pet_effect_panel'
        )
    elif case == 'wrong_soul':
        db.execute('UPDATE pet_effect_panel SET effecticonid=123')
    elif case == 'wrong_owner':
        db.execute('UPDATE petsoulmarklink SET pet_id=999')
    elif case == 'huge_maximum':
        db.execute(
            "UPDATE pet_effect_panel SET description=replace(description,'上限3级','上限999999999级')"
        )
    else:
        db.execute(
            "UPDATE pet_effect_panel SET description=replace(description,'<sprite=4>','<sprite=3>')"
        )
    assert level_panel_artwork_matches(db, facts.facts, issues) == []


@pytest.mark.parametrize(
    ('table', 'column'),
    [
        ('special_effect_status_config', 'config_version'),
        ('render_asset_manifest', 'release_revision'),
    ],
)
def test_missing_version_columns_skip_without_error(table, column):
    db, facts, _ = fixture()
    db.execute(f'ALTER TABLE {table} DROP COLUMN {column}')
    assert level_panel_artwork_matches(db, facts.facts, []) == []
