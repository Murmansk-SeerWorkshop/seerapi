"""Presentation-only artwork from corroborated levelled panel definitions."""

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

_TAGS = re.compile(r'<[^>]*>')
_HEADING = re.compile(
    r'^<indent=0><sprite=5><indent=15>([^（():：]+)（上限([1-9]\d*)级，下场保留）：$'
)
_LEVEL = re.compile(r'^<indent=32><sprite=4><indent=48>([1-9]\d*)级：(.+)$')
_THRESHOLD = re.compile(r'当回合自身造成或受到的攻击伤害高于([1-9]\d*)')


def _unique_threshold(text: str) -> str | None:
    values = _THRESHOLD.findall(text)
    return values[0] if len(values) == 1 else None


def _soul_levels(text: str, name: str) -> dict[int, str] | None:
    levels: dict[int, str] = {}
    pattern = re.compile(r'([1-9]\d*)级' + re.escape(name) + r'：(.+)')
    for part in text.split('|'):
        match = pattern.fullmatch(part)
        if match:
            level = int(match[1])
            if level in levels:
                return None
            levels[level] = match[2]
    return levels


def _panel_levels(text: str) -> list[tuple[str, int, dict[int, str]]]:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    result = []
    for pos, line in enumerate(lines):
        heading = _HEADING.fullmatch(line)
        if heading is None:
            continue
        end = pos + 1
        while end < len(lines) and not lines[end].startswith('<indent=0>'):
            end += 1
        section = lines[pos + 1 : end]
        if len(section) < 3 or not all(
            item.startswith('<indent=16><sprite=6><indent=32>') for item in section[:2]
        ):
            continue
        if _TAGS.sub('', section[0]) != '初始为1级，满足特定的条件可以升级':
            continue
        if _TAGS.sub('', section[1]) != '根据当前的等级，触发对应的效果：':
            continue
        levels: dict[int, str] = {}
        for item in section[2:]:
            match = _LEVEL.fullmatch(item)
            if not match or int(match[1]) in levels:
                break
            levels[int(match[1])] = unescape(_TAGS.sub('', match[2]))
        else:
            result.append((heading[1], int(heading[2]), levels))
    return result


def level_panel_artwork_matches(
    connection: sqlite3.Connection,
    facts: list[SpecialEffectFact],
    issues: list[EffectResolutionIssue],
) -> list[ArtworkMatch]:
    required = {
        'pet_effect_panel',
        'soulmark',
        'petsoulmarklink',
        'glossary_entry',
        'special_effect_status_config',
        'render_asset_manifest',
    }
    tables = {
        r[0]
        for r in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    if not required <= tables:
        return []
    required_columns = {
        'special_effect_status_config': {'config_version'},
        'render_asset_manifest': {'release_revision'},
        'petsoulmarklink': {'pet_id', 'soulmark_id'},
    }
    for table, columns in required_columns.items():
        if not columns <= {
            row[1] for row in connection.execute(f'PRAGMA table_info({table})')
        }:
            return []
    names: dict[str, list[int]] = defaultdict(list)
    for gid, name in connection.execute('SELECT id,name FROM glossary_entry'):
        names[name].append(gid)
    statuses: dict[str, list[tuple[int, dict, str]]] = defaultdict(list)
    for sid, raw, version in connection.execute(
        'SELECT status_id,config_json,config_version FROM special_effect_status_config'
    ):
        cfg = json.loads(raw)
        if isinstance(cfg.get('dec'), str):
            statuses[cfg['dec']].append((sid, cfg, version))
    assets = {
        (key, version)
        for key, version in connection.execute(
            "SELECT asset_key,release_revision FROM render_asset_manifest WHERE asset_kind='sign_buff' AND available=1"
        )
    }
    indexed: dict[tuple[int, str], list[SpecialEffectFact]] = defaultdict(list)
    for fact in facts:
        indexed[fact.pet_id, fact.name].append(fact)
    blocked = {i.pet_id for i in issues if i.reason.startswith('panel_conflicting_')}
    offers = []
    for pid, pet, soul_id, panel, version, soul in connection.execute(
        'SELECT p.id,p.pet_id,p.effecticonid,p.description,p.config_version,s."desc" FROM pet_effect_panel p JOIN soulmark s ON s.id=p.effecticonid WHERE EXISTS (SELECT 1 FROM petsoulmarklink l WHERE l.pet_id=p.pet_id AND l.soulmark_id=s.id) ORDER BY p.id'
    ):
        if pet in blocked or not version:
            continue
        sections = _panel_levels(panel)
        if len(sections) != 1:
            continue
        title, maximum, panel_levels = sections[0]
        if maximum < 2 or maximum > 20:
            continue
        expected = set(range(1, maximum + 1))
        if set(panel_levels) != expected:
            continue
        for (owner, name), group in indexed.items():
            if (
                owner != pet
                or len(group) != 1
                or len(names.get(name, [])) != 1
                or len(statuses.get(name, [])) != 1
            ):
                continue
            fact = group[0]
            sid, cfg, status_version = statuses[name][0]
            if (
                not fact.display_in_pet_info
                or fact.glossary_id != names[name][0]
                or fact.status_id is not None
                or not any(s.rule == 'direct_pet_glossary' for s in fact.sources)
                or fact.icon_candidates
                or any(i.kind == 'sign_buff' for i in fact.icons)
                or cfg.get('class_name') not in ('', '*')
                or cfg.get('sp_icon') != []
                or cfg.get('frame') != []
                or cfg.get('sp_tips') != []
                or cfg.get('show_monster') != []
                or status_version != version
                or (str(sid), version) not in assets
            ):
                continue
            soul_levels = _soul_levels(soul, name)
            raw_levels = cfg.get('sp_des')
            if not isinstance(raw_levels, list):
                continue
            state_levels = {}
            for item in raw_levels:
                match = (
                    re.fullmatch(r'([1-9]\d*)_(.+)', item)
                    if isinstance(item, str)
                    else None
                )
                if not match or int(match[1]) in state_levels:
                    break
                state_levels[int(match[1])] = match[2]
            else:
                if soul_levels != panel_levels or state_levels != panel_levels:
                    continue
                state_desc = cfg.get('des')
                if not isinstance(state_desc, str):
                    continue
                threshold = _unique_threshold(soul)
                if (
                    not threshold
                    or threshold != _unique_threshold(_TAGS.sub('', panel))
                    or threshold != _unique_threshold(state_desc)
                ):
                    continue
                if not all(
                    x in soul and x in state_desc
                    for x in ('初始为1级', f'最高可升至{maximum}级', '下场后保留等级')
                ):
                    continue
                detail = json.dumps(
                    {
                        'panel_id': pid,
                        'panel_title': title,
                        'soulmark_id': soul_id,
                        'status_id': sid,
                        'config_version': version,
                        'threshold': int(threshold),
                        'levels': sorted(expected),
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                )
                source = EffectSource(
                    'pet_effect_level_panel_artwork',
                    pid,
                    'level_panel_exact_artwork',
                    detail,
                )
                offers.append(
                    ArtworkMatch(
                        fact, EffectIcon('sign_buff', str(sid)), source.rule, source
                    )
                )
    # Multiple panels offering the same card are not silently combined.
    counts: dict[tuple[int, str], int] = defaultdict(int)
    for offer in offers:
        counts[offer.fact.pet_id, offer.fact.effect_key] += 1
    return [
        offer
        for offer in offers
        if counts[offer.fact.pet_id, offer.fact.effect_key] == 1
    ]
