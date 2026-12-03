import json

import pytest
from test_pet_special_effect_facts import _connection

from scripts.client_effect_sources import ClientEffectData, replace_client_effect_tables
from solaris.analyze.output.pet_effect_glossary_artwork import (
    _component_count_matches,
    _confirmed_followup_matches,
    _record_predicate_matches,
    reference_artwork_matches,
)
from solaris.analyze.output.pet_effect_panels import PetEffectPanel
from solaris.analyze.output.pet_effect_related_artwork import (
    related_glossary_exact_artwork,
)
from solaris.analyze.output.pet_special_effect_facts import (
    replace_pet_special_effect_facts,
)
from solaris.analyze.output.pet_special_effect_types import (
    EffectIcon,
    EffectSource,
    SpecialEffectFactAccumulator,
)


@pytest.mark.parametrize(
    'scenario',
    [
        'exact',
        'name',
        'mechanism',
        'ambiguous',
        'restricted',
        'branch',
        'missing',
        'official',
        'owned',
        'unknown_config',
    ],
)
def test_related_glossary_fallback_is_exact_and_display_only(scenario):
    db = _connection()
    db.execute('CREATE TABLE render_asset_manifest(asset_kind,asset_key,available)')
    db.execute(
        "INSERT INTO render_asset_manifest VALUES ('sign_buff','186',?)",
        (scenario != 'missing',),
    )
    db.execute('CREATE TABLE special_effect_status_config(status_id,config_json)')
    cfg = {
        'dec': '血月' if scenario != 'name' else '血月改',
        'des': '完整机制' if scenario != 'mechanism' else '不同机制',
        'class_name': '*',
        'frame': [],
        'show_monster': [],
        'sp_icon': [],
        'sp_tips': [],
        'sp_des': [],
    }
    if scenario == 'restricted':
        cfg['show_monster'] = ['1_3432_0_1']
    if scenario == 'branch':
        cfg['sp_icon'] = ['1_2']
    if scenario == 'unknown_config':
        del cfg['show_monster']
    db.execute(
        'INSERT INTO special_effect_status_config VALUES (?,?)', (186, json.dumps(cfg))
    )
    if scenario == 'ambiguous':
        db.execute(
            'INSERT INTO special_effect_status_config VALUES (?,?)',
            (187, json.dumps(cfg)),
        )
    facts = SpecialEffectFactAccumulator()
    fact = facts.add(
        pet_id=1,
        glossary_id=2,
        name='血月',
        description='完整机制',
        source=EffectSource('glossary_link', 3, 'profile_glossary_enumeration'),
    )
    if scenario == 'official':
        fact.icons.append(EffectIcon('abnormal', '7'))
    if scenario == 'owned':
        fact.sources.add(EffectSource('pet_glossary', 2, 'direct_pet_glossary'))
    matches = related_glossary_exact_artwork(db, facts.facts)
    assert [(m.icon.kind, m.icon.key, m.icon.status_id) for m in matches] == (
        [('sign_buff', '186', None)] if scenario == 'exact' else []
    )
    assert fact.status_id is None


@pytest.mark.parametrize(
    'scenario',
    [
        'shared',
        'different_id',
        'substring',
        'unmarked',
        'ambiguous',
        'branch',
        'missing',
        'own_icon',
    ],
)
def test_skill_artwork_is_shared_by_resolved_glossary_id_only(scenario):
    db = _connection()
    db.executescript("""
        INSERT INTO pet VALUES (1,'owner'),(2,'reader');
        INSERT INTO glossary_entry VALUES (5,'圣剑','term'),(6,'圣剑重铸','other');
        INSERT INTO effect_description SELECT * FROM glossary_entry;
        INSERT INTO petglossaryentrylink VALUES (1,5);
        INSERT INTO special_effect_status VALUES (9,'圣剑','state',0);
        CREATE TABLE render_asset_manifest(asset_kind,asset_key,available);
        INSERT INTO render_asset_manifest VALUES ('sign_buff','9',1);
        INSERT INTO skillinpetorm VALUES (2,123);
    """)
    label = {'different_id': '圣剑(7)', 'substring': '圣剑重铸'}.get(scenario, '圣剑')
    if scenario in ('different_id', 'ambiguous'):
        db.execute("insert into glossary_entry values (7,'圣剑','another term')")
        db.execute("insert into effect_description values (7,'圣剑','another term')")
    text = label if scenario == 'unmarked' else f'消除[color=#f35555]{label}[/color]'
    db.execute("insert into skill values (123,'example',?,null)", (text,))
    if scenario == 'missing':
        db.execute('update render_asset_manifest set available=0')
    cfg = {'dec': '圣剑', 'sp_icon': ['2_7'] if scenario == 'branch' else []}
    replace_client_effect_tables(
        db,
        ClientEffectData(
            (
                PetEffectPanel(
                    8, 1, 0, '<indent=0><sprite=5><indent=15>圣剑：', False, 'v'
                ),
            ),
            ((5, 21),) if scenario == 'own_icon' else (),
            [],
            [],
            'v',
            ((9, json.dumps(cfg)),),
        ),
    )
    for now in (1, 2):
        replace_pet_special_effect_facts(db, now=now)
        assert list(
            db.execute(
                'select icon_kind,icon_asset_key,status_id from pet_special_effect_icon where pet_id=2'
            )
        ) == (
            [('sign_buff', '9', None)]
            if scenario == 'shared'
            else [('abnormal', '21', None), ('sign_buff', '9', None)]
            if scenario == 'own_icon'
            else []
        )
        assert not db.execute(
            'select 1 from pet_special_effect where pet_id=2 and status_id is not null'
        ).fetchone()
        assert not db.execute(
            'select 1 from pet_special_effect_icon_candidate where pet_id=2'
        ).fetchone()


def test_soulmark_editions_keep_their_own_official_glossary_artwork():
    db = _connection()
    db.executescript("""
        INSERT INTO pet VALUES (3,'reader');
        INSERT INTO glossary_entry VALUES (14,'印','首次抵挡伤害'),(26,'印','两次抵挡伤害');
        INSERT INTO effect_description SELECT * FROM glossary_entry;
        CREATE TABLE special_effect_glossary_icon(glossary_id,icon_id);
        INSERT INTO special_effect_glossary_icon VALUES (14,93),(26,94);
        INSERT INTO soulmark VALUES (61,'','获得[color=#f35555]印(14)[/color]','',0,0,62),
                                    (62,'','获得[color=#f35555]印(26)[/color]','',1,0,NULL);
        INSERT INTO petsoulmarklink VALUES (3,61),(3,62);
    """)
    replace_pet_special_effect_facts(db, now=1)
    rows = db.execute("""
        SELECT s.source_id,f.glossary_id,i.icon_kind,i.icon_asset_key,f.status_id
        FROM pet_special_effect f JOIN pet_special_effect_source s USING(pet_id,effect_key)
        JOIN pet_special_effect_icon i USING(pet_id,effect_key)
        WHERE s.source_kind='soulmark' ORDER BY s.source_id
    """).fetchall()
    assert rows == [(61, 14, 'abnormal', '93', None), (62, 26, 'abnormal', '94', None)]


def test_two_dispel_skills_reference_both_frozen_glossaries_without_owning_them():
    db = _connection()
    db.executescript("""
        INSERT INTO pet VALUES (2987,'source A'),(3711,'source B'),(3886,'冰魄'),(4187,'迪斯伯德');
        INSERT INTO glossary_entry VALUES (415,'神耀能量','term A'),(87,'自然祝福','term B');
        INSERT INTO effect_description SELECT * FROM glossary_entry;
        INSERT INTO petglossaryentrylink VALUES (2987,415),(3711,87);
        INSERT INTO special_effect_status VALUES (4,'神耀能量','A',0),(7,'自然祝福','B',0);
        CREATE TABLE render_asset_manifest(asset_kind,asset_key,available);
        INSERT INTO render_asset_manifest VALUES ('sign_buff','4',1),('sign_buff','7',1);
        INSERT INTO skillinpetorm VALUES (3886,33403),(4187,34905);
    """)
    raw = '消除对手[color=#f35555]神耀能量[/color]、[color=#f35555]自然祝福[/color]'
    db.executemany(
        'insert into skill values (?,?,?,null)',
        [(33403, '王·凛冬封印', raw), (34905, '万象归墟', raw)],
    )
    panels = tuple(
        PetEffectPanel(p, p, 0, f'<indent=0><sprite=5><indent=15>{name}：', False, 'v')
        for p, name in ((2987, '神耀能量'), (3711, '自然祝福'))
    )
    configs = tuple(
        (
            sid,
            json.dumps(
                {
                    'dec': name,
                    'class_name': f'SignBuffView_{sid}',
                    'sp_icon': [],
                    'sp_des': ['1_first', '2_second'],
                }
            ),
        )
        for sid, name in ((4, '神耀能量'), (7, '自然祝福'))
    )
    replace_client_effect_tables(db, ClientEffectData(panels, (), [], [], 'v', configs))
    replace_pet_special_effect_facts(db, now=1)
    for pet in (3886, 4187):
        assert list(
            db.execute(
                'select f.glossary_id,f.status_id,i.icon_asset_key from pet_special_effect f join pet_special_effect_icon i using(pet_id,effect_key) where pet_id=? order by f.glossary_id',
                (pet,),
            )
        ) == [(87, None, '7'), (415, None, '4')]


@pytest.mark.parametrize(
    ('scenario', 'expected'),
    [
        ('agree', True),
        ('frame_only', True),
        ('missing_asset', False),
        ('icon_restriction', True),
        ('explicit_base', True),
        ('implicit_base', False),
        ('base_variant', False),
        ('duplicate_base', False),
        ('unmarked_base', False),
        ('unknown_rule', False),
        ('branch', False),
        ('other_state', False),
        ('only_shared', False),
        ('unknown_mapping', False),
    ],
)
def test_glossary_consensus_requires_independent_agreeing_static_art(
    scenario, expected
):
    db = _connection()
    db.executescript("""
        CREATE TABLE render_asset_manifest(asset_kind,asset_key,available);
        CREATE TABLE special_effect_status_config(status_id,config_json);
        INSERT INTO glossary_entry VALUES (31,'字','正式词条');
        INSERT INTO render_asset_manifest VALUES ('sign_buff','14',1);
    """)
    cfg = {
        'sp_icon': ['1_2'] if scenario == 'branch' else [],
        'show_monster': {
            'frame_only': ['0_25_0_1'],
            'icon_restriction': ['0_25_1_1'],
            'unknown_rule': ['malformed'],
        }.get(scenario, []),
    }
    if scenario == 'unknown_mapping':
        del cfg['sp_icon']
    variant_rows = {
        'explicit_base': ['0_0', '17_5'],
        'implicit_base': ['17_0', '19_5'],
        'base_variant': ['0_4', '17_5'],
        'duplicate_base': ['0_0', '0_2', '17_5'],
        'unmarked_base': ['0_0', '17_5'],
    }
    if scenario in variant_rows:
        cfg.update(sp_icon=variant_rows[scenario], sp_tips=[])
    db.execute(
        'INSERT INTO special_effect_status_config VALUES (14,?)', (json.dumps(cfg),)
    )
    if scenario == 'missing_asset':
        db.execute('UPDATE render_asset_manifest SET available=0')
    facts = SpecialEffectFactAccumulator()
    reader = facts.add(
        pet_id=10,
        name='字',
        glossary_id=31,
        source=EffectSource('pet_glossary', 31, 'direct_pet_glossary'),
        description='正式词条',
    )
    if scenario in variant_rows and scenario != 'unmarked_base':
        reader.sources.add(EffectSource('soulmark', 6, 'soulmark_highlight_exact'))
    for p in (20, 25):
        sid = 17 if p == 25 and scenario == 'other_state' else 14
        anchor = facts.add(
            pet_id=p,
            name='字',
            glossary_id=31,
            status_id=sid,
            source=EffectSource('skill', p, 'skill_highlight_exact'),
            description='正式词条',
        )
        if scenario != 'only_shared':
            anchor.sources.add(
                EffectSource('pet_effect_panel', p, 'panel_heading_unique_status')
            )
        anchor.icons.append(EffectIcon('sign_buff', str(sid), sid))
    for order in (facts.facts, list(reversed(facts.facts))):
        matches = [m for m in reference_artwork_matches(db, order) if m.fact is reader]
        assert [m.icon for m in matches] == (
            [EffectIcon('sign_buff', '14')] if expected else []
        )
        if matches:
            source = matches[0].source
            assert source is not None
            assert source.detail is not None
            assert json.loads(source.detail)['pet_ids'] == [20, 25]
            if scenario == 'explicit_base':
                assert json.loads(source.detail)['base_mapping'] == '0_0'
    assert reader.status_id is None


@pytest.mark.parametrize(
    'scenario',
    [
        'match',
        'wrong_bit',
        'reordered',
        'partial',
        'duplicate',
        'no_direct',
        'wrong_count',
        'condition',
        'no_asset',
        'different_trigger',
        'extra_rule',
        'other_mechanism',
        'same_name',
    ],
)
def test_record_table_must_explain_the_entire_numbered_glossary(scenario):
    db = _connection()
    labels = '甲、乙、丙' if scenario != 'duplicate' else '甲、甲、丙'
    count = '二' if scenario == 'wrong_count' else '三'
    text = f'战斗开始时，获得{labels}{count}项记录'
    if scenario == 'different_trigger':
        text = text.replace('战斗开始时', '回合结束时')
    db.execute("INSERT INTO glossary_entry VALUES (5,'册',?)", (text,))
    db.executescript("""
        INSERT INTO pet VALUES (2,'reader');
        INSERT INTO effect_description SELECT * FROM glossary_entry;
        INSERT INTO skill VALUES (123,'example','获得[color=#f35555]册[/color]',null);
        INSERT INTO skillinpetorm VALUES (2,123);
        CREATE TABLE render_asset_manifest(asset_kind,asset_key,available);
        INSERT INTO render_asset_manifest VALUES ('sign_buff','9',1);
    """)
    if scenario != 'no_direct':
        db.execute('insert into petglossaryentrylink values (2,5)')
    if scenario == 'no_asset':
        db.execute('update render_asset_manifest set available=0')
    rows = ['1_甲', '3_甲、乙', '7_甲、乙、丙']
    if scenario == 'wrong_bit':
        rows[1] = '2_甲、乙'
    if scenario == 'reordered':
        rows[1] = '3_乙、甲'
    if scenario == 'partial':
        rows.pop()
    if scenario == 'duplicate':
        rows = ['1_甲', '3_甲、甲', '7_甲、甲、丙']
    if scenario == 'extra_rule':
        rows.append('8_其他')
    cfg = {
        'dec': '册',
        'tips': '册',
        'des': '无法获得' if scenario == 'other_mechanism' else '',
        'class_name': '*',
        'sp_des': rows,
        'sp_tips': [],
        'sp_icon': [],
        'show_monster': [],
        'frame': ['restricted'] if scenario == 'condition' else [],
    }
    configs = [(9, json.dumps(cfg))]
    if scenario == 'same_name':
        configs.append((10, json.dumps(cfg)))
    replace_client_effect_tables(
        db, ClientEffectData((), (), [], [], 'v', tuple(configs))
    )
    replace_pet_special_effect_facts(db, now=1)
    assert db.execute(
        'select status_id from pet_special_effect where pet_id=2'
    ).fetchall() == [(None,)]
    assert db.execute(
        'select icon_asset_key,status_id from pet_special_effect_icon where pet_id=2'
    ).fetchall() == ([('9', None)] if scenario == 'match' else [])


@pytest.mark.parametrize(
    'scenario',
    [
        'match',
        'wrong_body',
        'other_target',
        'longer_label',
        'wrong_arg',
        'unlinked',
        'branch',
    ],
)
def test_attachment_definition_requires_complete_structured_grant(scenario):
    db = _connection()
    db.executescript("""
        INSERT INTO pet VALUES (2,'reader');
        INSERT INTO glossary_entry VALUES (5,'示例效果','命中时消耗1道；最高2道');
        INSERT INTO effect_description SELECT * FROM glossary_entry;
        INSERT INTO petglossaryentrylink VALUES (2,5);
        INSERT INTO skill VALUES (123,'example','[color=#f35555]示例效果[/color]',null);
        INSERT INTO skillinpetorm VALUES (2,123);
        ALTER TABLE skill_effect_in_use ADD COLUMN args TEXT;
        INSERT INTO skilleffectlink VALUES (123,33);
        CREATE TABLE render_asset_manifest(asset_kind,asset_key,available);
        INSERT INTO render_asset_manifest VALUES ('sign_buff','9',1);
    """)
    label = '示例效果改' if scenario == 'longer_label' else '示例效果'
    target = '对方' if scenario == 'other_target' else '自身'
    clause = f'[sprite name=iconHit]获得2道[color=#f35555]{label}[/color]并附着至{target}的攻击技能'
    args = '[3]' if scenario == 'wrong_arg' else '[2]'
    db.execute('INSERT INTO skill_effect_in_use VALUES (33,NULL,?,?)', (clause, args))
    if scenario == 'unlinked':
        db.execute('UPDATE skilleffectlink SET skill_id=456')
    cfg = {
        'dec': '示例效果',
        'des': f'命中时消耗{2 if scenario == "wrong_body" else 1}道；当前附着于所有攻击技能',
        'class_name': '*',
        'is_show_num': 1,
        'num_des': '剩余道数',
        'sp_des': [],
        'sp_tips': [],
        'sp_icon': ['1_2'] if scenario == 'branch' else [],
        'show_monster': [],
        'frame': [],
    }
    replace_client_effect_tables(
        db, ClientEffectData((), (), [], [], 'v', ((9, json.dumps(cfg)),))
    )
    replace_pet_special_effect_facts(db, now=1)
    assert db.execute(
        'SELECT icon_asset_key,status_id FROM pet_special_effect_icon WHERE pet_id=2'
    ).fetchall() == ([('9', None)] if scenario == 'match' else [])
    assert db.execute(
        'SELECT status_id FROM pet_special_effect WHERE pet_id=2'
    ).fetchall() == [(None,)]


@pytest.mark.parametrize(
    'scenario',
    [
        'match',
        'wrong_prefix',
        'different_damage',
        'other_side',
        'other_skill',
        'shared_skill',
        'wrong_marker',
        'ordinary_text',
        'branch',
    ],
)
def test_summon_alias_must_be_the_exact_marked_effect_of_the_scoped_move(scenario):
    db = _connection()
    intro = '幻系额外精灵；场上每有一只'
    body = '，己方行动后附加100点伤害'
    db.executescript("""
        INSERT INTO pet VALUES (2,'reader'),(3,'other');
        INSERT INTO petglossaryentrylink VALUES (2,5);
        CREATE TABLE render_asset_manifest(asset_kind,asset_key,available);
        INSERT INTO render_asset_manifest VALUES ('sign_buff','9',1);
    """)
    title = '他名' if scenario == 'wrong_prefix' else '玄光'
    db.execute(
        "INSERT INTO glossary_entry VALUES (5,'浮影',?)",
        (intro + title + '·浮影' + body,),
    )
    db.execute('INSERT INTO effect_description SELECT * FROM glossary_entry')
    db.execute(
        "INSERT INTO skill VALUES (123,'玄光·浮影','获得[color=#f35555]浮影[/color]',NULL)"
    )
    db.execute('INSERT INTO skillinpetorm VALUES (2,123)')
    if scenario == 'shared_skill':
        db.execute('INSERT INTO skillinpetorm VALUES (3,123)')
    alias = '浮影魔' if scenario == 'wrong_marker' else '浮影'
    target = '对方' if scenario == 'other_side' else '己方'
    marked = alias if scenario == 'ordinary_text' else f'[color=#f35555]{alias}[/color]'
    raw = f'[sprite name=iconHit]若条件满足，则在{target}场上召唤1只{marked}'
    db.execute('INSERT INTO skill_effect_in_use VALUES (33,NULL,?)', (raw,))
    db.execute(
        'INSERT INTO skilleffectlink VALUES (?,33)',
        (555 if scenario == 'other_skill' else 123,),
    )
    desc = (
        intro
        + '浮影'
        + (body.replace('100', '101') if scenario == 'different_damage' else body)
    )
    cfg = {
        'dec': '浮影',
        'des': desc,
        'class_name': '*',
        'sp_des': [],
        'sp_tips': [],
        'sp_icon': ['1_2'] if scenario == 'branch' else [],
        'show_monster': [],
        'frame': [],
    }
    replace_client_effect_tables(
        db, ClientEffectData((), (), [], [], 'v', ((9, json.dumps(cfg)),))
    )
    replace_pet_special_effect_facts(db, now=1)
    assert db.execute(
        'SELECT icon_asset_key,status_id FROM pet_special_effect_icon WHERE pet_id=2'
    ).fetchall() == ([('9', None)] if scenario == 'match' else [])
    assert db.execute(
        'SELECT status_id FROM pet_special_effect WHERE pet_id=2'
    ).fetchall() == [(None,)]


@pytest.mark.parametrize(
    'scenario',
    [
        'match',
        'duration_change',
        'wrong_target',
        'wrong_value',
        'wrong_pet',
        'weak_source',
        'missing_caption',
        'both_editions',
        'wrong_timing',
    ],
)
def test_partner_caption_corroborates_pp_effect_without_equating_timings(scenario):
    db = _connection()
    db.executescript("""
        INSERT INTO pet VALUES (2,'甲'), (4,'乙');
        INSERT INTO petglossaryentrylink VALUES (2,5);
        INSERT INTO soulmark VALUES (7,'','[color=#f35555]残影[/color]','',0,0,NULL);
        INSERT INTO petsoulmarklink VALUES (2,7);
        CREATE TABLE render_asset_manifest(asset_kind,asset_key,available);
        INSERT INTO render_asset_manifest VALUES ('sign_buff','9',1);
        ALTER TABLE pet_partner_upgrade ADD COLUMN source TEXT;
    """)
    first = '残影吸取对手最大体力的1/6恢复至己方在场精灵且消耗1具'
    second = '对方在场精灵下场时，每受到过1点上述伤害，下只精灵出战时甲吸取其1体力'
    end = '上限6具'
    term = f'对方在场精灵的PP值被清除后，{first}；{second}；{end}'
    db.execute("INSERT INTO glossary_entry VALUES (5,'残影',?)", (term,))
    db.execute('INSERT INTO effect_description SELECT * FROM glossary_entry')
    caption = (
        f'残影：对手的PP值被清除时，{first}，{second.replace("受到过", "受到")}；{end}'
    )
    edits = {
        'duration_change': ('上限6', '上限5'),
        'wrong_target': ('对手的PP值', '己方的PP值'),
        'wrong_value': ('1/6', '1/5'),
        'missing_caption': ('残影：', '引用残影：'),
        'wrong_timing': ('被清除时', '被清除前'),
    }
    if scenario in edits:
        caption = caption.replace(*edits[scenario])
    db.execute(
        'INSERT INTO pet_partner_upgrade VALUES (?,?,?,?)',
        (
            4 if scenario == 'wrong_pet' else 2,
            caption if scenario == 'both_editions' else '',
            caption,
            'community'
            if scenario == 'weak_source'
            else 'ConfigPackage/partnerEffectUpgrade.bytes#normalized-v1',
        ),
    )
    state = {
        'dec': '残影',
        'des': term.replace('被清除后', '被清除时'),
        'num_des': '当前具数',
        'is_show_num': 1,
        'class_name': '*',
        'sp_des': [],
        'sp_tips': [],
        'sp_icon': [],
        'show_monster': [],
        'frame': [],
    }
    replace_client_effect_tables(
        db, ClientEffectData((), (), [], [], 'v', ((9, json.dumps(state)),))
    )
    replace_pet_special_effect_facts(db, now=1)
    assert db.execute(
        'SELECT icon_asset_key,status_id FROM pet_special_effect_icon WHERE pet_id=2'
    ).fetchall() == ([('9', None)] if scenario == 'match' else [])
    assert db.execute(
        'SELECT description,status_id FROM pet_special_effect WHERE pet_id=2'
    ).fetchall() == [(term, None)]


@pytest.mark.parametrize(
    'scenario',
    [
        'match',
        'wrong_pet',
        'wrong_panel_step',
        'soul_incomplete',
        'wrong_limit',
        'wrong_phase',
        'different_effect',
        'duplicate',
    ],
)
def test_followup_requires_full_soulmark_and_scoped_panel_to_agree(scenario):
    db = _connection()
    db.execute('CREATE TABLE pet_effect_panel(pet_id,effecticonid,description)')
    state = '甲每次行动结束后，若本回合所选技能的复唱效果生效且条件满足，甲会抹除一篇印记，抹除成功后进行一次额外行动触发复唱效果，最多累计12篇'
    term = (
        state.replace('，抹除成功后进行一次额外行动触发', '以进行一次额外行动执行')
        + '，下场保留'
    )
    soul = (
        '复唱：甲技能中的复唱效果不因原本的行动而触发，每次行动结束后，'
        '若本回合所选技能的复唱效果生效且条件满足，则甲会抹除一篇印记，'
        '抹除成功后进行一次额外行动以触发对应的复唱'
    )
    panel = '\n'.join(
        [
            '<indent=0><sprite=0><indent=16>复唱：',
            '<indent=16><sprite=3><indent=32>甲的技能中的复唱效果不会仅因原本的行动而触发',
            '<indent=16><sprite=3><indent=32>每次行动结束后，如果本回合所选技能的<b>效果生效</b>且复唱的条件满足，甲会抹除一篇印记',
            '<indent=32><sprite=4><indent=48>抹除成功后，甲会进行一次额外行动，触发复唱效果',
        ]
    )
    if scenario == 'wrong_panel_step':
        panel = panel.replace('抹除成功后', '抹除之前')
    if scenario == 'soul_incomplete':
        soul = soul.replace('抹除成功后', '')
    if scenario == 'different_effect':
        soul = soul.replace('印记', '印记增益')
    if scenario == 'wrong_limit':
        term = term.replace('12篇', '13篇')
    if scenario == 'wrong_phase':
        term = term.replace('行动结束后', '行动开始后')
    db.execute("INSERT INTO soulmark VALUES (4,?,'','',0,0,NULL)", (soul,))
    db.execute(
        'INSERT INTO petsoulmarklink VALUES (?,4)',
        (9 if scenario == 'wrong_pet' else 2,),
    )
    db.execute('INSERT INTO pet_effect_panel VALUES (2,4,?)', (panel,))
    if scenario == 'duplicate':
        db.execute('INSERT INTO pet_effect_panel VALUES (2,4,?)', (panel,))
    a = SpecialEffectFactAccumulator()
    fact = a.add(
        pet_id=2,
        glossary_id=5,
        name='印记',
        description=term,
        source=EffectSource('pet_glossary', 5, 'direct_pet_glossary'),
    )
    fact.sources.add(EffectSource('soulmark', 4, 'soulmark_highlight_exact'))
    assert _confirmed_followup_matches(db, fact, state, '当前篇数') is (
        scenario == 'match'
    )


@pytest.mark.parametrize(
    'case',
    [
        'match',
        'wrong_verb',
        'wrong_timing',
        'wrong_subject',
        'unmarked_exit',
        'other_soul',
        'without_direct',
        'unconfirmed_second_version',
    ],
)
def test_repeated_record_predicate_requires_official_entry_and_exit(case):
    db = _connection()
    state = (
        '若自身没有异常状态记录，则对手进入异常状态时自身记录该异常状态；'
        '若自身没有技能类型记录，则自身使用技能后记录该技能类型'
    )
    term = state.replace('后记录', '后')
    if case == 'wrong_verb':
        state = state.replace('后记录', '后删除')
    if case == 'wrong_timing':
        term = term.replace('技能后', '技能前')
    if case == 'wrong_subject':
        term = term.replace('则自身使用', '则对手使用')
    plain = '战斗开始时，自身进入观测示例状态；自身受到致死伤害时，退出观测示例以消除对手的能力提升状态、回合类效果并重生'
    rich = plain.replace('观测示例', '[color=#f35555]观测示例[/color]')
    if case == 'unmarked_exit':
        rich = rich.replace('退出[color=#f35555]观测示例[/color]', '退出观测示例')
    db.execute("INSERT INTO soulmark VALUES(7,?,?,'',0,0,NULL)", (plain, rich))
    db.execute(
        'INSERT INTO petsoulmarklink VALUES (?,7)', (3 if case == 'other_soul' else 2,)
    )
    a = SpecialEffectFactAccumulator()
    fact = a.add(
        pet_id=2,
        glossary_id=5,
        name='观测示例',
        description=term,
        source=EffectSource('soulmark', 7, 'soulmark_highlight_exact'),
    )
    if case != 'without_direct':
        fact.sources.add(EffectSource('pet_glossary', 5, 'direct_pet_glossary'))
    if case == 'unconfirmed_second_version':
        fact.sources.add(EffectSource('soulmark', 9, 'soulmark_highlight_exact'))
    assert _record_predicate_matches(db, fact, state) is (case == 'match')


@pytest.mark.parametrize(
    'case',
    [
        'match',
        'other_pet',
        'count_combo',
        'wrong_action',
        'wrong_bonus',
        'different_target',
        'unmarked',
    ],
)
def test_component_count_requires_scoped_action_and_separate_summon(case):
    db = _connection()
    db.executescript("""
        INSERT INTO pet VALUES(2,'甲·乙'),(3,'丙');
        INSERT INTO skilleffectlink VALUES(123,1),(234,2);
        INSERT INTO skillinpetorm VALUES(2,123);
    """)
    db.execute(
        'INSERT INTO skillinpetorm VALUES (?,234)', (3 if case == 'other_pet' else 2,)
    )
    state = (
        '阵亡的幻系额外精灵；甲每剥离1项对手的系别，本场战斗合阵附加的伤害提升50点；'
        '甲每回合首次造成致死伤害时，所有能力值提升50点；甲行动阶段结束时，'
        '若对手所处的异常状态达到6种，则消耗1具并秒杀对手；下场保留'
    )
    term = state.replace('每剥离1项对手的系别，', '剥离对手的系别时，每剥离1种单系别')
    if case == 'wrong_bonus':
        term = term.replace('提升50点', '提升51点', 1)
    if case == 'different_target':
        term = term.replace('秒杀对手', '秒杀己方')
    mark = '幻像' if case == 'unmarked' else '[color=#f35555]幻像[/color]'
    summon = f'[sprite name=iconInherent]战斗开始时，为自身召唤1具幻像，自身登场时，令双方1只阵亡精灵消逝以召唤1具{mark}'
    action = '异阵' if case == 'wrong_action' else '合阵'
    raw = (
        f'若对手不为普通系则剥离对手的系别，每剥离出1种单系别附加1种控制类异常状态，'
        f'每有1种异常状态未触发自身下2次行动结束后进行额外行动以触发{action}：附加250点所剥夺系别的伤害'
    )
    if case == 'count_combo':
        raw = raw.replace('单系别', '复合系别')
    db.execute('INSERT INTO skill_effect_in_use VALUES(1,NULL,?)', (summon,))
    db.execute('INSERT INTO skill_effect_in_use VALUES(2,?,NULL)', (raw,))
    a = SpecialEffectFactAccumulator()
    fact = a.add(
        pet_id=2,
        glossary_id=5,
        name='幻像',
        description=term,
        source=EffectSource('skill', 123, 'skill_highlight_exact'),
    )
    fact.sources.add(EffectSource('pet_glossary', 5, 'direct_pet_glossary'))
    assert _component_count_matches(db, fact, state) is (case == 'match')


@pytest.mark.parametrize(
    ('term', 'state', 'scenario', 'expected'),
    [
        ('恢复20%体力', '恢复20%体力', 'skill', ['9']),
        ('恢复20%体力', '恢复20%体力', 'soulmark', ['9']),
        ('恢复20%体力', '恢复20%体力', 'duplicate_state', []),
        ('对方伤害减少', '对方伤害不减少', 'skill', []),
        ('攻击前恢复体力', '攻击后恢复体力', 'skill', []),
        ('最多5回合', '最多5回合', 'skill', []),
        ('对方减少20%伤害', '对方减少20%伤害；最多5回合', 'skill', ['9']),
        ('恢复20%体力；下场保留', '恢复20%体力', 'soulmark', ['9']),
        ('A；最多5回合', 'A;下场保留；最多 5 回合。', 'skill', ['9']),
        ('A；最多3回合', 'A；最多5回合', 'skill', []),
        ('A；下场保留', 'A；下场消失', 'skill', []),
        ('A；最多3回合', 'A；下场保留', 'skill', []),
        ('恢复20%体力；下场保留', '恢复25%体力', 'skill', []),
        ('对方减少伤害；下场保留', '己方减少伤害', 'skill', []),
        ('A（最多5回合）', 'A', 'skill', []),
        ('A，下场保留', 'A', 'skill', []),
        ('下场保留；A', 'A', 'skill', []),
        ('最多5回合；下场保留', '最多5回合', 'skill', []),
        ('A；最多3回合；最多5回合', 'A', 'skill', []),
        ('A；下场保留', 'A', 'longer_label', []),
        ('A；下场保留', 'A', 'plain_text', []),
        ('A；下场保留', 'A', 'duplicate_state', []),
        ('A；下场保留', 'A', 'duplicate_glossary', []),
        ('A；下场保留', 'A', 'branch', []),
        ('A；下场保留', 'A', 'restricted', ['9']),
        ('4回合内，双方无法恢复体力', '双方无法恢复体力', 'turn_counter', ['9']),
        ('4回合内，双方无法恢复体力', '双方无法恢复体力', 'skill', []),
        ('4回合内，双方无法恢复体力', '3回合内，双方无法恢复体力', 'turn_counter', []),
        ('4回合内，双方无法恢复体力', '对手无法恢复体力', 'turn_counter', []),
        (
            '消除成功则1回合内免疫；保留印记',
            '消除成功则当回合免疫；保留印记',
            'skill',
            ['9'],
        ),
        (
            '消除成功则2回合内免疫；保留印记',
            '消除成功则当回合免疫；保留印记',
            'skill',
            [],
        ),
        (
            '消除成功则1回合内免疫；保留印记',
            '消除成功则当回合免疫；不保留印记',
            'skill',
            [],
        ),
        ('A；下场保留', 'A', 'missing_asset', []),
        ('A；下场保留', 'A', 'official_icon', ['67']),
    ],
)
def test_footnotes_supply_only_artwork(term, state, scenario, expected):
    db = _connection()
    db.executescript("""
        INSERT INTO pet VALUES (2,'reader');
        CREATE TABLE render_asset_manifest(asset_kind,asset_key,available);
        INSERT INTO render_asset_manifest VALUES ('sign_buff','9',1);
    """)
    db.execute("INSERT INTO glossary_entry VALUES (5,'圣剑',?)", (term,))
    db.execute('INSERT INTO effect_description SELECT * FROM glossary_entry')
    raw = '消除对方[color=#f35555]圣剑[/color]'
    if scenario == 'longer_label':
        raw = raw.replace('圣剑', '圣剑重铸')
    elif scenario == 'plain_text':
        raw = '消除对方圣剑'
    elif scenario == 'duplicate_glossary':
        db.execute("INSERT INTO glossary_entry VALUES (7,'圣剑','other')")
        db.execute("INSERT INTO effect_description VALUES (7,'圣剑','other')")
        raw = raw.replace('圣剑', '圣剑(5)')
    if scenario == 'soulmark':
        db.execute("INSERT INTO soulmark VALUES (3,'',?,'',0,0,NULL)", (raw,))
        db.execute('INSERT INTO petsoulmarklink VALUES (2,3)')
    else:
        db.execute("INSERT INTO skill VALUES (123,'example',?,null)", (raw,))
        db.execute('INSERT INTO skillinpetorm VALUES (2,123)')
    cfg = {
        'dec': '圣剑',
        'des': state,
        'class_name': '*',
        'sp_tips': [],
        'sp_des': [],
        'sp_icon': [],
        'show_monster': [],
        'frame': [],
    }
    if scenario == 'restricted':
        cfg['show_monster'] = ['0_45_1_1']
    if scenario == 'turn_counter':
        cfg.update(is_show_num=1, num_des='剩余回合')
    if scenario == 'branch':
        cfg['sp_icon'] = ['2_7']
    configs = [(9, json.dumps(cfg))]
    if scenario == 'duplicate_state':
        configs.append((10, json.dumps(cfg)))  # Missing art must not resolve ambiguity.
    if scenario == 'missing_asset':
        db.execute('UPDATE render_asset_manifest SET available=0')
    replace_client_effect_tables(
        db,
        ClientEffectData(
            (),
            ((5, 67),) if scenario == 'official_icon' else (),
            [],
            [],
            'v',
            tuple(configs),
        ),
    )
    for now in (1, 2):
        replace_pet_special_effect_facts(db, now=now)
        assert db.execute(
            'SELECT icon_asset_key,status_id FROM pet_special_effect_icon WHERE pet_id=2'
        ).fetchall() == [(key, None) for key in expected]
        if expected:
            assert db.execute(
                'SELECT glossary_id,description,status_id FROM pet_special_effect WHERE pet_id=2'
            ).fetchall() == [(5, term, None)]
            assert db.execute(
                'SELECT source_kind,source_id FROM pet_special_effect_source WHERE pet_id=2'
            ).fetchall() == [
                ('soulmark', 3) if scenario == 'soulmark' else ('skill', 123)
            ]
