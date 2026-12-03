"""Corroborate a narrowly defined owner/holder reaction for artwork only."""

from __future__ import annotations

from collections import defaultdict
from html import unescape
import json
import re
import sqlite3

from .pet_special_effect_types import (
    ArtworkMatch,
    EffectIcon,
    EffectResolutionIssue,
    EffectSource,
    SpecialEffectFact,
)

_TAG = re.compile(r'<[^>]*>')
_ALLOWED_TAG = re.compile(
    r'<(?:indent=\d+|sprite=\d+|/?b|color=#[0-9A-Fa-f]{6}|/color)>'
)
_TERM = re.compile(r'处于(.+)的精灵在(.+)的专属特性结算中视为(.+系)，下场保留')


def _panel_matches(panel: str, term: str, element: str, damage: str) -> bool:
    stripped = _TAG.sub('', panel)
    if (
        '<' in stripped
        or '>' in stripped
        or any(not _ALLOWED_TAG.fullmatch(tag.group()) for tag in _TAG.finditer(panel))
    ):
        return False
    lines = [
        unescape(_TAG.sub('', line)).strip()
        for line in panel.splitlines()
        if line.strip()
    ]
    expected = [
        '常驻效果：',
        f'对手使用攻击技能时若对手的系别中带有{element}则本次攻击伤害不计算克制倍数与本系加成',
        f'对手使用属性技能时若对手的系别中带有{element}则当回合自身免疫异常状态',
        f'对手拥有{term}时在上述效果中视为{element}',
        '触发效果：',
        '自身每次使用、受到攻击技能后：',
        f'若对手没有{term}则附加给对手{term}并吸取对手{damage}点体力',
        f'若对手拥有{term}则解放{term}并将对手所处的所有异常状态转化为诅咒',
        '对手不处于异常状态时100%令对手害怕',
    ]
    raw = [line.strip() for line in panel.splitlines() if line.strip()]
    prefixes = [
        '<indent=0><sprite=0><indent=16>',
        *['<indent=16><sprite=3><indent=32>'] * 3,
        '<indent=0><sprite=0><indent=16>',
        '<indent=16><sprite=3><indent=32>',
        *['<indent=32><sprite=4><indent=48>'] * 2,
        '<indent=32><sprite=4><sprite=4><indent=64>',
    ]
    return (
        lines == expected
        and len(raw) == len(prefixes)
        and all(
            line.startswith(prefix) for line, prefix in zip(raw, prefixes, strict=True)
        )
    )


def reactive_panel_artwork_matches(
    connection: sqlite3.Connection,
    facts: list[SpecialEffectFact],
    issues: list[EffectResolutionIssue],
) -> list[ArtworkMatch]:
    columns = {
        'pet': {'id', 'name'},
        'pet_effect_panel': {
            'id',
            'pet_id',
            'effecticonid',
            'description',
            'config_version',
        },
        'soulmark': {'id', 'desc'},
        'petsoulmarklink': {'pet_id', 'soulmark_id'},
        'glossary_entry': {'id', 'name', 'desc'},
        'special_effect_status_config': {'status_id', 'config_json', 'config_version'},
        'render_asset_manifest': {
            'asset_kind',
            'asset_key',
            'release_revision',
            'available',
        },
    }
    for table, required in columns.items():
        if not required <= {
            row[1] for row in connection.execute(f'PRAGMA table_info({table})')
        }:
            return []
    glossary: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for gid, name, desc in connection.execute(
        'SELECT id,name,"desc" FROM glossary_entry'
    ):
        glossary[name].append((gid, desc))
    pets = dict(connection.execute('SELECT id,name FROM pet'))
    statuses: dict[str, list[tuple[int, dict, str]]] = defaultdict(list)
    for sid, raw, version in connection.execute(
        'SELECT status_id,config_json,config_version FROM special_effect_status_config'
    ):
        cfg = json.loads(raw)
        if isinstance(cfg.get('dec'), str):
            statuses[cfg['dec']].append((sid, cfg, version))
    assets = {
        (k, v)
        for k, v in connection.execute(
            "SELECT asset_key,release_revision FROM render_asset_manifest WHERE asset_kind='sign_buff' AND available=1"
        )
    }
    facts_by_pet: dict[int, dict[str, list[SpecialEffectFact]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for fact in facts:
        facts_by_pet[fact.pet_id][fact.name].append(fact)
    blocked = {i.pet_id for i in issues if i.reason.startswith('panel_conflicting_')}
    offers = []
    panels = connection.execute(
        'SELECT p.id,p.pet_id,p.effecticonid,p.description,p.config_version,s."desc" FROM pet_effect_panel p JOIN soulmark s ON s.id=p.effecticonid WHERE EXISTS (SELECT 1 FROM petsoulmarklink l WHERE l.pet_id=p.pet_id AND l.soulmark_id=s.id) ORDER BY p.id'
    )
    for pid, pet, soul_id, panel, version, soul in panels:
        if not version or pet in blocked:
            continue
        for name, group in facts_by_pet.get(pet, {}).items():
            entries = glossary.get(name, [])
            candidates = statuses.get(name, [])
            if len(group) != 1 or len(entries) != 1 or len(candidates) != 1:
                continue
            fact = group[0]
            gid, desc = entries[0]
            sid, cfg, cfg_version = candidates[0]
            term = _TERM.fullmatch(desc or '')
            if (
                term is None
                or term[1] != name
                or fact.description != desc
                or fact.glossary_id != gid
                or fact.status_id is not None
                or not fact.display_in_pet_info
                or not any(s.rule == 'direct_pet_glossary' for s in fact.sources)
                or fact.icon_candidates
                or any(i.kind == 'sign_buff' for i in fact.icons)
                or cfg.get('class_name') not in ('', '*')
                or any(
                    cfg.get(k) != []
                    for k in ('sp_icon', 'sp_des', 'sp_tips', 'frame', 'show_monster')
                )
                or cfg_version != version
                or (str(sid), version) not in assets
            ):
                continue
            actor, element = term[2], term[3]
            pet_name = pets.get(pet)
            if not isinstance(pet_name, str) or actor not in (
                pet_name,
                pet_name.split('·')[-1],
            ):
                continue
            if (
                cfg.get('des')
                != f'{actor}每次使用、受到攻击技能后，自身所处的异常状态将会转化为诅咒，自身不处于异常状态时100%害怕'
            ):
                continue
            match = re.fullmatch(
                rf'对手使用攻击技能时，若对手的系别中带有{re.escape(element)}则本次攻击伤害不计算克制倍数与本系加成，对手使用属性技能时若对手的系别中带有{re.escape(element)}则当回合自身免疫异常状态\|自身每次使用、受到攻击技能后，若对手没有{re.escape(name)}则附加{re.escape(name)}并吸取对手([1-9]\d*)点体力，若对手拥有{re.escape(name)}则解放{re.escape(name)}并将对手所处的所有异常状态转化为诅咒，对手不处于异常状态时100%令对手害怕\|（boss无效）',
                soul,
            )
            if not match or not _panel_matches(panel, name, element, match[1]):
                continue
            detail = json.dumps(
                {
                    'panel_id': pid,
                    'soulmark_id': soul_id,
                    'status_id': sid,
                    'config_version': version,
                    'actor': actor,
                    'element': element,
                    'damage': int(match[1]),
                },
                ensure_ascii=False,
                sort_keys=True,
            )
            source = EffectSource(
                'pet_effect_reactive_panel_artwork',
                pid,
                'reactive_panel_holder_artwork',
                detail,
            )
            offers.append(
                ArtworkMatch(
                    fact, EffectIcon('sign_buff', str(sid)), source.rule, source
                )
            )
    counts: dict[tuple[int, str], int] = defaultdict(int)
    for offer in offers:
        counts[offer.fact.pet_id, offer.fact.effect_key] += 1
    return [
        offer
        for offer in offers
        if counts[offer.fact.pet_id, offer.fact.effect_key] == 1
    ]
