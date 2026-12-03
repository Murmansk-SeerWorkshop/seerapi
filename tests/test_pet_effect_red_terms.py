import sqlite3

from solaris.analyze.output.pet_effect_red_terms import iter_red_terms


def test_occurrences_and_conservative_resolution():
    db = sqlite3.connect(':memory:')
    db.executescript("""
        CREATE TABLE glossary_entry (id INTEGER, name TEXT);
        INSERT INTO glossary_entry VALUES (1,'长名称'), (2,'重名'), (3,'重名');
        CREATE TABLE skillinpetorm (pet_id INTEGER, skill_id INTEGER);
        CREATE TABLE skill (id INTEGER, name TEXT, info TEXT, hide_effect_id INTEGER);
        CREATE TABLE skilleffectlink (skill_id INTEGER, effect_in_use_id INTEGER);
        CREATE TABLE skillfriendskilleffectlink (skill_id INTEGER, effect_in_use_id INTEGER);
        CREATE TABLE skill_effect_in_use (id INTEGER, info TEXT, analyze_info TEXT);
        CREATE TABLE skill_hide_effect (id INTEGER, description TEXT);
        CREATE TABLE soulmark (id INTEGER, desc TEXT, analyze_desc TEXT, desc_formatting_adjustment TEXT);
        CREATE TABLE petsoulmarklink (pet_id INTEGER, soulmark_id INTEGER);
        INSERT INTO skillinpetorm VALUES (7,10);
        INSERT INTO skill VALUES (10,'技能',
          '[color=#f35555]名称(1)、重名、名称(9)、长名称[/color][color=#f35555]长名称[/color]',NULL);
        INSERT INTO soulmark VALUES (20,'[color=#f35555]长名称[/color]','','');
        INSERT INTO petsoulmarklink VALUES (7,20);
    """)
    terms = list(iter_red_terms(db))
    assert [(x.raw_fragment, x.glossary_id, x.reason) for x in terms] == [
        ('名称(1)', None, 'id_name_mismatch'),
        ('重名', None, 'ambiguous_name'),
        ('名称(9)', None, 'unknown_glossary_id'),
        ('长名称', 1, 'unique_name'),
        ('长名称', 1, 'unique_name'),
        ('长名称', 1, 'unique_name'),
    ]
    assert len({(x.source_kind, x.occurrence_identity) for x in terms}) == 6
    assert terms[-1].source_kind == 'soulmark'
    assert terms[0].marked_fragment.startswith('[color=#f35555]')
    assert terms[0].item_text == terms[0].raw_fragment
    from solaris.analyze.output.pet_effect_red_terms import iter_orphan_red_terms

    db.executescript("""
        INSERT INTO glossary_entry VALUES (4,'套装A'), (5,'套装B'), (6,'圣剑');
        INSERT INTO skill VALUES (11,'孤立',
          '<color=#f35555>A(4)、B(5)</color><color=#f35555>剑(6)</color>',NULL);
        INSERT INTO soulmark VALUES (21,'<color=#f35555>长名称','','');
    """)
    orphan = list(iter_orphan_red_terms(db))
    assert [(x.pet_id, x.glossary_id, x.reason) for x in orphan] == [
        (None, None, 'id_name_mismatch'),
        (None, None, 'id_name_mismatch'),
        (None, None, 'id_name_mismatch'),
        (None, None, 'malformed_markup'),
    ]


def test_no_substring_or_unclosed_highlight():
    from solaris.analyze.output.pet_effect_red_terms import _highlights, _resolve

    assert list(_highlights('[color=#f35555]未闭合')) == [(0, 18, '未闭合', True)]
    assert _resolve('前长名称后', {1: '长名称'}, {'长名称': [1]}) == (
        None,
        'unknown_name',
    )
    assert _resolve('别名(1)', {1: '长名称'}, {'长名称': [1]}) == (
        None,
        'id_name_mismatch',
    )


def test_angle_markup_and_malformed_offsets():
    from solaris.analyze.output.pet_effect_red_terms import _highlights

    text = '前<color=#F35555><b>名称</b></color>后'
    start, end, value, malformed = next(_highlights(text))
    assert text[start:end] == '<color=#F35555><b>名称</b></color>'
    assert (value, malformed) == ('名称', False)
    assert next(_highlights('<color=#f35555>名称[/color]'))[-1]
    assert next(_highlights('<color=#f35555><future=1>名称</color>'))[-1]


def test_official_batched_colors_and_full_names_only():
    from solaris.analyze.output.pet_effect_red_terms import _highlights, _resolve

    text = '[color=#f35555][color=#ffffff]名称[/color]之后'
    start, end, value, malformed = next(_highlights(text))
    assert text[start:end] == '[color=#f35555][color=#ffffff]名称[/color]'
    assert (value, malformed) == ('名称', False)
    assert _resolve('名称尾', {1: '名称'}, {'名称': [1]}) == (None, 'unknown_name')
    assert _resolve('名称(1)', {1: '名称'}, {'名称': [1]}) == (1, 'explicit_id')


def test_all_kinds_and_repeated_list_items_preserve_markup():
    db = sqlite3.connect(':memory:')
    db.executescript("""
        CREATE TABLE glossary_entry (id INTEGER, name TEXT, kind INTEGER);
        INSERT INTO glossary_entry VALUES (1,'甲',1), (2,'乙',2), (3,'未来',999),
            (4,'丙',3), (5,'丁',4), (6,'圣剑重铸',5), (7,'己',6), (8,'圣剑',1), (9,'起',4);
        CREATE TABLE skillinpetorm (pet_id INTEGER, skill_id INTEGER);
        CREATE TABLE skill (id INTEGER, name TEXT, info TEXT, hide_effect_id INTEGER);
        CREATE TABLE skilleffectlink (skill_id INTEGER, effect_in_use_id INTEGER);
        CREATE TABLE skillfriendskilleffectlink (skill_id INTEGER, effect_in_use_id INTEGER);
        CREATE TABLE skill_effect_in_use (id INTEGER, info TEXT, analyze_info TEXT);
        CREATE TABLE skill_hide_effect (id INTEGER, description TEXT);
        CREATE TABLE soulmark (id INTEGER, desc TEXT, analyze_desc TEXT, desc_formatting_adjustment TEXT);
        CREATE TABLE petsoulmarklink (pet_id INTEGER, soulmark_id INTEGER);
        INSERT INTO skillinpetorm VALUES (7,10);
        INSERT INTO skill VALUES (10,'技能',
          '起身后<color=#F35555>甲、乙、未来、甲、丙、丁、圣剑重铸、己</color>',NULL);
    """)
    terms = list(iter_red_terms(db))
    assert [t.glossary_id for t in terms] == [1, 2, 3, 1, 4, 5, 6, 7]
    assert [t.raw_fragment for t in terms] == [
        '甲',
        '乙',
        '未来',
        '甲',
        '丙',
        '丁',
        '圣剑重铸',
        '己',
    ]
    assert all(
        t.marked_fragment
        == '<color=#F35555>甲、乙、未来、甲、丙、丁、圣剑重铸、己</color>'
        for t in terms
    )
    assert len({t.occurrence_identity for t in terms}) == 8
