import pytest

from solaris.analyze.output.pet_effect_profile_definitions import (
    profile_wording_difference,
)


@pytest.mark.parametrize(
    ('name', 'term', 'tooltip', 'counter', 'rule'),
    [
        (
            '甲',
            '3回合内令对手属性技能无效且对手攻击结束后自身附加等同于当次攻击伤害的真实伤害，任意一项触发后则甲消失',
            '令对手属性技能无效且对手攻击结束后受到等同于当次攻击伤害的真实伤害，任意一项触发成功则甲消失',
            '剩余回合',
            'profile_glossary_linked_two_part_status',
        ),
        (
            '乙',
            '乙的数量达到90时，转为冰系；此后受到的天敌攻击伤害额外减少20%；最高90个',
            '乙的数量达到90时，转为冰系；此后受到的天敌攻击伤害减少20%；最高90个',
            '剩余回合',
            'profile_glossary_counted_resistance_wording',
        ),
        (
            '丙',
            '自身受到技能伤害后，若自身体力值低于丙，则移除丙并消耗自身全部体力；下场保留',
            '自身受到攻击伤害时，若体力值低于丙，则移除丙并消耗自身全部体力',
            '当前点数',
            'profile_glossary_threshold_trigger_wording',
        ),
        (
            '丁',
            '若自身为准备状态，则消耗所有丁并平均恢复信仰对象为自身的精灵的体力，若自身为爆发状态，则消耗所有丁并使自身下次攻击时附加等量的固定伤害；下场保留',
            '若自身为准备状态，则消耗丁平均恢复至信仰对象为自身的精灵，若自身为爆发状态，则消耗丁使自身下次攻击时附加等量的固定伤害',
            '当前点数',
            'profile_glossary_resource_usage_wording',
        ),
    ],
)
def test_complete_profile_definitions_do_not_treat_other_changes_as_display_wording(
    name, term, tooltip, counter, rule
):
    assert profile_wording_difference(name, term, tooltip, counter) == rule
    assert profile_wording_difference(name, term, tooltip, '其他计数器') is None
    assert profile_wording_difference(name + '字', term, tooltip, counter) is None
    assert (
        profile_wording_difference(
            name, term, tooltip.replace('自身', '对手') + '额外伤害', counter
        )
        is None
    )
    assert profile_wording_difference(name, term, '不' + tooltip, counter) is None
