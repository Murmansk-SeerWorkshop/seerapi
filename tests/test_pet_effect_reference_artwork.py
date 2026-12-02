
import pytest
from test_pet_special_effect_facts import _connection

from solaris.analyze.output.pet_effect_glossary_artwork import (
    _component_count_matches,
    _confirmed_followup_matches,
    _record_predicate_matches,
)
from solaris.analyze.output.pet_special_effect_facts import (
    replace_pet_special_effect_facts,
)
from solaris.analyze.output.pet_special_effect_types import (
    EffectSource,
    SpecialEffectFactAccumulator,
)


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
