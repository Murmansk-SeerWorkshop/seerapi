"""Enumerate official red highlights without deduplicating their occurrences."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from html import unescape
from itertools import chain
import re
import sqlite3

_TOKEN = re.compile(r'\[/?[^\]]+\]|<[^>]+>|[^\[<]+|[\[<]')
_OPEN = re.compile(r'(?:\[color=(#[0-9a-fA-F]{6})\]|<color=(#[0-9a-fA-F]{6})>)', re.I)
_CLOSE = frozenset({'[/color]', '</color>'})
_FORMAT = re.compile(
    r'(?:</?(?:b|i|u)>|\[/?(?:b|i|u)\]|<sprite(?:=[^>]*)?>|\[sprite(?: [^\]]*)?\])',
    re.I,
)
_SEPARATOR = re.compile(r'[\s、，,；;/]+')
_ID = re.compile(r'^(.*?)\((\d+)\)$')


@dataclass(frozen=True)
class RedTerm:
    pet_id: int | None
    source_kind: str
    source_id: int
    source_name: str
    occurrence_identity: tuple[int, int, int, int]
    raw_fragment: str
    glossary_id: int | None
    reason: str
    marked_fragment: str = ''
    item_text: str = ''


def _highlights(text: str) -> Iterator[tuple[int, int, str, bool]]:
    stack: list[tuple[str, str]] = []
    pieces: list[str] = []
    start = 0
    uncertain = False
    current_opens = 0
    last_batch = 0
    for match in _TOKEN.finditer(text):
        token = match.group()
        opening = _OPEN.fullmatch(token)
        active = any(color == '#f35555' for color, _ in stack)
        if opening:
            color = (opening.group(1) or opening.group(2)).casefold()
            if not active and color == '#f35555':
                start = match.start()
                pieces = []
                uncertain = False
            stack.append((color, ']' if token.startswith('[') else '>'))
            current_opens += 1
        elif token.casefold() in _CLOSE:
            if stack:
                for _ in range(min(max(1, last_batch), len(stack))):
                    _, bracket = stack.pop()
                    if bracket != token[-1] and active:
                        uncertain = True
            current_opens = last_batch = 0
            if active and not any(color == '#f35555' for color, _ in stack):
                yield start, match.end(), unescape(''.join(pieces)), uncertain
                pieces = []
        elif active:
            if _FORMAT.fullmatch(token):
                continue
            if token.startswith(('<', '[')):
                uncertain = True
            pieces.append(token)
            last_batch, current_opens = current_opens, 0
        else:
            last_batch, current_opens = current_opens, 0
    if any(color == '#f35555' for color, _ in stack):
        yield start, len(text), unescape(''.join(pieces)), True


def _resolve(
    token: str, by_id: dict[int, str], by_name: dict[str, list[int]]
) -> tuple[int | None, str]:
    token = token.strip()
    match = _ID.fullmatch(token)
    if match:
        label, number = match.group(1).strip(), int(match.group(2))
        name = by_id.get(number)
        if name is None:
            return None, 'unknown_glossary_id'
        if label == name:
            return number, 'explicit_id'
        return None, 'id_name_mismatch'
    ids = by_name.get(token, [])
    if len(ids) == 1:
        return ids[0], 'unique_name'
    return None, 'ambiguous_name' if ids else 'unknown_name'


def _iter_red_terms(
    connection: sqlite3.Connection, *, orphans: bool
) -> Iterator[RedTerm]:
    """Yield one record per red list item, including unresolved and repeated items.

    Identity is (source-text ordinal, highlight start, highlight end, item ordinal),
    scoped by pet_id, source_kind and source_id. Offsets index the source text.
    """
    by_id: dict[int, str] = {}
    by_name: dict[str, list[int]] = defaultdict(list)
    for gid, name in connection.execute(
        'SELECT id, name FROM glossary_entry ORDER BY id'
    ):
        name = str(name or '').strip()
        if name:
            by_id[int(gid)] = name
            by_name[name].append(int(gid))
    texts = connection.execute("""
        SELECT link.pet_id, skill.id, skill.name, texts.value
        FROM skillinpetorm AS link JOIN skill ON skill.id = link.skill_id
        JOIN (
            SELECT id AS skill_id, info AS value FROM skill
            UNION ALL SELECT skill_id, analyze_info FROM skilleffectlink
              JOIN skill_effect_in_use ON skill_effect_in_use.id = effect_in_use_id
            UNION ALL SELECT skill_id, info FROM skilleffectlink
              JOIN skill_effect_in_use ON skill_effect_in_use.id = effect_in_use_id
            UNION ALL SELECT skill_id, analyze_info FROM skillfriendskilleffectlink
              JOIN skill_effect_in_use ON skill_effect_in_use.id = effect_in_use_id
            UNION ALL SELECT skill_id, info FROM skillfriendskilleffectlink
              JOIN skill_effect_in_use ON skill_effect_in_use.id = effect_in_use_id
            UNION ALL SELECT skill.id, skill_hide_effect.description FROM skill
              JOIN skill_hide_effect ON skill_hide_effect.id = skill.hide_effect_id
        ) AS texts ON texts.skill_id = skill.id
        WHERE link.pet_id IS NOT NULL AND texts.value IS NOT NULL AND texts.value <> ''
        ORDER BY link.pet_id, skill.id, texts.value
    """)
    skills = ((int(p), 'skill', int(s), str(n or ''), str(t)) for p, s, n, t in texts)
    soul_rows = connection.execute("""
        SELECT link.pet_id, soulmark.id, soulmark.desc, soulmark.analyze_desc,
               soulmark.desc_formatting_adjustment
        FROM petsoulmarklink AS link JOIN soulmark ON soulmark.id = link.soulmark_id
        WHERE link.pet_id IS NOT NULL
        ORDER BY link.pet_id, soulmark.id
    """)
    souls = (
        (int(p), 'soulmark', int(s), '', str(text))
        for p, s, *fields in soul_rows
        for text in fields
        if text
    )
    if orphans:
        texts = connection.execute("""
            SELECT NULL, skill.id, skill.name, texts.value
            FROM skill JOIN (
                SELECT id AS skill_id, info AS value FROM skill
                UNION ALL SELECT skill_id, analyze_info FROM skilleffectlink JOIN skill_effect_in_use ON skill_effect_in_use.id = effect_in_use_id
                UNION ALL SELECT skill_id, info FROM skilleffectlink JOIN skill_effect_in_use ON skill_effect_in_use.id = effect_in_use_id
                UNION ALL SELECT skill_id, analyze_info FROM skillfriendskilleffectlink JOIN skill_effect_in_use ON skill_effect_in_use.id = effect_in_use_id
                UNION ALL SELECT skill_id, info FROM skillfriendskilleffectlink JOIN skill_effect_in_use ON skill_effect_in_use.id = effect_in_use_id
                UNION ALL SELECT skill.id, skill_hide_effect.description FROM skill JOIN skill_hide_effect ON skill_hide_effect.id = skill.hide_effect_id
            ) AS texts ON texts.skill_id = skill.id
            WHERE texts.value IS NOT NULL AND texts.value <> ''
              AND NOT EXISTS (SELECT 1 FROM skillinpetorm WHERE skill_id = skill.id AND pet_id IS NOT NULL)
            ORDER BY skill.id, texts.value
        """)
        skills = ((None, 'skill', int(s), str(n or ''), str(t)) for _, s, n, t in texts)
        soul_rows = connection.execute("""
            SELECT NULL, soulmark.id, soulmark.desc, soulmark.analyze_desc, soulmark.desc_formatting_adjustment
            FROM soulmark WHERE NOT EXISTS (
                SELECT 1 FROM petsoulmarklink WHERE soulmark_id = soulmark.id AND pet_id IS NOT NULL
            ) ORDER BY soulmark.id
        """)
        souls = (
            (None, 'soulmark', int(s), '', str(t))
            for _, s, *fields in soul_rows
            for t in fields
            if t
        )
    ordinals: Counter[tuple[int | None, str, int]] = Counter()

    for pet, kind, sid, name, text in chain(skills, souls):
        key = (pet, kind, sid)
        ordinal = ordinals[key]
        ordinals[key] += 1
        for start, end, content, malformed in _highlights(text):
            # A complete known name takes precedence over separator splitting.
            stripped = content.strip()
            parts = [stripped] if stripped in by_name else _SEPARATOR.split(stripped)
            for index, part in enumerate(parts):
                gid, reason = _resolve(part, by_id, by_name)
                if malformed:
                    gid, reason = None, 'malformed_markup'
                yield RedTerm(
                    pet,
                    kind,
                    sid,
                    name,
                    (ordinal, start, end, index),
                    part,
                    gid,
                    reason,
                    text[start:end],
                    part,
                )


def iter_red_terms(connection: sqlite3.Connection) -> Iterator[RedTerm]:
    """Yield linked red occurrences with offsets into each original text."""
    yield from _iter_red_terms(connection, orphans=False)


def iter_orphan_red_terms(connection: sqlite3.Connection) -> Iterator[RedTerm]:
    """Yield unlinked sources separately; their pet_id is None."""
    yield from _iter_red_terms(connection, orphans=True)
