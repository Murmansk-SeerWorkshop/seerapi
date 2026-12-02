"""Extract reviewed records from an immutable official-client configuration mirror.

This offline evidence tool does not fetch live data or publish a release.
"""

from __future__ import annotations

import argparse
from collections.abc import Iterator
from hashlib import sha256
import json
from pathlib import Path
import re
from typing import Any

SNAPSHOT_COMMIT = '6b739dd661f68807cc3710159ba510c5ff1cfd2f'
SNAPSHOT_ROOT = (
    'https://raw.githubusercontent.com/Nattsu39/seer_data/'
    f'{SNAPSHOT_COMMIT}/resource/config/xml/'
)
PANEL_SHA256 = '67134f0b709d3b163cc9d6d3574be97c7643d7fc292d8379345da6917569c274'


def objects(value: Any) -> Iterator[dict[str, Any]]:
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from objects(child)
    elif isinstance(value, list):
        for child in value:
            yield from objects(child)


def record(document: Any, record_id: int, required: str) -> dict[str, Any]:
    matches = [
        row
        for row in objects(document)
        if row.get('ID', row.get('id', row.get('Id'))) == record_id and required in row
    ]
    if len(matches) != 1:
        raise ValueError(f'Expected exactly one {record_id} record with {required}')
    return matches[0]


def extract(source: Path, panel: Path) -> dict[str, Any]:
    if sha256(panel.read_bytes()).hexdigest() != PANEL_SHA256:
        raise ValueError('Official panel SHA256 differs from the reviewed source')
    documents = {}
    files = {}
    for name in (
        'monsters.json',
        'moves.json',
        'petbook.json',
        'effectIcon.json',
        'effectInfo.json',
    ):
        raw = (source / name).read_bytes()
        documents[name] = json.loads(raw)
        files[name] = {'url': SNAPSHOT_ROOT + name, 'sha256': sha256(raw).hexdigest()}
    monster = record(documents['monsters.json'], 4543, 'DefName')
    ordinary = monster['LearnableMoves']['Move']
    fifth = monster['ExtraMoves']['Move']
    learnset = [*ordinary, *([fifth] if isinstance(fifth, dict) else fifth)]
    if len(learnset) != len({row['ID'] for row in learnset}):
        raise ValueError('Duplicate original learnset IDs')
    moves = [record(documents['moves.json'], move['ID'], 'Name') for move in learnset]
    soulmarks = [
        row
        for row in objects(documents['effectIcon.json'])
        if 'tips' in row
        and 4543 in reference_ids(row.get('petId', row.get('pet_id', [])))
    ]
    if not soulmarks:
        raise ValueError('Original soulmark association not found')
    result = {
        'schema': 1,
        'pet_id': 4543,
        'name': monster['DefName'],
        'provenance': {
            'snapshot_repository': 'https://github.com/Nattsu39/seer_data',
            'snapshot_commit': SNAPSHOT_COMMIT,
            'snapshot_committed_at': '2023-09-04T04:18:39Z',
            'source_kind': 'third_party_archive_of_official_h5_configuration',
            'files': files,
            'official_panel': {
                'url': 'https://seer.61.com/resource/pet/petInfo/4543.swf',
                'sha256': PANEL_SHA256,
                'visible_base_stats': {
                    'hp': 165,
                    'atk': 140,
                    'def': 110,
                    'sp_atk': 70,
                    'sp_def': 110,
                    'spd': 130,
                },
            },
        },
        'monster': monster,
        'book': record(documents['petbook.json'], 4543, 'DefName'),
        'moves': moves,
        'soulmarks': soulmarks,
        'effect_templates': [
            record(documents['effectInfo.json'], effect_id, 'info')
            for effect_id in sorted(
                {
                    effect_id
                    for move in moves
                    for effect_id in reference_ids(move.get('SideEffect', []))
                }
            )
        ],
    }
    result['records_sha256'] = sha256(
        json.dumps(
            {
                key: result[key]
                for key in ('monster', 'book', 'moves', 'soulmarks', 'effect_templates')
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(',', ':'),
        ).encode()
    ).hexdigest()
    return result


def reference_ids(value: Any) -> list[int]:
    if isinstance(value, int):
        return [value] if value else []
    if isinstance(value, str):
        return [int(v) for v in re.split(r'[\s,/]+', value.strip()) if v and int(v)]
    return list(value or [])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--panel', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = extract(args.source, args.panel)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x', encoding='utf-8') as output:
        json.dump(result, output, ensure_ascii=False, indent=2)
        output.write('\n')


if __name__ == '__main__':
    main()
