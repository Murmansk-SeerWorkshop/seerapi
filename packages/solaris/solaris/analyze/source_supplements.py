"""Reviewed missing-record supplements, never replacements for live client rows."""

from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
from importlib.resources import files
import json
from pathlib import Path
import re
from typing import Any


def _ids(value: Any) -> list[int]:
    if isinstance(value, int):
        return [value]
    if isinstance(value, str):
        return [int(v) for v in re.split(r'[\s,/]+', value.strip()) if v]
    return list(value or [])


def reviewed_pet_supplements() -> tuple[dict[str, Any], ...]:
    """Load packaged source records and verify their internal integrity."""
    directory = files('solaris').joinpath('analyze/data/pet_supplements')
    result = []
    seen = set()
    for path in sorted(directory.iterdir(), key=lambda p: p.name):
        if not path.name.endswith('.json'):
            continue
        item = json.loads(path.read_text(encoding='utf-8'))
        payload = {
            k: item[k]
            for k in ('monster', 'book', 'moves', 'soulmarks', 'effect_templates')
        }
        digest = sha256(
            json.dumps(
                payload, ensure_ascii=False, sort_keys=True, separators=(',', ':')
            ).encode()
        ).hexdigest()
        if item['schema'] != 1 or digest != item['records_sha256']:
            raise ValueError(f'Invalid reviewed pet supplement: {path.name}')
        monster = item['monster']
        if monster['ID'] != item['pet_id'] or monster['DefName'] != item['name']:
            raise ValueError(f'Supplement identity mismatch: {path.name}')
        if item['pet_id'] in seen or path.name != f'{item["pet_id"]}.json':
            raise ValueError(f'Duplicate or misnamed supplement: {path.name}')
        seen.add(item['pet_id'])
        if (item['book']['ID'], item['book']['DefName']) != (
            item['pet_id'],
            item['name'],
        ):
            raise ValueError(f'Supplement book identity mismatch: {path.name}')
        ordinary = monster['LearnableMoves']['Move']
        fifth = monster['ExtraMoves']['Move']
        learning = [*ordinary, *([fifth] if isinstance(fifth, dict) else fifth)]
        move_ids = [row['ID'] for row in item['moves']]
        if len(move_ids) != len(set(move_ids)) or set(move_ids) != {
            row['ID'] for row in learning
        }:
            raise ValueError(f'Incomplete reviewed learnset: {path.name}')
        if any(item['pet_id'] not in _ids(row['petId']) for row in item['soulmarks']):
            raise ValueError(f'Supplement soulmark owner differs: {path.name}')
        actual = {
            key: monster[old]
            for key, old in (
                ('hp', 'HP'),
                ('atk', 'Atk'),
                ('def', 'Def'),
                ('sp_atk', 'SpAtk'),
                ('sp_def', 'SpDef'),
                ('spd', 'Spd'),
            )
        }
        if actual != item['provenance']['official_panel']['visible_base_stats']:
            raise ValueError(f'Supplement differs from the official panel: {path.name}')
        result.append(item)
    return tuple(result)


def reviewed_restoration_keys() -> frozenset[tuple[str, int]]:
    """Original source identities are not newly released game content."""
    result = set()
    for item in reviewed_pet_supplements():
        result.add(('pet', item['pet_id']))
        result.update(('skill', row['ID']) for row in item['moves'])
        result.update(('soulmark', row['Id']) for row in item['soulmarks'])
    return frozenset(result)


def _learning(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    result = {}
    for old, new in (('Move', 'move'), ('SpMove', 'sp_move'), ('AdvMove', 'adv_move')):
        rows = value.get(old, [])
        if isinstance(rows, dict):
            rows = [rows]
        result[new] = [
            {
                key: row[source]
                for source, key in (
                    ('ID', 'id'),
                    ('LearningLv', 'learning_lv'),
                    ('Rec', 'rec'),
                    ('Tag', 'tag'),
                )
                if source in row
            }
            for row in rows
        ]
    return result


def _monster(raw: dict[str, Any]) -> dict[str, Any]:
    fields = {
        'ID': 'id',
        'DefName': 'def_name',
        'Type': 'type',
        'HP': 'hp',
        'Atk': 'atk',
        'Def': 'def',
        'SpAtk': 'sp_atk',
        'SpDef': 'sp_def',
        'Spd': 'spd',
        'Gender': 'gender',
        'PetClass': 'pet_class',
        'FreeForbidden': 'free_forbidden',
        'EvolvingLv': 'evolving_lv',
        'EvolvesTo': 'evolves_to',
        'RealId': 'real_id',
    }
    result = {new: raw[old] for old, new in fields.items() if old in raw}
    result['learnable_moves'] = _learning(raw.get('LearnableMoves'))
    result['extra_moves'] = _learning(raw.get('ExtraMoves'))
    return result


def _move(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        'id': raw['ID'],
        'name': raw['Name'],
        'type': raw['Type'],
        'category': raw['Category'],
        'power': raw.get('Power', 0) if raw['Category'] == 4 else raw['Power'],
        'max_pp': raw['MaxPP'],
        'accuracy': raw['Accuracy'],
        # Absent legacy XML flags use the same engine defaults as ordinary moves.
        'priority': raw.get('Priority', 0),
        'must_hit': raw.get('MustHit', 0),
        'atk_num': raw.get('AtkNum', 1),
        'info': raw.get('info', ''),
        'side_effect': _ids(raw.get('SideEffect')),
        'side_effect_arg': _ids(raw.get('SideEffectArg')),
        'friend_side_effect': _ids(raw.get('FriendSideEffect')),
        'friend_side_effect_arg': _ids(raw.get('FriendSideEffectArg')),
    }


def _soulmark(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        'id': raw['Id'],
        'pet_id': _ids(raw['petId']),
        'icon_id': raw['iconId'],
        'effect_id': raw['effectId'],
        'tips': raw['tips'],
        'args': raw.get('args', ''),
        'kind': _ids(raw.get('kind')),
        'analyze': '',
        'intensify': 0,
        'to': 0,
    }


def _append_missing(
    rows: list[dict[str, Any]],
    additions: list[dict[str, Any]],
    *,
    id_key: str,
    name_key: str | None = None,
) -> None:
    known = {row[id_key]: row for row in rows}
    for incoming in additions:
        identity = incoming[id_key]
        if identity in known:
            current = known[identity]
            if name_key and current[name_key] != incoming[name_key]:
                raise ValueError(f'Reviewed supplement ID reused: {identity}')
            if 'pet_id' in incoming and not set(incoming['pet_id']) <= set(
                current.get('pet_id', [])
            ):
                raise ValueError(
                    f'Reviewed supplement soulmark identity differs: {identity}'
                )
            continue
        copy = deepcopy(incoming)
        rows.append(copy)
        known[identity] = copy


def apply_reviewed_pet_supplements(
    source: str,
    filename: str,
    document: Any,
) -> Any:
    """Enrich an analysis-owned object; never modify the raw source files."""
    target = (source, Path(filename).name)
    supported = {
        ('unity', 'monsters.json'),
        ('unity', 'moves.json'),
        ('unity', 'effectIcon.json'),
        ('flash', 'config.xml.PetXMLInfo.xml'),
        ('flash', 'config.xml.PetBookXMLInfo.xml'),
        ('flash', 'config.xml.SkillXMLInfo.xml'),
    }
    if target not in supported:
        return document
    for item in reviewed_pet_supplements():
        if target == ('unity', 'monsters.json'):
            _append_missing(
                document['monsters']['monster'],
                [_monster(item['monster'])],
                id_key='id',
                name_key='def_name',
            )
        elif target == ('unity', 'moves.json'):
            _append_missing(
                document['root']['moves']['move'],
                [_move(r) for r in item['moves']],
                id_key='id',
                name_key='name',
            )
        elif target == ('unity', 'effectIcon.json'):
            _append_missing(
                document['root']['effect'],
                [_soulmark(r) for r in item['soulmarks']],
                id_key='id',
            )
        elif target == ('flash', 'config.xml.PetXMLInfo.xml'):
            _append_missing(
                document['Monsters']['Monster'],
                [item['monster']],
                id_key='ID',
                name_key='DefName',
            )
        elif target == ('flash', 'config.xml.PetBookXMLInfo.xml'):
            _append_missing(
                document['root']['Monster'],
                [item['book']],
                id_key='ID',
                name_key='DefName',
            )
        elif target == ('flash', 'config.xml.SkillXMLInfo.xml'):
            _append_missing(
                document['root']['item'], item['moves'], id_key='ID', name_key='Name'
            )
    return document
