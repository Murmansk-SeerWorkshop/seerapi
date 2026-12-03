from __future__ import annotations

import json
import sqlite3

import pytest

from scripts.client_effect_asset_requests import effect_icon_requests
from scripts.status_icon_asset_requests import status_icon_requests
from solaris.analyze.output.pet_effect_artwork import accept_artwork
from solaris.analyze.output.pet_effect_branch_artwork import branch_group_matches
from solaris.analyze.output.pet_special_effect_types import (
    EffectIcon,
    EffectSource,
    SpecialEffectFactAccumulator,
)


@pytest.mark.parametrize(
    ('scenario', 'expected'),
    [
        ('linked', [('a', '10'), ('b', '10_2')]),
        ('same_skill', [('a', '10'), ('b', '10_2')]),
        ('no_independent_evidence', []),
        ('inexact_description', []),
        ('ambiguous_pets', []),
        ('ambiguous_states', []),
        ('configured_for_other_pet', []),
        ('unknown_asset', [('a', '10')]),
        ('existing_icon', [('a', '10'), ('b', '10_2')]),
        ('complete_static_set', [('a', '10_1'), ('b', '10_2')]),
        ('incomplete_static_set', [('a', '10'), ('b', '10')]),
    ],
)
def test_branch_artwork_requires_complete_unique_corroborated_group(scenario, expected):
    db = sqlite3.connect(':memory:')
    db.executescript(
        """
        CREATE TABLE special_effect_status_config (status_id, config_json, config_version);
        CREATE TABLE special_effect_status_variant (status_id, variant_value, name, description, icon_key);
        CREATE TABLE glossaryentrylink (source_id, target_id);
        CREATE TABLE render_asset_manifest (asset_kind, asset_key, available);
        INSERT INTO render_asset_manifest VALUES ('sign_buff','10',1),('sign_buff','10_2',1);
        """
    )
    raw = json.dumps(
        {'show_monster': ['1_99_1_1']} if scenario == 'configured_for_other_pet' else {}
    )
    db.execute(
        "INSERT INTO special_effect_status_config VALUES (10,?,'frozen')", (raw,)
    )
    db.executemany(
        'INSERT INTO special_effect_status_variant VALUES (10,?,?,?,?)',
        [(1, 'a', 'original a', '10'), (2, 'b', 'original b', '10_2')],
    )
    if scenario == 'ambiguous_states':
        db.execute("INSERT INTO special_effect_status_config VALUES (11,'{}','frozen')")
        db.execute(
            "INSERT INTO special_effect_status_variant SELECT 11,variant_value,name,description,'11' "
            'FROM special_effect_status_variant WHERE status_id=10'
        )
    if scenario.endswith('static_set'):
        db.execute("UPDATE special_effect_status_variant SET icon_key='10'")
        if scenario == 'complete_static_set':
            db.execute(
                "INSERT INTO render_asset_manifest VALUES ('sign_buff','10_1',1)"
            )
    if scenario not in ('same_skill', 'no_independent_evidence'):
        db.execute('INSERT INTO glossaryentrylink VALUES (1,2)')
    if scenario == 'unknown_asset':
        db.execute(
            "UPDATE render_asset_manifest SET available=0 WHERE asset_key='10_2'"
        )

    facts = SpecialEffectFactAccumulator()
    for pet in (1, 2) if scenario == 'ambiguous_pets' else (1,):
        for gid, name in [(1, 'a'), (2, 'b')]:
            fact = facts.add(
                pet_id=pet,
                name=name,
                description='changed'
                if gid == 1 and scenario == 'inexact_description'
                else f'original {name}',
                glossary_id=gid,
                source=EffectSource('pet_glossary', gid, 'direct_pet_glossary'),
            )
            if scenario == 'same_skill':
                fact.sources.add(EffectSource('skill', 99, 'skill_highlight_exact'))
            if gid == 1 and scenario == 'existing_icon':
                fact.icons.append(EffectIcon('abnormal', '71'))

    accept_artwork(branch_group_matches(db, facts.facts), [])
    assert [
        (f.name, i.key) for f in facts.facts for i in f.icons if i.kind == 'sign_buff'
    ] == expected
    assert all(f.status_id is None for f in facts.facts)
    if expected:
        evidence = []
        for f in facts.facts:
            for source in f.sources:
                if source.rule == 'client_branch_group_artwork':
                    assert source.detail is not None
                    evidence.append(json.loads(source.detail))
        assert len(evidence) == len(expected)
        assert all(
            e['glossary_ids'] == [1, 2] and e['config_version'] == 'frozen'
            for e in evidence
        )


@pytest.mark.parametrize('parent_marked', [False, True])
def test_explicit_parent_glossary_links_cover_every_variant(parent_marked):
    db = sqlite3.connect(':memory:')
    db.executescript(
        """
        CREATE TABLE special_effect_status_config (status_id, config_json, config_version);
        CREATE TABLE special_effect_status_variant (status_id, variant_value, name, description, icon_key);
        CREATE TABLE glossaryentrylink (source_id, target_id);
        CREATE TABLE render_asset_manifest (asset_kind, asset_key, available);
        INSERT INTO special_effect_status_config VALUES (10,'{"dec":"parent"}','frozen');
        INSERT INTO glossaryentrylink VALUES (99,1),(99,2),(99,3);
        """
    )
    facts = SpecialEffectFactAccumulator()
    parent = facts.add(
        pet_id=1,
        name='parent',
        description='group',
        glossary_id=99,
        source=EffectSource('pet_glossary', 99, 'direct_pet_glossary'),
    )
    if parent_marked:
        parent.sources.add(EffectSource('soulmark', 90, 'soulmark_highlight_exact'))
    for i in (1, 2, 3):
        name, key = f'branch {i}', f'10_{i}'
        db.execute(
            'INSERT INTO special_effect_status_variant VALUES (10,?,?,?,?)',
            (i, name, 'battle text', key),
        )
        db.execute("INSERT INTO render_asset_manifest VALUES ('sign_buff',?,1)", (key,))
        facts.add(
            pet_id=1,
            name=name,
            description='glossary text',
            glossary_id=i,
            source=EffectSource('pet_glossary', i, 'direct_pet_glossary'),
        )
    accept_artwork(branch_group_matches(db, facts.facts), [])
    assert [i.key for f in facts.facts for i in f.icons] == (
        ['10_1', '10_2', '10_3'] if parent_marked else []
    )
    assert parent.status_id is None
    assert not parent.icons


def test_asset_inventory_requests_static_group_without_changing_battle_keys():
    db = sqlite3.connect(':memory:')
    db.executescript("""
        CREATE TABLE special_effect_status_config(status_id,config_json);
        CREATE TABLE special_effect_status_variant(status_id,variant_value,icon_key);
        INSERT INTO special_effect_status_config VALUES (21,'{"sp_icon":[]}'),(22,'{"sp_icon":["1_7"]}');
        INSERT INTO special_effect_status_variant VALUES (21,1,'21'),(21,2,'21'),(22,1,'22_7'),(22,2,'22_7');
    """)
    assert {r.asset_key for r in effect_icon_requests(db, (21, 22))} == {
        '21',
        '21_1',
        '21_2',
        '22',
        '22_7',
    }
    assert db.execute(
        'select distinct icon_key from special_effect_status_variant where status_id=21'
    ).fetchall() == [('21',)]


def test_feature_inventory_preserves_generic_status_requests_and_order():
    db = sqlite3.connect(':memory:')
    db.executescript("""
        CREATE TABLE special_effect_status_variant(status_id,variant_value,icon_key);
        CREATE TABLE special_effect_glossary_icon(icon_id);
        INSERT INTO special_effect_status_variant VALUES
            (21,1,'21_1'),(21,2,'21_1'),(21,3,'0'),(21,4,NULL);
        INSERT INTO special_effect_glossary_icon VALUES (39),(39),(0),(NULL);
    """)
    generic = status_icon_requests(db, (21, 21, 22))
    combined = effect_icon_requests(db, (21, 21, 22))
    assert [(r.asset_kind, r.asset_key) for r in generic] == [
        ('sign_buff', '21'),
        ('sign_buff', '21_1'),
        ('sign_buff', '22'),
    ]
    assert [(r.asset_kind, r.asset_key) for r in combined] == [
        ('abnormal', '39'),
        ('sign_buff', '21'),
        ('sign_buff', '21_1'),
        ('sign_buff', '22'),
    ]
    assert combined[1:] == generic


def test_unnamed_explicit_icon_values_are_inventoried_without_creating_card_facts():
    db = sqlite3.connect(':memory:')
    db.executescript("""
        CREATE TABLE special_effect_status_config(status_id,config_json);
        INSERT INTO special_effect_status_config VALUES
            (36,'{"sp_tips":[],"sp_icon":["1000_1","2000_1","3121_4","0_0","3_-1","4_2","4_5","5_1/2",7,"5_2147483648","2147483648_13"]}'),
            (37,'{"sp_icon":["2_3","2_3"]}');
    """)
    requests = effect_icon_requests(db, (36, 37))
    assert {r.asset_key for r in requests} == {'36', '36_1', '36_4', '37', '37_3'}
    assert not db.execute(
        "SELECT 1 FROM sqlite_master WHERE name IN ('special_effect_status_variant','pet_special_effect')"
    ).fetchone()
