import sqlite3

from scripts import audit_official_red_coverage as audit
from solaris.analyze.output.pet_effect_red_terms import RedTerm, iter_orphan_red_terms


def database():
    db = sqlite3.connect(':memory:')
    db.row_factory = sqlite3.Row
    db.execute(
        'CREATE TABLE pet_special_effect (pet_id INTEGER, effect_key TEXT, name TEXT)'
    )
    db.execute(
        'CREATE TABLE pet_special_effect_icon (pet_id INTEGER, effect_key TEXT, icon_kind TEXT, icon_asset_key TEXT)'
    )
    for table in (
        'pet_special_effect_icon_candidate',
        'pet_special_effect_source',
        'pet_special_effect_artwork_evidence',
    ):
        db.execute(f'CREATE TABLE {table} (pet_id INTEGER, effect_key TEXT)')
    db.execute(
        'CREATE TABLE render_asset_manifest (asset_kind TEXT, asset_key TEXT, available INTEGER)'
    )
    return db


def test_orphan_original_text_offsets_and_both_markups():
    db = sqlite3.connect(':memory:')
    db.executescript("""
        CREATE TABLE glossary_entry (id INTEGER, name TEXT);
        CREATE TABLE skill (id INTEGER, name TEXT, info TEXT, hide_effect_id INTEGER);
        CREATE TABLE skillinpetorm (pet_id INTEGER, skill_id INTEGER);
        CREATE TABLE skilleffectlink (skill_id INTEGER, effect_in_use_id INTEGER);
        CREATE TABLE skillfriendskilleffectlink (skill_id INTEGER, effect_in_use_id INTEGER);
        CREATE TABLE skill_effect_in_use (id INTEGER, info TEXT, analyze_info TEXT);
        CREATE TABLE skill_hide_effect (id INTEGER, description TEXT);
        CREATE TABLE soulmark (id INTEGER, desc TEXT, analyze_desc TEXT, desc_formatting_adjustment TEXT);
        CREATE TABLE petsoulmarklink (pet_id INTEGER, soulmark_id INTEGER);
        INSERT INTO glossary_entry VALUES (1,'A');
        INSERT INTO skill VALUES (5,'orphan','[color=#f35555]A[/color]<color=#f35555>A</color>',NULL);
        INSERT INTO skillinpetorm VALUES (NULL,5);
    """)
    texts = audit.source_texts(db)
    terms = list(iter_orphan_red_terms(db))
    assert len(terms) == 2
    for term in terms:
        ordinal, start, end, _ = term.occurrence_identity
        assert texts[(None, 'skill', 5)][ordinal][start:end] == term.marked_fragment
    assert len(audit.unattached_inventory(db)) == 1


def test_full_row_diff_preserves_repeats_and_icon_namespaces():
    old, new = database(), database()
    old.executemany(
        'INSERT INTO pet_special_effect VALUES (?,?,?)', [(1, 'g:1', 'old')] * 2
    )
    new.execute('INSERT INTO pet_special_effect VALUES (?,?,?)', (1, 'g:1', 'new'))
    old.execute(
        'INSERT INTO pet_special_effect_icon VALUES (?,?,?,?)',
        (1, 'g:1', 'abnormal', '39'),
    )
    new.execute(
        'INSERT INTO pet_special_effect_icon VALUES (?,?,?,?)',
        (1, 'g:1', 'sign_buff', '39'),
    )
    diff = audit.differences(old, new)
    assert diff['pet_special_effect']['removed'][0]['count'] == 2
    assert diff['pet_special_effect']['added'][0]['row']['name'] == 'new'
    assert (
        diff['pet_special_effect_icon']['removed'][0]['row']['icon_kind'] == 'abnormal'
    )
    assert (
        diff['pet_special_effect_icon']['added'][0]['row']['icon_kind'] == 'sign_buff'
    )
    assert sum(audit.rows(old, 'pet_special_effect').values()) == 2


def test_coverage_preserves_repeated_members_and_three_outcomes(monkeypatch):
    db = sqlite3.connect(':memory:')
    db.row_factory = sqlite3.Row
    db.execute(
        'CREATE TABLE pet_special_effect (pet_id INTEGER, effect_key TEXT, glossary_id INTEGER, display_in_pet_info INTEGER, description TEXT)'
    )
    db.execute(
        'CREATE TABLE pet_special_effect_source (pet_id INTEGER, effect_key TEXT, source_kind TEXT, source_id INTEGER, resolution_rule TEXT)'
    )
    db.execute(
        'CREATE TABLE pet_special_effect_icon (pet_id INTEGER, effect_key TEXT, icon_kind TEXT, icon_asset_key TEXT)'
    )
    db.execute(
        'CREATE TABLE render_asset_manifest (asset_kind TEXT, asset_key TEXT, available INTEGER)'
    )
    db.execute(
        'CREATE TABLE pet_special_effect_icon_candidate (pet_id INTEGER, effect_key TEXT, status_id INTEGER, icon_asset_key TEXT)'
    )
    db.execute(
        'CREATE TABLE pet_special_effect_artwork_evidence (pet_id INTEGER, effect_key TEXT)'
    )
    db.executemany(
        'INSERT INTO pet_special_effect VALUES (?,?,?,?,?)',
        [
            (1, 'g:1', 1, 1, 'text'),
            (1, 'g:2', 2, 0, 'text'),
            (1, 'g:3', 3, 1, 'text'),
            (1, 's:222', None, 1, 'parent'),
        ],
    )
    db.executemany(
        'INSERT INTO pet_special_effect_source VALUES (?,?,?,?,?)',
        [
            (1, 'g:1', 'skill', 5, 'exact'),
            (1, 'g:2', 'skill', 5, 'exact'),
            (1, 'g:3', 'skill', 6, 'exact'),
            (1, 'g:1', 'status_branch_parent', 222, 'verified_red_branch_member'),
        ],
    )
    db.execute("INSERT INTO pet_special_effect_icon VALUES (1,'g:1','abnormal','1')")
    db.execute("INSERT INTO render_asset_manifest VALUES ('abnormal','1',1)")
    db.execute("INSERT INTO pet_special_effect_icon_candidate VALUES (1,'g:1',7,'7')")
    db.execute("INSERT INTO render_asset_manifest VALUES ('sign_buff','7',1)")
    terms = [
        RedTerm(1, 'skill', 5, '', (0, 0, 10, i), name, gid, reason, '1234567890')
        for i, (name, gid, reason) in enumerate(
            [
                ('a', 1, 'unique_name'),
                ('a', 1, 'unique_name'),
                ('b', 2, 'unique_name'),
                ('c', None, 'unknown_name'),
                ('d', 3, 'unique_name'),
            ]
        )
    ]
    monkeypatch.setattr(audit, 'iter_red_terms', lambda _: iter(terms))
    monkeypatch.setattr(audit, 'iter_orphan_red_terms', lambda _: iter(()))
    monkeypatch.setattr(audit, 'source_counts', lambda _: {})
    monkeypatch.setattr(
        audit, 'source_texts', lambda _: {(1, 'skill', 5): ['1234567890']}
    )
    monkeypatch.setattr(audit, 'unattached_inventory', lambda _: [])
    report = audit.coverage(db)
    assert report['member_count'] == 5
    assert report['tokenizer_span_count'] == 1
    assert report['outcomes'] == {'image': 2, 'body_only': 3}
    assert report['occurrences'][-2]['outcome_reason'] == 'unknown_name'
    assert report['occurrences'][-1]['outcome_reason'] == 'no_source_matched_card'
    db.execute('DELETE FROM pet_special_effect_icon')
    assert audit.coverage(db)['outcomes'] == {'image': 2, 'body_only': 3}
    db.execute(
        "UPDATE render_asset_manifest SET available=0 WHERE asset_kind='sign_buff'"
    )
    assert audit.coverage(db)['outcomes'] == {'description_only': 2, 'body_only': 3}
    assert report['occurrences'][0]['raw_span'] == '1234567890'
    assert (
        report['occurrences'][0]['matching_cards'][0]['parents'][0]['effect_key']
        == 's:222'
    )
    assert (
        report['occurrences'][0]['matching_cards'][0][
            'pet_special_effect_icon_candidate'
        ][0]['manifest'][0]['available']
        == 1
    )
