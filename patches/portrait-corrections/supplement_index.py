"""Build a shared, publication-bound calculator index from current verified assets."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sqlite3

from build import LIMIT, digest
from publication import database_version, manifest_identity, require

INDEX_NAME = 'seer-supplement-index.json'


def build_index(
    database: Path,
    sha256: str,
    manifest: Path | None,
    supplement: Path,
    base_url: str,
    *,
    mapping_index: Path | None = None,
) -> bytes:
    version = database_version(database, sha256)
    require(supplement.stat().st_size <= LIMIT, 'Oversized pet supplement')
    raw = supplement.read_bytes()
    data = json.loads(raw)
    require(
        data['format'] == 'seer-calculator-supplement' and data['version'] == 1,
        'Expected a version 1 pet supplement',
    )
    pet = data['pet']
    pet_id = pet['id']
    portraits: dict[int, str] = {}
    with sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True) as db:
        require(
            db.execute(
                'SELECT name, type_id FROM pet WHERE id = ?', (pet_id,)
            ).fetchone()
            == (pet['name'], pet['type_id']),
            'Supplement pet does not match the current catalog',
        )
        stats = pet['base_stats']
        require(
            db.execute(
                'SELECT hp, atk, def, sp_atk, sp_def, spd FROM pet_base_stats WHERE id = ?',
                (pet_id,),
            ).fetchone()
            == tuple(
                stats[key]
                for key in (
                    'hp',
                    'attack',
                    'defense',
                    'special_attack',
                    'special_defense',
                    'speed',
                )
            ),
            'Supplement base stats do not match the current catalog',
        )
        require(
            sorted(
                row[0]
                for row in db.execute(
                    'SELECT soulmark_id FROM petsoulmarklink WHERE pet_id = ?',
                    (pet_id,),
                )
            )
            == sorted(mark['id'] for mark in data['soulmarks']),
            'Supplement soulmark links do not match the current catalog',
        )
        skills = db.execute(
            'SELECT skill_id, learning_level, is_fifth FROM skillinpetorm '
            'WHERE pet_id = ?',
            (pet_id,),
        ).fetchall()
        require(
            sorted(skills)
            == sorted(
                (skill['id'], skill['learning_level'], int(skill['is_fifth']))
                for skill in data['skills']
            ),
            'Supplement skill links do not match the current catalog',
        )
        if manifest is not None:
            portraits = dict(
                db.execute(
                    'SELECT display_id, replacement_sha256 FROM pet_portrait_correction'
                )
            )
    base_url = base_url.rstrip('/')
    items = [
        {
            'pet_id': pet_id,
            'kind': 'pet_data',
            'revision': 'v1',
            'url': f'{base_url}/{supplement.name}',
            'sha256': digest(raw),
        }
    ]
    if manifest is not None:
        revision, manifest_digest = manifest_identity(manifest)
        corrections = json.loads(manifest.read_bytes())['corrections']
        require(
            portraits
            == {row['id']: row['replacement']['sha256'] for row in corrections},
            'Published portrait manifest does not match the embedded current portraits',
        )
        items.extend(
            {
                'pet_id': row['id'],
                'kind': 'portrait',
                'display_id': row['id'],
                'revision': revision,
                'url': f'{base_url}/{manifest.name}',
                'sha256': manifest_digest,
            }
            for row in corrections
        )
    publication = {'database_sha256': sha256, 'config_package_version': version}
    discovery = {}
    if mapping_index is not None:
        mapping = json.loads(mapping_index.read_bytes())
        require(
            mapping['publication'] == publication, 'Mixed portrait discovery generation'
        )
        discovery['portrait_mapping'] = {
            'index_url': f'{base_url}/portrait-mapping-index.json',
            'rules_url': f'{base_url}/portrait-mappings.json',
            'verified_url': f'{base_url}/seerapi-data-verified.sha256',
            'sha256': mapping['mapping']['sha256'],
            'row_count': mapping['mapping']['row_count'],
        }
    return (
        json.dumps(
            {
                'format': 'seer-supplement-index',
                'version': 1,
                'publication': publication,
                **discovery,
                'items': items,
            },
            indent=2,
        )
        + '\n'
    ).encode('ascii')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('database', type=Path)
    parser.add_argument('sha256')
    parser.add_argument('manifest', help='Legacy manifest path, or - for pet data only')
    parser.add_argument('supplement', type=Path)
    parser.add_argument('base_url')
    parser.add_argument('output', type=Path)
    parser.add_argument('--mapping-index', type=Path)
    args = parser.parse_args()
    args.output.write_bytes(
        build_index(
            args.database,
            args.sha256,
            None if args.manifest == '-' else Path(args.manifest),
            args.supplement,
            args.base_url,
            mapping_index=args.mapping_index,
        )
    )


if __name__ == '__main__':
    main()
