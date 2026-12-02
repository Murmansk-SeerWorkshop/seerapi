"""Versioned reference artwork derived from printed source definitions."""

from collections import defaultdict
import json
import re
import sqlite3

from .pet_special_effect_types import (
    ArtworkMatch,
    EffectIcon,
    EffectSource,
    SpecialEffectFactAccumulator,
)

_TERM = re.compile(r'由存活的不在场精灵发起的，为在场精灵提供的效果')
_RICH_LABEL = re.compile(r'\[color=#f35555\]([^\[]+)\[/color\]')
_ENUMERATION = re.compile(
    r'自身存活于出战背包时，为己方提供(.+?)([1-9][0-9]*)种([^，；|]+?)且己方免疫首次受到的秒杀'
)
_STATUS_HEADER = re.compile(r'己方在场精灵满足条件时，([^，：]+)将提供如下([^，：]+)：')
_COUNTS = {
    'floor': re.compile(r'攻击技能无效时，.+?(?:不|无法)低于([1-9]\d*)'),
    'guard': re.compile(
        r'(?:每回合首次)?(?:进入|受到)异常状态时，.+?分别(?:附加|获得)([1-9]\d*)点护盾、护罩'
    ),
    'heal': re.compile(
        r'击败对手后，.+?恢复(?:自身(?:的)?|受援者的?)?最大体力(?:值)?(?:的)?([1-9]\d*)%'
    ),
    'death': re.compile(
        r'被击败后，.+?消除对手(?:的)?回合类效果(?:并令对手随机1个技能PP值归零)?'
    ),
    'critical': re.compile(
        r'打出致命一击时，?(?:自身使)?造成(?:的)?(?:攻击)?伤害(?:提高|提升)([1-9]\d*)%'
    ),
}


def _signature(text: list[str]) -> dict[str, int]:
    signature = {}
    for line in text:
        line = line.removeprefix('被支援者')
        found = [(k, m) for k, p in _COUNTS.items() if (m := p.fullmatch(line))]
        if len(found) != 1 or found[0][0] in signature:
            return {}
        key, match = found[0]
        signature[key] = int(match[1]) if match.lastindex else 0
    return signature


def _named_lines(lines: list[str]) -> tuple[list[str], dict[str, int]]:
    pairs = [line.partition('：') for line in lines]
    if any(not name or not sep or not body for name, sep, body in pairs):
        return [], {}
    names = [name for name, _, _ in pairs]
    return names, _signature([body for _, _, body in pairs])


def _edition_signature(
    raw: str, rich: str, name: str, terms: dict[str, list[tuple[int, str]]]
) -> dict[str, int]:
    match = _ENUMERATION.match(raw)
    if not match or match[3] != name:
        return {}
    labels = match[1].split('、')
    if len(labels) != int(match[2]) or labels != _RICH_LABEL.findall(
        rich.split('|', 1)[0]
    ):
        return {}
    entries = [terms.get(label, []) for label in labels]
    return (
        _signature([row[0][1] for row in entries])
        if all(len(row) == 1 for row in entries)
        else {}
    )


def _panel_signature(panel: str, name: str) -> tuple[list[str], dict[str, int]]:
    lines = [line.strip() for line in panel.splitlines() if line.strip()]
    prefix = '<indent=32><sprite=4><indent=48>'
    child = '<indent=32><sprite=4><sprite=4><indent=64>'
    groups = []
    for i, line in enumerate(lines):
        if line.startswith(prefix) and re.sub(r'<[^>]+>', '', line).endswith(
            f'为在场精灵提供下述{name}：'
        ):
            body = []
            for row in lines[i + 1 :]:
                if not row.startswith(child):
                    break
                body.append(
                    re.sub(
                        r'</?b>|<color=#[0-9a-fA-F]+>|</color>',
                        '',
                        row.removeprefix(child),
                    )
                )
            groups.append(_named_lines(body))
    return groups[0] if len(groups) == 1 else ([], {})


def versioned_profile_matches(
    connection: sqlite3.Connection, facts: SpecialEffectFactAccumulator
) -> list[ArtworkMatch]:
    columns = {
        'glossary_entry': {'id', 'name', 'desc'},
        'pet': {'id', 'name'},
        'soulmark': {'id', 'desc', 'analyze_desc', 'intensified_to_id'},
        'petsoulmarklink': {'pet_id', 'soulmark_id'},
        'pet_effect_panel': {
            'id',
            'pet_id',
            'effecticonid',
            'description',
            'config_version',
        },
        'special_effect_status_config': {'status_id', 'config_json', 'config_version'},
        'render_asset_manifest': {
            'asset_kind',
            'asset_key',
            'available',
            'release_revision',
        },
    }
    for table, required in columns.items():
        if not required <= {
            row[1] for row in connection.execute(f'PRAGMA table_info({table})')
        }:
            return []
    terms: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for gid, name, desc in connection.execute(
        'SELECT id,name,"desc" FROM glossary_entry'
    ):
        terms[name].append((gid, desc))

    summaries = {}
    for sid, raw, version in connection.execute(
        'SELECT status_id,config_json,config_version FROM special_effect_status_config'
    ):
        cfg = json.loads(raw)
        name = cfg.get('dec')
        desc = cfg.get('des')
        if not isinstance(name, str) or not isinstance(desc, str):
            continue
        lines = desc.replace('\\n', '\n').splitlines()
        match = _STATUS_HEADER.fullmatch(lines[0]) if lines else None
        if (
            match
            and match[2] == name
            and cfg.get('class_name') in ('', '*')
            and all(cfg.get(k) == [] for k in ('sp_tips', 'show_monster', 'frame'))
        ):
            names, signature = _named_lines(lines[1:])
            if signature:
                summaries[sid] = (match[1], name, version, names, signature)
    if not summaries:
        return []
    assets = set(
        connection.execute(
            "SELECT asset_key,release_revision FROM render_asset_manifest WHERE asset_kind='sign_buff' AND available=1"
        )
    )
    panels = defaultdict(list)
    for row in connection.execute(
        'SELECT id,pet_id,effecticonid,description,config_version FROM pet_effect_panel'
    ):
        panels[row[1], row[2]].append((row[0], row[3], row[4]))
    offers = []
    for (
        pet,
        actor,
        normal_id,
        advanced_id,
        plain,
        rich,
        adv_plain,
        adv_rich,
    ) in connection.execute(
        'SELECT a.pet_id,p.name,s.id,t.id,s."desc",s.analyze_desc,t."desc",t.analyze_desc '
        'FROM petsoulmarklink a JOIN soulmark s ON s.id=a.soulmark_id '
        'JOIN soulmark t ON t.id=s.intensified_to_id JOIN petsoulmarklink b '
        'ON b.soulmark_id=t.id AND b.pet_id=a.pet_id JOIN pet p ON p.id=a.pet_id ORDER BY a.pet_id,s.id'
    ):
        if not all(isinstance(x, str) for x in (plain, rich, adv_plain, adv_rich)):
            continue
        first, second = panels[pet, normal_id], panels[pet, advanced_id]
        if (
            len(first) != 1
            or len(second) != 1
            or first[0][2] != second[0][2]
            or not first[0][2]
        ):
            continue
        heading = _ENUMERATION.match(plain)
        if heading is None:
            continue
        name = heading[3]
        entries = terms.get(name, [])
        if (
            len(entries) != 1
            or not _TERM.fullmatch(entries[0][1] or '')
            or any(f.pet_id == pet and f.name == name for f in facts.facts)
        ):
            continue
        choices = []
        for soul, raw, markup, (pid, panel, version) in (
            (normal_id, plain, rich, first[0]),
            (advanced_id, adv_plain, adv_rich, second[0]),
        ):
            labels, profile = _panel_signature(panel, name)
            expected = _edition_signature(raw, markup, name, terms)
            if not expected or expected != profile:
                break
            matched = [
                sid
                for sid, s in summaries.items()
                if s == (actor, name, version, labels, expected)
            ]
            if len(matched) != 1 or (str(matched[0]), version) not in assets:
                break
            choices.append((soul, pid, matched[0], version))
        if len(choices) != 2 or choices[0][2] == choices[1][2]:
            continue
        gid, description = entries[0]
        rule = 'profile_versioned_reference'
        for soul, pid, sid, version in choices:
            detail = json.dumps(
                {'panel_id': pid, 'status_id': sid, 'config_version': version},
                sort_keys=True,
            )
            fact = facts.add(
                pet_id=pet,
                name=name,
                description=description,
                glossary_id=gid,
                source=EffectSource('soulmark', soul, rule),
            )
            source = EffectSource('profile_edition_artwork', soul, rule, detail)
            offers.append(
                ArtworkMatch(fact, EffectIcon('sign_buff', str(sid)), rule, source)
            )
    return offers
