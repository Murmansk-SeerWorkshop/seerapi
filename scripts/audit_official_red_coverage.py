"""Read-only inventory of official red references and card/icon changes."""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict
from hashlib import sha256
from itertools import chain
import json
from pathlib import Path
import re
import sqlite3

from solaris.analyze.output.pet_effect_red_terms import (
    iter_orphan_red_terms,
    iter_red_terms,
)

RED = re.compile(r'(?:\[color=#f35555\]|<color=#f35555>)', re.IGNORECASE)
RED_SPAN = re.compile(
    r'(?:\[color=#f35555\]|<color=#f35555>)(.*?)(?:\[/color\]|</color>)',
    re.IGNORECASE | re.DOTALL,
)
MARKUP = re.compile(r'\[(?:/?color(?:=#[0-9a-f]{6})?|sprite name=\w+)\]', re.IGNORECASE)
SEPARATORS = re.compile(r'[\s、，,；;/]+')
TABLES = (
    'pet_special_effect',
    'pet_special_effect_icon',
    'pet_special_effect_icon_candidate',
    'pet_special_effect_source',
    'pet_special_effect_artwork_evidence',
    'render_asset_manifest',
)


def connect(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)
    db.row_factory = sqlite3.Row
    return db


def source_counts(db: sqlite3.Connection) -> dict[str, int | str]:
    # Count raw source tags separately from the production tokenizer.
    # Independent UNION ALL preserves multiplicities, without multiplying joins.
    query = """SELECT s.info FROM skillinpetorm l JOIN skill s ON s.id=l.skill_id WHERE s.id<>?
      UNION ALL SELECT e.info FROM skillinpetorm l JOIN skill s ON s.id=l.skill_id JOIN skilleffectlink x ON x.skill_id=s.id JOIN skill_effect_in_use e ON e.id=x.effect_in_use_id WHERE s.id<>?
      UNION ALL SELECT e.analyze_info FROM skillinpetorm l JOIN skill s ON s.id=l.skill_id JOIN skilleffectlink x ON x.skill_id=s.id JOIN skill_effect_in_use e ON e.id=x.effect_in_use_id WHERE s.id<>?
      UNION ALL SELECT e.info FROM skillinpetorm l JOIN skill s ON s.id=l.skill_id JOIN skillfriendskilleffectlink x ON x.skill_id=s.id JOIN skill_effect_in_use e ON e.id=x.effect_in_use_id WHERE s.id<>?
      UNION ALL SELECT e.analyze_info FROM skillinpetorm l JOIN skill s ON s.id=l.skill_id JOIN skillfriendskilleffectlink x ON x.skill_id=s.id JOIN skill_effect_in_use e ON e.id=x.effect_in_use_id WHERE s.id<>?
      UNION ALL SELECT h.description FROM skillinpetorm l JOIN skill s ON s.id=l.skill_id JOIN skill_hide_effect h ON h.id=s.hide_effect_id WHERE s.id<>?"""
    query = query.replace(' WHERE s.id<>?', '')
    skills = [str(r[0] or '') for r in db.execute(query)]
    souls = [
        str(v or '')
        for row in db.execute(
            'SELECT s.desc,s.analyze_desc,s.desc_formatting_adjustment FROM petsoulmarklink l JOIN soulmark s ON s.id=l.soulmark_id'
        )
        for v in row
    ]
    names = {
        str(r[0]).strip() for r in db.execute('SELECT name FROM glossary_entry') if r[0]
    }

    def members(texts):
        count = 0
        for text in texts:
            for match in RED_SPAN.finditer(text):
                content = MARKUP.sub('', match.group(1)).strip()
                count += 1 if content in names else len(SEPARATORS.split(content))
        return count

    return {
        'skill_red_open_tags': sum(len(RED.findall(s)) for s in skills),
        'soulmark_red_open_tags': sum(len(RED.findall(s)) for s in souls),
        'independent_regex_member_count': members(skills) + members(souls),
        'member_count_method': 'independent non-nested regex; discrepancies require review',
    }


def source_texts(db: sqlite3.Connection) -> dict:
    texts: dict[tuple[int | None, str, int], list[str]] = {}
    query = """SELECT l.pet_id,s.id,t.value FROM skillinpetorm l JOIN skill s ON s.id=l.skill_id
      JOIN (SELECT id AS skill_id,info AS value FROM skill
      UNION ALL SELECT skill_id,e.analyze_info FROM skilleffectlink x JOIN skill_effect_in_use e ON e.id=x.effect_in_use_id
      UNION ALL SELECT skill_id,e.info FROM skilleffectlink x JOIN skill_effect_in_use e ON e.id=x.effect_in_use_id
      UNION ALL SELECT skill_id,e.analyze_info FROM skillfriendskilleffectlink x JOIN skill_effect_in_use e ON e.id=x.effect_in_use_id
      UNION ALL SELECT skill_id,e.info FROM skillfriendskilleffectlink x JOIN skill_effect_in_use e ON e.id=x.effect_in_use_id
      UNION ALL SELECT s.id,h.description FROM skill s JOIN skill_hide_effect h ON h.id=s.hide_effect_id) t ON t.skill_id=s.id
      WHERE t.value IS NOT NULL AND t.value<>'' ORDER BY l.pet_id,s.id,t.value"""
    for pet, sid, value in db.execute(query):
        texts.setdefault((pet, 'skill', sid), []).append(str(value))
    for (
        pet,
        sid,
        *fields,
    ) in db.execute("""SELECT l.pet_id,s.id,s.desc,s.analyze_desc,s.desc_formatting_adjustment
        FROM petsoulmarklink l JOIN soulmark s ON s.id=l.soulmark_id ORDER BY l.pet_id,s.id"""):
        texts.setdefault((pet, 'soulmark', sid), []).extend(str(v) for v in fields if v)
    orphan_skills = """SELECT s.id,t.value FROM skill s JOIN (
        SELECT id AS skill_id,info AS value FROM skill
        UNION ALL SELECT skill_id,e.analyze_info FROM skilleffectlink x JOIN skill_effect_in_use e ON e.id=x.effect_in_use_id
        UNION ALL SELECT skill_id,e.info FROM skilleffectlink x JOIN skill_effect_in_use e ON e.id=x.effect_in_use_id
        UNION ALL SELECT skill_id,e.analyze_info FROM skillfriendskilleffectlink x JOIN skill_effect_in_use e ON e.id=x.effect_in_use_id
        UNION ALL SELECT skill_id,e.info FROM skillfriendskilleffectlink x JOIN skill_effect_in_use e ON e.id=x.effect_in_use_id
        UNION ALL SELECT s.id,h.description FROM skill s JOIN skill_hide_effect h ON h.id=s.hide_effect_id
        ) t ON t.skill_id=s.id WHERE t.value IS NOT NULL AND t.value<>''
        AND NOT EXISTS (SELECT 1 FROM skillinpetorm l WHERE l.skill_id=s.id AND l.pet_id IS NOT NULL)
        ORDER BY s.id,t.value"""
    for sid, value in db.execute(orphan_skills):
        texts.setdefault((None, 'skill', sid), []).append(str(value))
    for (
        sid,
        *fields,
    ) in db.execute("""SELECT s.id,s.desc,s.analyze_desc,s.desc_formatting_adjustment
        FROM soulmark s WHERE NOT EXISTS (SELECT 1 FROM petsoulmarklink l
        WHERE l.soulmark_id=s.id AND l.pet_id IS NOT NULL) ORDER BY s.id"""):
        texts.setdefault((None, 'soulmark', sid), []).extend(
            str(v) for v in fields if v
        )
    return texts


def unattached_inventory(db: sqlite3.Connection) -> list[dict]:
    # Retain red-bearing orphan skill/soul rows rather than silently counting only linked pets.
    result = []
    query = """SELECT s.id,s.info,h.description FROM skill s LEFT JOIN skill_hide_effect h ON h.id=s.hide_effect_id
        WHERE NOT EXISTS (SELECT 1 FROM skillinpetorm l WHERE l.skill_id=s.id AND l.pet_id IS NOT NULL)"""
    for sid, info, hidden in db.execute(query):
        for field, text in (('info', info), ('hide_description', hidden)):
            if text and ('f35555' in text.lower()):
                result.append(
                    {
                        'source_kind': 'skill',
                        'source_id': sid,
                        'field': field,
                        'text': text,
                        'reason': 'unattached_source',
                    }
                )
    for (
        sid,
        effect_id,
        info,
        analyzed,
    ) in db.execute("""SELECT s.id,e.id,e.info,e.analyze_info FROM skill s
        JOIN (SELECT skill_id,effect_in_use_id FROM skilleffectlink UNION ALL SELECT skill_id,effect_in_use_id FROM skillfriendskilleffectlink) x ON x.skill_id=s.id
        JOIN skill_effect_in_use e ON e.id=x.effect_in_use_id
        WHERE NOT EXISTS (SELECT 1 FROM skillinpetorm l WHERE l.skill_id=s.id AND l.pet_id IS NOT NULL)"""):
        for field, text in (('effect_info', info), ('effect_analyze_info', analyzed)):
            if text and 'f35555' in text.lower():
                result.append(
                    {
                        'source_kind': 'skill',
                        'source_id': sid,
                        'effect_in_use_id': effect_id,
                        'field': field,
                        'text': text,
                        'reason': 'unattached_source',
                    }
                )
    for row in db.execute("""SELECT s.id,s.desc,s.analyze_desc,s.desc_formatting_adjustment FROM soulmark s
        WHERE NOT EXISTS (SELECT 1 FROM petsoulmarklink l WHERE l.soulmark_id=s.id AND l.pet_id IS NOT NULL)"""):
        for field, text in zip(
            ('desc', 'analyze_desc', 'desc_formatting_adjustment'), row[1:]
        ):
            if text and ('f35555' in text.lower()):
                result.append(
                    {
                        'source_kind': 'soulmark',
                        'source_id': row[0],
                        'field': field,
                        'text': text,
                        'reason': 'unattached_source',
                    }
                )
    for record in result:
        record['red_open_tags'] = len(RED.findall(record['text']))
        record['raw_red_spans'] = [
            match.group() for match in RED_SPAN.finditer(record['text'])
        ]
    return result


def coverage(db: sqlite3.Connection) -> dict:
    cards: dict[tuple[int, int, str, int], list[dict]] = {}
    for row in db.execute("""SELECT f.*, s.source_kind AS audit_source_kind, s.source_id AS audit_source_id
        FROM pet_special_effect f JOIN pet_special_effect_source s
        ON s.pet_id=f.pet_id AND s.effect_key=f.effect_key
        WHERE f.glossary_id IS NOT NULL AND s.source_kind IN ('skill','soulmark')"""):
        card = dict(row)
        key = (
            card['pet_id'],
            card['glossary_id'],
            card.pop('audit_source_kind'),
            card.pop('audit_source_id'),
        )
        if card not in cards.setdefault(key, []):
            cards[key].append(card)
    texts = source_texts(db)
    markup_variants = []
    for (pet, kind, sid), values in texts.items():
        for ordinal, text in enumerate(values):
            for marker in re.finditer(
                r'(?i)(?:\[[^\]\r\n]*f35555[^\]\r\n]*\]|<[^>\r\n]*f35555[^>\r\n]*>)',
                text,
            ):
                if not RED.fullmatch(marker.group()):
                    markup_variants.append(
                        {
                            'pet_id': pet,
                            'source_kind': kind,
                            'source_id': sid,
                            'source_text_ordinal': ordinal,
                            'offset': marker.start(),
                            'tag': marker.group(),
                            'source_text': text,
                        }
                    )
    items = []
    identities = set()
    for term in chain(iter_red_terms(db), iter_orphan_red_terms(db)):
        item = asdict(term)
        identity = (
            term.pet_id,
            term.source_kind,
            term.source_id,
            *term.occurrence_identity,
        )
        if identity in identities:
            raise ValueError(f'duplicate occurrence identity: {identity!r}')
        identities.add(identity)
        source_key = (term.pet_id, term.source_kind, term.source_id)
        text_list = texts.get(source_key, [])
        ordinal, start, end, _ = term.occurrence_identity
        text = text_list[ordinal] if ordinal < len(text_list) else None
        if text is None or text[start:end] != term.marked_fragment:
            raise ValueError(
                f'source text mismatch: {source_key!r} {term.occurrence_identity!r}'
            )
        item['raw_span'] = text[start:end] if text is not None else term.marked_fragment
        item['source_text'] = text
        matches = (
            cards.get(
                (term.pet_id, term.glossary_id, term.source_kind, term.source_id), []
            )
            if term.glossary_id is not None and term.pet_id is not None
            else []
        )
        visible = [r for r in matches if r['display_in_pet_info']]
        for card in matches:
            params = (card['pet_id'], card['effect_key'])
            for table in (
                'pet_special_effect_icon',
                'pet_special_effect_icon_candidate',
                'pet_special_effect_source',
                'pet_special_effect_artwork_evidence',
            ):
                card[table] = [
                    dict(row)
                    for row in db.execute(
                        f'SELECT * FROM {table} WHERE pet_id=? AND effect_key=?', params
                    )
                ]
            for icon in card['pet_special_effect_icon']:
                icon['manifest'] = [
                    dict(row)
                    for row in db.execute(
                        'SELECT * FROM render_asset_manifest WHERE asset_kind=? AND asset_key=?',
                        (icon['icon_kind'], icon['icon_asset_key']),
                    )
                ]
            for icon in card['pet_special_effect_icon_candidate']:
                icon['manifest'] = [
                    dict(row)
                    for row in db.execute(
                        'SELECT * FROM render_asset_manifest WHERE asset_kind=? AND asset_key=?',
                        ('sign_buff', icon['icon_asset_key']),
                    )
                ]
            card['parents'] = []
            for source in card['pet_special_effect_source']:
                if (
                    source['source_kind'] == 'status_branch_parent'
                    and source['resolution_rule'] == 'verified_red_branch_member'
                ):
                    card['parents'].extend(
                        dict(row)
                        for row in db.execute(
                            'SELECT * FROM pet_special_effect WHERE pet_id=? AND effect_key=?',
                            (term.pet_id, f's:{source["source_id"]}'),
                        )
                    )
        image = any(
            i['manifest'] and any(m['available'] for m in i['manifest'])
            for c in visible
            for table in ('pet_special_effect_icon', 'pet_special_effect_icon_candidate')
            for i in c[table]
        )
        if term.pet_id is None:
            outcome, reason = 'body_only', 'unattached_source_no_pet_association'
        elif image:
            outcome, reason = 'image', 'source_matched_visible_card_available_icon'
        elif any(str(c.get('description') or '').strip() for c in visible):
            outcome, reason = (
                'description_only',
                'source_matched_visible_card_no_available_icon',
            )
        else:
            outcome = 'body_only'
            reason = (
                'hidden_source_matched_card'
                if matches and not visible
                else 'visible_card_without_description_or_available_icon'
                if visible
                else term.reason
                if term.glossary_id is None
                else 'no_source_matched_card'
            )
        item.update(outcome=outcome, outcome_reason=reason, matching_cards=matches)
        items.append(item)
    spans = {
        (i['pet_id'], i['source_kind'], i['source_id'], *i['occurrence_identity'][:3])
        for i in items
    }
    return {
        'source_counts': source_counts(db),
        'unattached_sources': unattached_inventory(db),
        'nonstandard_red_markup': markup_variants,
        'tokenizer_span_count': len(spans),
        'member_count': len(items),
        'outcomes': dict(Counter(i['outcome'] for i in items)),
        'outcome_reasons': dict(Counter(i['outcome_reason'] for i in items)),
        'resolution_reasons': dict(Counter(i['reason'] for i in items)),
        'occurrences': items,
    }


def rows(db: sqlite3.Connection, table: str) -> Counter[str]:
    columns = [
        r['name']
        for r in db.execute(f'PRAGMA table_info("{table}")')
        if r['name'] != 'updated_at'
    ]
    if not columns:
        raise ValueError(f'missing table: {table}')

    def encode(value):
        return (
            {'blob_sha256': sha256(value).hexdigest(), 'bytes': len(value)}
            if isinstance(value, bytes)
            else value
        )

    return Counter(
        json.dumps(
            {k: encode(row[k]) for k in columns}, ensure_ascii=False, sort_keys=True
        )
        for row in db.execute(f'SELECT * FROM "{table}"')
    )


def differences(before: sqlite3.Connection, after: sqlite3.Connection) -> dict:
    result = {}
    for table in TABLES:
        old, new = rows(before, table), rows(after, table)
        result[table] = {
            'removed': [
                {'row': json.loads(k), 'count': n}
                for k, n in sorted((old - new).items())
            ],
            'added': [
                {'row': json.loads(k), 'count': n}
                for k, n in sorted((new - old).items())
            ],
        }
    return result


def digest(path: Path) -> str:
    h = sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--baseline', required=True, type=Path)
    parser.add_argument('--candidate', type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--evidence-dir', type=Path)
    args = parser.parse_args()
    with connect(args.baseline) as old:
        result = {
            'baseline': {
                'path': str(args.baseline),
                'sha256': digest(args.baseline),
                'coverage': coverage(old),
            }
        }
        if args.candidate:
            with connect(args.candidate) as new:
                result['candidate'] = {
                    'path': str(args.candidate),
                    'sha256': digest(args.candidate),
                    'coverage': coverage(new),
                }
                result['card_icon_diff'] = differences(old, new)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8'
    )
    if args.evidence_dir:
        args.evidence_dir.mkdir(parents=True, exist_ok=True)
        lines = [
            '# 官方红字覆盖审计',
            '',
            '逐次记录保留重复。按机器人实际读库规则统计有素材的正式图和展示候选图，保留各自证据，不将候选关系视为战斗归属。',
            '',
        ]
        for name in ('baseline', 'candidate'):
            if name not in result:
                continue
            section = result[name]
            (args.evidence_dir / f'{name}-coverage.json').write_text(
                json.dumps(section, ensure_ascii=False, indent=2), encoding='utf-8'
            )
            cov = section['coverage']
            lines.extend(
                [
                    f'## {name}',
                    '',
                    f'- 数据库 SHA256：{section["sha256"]}',
                    f'- 红字片段：{cov["tokenizer_span_count"]}；逐项出现：{cov["member_count"]}',
                    f'- 结果：{cov["outcomes"]}',
                    f'- 原因：{cov["outcome_reasons"]}',
                    f'- 无精灵来源记录：{len(cov["unattached_sources"])}；非标准标记：{len(cov["nonstandard_red_markup"])}',
                    '',
                ]
            )
        lines.extend(
            [
                '## 注意',
                '',
                '独立正则统计仅作对照，不处理嵌套；与分词器计数口径不同。',
                '无精灵来源不推断归属；未匹配、名称冲突和缺图均保留原文与原因。',
                '完整逐次来源、匹配卡片、候选图和表级差异见 JSON。',
                '',
            ]
        )
        (args.evidence_dir / 'coverage-summary.md').write_text(
            '\n'.join(lines), encoding='utf-8'
        )


if __name__ == '__main__':
    main()
