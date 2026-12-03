import json
import sqlite3
from types import SimpleNamespace

import pytest

from solaris.analyze.output.pet_effect_red_branches import add_red_branch_groups
from solaris.analyze.output.pet_special_effect_types import SpecialEffectFactAccumulator


@pytest.mark.parametrize(
    'case',
    [
        'ok',
        'split_source',
        'different_description',
        'ambiguous_status',
        'missing_asset',
        'existing_status',
    ],
)
def test_red_branches_require_corroborated_group(monkeypatch, case):
    db = sqlite3.connect(':memory:')
    db.executescript("""
        CREATE TABLE glossary_entry (id, name, desc);
        CREATE TABLE special_effect_status_config (status_id, config_json, config_version);
        CREATE TABLE special_effect_status_variant (status_id, variant_value, name, description, icon_key);
        CREATE TABLE render_asset_manifest (asset_kind, asset_key, available);
        INSERT INTO glossary_entry VALUES (1,'A','first'),(2,'B','second'),(3,'C','third');
        INSERT INTO special_effect_status_config VALUES (10,'{"dec":"group"}','v');
        INSERT INTO special_effect_status_variant VALUES (10,1,'A','A：first','10_1'),(10,2,'B','B：second','10_2'),(10,3,'C','C：third','10_3');
        INSERT INTO render_asset_manifest VALUES ('sign_buff','10_1',1),('sign_buff','10_2',1),('sign_buff','10_3',1);
    """)
    if case == 'different_description':
        db.execute("UPDATE glossary_entry SET desc='changed' WHERE id=2")
    if case == 'ambiguous_status':
        db.execute(
            'INSERT INTO special_effect_status_config VALUES (11,\'{"dec":"other"}\',\'v\')'
        )
        db.execute(
            'INSERT INTO special_effect_status_variant SELECT 11,variant_value,name,description,icon_key FROM special_effect_status_variant WHERE status_id=10'
        )
    if case == 'missing_asset':
        db.execute(
            "UPDATE render_asset_manifest SET available=0 WHERE asset_key='10_2'"
        )
    terms = [
        SimpleNamespace(
            pet_id=7,
            source_kind='skill',
            source_id=20 if case != 'split_source' or gid == 1 else 21,
            source_name='skill',
            glossary_id=gid,
        )
        for gid in (1, 2)
    ]
    monkeypatch.setattr(
        'solaris.analyze.output.pet_effect_red_terms.iter_red_terms',
        lambda _: iter(terms),
    )
    facts = SpecialEffectFactAccumulator()
    if case == 'existing_status':
        from solaris.analyze.output.pet_special_effect_types import EffectSource

        facts.add(
            pet_id=7,
            name='existing',
            description='kept',
            status_id=10,
            source=EffectSource('skill', 1, 'skill_highlight_exact'),
        )
    add_red_branch_groups(db, facts)
    if case in ('ok', 'missing_asset'):
        assert len(facts.facts) == 3
        parent, first, second = facts.facts
        assert (parent.name, parent.status_id, parent.description, parent.icons) == (
            'group',
            10,
            None,
            [],
        )
        assert [(f.glossary_id, f.description) for f in (first, second)] == [
            (1, 'first'),
            (2, 'second'),
        ]
        assert [i.key for i in first.icons] == ['10_1']
        assert [i.key for i in second.icons] == (
            [] if case == 'missing_asset' else ['10_2']
        )
        for child in (first, second):
            assert any(
                (s.kind, s.id, s.rule)
                == ('status_branch_parent', 10, 'verified_red_branch_member')
                for s in child.sources
            )
            parent_source = next(
                s for s in child.sources if s.kind == 'status_branch_parent'
            )
            assert parent_source.detail is not None
            assert (
                json.loads(parent_source.detail)['variant_value'] == child.glossary_id
            )
        evidence = next(s for s in first.sources if s.kind == 'client_status_variant')
        assert evidence.detail is not None
        assert json.loads(evidence.detail)['state_value'] == 1
    elif case == 'existing_status':
        assert facts.facts[0].description == 'kept'
        assert not facts.facts[0].icons
    else:
        assert not facts.facts


def test_single_branch_reuses_trusted_parent_and_rejects_conflicting_child(monkeypatch):
    from solaris.analyze.output.pet_special_effect_types import EffectSource

    db = sqlite3.connect(':memory:')
    db.executescript("""
        CREATE TABLE glossary_entry (id, name, desc, kind);
        CREATE TABLE special_effect_status_config (status_id, config_json, config_version);
        CREATE TABLE special_effect_status_variant (status_id, variant_value, name, description, icon_key);
        CREATE TABLE render_asset_manifest (asset_kind, asset_key, available);
        INSERT INTO glossary_entry VALUES (1,'A','first',99),(2,'B','second',99);
        INSERT INTO special_effect_status_config VALUES (10,'{"dec":"group"}','v');
        INSERT INTO special_effect_status_variant VALUES (10,1,'A','A：first','10_1'),(10,2,'B','B：second','10_2');
    """)
    term = SimpleNamespace(
        pet_id=7, source_kind='skill', source_id=20, source_name='skill', glossary_id=1
    )
    monkeypatch.setattr(
        'solaris.analyze.output.pet_effect_red_terms.iter_red_terms',
        lambda _: iter([term]),
    )
    facts = SpecialEffectFactAccumulator()
    parent = facts.add(
        pet_id=7,
        name='group',
        description='keep parent',
        status_id=10,
        source=EffectSource('client_status_display', 10, 'client_conditional_display'),
    )
    add_red_branch_groups(db, facts)
    assert parent.description == 'keep parent'
    child = next(f for f in facts.facts if f.glossary_id == 1)
    assert child.description == 'first'
    assert not child.icons
    assert any(s.kind == 'status_branch_parent' for s in child.sources)

    conflicting = SpecialEffectFactAccumulator()
    conflicting.add(
        pet_id=7,
        name='group',
        description=None,
        status_id=10,
        source=EffectSource('client_status_display', 10, 'client_conditional_display'),
    )
    other = conflicting.add(
        pet_id=7,
        name='A',
        description='first',
        glossary_id=1,
        status_id=11,
        source=EffectSource('pet_glossary', 1, 'direct_pet_glossary'),
    )
    db.execute("INSERT INTO render_asset_manifest VALUES ('sign_buff','10_1',1)")
    add_red_branch_groups(db, conflicting)
    assert not other.icons
    assert all(s.kind != 'status_branch_parent' for s in other.sources)


def test_independent_groups_in_one_source_are_not_ambiguous(monkeypatch):
    db = sqlite3.connect(':memory:')
    db.executescript("""
        CREATE TABLE glossary_entry (id, name, desc);
        CREATE TABLE special_effect_status_config (status_id, config_json, config_version);
        CREATE TABLE special_effect_status_variant (status_id, variant_value, name, description, icon_key);
        CREATE TABLE render_asset_manifest (asset_kind, asset_key, available);
        INSERT INTO glossary_entry VALUES (1,'A','a'),(2,'B','b'),(3,'C','c'),(4,'D','d');
        INSERT INTO special_effect_status_config VALUES (10,'{"dec":"one"}','v'),(11,'{"dec":"two"}','v');
        INSERT INTO special_effect_status_variant VALUES (10,1,'A','a','10_1'),(10,2,'B','b','10_2'),(11,1,'C','c','11_1'),(11,2,'D','d','11_2');
    """)
    terms = [
        SimpleNamespace(
            pet_id=7,
            source_kind='skill',
            source_id=20,
            source_name='skill',
            glossary_id=gid,
        )
        for gid in range(1, 5)
    ]
    monkeypatch.setattr(
        'solaris.analyze.output.pet_effect_red_terms.iter_red_terms',
        lambda _: iter(terms),
    )
    facts = SpecialEffectFactAccumulator()
    add_red_branch_groups(db, facts)
    assert {f.status_id for f in facts.facts if f.status_id is not None} == {10, 11}
    assert {f.glossary_id for f in facts.facts if f.glossary_id is not None} == {
        1,
        2,
        3,
        4,
    }


def test_single_red_reference_enriches_established_fact_without_creating_cards(
    monkeypatch,
):
    from solaris.analyze.output.pet_special_effect_types import EffectSource

    db = sqlite3.connect(':memory:')
    db.executescript("""
        CREATE TABLE glossary_entry (id, name, desc, kind);
        CREATE TABLE special_effect_status_config (status_id, config_json, config_version);
        CREATE TABLE special_effect_status_variant (status_id, variant_value, name, description, icon_key);
        CREATE TABLE render_asset_manifest (asset_kind, asset_key, available);
        INSERT INTO glossary_entry VALUES (1,'term','text',99),(2,'common','text',99);
    """)
    terms = [
        SimpleNamespace(
            pet_id=7,
            source_kind='skill',
            source_id=20,
            source_name='skill',
            glossary_id=gid,
        )
        for gid in (1, 2)
    ]
    monkeypatch.setattr(
        'solaris.analyze.output.pet_effect_red_terms.iter_red_terms',
        lambda _: iter(terms),
    )
    facts = SpecialEffectFactAccumulator()
    fact = facts.add(
        pet_id=7,
        glossary_id=1,
        name='term',
        description='text',
        source=EffectSource('pet_glossary', 1, 'direct_pet_glossary'),
    )
    add_red_branch_groups(db, facts)
    assert facts.facts == [fact]
    assert EffectSource('skill', 20, 'skill_highlight_exact', 'skill') in fact.sources


def test_independent_direct_facts_with_art_are_not_regrouped(monkeypatch):
    from solaris.analyze.output.pet_special_effect_types import EffectIcon, EffectSource

    db = sqlite3.connect(':memory:')
    db.executescript("""
        CREATE TABLE glossary_entry (id, name, desc);
        CREATE TABLE special_effect_status_config (status_id, config_json, config_version);
        CREATE TABLE special_effect_status_variant (status_id, variant_value, name, description, icon_key);
        CREATE TABLE render_asset_manifest (asset_kind, asset_key, available);
        INSERT INTO glossary_entry VALUES (1,'A','first'),(2,'B','second');
        INSERT INTO special_effect_status_config VALUES (10,'{"dec":"group"}','v');
        INSERT INTO special_effect_status_variant VALUES (10,1,'A','first','10_1'),(10,2,'B','second','10_2');
        INSERT INTO render_asset_manifest VALUES ('sign_buff','10_1',1),('sign_buff','10_2',1);
    """)
    terms = [
        SimpleNamespace(
            pet_id=7,
            source_kind='skill',
            source_id=20,
            source_name='skill',
            glossary_id=gid,
        )
        for gid in (1, 2)
    ]
    monkeypatch.setattr(
        'solaris.analyze.output.pet_effect_red_terms.iter_red_terms',
        lambda _: iter(terms),
    )
    facts = SpecialEffectFactAccumulator()
    for gid, name, description in [(1, 'A', 'first'), (2, 'B', 'second')]:
        fact = facts.add(
            pet_id=7,
            glossary_id=gid,
            name=name,
            description=description,
            source=EffectSource('pet_glossary', gid, 'direct_pet_glossary'),
        )
        fact.icons.append(EffectIcon('sign_buff', f'10_{gid}', 10, gid))
    add_red_branch_groups(db, facts)
    assert len(facts.facts) == 2
    assert all(f.status_id is None for f in facts.facts)
    assert all(
        all(s.kind != 'status_branch_parent' for s in f.sources) for f in facts.facts
    )
    assert [[icon.key for icon in f.icons] for f in facts.facts] == [['10_1'], ['10_2']]


@pytest.mark.parametrize('cycle', [False, True])
def test_transition_extends_only_verified_same_status_without_skill_claim(
    monkeypatch, cycle
):
    db = sqlite3.connect(':memory:')
    db.executescript("""
        CREATE TABLE glossary_entry (id, name, desc);
        CREATE TABLE special_effect_status_config (status_id, config_json, config_version);
        CREATE TABLE special_effect_status_variant (status_id, variant_value, name, description, icon_key);
        CREATE TABLE render_asset_manifest (asset_kind, asset_key, available);
        INSERT INTO glossary_entry VALUES (1,'A','推进至B'),(2,'B','推进至C'),(3,'C','end');
        INSERT INTO special_effect_status_config VALUES (10,'{"dec":"group"}','v');
        INSERT INTO special_effect_status_variant VALUES (10,1,'A','推进至B','10_1'),(10,2,'B','推进至C','10_2'),(10,3,'C','end','10_3');
    """)
    if cycle:
        db.execute(
            "UPDATE special_effect_status_variant SET description='推进至A' WHERE name='C'"
        )
        db.execute("UPDATE glossary_entry SET desc='推进至A' WHERE name='C'")
    terms = [
        SimpleNamespace(
            pet_id=7,
            source_kind='skill',
            source_id=20,
            source_name='skill',
            glossary_id=gid,
        )
        for gid in (1, 2)
    ]
    monkeypatch.setattr(
        'solaris.analyze.output.pet_effect_red_terms.iter_red_terms',
        lambda _: iter(terms),
    )
    facts = SpecialEffectFactAccumulator()
    add_red_branch_groups(db, facts)
    result = [f for f in facts.facts if f.glossary_id == 3]
    if cycle:
        assert not result
    else:
        assert len(result) == 1
        child = result[0]
        assert child.description == 'end'
        assert not child.icons
        assert not any(s.kind == 'skill' for s in child.sources)
        assert any(s.rule == 'verified_red_branch_transition' for s in child.sources)
        source = next(s for s in child.sources if s.kind == 'status_branch_parent')
        assert source.detail is not None
        assert json.loads(source.detail) == {'variant_value': 3}


def test_existing_verified_variants_keep_art_and_hidden_parent(monkeypatch):
    from solaris.analyze.output.pet_special_effect_types import EffectIcon, EffectSource

    db = sqlite3.connect(':memory:')
    db.executescript("""
        CREATE TABLE glossary_entry (id, name, desc);
        CREATE TABLE special_effect_status_config (status_id, config_json, config_version);
        CREATE TABLE special_effect_status_variant (status_id, variant_value, name, description, icon_key);
        CREATE TABLE render_asset_manifest (asset_kind, asset_key, available);
        INSERT INTO special_effect_status_config VALUES (10,'{"dec":"group"}','v');
    """)
    monkeypatch.setattr(
        'solaris.analyze.output.pet_effect_red_terms.iter_red_terms', lambda _: iter(())
    )
    facts = SpecialEffectFactAccumulator()
    parent = facts.add(
        pet_id=7,
        name='group',
        description='useful',
        status_id=10,
        source=EffectSource('client_status_display', 10, 'client_conditional_display'),
    )
    parent.display_in_pet_info = False
    for value in (1, 2):
        child = facts.add(
            pet_id=7,
            name=f'branch {value}',
            description='text',
            glossary_id=value,
            source=EffectSource(
                'client_status_variant',
                10,
                'client_variant_display_reference',
                json.dumps({'state_value': value}),
            ),
        )
        child.icons.append(EffectIcon('sign_buff', f'10_{value}', 10, value))
    add_red_branch_groups(db, facts)
    assert not parent.display_in_pet_info
    assert parent.description == 'useful'
    for child in facts.facts[1:]:
        assert [i.key for i in child.icons] == [f'10_{child.glossary_id}']
        source = next(s for s in child.sources if s.kind == 'status_branch_parent')
        assert source.detail is not None
        assert json.loads(source.detail) == {'variant_value': child.glossary_id}


@pytest.mark.parametrize('evidence', ['consistent', 'missing', 'conflicting'])
def test_marked_parent_is_reused_only_with_unambiguous_evidence(monkeypatch, evidence):
    from solaris.analyze.output.pet_special_effect_types import EffectSource

    db = sqlite3.connect(':memory:')
    db.executescript("""
        CREATE TABLE glossary_entry (id, name, desc);
        CREATE TABLE special_effect_status_config (status_id, config_json, config_version);
        CREATE TABLE special_effect_status_variant (status_id, variant_value, name, description, icon_key);
        CREATE TABLE render_asset_manifest (asset_kind, asset_key, available);
        INSERT INTO special_effect_status_config VALUES (10,'{"dec":"group"}','v');
    """)
    monkeypatch.setattr(
        'solaris.analyze.output.pet_effect_red_terms.iter_red_terms', lambda _: iter(())
    )
    facts = SpecialEffectFactAccumulator()
    parent = facts.add(
        pet_id=7,
        name='group',
        description='branch 1, branch 2',
        glossary_id=9,
        source=EffectSource('soulmark', 20, 'soulmark_highlight_exact'),
    )
    for value in (1, 2):
        parent_id = (
            9
            if evidence == 'consistent' or (evidence == 'conflicting' and value == 1)
            else None
        )
        child = facts.add(
            pet_id=7,
            name=f'branch {value}',
            description='text',
            glossary_id=value,
            source=EffectSource('pet_glossary', value, 'direct_pet_glossary'),
        )
        child.sources.add(
            EffectSource(
                'client_status_variant',
                10,
                'client_branch_group_artwork',
                json.dumps(
                    {'state_value': value, 'marked_parent_glossary_id': parent_id}
                ),
            ),
        )
    add_red_branch_groups(db, facts)
    assert parent.description == 'branch 1, branch 2'
    assert any(s.kind == 'soulmark' for s in parent.sources)
    status_parents = [f for f in facts.facts if f.status_id == 10]
    assert len(status_parents) == (0 if evidence == 'consistent' else 1)
    for child in (f for f in facts.facts if f.glossary_id in (1, 2)):
        source = next(s for s in child.sources if s.kind == 'status_branch_parent')
        assert source.detail is not None
        detail = json.loads(source.detail)
        assert detail.get('parent_effect_key') == (
            'g:9' if evidence == 'consistent' else None
        )
