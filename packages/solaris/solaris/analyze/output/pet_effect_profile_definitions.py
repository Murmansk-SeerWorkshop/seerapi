"""Compare complete profile definitions without reconciling live battle rules."""

import re


def profile_wording_difference(
    name: str, term: str, tooltip: str, counter: object
) -> str | None:
    """Allow narrowly typed differences only on an already corroborated title.

    The caller checks the official reference, name ambiguity and availability.
    These comparisons identify artwork, never a combat rule or status binding.
    """
    if not name or not tooltip:
        return None
    if counter == '剩余回合':
        duration = re.fullmatch(r'[1-9][0-9]*回合内(令.+)', term)
        if (
            duration is not None
            and duration[1].endswith(f'，任意一项触发后则{name}消失')
            and duration[1].count('对手攻击结束后自身附加等同于当次攻击伤害的真实伤害')
            == 1
            and duration[1]
            .replace(
                '对手攻击结束后自身附加等同于当次攻击伤害的真实伤害',
                '对手攻击结束后受到等同于当次攻击伤害的真实伤害',
            )
            .removesuffix(f'，任意一项触发后则{name}消失')
            + f'，任意一项触发成功则{name}消失'
            == tooltip
        ):
            return 'profile_glossary_linked_two_part_status'
        if (
            term.startswith(f'{name}的数量达到')
            and re.search(r'；最高[1-9][0-9]*个$', term)
            and term.count('受到的天敌攻击伤害额外减少') == 1
            and term.replace('受到的天敌攻击伤害额外减少', '受到的天敌攻击伤害减少')
            == tooltip
        ):
            return 'profile_glossary_counted_resistance_wording'
    if counter == '当前点数':
        # Both descriptions name the resource and agree on the entire outcome.
        if term == (
            f'自身受到技能伤害后，若自身体力值低于{name}，'
            f'则移除{name}并消耗自身全部体力；下场保留'
        ) and tooltip == (
            f'自身受到攻击伤害时，若体力值低于{name}，则移除{name}并消耗自身全部体力'
        ):
            return 'profile_glossary_threshold_trigger_wording'
        if (
            term.endswith('；下场保留')
            and term.count(f'消耗所有{name}并') == 2
            and term.count('平均恢复信仰对象为自身的精灵的体力') == 1
            and '自身下次攻击时附加等量的固定伤害' in term
            and term.removesuffix('；下场保留')
            .replace(f'消耗所有{name}并', f'消耗{name}')
            .replace(
                '平均恢复信仰对象为自身的精灵的体力', '平均恢复至信仰对象为自身的精灵'
            )
            == tooltip
        ):
            return 'profile_glossary_resource_usage_wording'
    return None
