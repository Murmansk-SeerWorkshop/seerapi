"""Presentation-only artwork evidence from structured client panel headings."""

from __future__ import annotations

from collections import Counter, defaultdict
from html import unescape
from itertools import pairwise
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

_HEADING = re.compile(r'^\s*<indent=0>\s*<sprite=5>\s*<indent=16>(.*)$')
_CHILD = re.compile(r'^\s*<indent=16>\s*<sprite=6>\s*<indent=32>(.+)$')
_TAGS = re.compile(r'<[^>]*>')
_LIMIT_HEADER = re.compile(
    r'<indent=0><sprite=0><indent=16>限定效果（每场战斗限([1-9][0-9]*)次）：'
)
_LIMIT_BODY = re.compile(
    r'<indent=16><sprite=3><indent=32>回合开始时若对手场下存在满体力的精灵'
    r'则对其中的首位精灵释放([1-9][0-9]*)([支枚])([^：，；]+)：'
    r'直接扣除其([1-9][0-9]*)点体力，致其体力归0时保留([1-9][0-9]*)点体力'
)
_NOTE = re.compile(
    r'(?:下场保留|(?:上限|限)\s*\d+\s*[层方只点道滴级柄枚支片]|上限为自身最大体力)(?:[，,、]\s*(?:下场保留|(?:上限|限)\s*\d+\s*[层方只点道滴级柄枚支片]|上限为自身最大体力))*'
)


def structural_headings(description: str) -> tuple[tuple[str, str], ...]:
    """Return colonless top-level headings with an immediate real child paragraph."""
    lines = [line.strip() for line in description.splitlines() if line.strip()]
    result = []
    for index, line in enumerate(lines[:-1]):
        match = _HEADING.fullmatch(line)
        child = _CHILD.fullmatch(lines[index + 1])
        if not match or not child or not unescape(_TAGS.sub('', child[1])).strip():
            continue
        raw = unescape(_TAGS.sub('', match[1])).strip()
        if not raw or raw.endswith(('：', ':')):
            continue
        name = raw
        note = re.fullmatch(r'(.+?)[（(]([^（）()]*)[）)]', raw)
        if note and _NOTE.fullmatch(note[2]):
            name = note[1].strip()
        if name:
            result.append((name, raw))
    return tuple(result)


def _scoped_release_descriptions(
    panel: str, soulmark: str, term: str
) -> tuple[tuple[str, str, str, str], ...]:
    result = []
    lines = [line.strip() for line in panel.splitlines() if line.strip()]
    clauses = soulmark.split('|')
    for top, child in pairwise(lines):
        header = _LIMIT_HEADER.fullmatch(top)
        body = _LIMIT_BODY.fullmatch(
            unescape(re.sub(r'</?b>|<color=#[0-9A-Fa-f]+>|</color>', '', child))
        )
        if header is None or body is None:
            continue
        count = header[1]
        release, unit, name, damage, floor = body.groups()
        if int(release) > int(count):
            continue
        target = '对手场下满体力的首位精灵'
        shared = f'攻击{target}，直接扣除其{damage}点体力'
        if (
            clauses[0] != f'回合开始时释放{release}{unit}{name}{shared}；'
            or clauses[-1]
            != (
                f'（{name}每场战斗中最多可释放{count}{unit}，若对手场下无满体力精灵则该效果不触发，'
                f'对方精灵因{name}效果死亡时会残留{floor}点体力，所有特效boss无效）'
            )
            or re.fullmatch(
                r'([^，；。]+)进入战斗时会携带'
                + re.escape(
                    f'{count}{unit}，每回合开始时释放{release}{unit}扣除{target}{damage}点体力，释放完毕后'
                )
                + r'\1的作战能力将得到额外加强',
                term,
            )
            is None
        ):
            continue
        result.append(
            (
                name,
                f'回合开始时释放{release}{unit}，{shared}',
                f'剩余{unit}数',
                _TAGS.sub('', top),
            )
        )
    return tuple(result)


def panel_artwork_matches(
    connection: sqlite3.Connection,
    facts: list[SpecialEffectFact],
    issues: list[EffectResolutionIssue],
) -> list[ArtworkMatch]:
    """Offer a base image without attaching a status identity to the fact."""
    required = {
        'pet_effect_panel',
        'glossary_entry',
        'special_effect_status_config',
        'render_asset_manifest',
    }
    tables = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    if not required <= tables:
        return []
    glossaries: dict[str, list[int]] = defaultdict(list)
    for gid, name in connection.execute('SELECT id,name FROM glossary_entry'):
        glossaries[name].append(gid)
    statuses: dict[str, list[tuple[int, dict]]] = defaultdict(list)
    for sid, raw in connection.execute(
        'SELECT status_id,config_json FROM special_effect_status_config'
    ):
        config = json.loads(raw)
        if isinstance(config.get('dec'), str):
            statuses[config['dec']].append((sid, config))
    available = {
        key
        for (key,) in connection.execute(
            "SELECT asset_key FROM render_asset_manifest WHERE asset_kind='sign_buff' AND available=1"
        )
    }
    by_pet_name: dict[tuple[int, str], list[SpecialEffectFact]] = defaultdict(list)
    for fact in facts:
        by_pet_name[fact.pet_id, fact.name].append(fact)
    # Any unresolved panel conflict for a pet blocks this supplemental evidence.
    conflicted = {
        issue.pet_id
        for issue in issues
        if issue.reason.startswith('panel_conflicting_')
    }
    offers = []
    for panel_id, pet_id, effecticonid, description, version in connection.execute(
        'SELECT id,pet_id,effecticonid,description,config_version FROM pet_effect_panel ORDER BY id'
    ):
        if pet_id in conflicted:
            continue
        headings = structural_headings(description)
        releases: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
        if {'soulmark', 'petsoulmarklink'} <= tables and any(
            _LIMIT_HEADER.fullmatch(line.strip()) for line in description.splitlines()
        ):
            original = connection.execute(
                'SELECT s.desc FROM soulmark s JOIN petsoulmarklink p ON p.soulmark_id=s.id '
                'WHERE p.pet_id=? AND s.id=?',
                (pet_id, effecticonid),
            ).fetchall()
            if len(original) == 1 and isinstance(original[0][0], str):
                for (fact_pet_id, name), group in by_pet_name.items():
                    if fact_pet_id != pet_id or len(group) != 1:
                        continue
                    fact = group[0]
                    if fact.description and any(
                        s.rule == 'direct_pet_glossary' for s in fact.sources
                    ):
                        for (
                            release_name,
                            state_desc,
                            counter,
                            title,
                        ) in _scoped_release_descriptions(
                            description, original[0][0], fact.description
                        ):
                            if name == release_name:
                                releases[name].append((state_desc, counter, title))
        headings += tuple(
            (name, title) for name, rows in releases.items() for _, _, title in rows
        )
        counts = Counter(name for name, _ in headings)
        for name, raw in headings:
            gs, ss, existing = (
                glossaries.get(name, []),
                statuses.get(name, []),
                by_pet_name.get((pet_id, name), []),
            )
            if counts[name] != 1 or len(gs) != 1 or len(ss) != 1 or len(existing) != 1:
                continue
            fact = existing[0]
            sid, cfg = ss[0]
            rule = 'panel_structural_heading_artwork'
            if name in releases:
                if (
                    releases[name] != [(cfg.get('des'), cfg.get('num_des'), raw)]
                    or cfg.get('is_show_num') != 1
                    or any(cfg.get(key) != [] for key in ('frame', 'sp_tips', 'sp_des'))
                ):
                    continue
                rule = 'panel_scoped_release_artwork'
            if (
                not fact.display_in_pet_info
                or fact.glossary_id != gs[0]
                or fact.status_id is not None
                or fact.icon_candidates
                or any(i.kind == 'sign_buff' for i in fact.icons)
                or cfg.get('class_name') not in ('', '*')
                or cfg.get('sp_icon') != []
                or cfg.get('show_monster') != []
                or str(sid) not in available
            ):
                continue
            detail = json.dumps(
                {
                    'heading': name,
                    'raw_heading': raw,
                    'config_version': version,
                    'effecticonid': effecticonid,
                    'status_id': sid,
                },
                ensure_ascii=False,
                sort_keys=True,
            )
            source = EffectSource(
                'pet_effect_panel_artwork',
                panel_id,
                rule,
                detail,
            )
            offers.append(
                ArtworkMatch(
                    fact, EffectIcon('sign_buff', str(sid)), source.rule, source
                )
            )
    return offers
