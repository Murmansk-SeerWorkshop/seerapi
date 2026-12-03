import json
import sqlite3

import pytest

from solaris.analyze.output.pet_effect_artwork import accept_artwork
from solaris.analyze.output.pet_effect_profile_editions import versioned_profile_matches
from solaris.analyze.output.pet_special_effect_types import SpecialEffectFactAccumulator


@pytest.mark.parametrize(
    'scenario',
    [
        'valid',
        'other_pet',
        'missing_asset',
        'wrong_panel_value',
        'wrong_glossary_value',
        'different_source_version',
        'duplicate_status',
        'same_stats',
        'no_chain',
        'ordinary_text',
    ],
)
def test_profile_editions_use_scoped_versions_and_values_not_number_of_rows(scenario):
    db = sqlite3.connect(':memory:')
    db.executescript("""
        CREATE TABLE glossary_entry(id,name,desc);
        CREATE TABLE pet(id,name);
        CREATE TABLE soulmark(id,desc,analyze_desc,intensified_to_id);
        CREATE TABLE petsoulmarklink(pet_id,soulmark_id);
        CREATE TABLE pet_effect_panel(id,pet_id,effecticonid,description,config_version);
        CREATE TABLE special_effect_status_config(status_id,config_json,config_version);
        CREATE TABLE render_asset_manifest(asset_kind,asset_key,available,release_revision);
        INSERT INTO pet VALUES(1,'测试精灵'),(2,'其他精灵');
        INSERT INTO glossary_entry VALUES(3,'援助术','由存活的不在场精灵发起的，为在场精灵提供的效果');
        INSERT INTO render_asset_manifest VALUES('sign_buff','100',1,'v'),('sign_buff','200',1,'v');
    """)
    for i, (mark, sid, floor) in enumerate([(10, 100, 301), (20, 200, 352)]):
        labels = [f'光{"前后"[i]}', f'甲{"前后"[i]}']
        descriptions = [
            f'攻击技能无效时，本次攻击造成的伤害不低于{floor}',
            '击败对手后，自身将恢复最大体力的30%',
        ]
        raw = f'自身存活于出战背包时，为己方提供{"、".join(labels)}2种援助术且己方免疫首次受到的秒杀'
        rich = '、'.join(f'[color=#f35555]{label}[/color]' for label in labels)
        db.executemany(
            'INSERT INTO glossary_entry VALUES(?,?,?)',
            [
                (mark + j, label, body)
                for j, (label, body) in enumerate(
                    zip(labels, descriptions, strict=True)
                )
            ],
        )
        db.execute(
            'INSERT INTO soulmark VALUES (?,?,?,?)',
            (
                mark,
                raw,
                raw if scenario == 'ordinary_text' else rich,
                20 if mark == 10 and scenario != 'no_chain' else None,
            ),
        )
        db.execute(
            'INSERT INTO petsoulmarklink VALUES (?,?)',
            (2 if mark == 20 and scenario == 'other_pet' else 1, mark),
        )
        lines = [
            f'{label}：{body}' for label, body in zip(labels, descriptions, strict=True)
        ]
        panel = (
            '<indent=32><sprite=4><indent=48>为在场精灵提供下述援助术：\n'
            + '\n'.join(
                '<indent=32><sprite=4><sprite=4><indent=64>' + line for line in lines
            )
        )
        db.execute(
            'INSERT INTO pet_effect_panel VALUES(?,1,?,?,?)',
            (
                mark,
                mark,
                panel.replace('352', '355')
                if scenario == 'wrong_panel_value'
                else panel,
                'w' if scenario == 'different_source_version' and i else 'v',
            ),
        )
        desc = '己方在场精灵满足条件时，测试精灵将提供如下援助术：\\n' + '\\n'.join(
            lines
        )
        if scenario == 'same_stats':
            desc = desc.replace('352', '301')
        db.execute(
            'INSERT INTO special_effect_status_config VALUES(?,?,?)',
            (
                sid,
                json.dumps(
                    {
                        'dec': '援助术',
                        'des': desc,
                        'class_name': '*',
                        'frame': [],
                        'sp_tips': [],
                        'show_monster': [],
                    }
                ),
                'v',
            ),
        )
    if scenario == 'missing_asset':
        db.execute("DELETE FROM render_asset_manifest WHERE asset_key='200'")
    if scenario == 'duplicate_status':
        db.execute(
            'INSERT INTO special_effect_status_config SELECT 300,config_json,config_version FROM special_effect_status_config WHERE status_id=200'
        )
    if scenario == 'wrong_glossary_value':
        db.execute("UPDATE glossary_entry SET desc=replace(desc,'352','351')")
    facts = SpecialEffectFactAccumulator()
    matches = versioned_profile_matches(db, facts)
    accept_artwork(matches, [], independent_editions=True)
    if scenario == 'valid':
        (fact,) = facts.facts
        assert (fact.name, fact.glossary_id, fact.status_id) == ('援助术', 3, None)
        assert [(x.key, x.status_id) for x in fact.icons] == [
            ('100', None),
            ('200', None),
        ]
        assert {s.id for s in fact.sources if s.kind == 'soulmark'} == {10, 20}
    else:
        assert not facts.facts
