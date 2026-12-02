from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
from typing import Any, cast

import pytest

from solaris.analyze.base import DataImportConfig, DataLoader
from solaris.analyze.settings import DataSourceDirSettings
from solaris.analyze.source_references import official_pet_ids
from solaris.analyze.source_supplements import (
    _move,
    apply_reviewed_pet_supplements,
    reviewed_pet_supplements,
)


def test_snapshot_has_real_ids_full_learnset_and_verified_stats():
    (item,) = reviewed_pet_supplements()
    assert item['pet_id'] == 4543
    assert (
        item['provenance']['snapshot_commit']
        == '6b739dd661f68807cc3710159ba510c5ff1cfd2f'
    )
    assert len(item['moves']) == 17
    assert {r['ID'] for r in item['moves']} == {
        10047,
        22660,
        14897,
        10313,
        14935,
        36798,
        22662,
        14898,
        22637,
        22053,
        24558,
        36799,
        28411,
        36800,
        28412,
        36801,
        36802,
    }
    assert item['monster']['HP'] == 165
    assert (
        sum(item['monster'][k] for k in ('HP', 'Atk', 'Def', 'SpAtk', 'SpDef', 'Spd'))
        == 725
    )
    assert item['soulmarks'][0]['Id'] == 1753
    assert item['soulmarks'][0]['effectId'] == 2145
    assert item['soulmarks'][0]['iconId'] == 1730


def test_regular_monster_and_book_identity_are_restored_without_display_flags():
    document = {'monsters': {'monster': []}}
    for _ in range(2):
        apply_reviewed_pet_supplements('unity', 'monsters.json', document)
    (pet,) = document['monsters']['monster']
    assert pet['id'] == 4543
    assert pet['def_name'] == '九青'
    assert pet['type'] == 100
    assert pet['gender'] == 2
    assert len(pet['learnable_moves']['move']) == 16
    assert pet['extra_moves']['move'] == [{'id': 36802, 'learning_lv': 76}]
    assert set(pet) >= {'hp', 'atk', 'def', 'sp_atk', 'sp_def', 'spd'}
    assert not any('histor' in key for key in pet)
    assert official_pet_ids(document, [4543]) == {4543}
    book = {'root': {'Monster': []}}
    apply_reviewed_pet_supplements('flash', 'config.xml.PetBookXMLInfo.xml', book)
    assert book['root']['Monster'][0]['Height'] == 162
    assert book['root']['Monster'][0]['Weight'] == 56


def test_existing_official_skill_values_are_not_replaced_by_old_snapshot():
    row = {'id': 36798, 'name': '生尘眷盼', 'power': 999}
    document = {'root': {'moves': {'move': [row]}}}
    for _ in range(2):
        apply_reviewed_pet_supplements('unity', 'moves.json', document)
    assert document['root']['moves']['move'][0] == row
    assert len(document['root']['moves']['move']) == 17
    assert len({r['id'] for r in document['root']['moves']['move']}) == 17


def test_supplement_cannot_steal_a_reused_live_identifier():
    document = {'monsters': {'monster': [{'id': 4543, 'def_name': 'different pet'}]}}
    with pytest.raises(ValueError, match='ID reused'):
        apply_reviewed_pet_supplements('unity', 'monsters.json', document)


def test_live_soulmark_identity_and_text_win():
    current = {'id': 1753, 'pet_id': [4543], 'tips': 'new official text'}
    document = {'root': {'effect': [current]}}
    apply_reviewed_pet_supplements('unity', 'effectIcon.json', document)
    assert document['root']['effect'] == [current]
    bad = {'root': {'effect': [{'id': 1753, 'pet_id': [3954], 'tips': 'different'}]}}
    with pytest.raises(ValueError, match='soulmark identity differs'):
        apply_reviewed_pet_supplements('unity', 'effectIcon.json', bad)


def test_effect_parameters_preserve_zero_and_negative_values():
    raw = deepcopy(reviewed_pet_supplements()[0]['moves'][0])
    raw['SideEffectArg'] = '0 -1 100'
    assert _move(raw)['side_effect_arg'] == [0, -1, 100]


def test_raw_flash_record_provides_actual_required_values():
    document = {'Monsters': {'Monster': []}}
    apply_reviewed_pet_supplements('flash', 'config.xml.PetXMLInfo.xml', document)
    (raw,) = document['Monsters']['Monster']
    assert raw['YieldingExp'] == 140
    assert raw['CatchRate'] == 0
    assert raw['YieldingEV'] == '0 0 0 0 0 0'
    assert raw['Resist'] == 1


def test_standard_loader_applies_supplement_without_rewriting_source(
    tmp_path, monkeypatch
):
    source = tmp_path / 'unity' / 'monsters.json'
    source.parent.mkdir()
    raw = json.dumps({'monsters': {'monster': []}})
    source.write_text(raw, encoding='utf-8')
    monkeypatch.setattr(
        DataImportConfig,
        'SOURCE_DIR_SETTINGS',
        DataSourceDirSettings(BASE_DIR=tmp_path),
    )

    class Loader(DataLoader):
        @classmethod
        def get_data_import_config(cls):
            return DataImportConfig(unity_paths=('monsters.json',))

    loader = Loader()
    data = cast(dict[str, Any], loader.data)
    assert data['unity']['monsters.json']['monsters']['monster'][0]['id'] == 4543
    assert source.read_text(encoding='utf-8') == raw


@pytest.mark.parametrize('corruption', ['digest', 'learnset', 'owner', 'stats'])
def test_reviewed_catalog_rejects_corruption(tmp_path, monkeypatch, corruption):
    item = deepcopy(reviewed_pet_supplements()[0])
    if corruption == 'learnset':
        item['moves'].pop()
    elif corruption == 'owner':
        item['soulmarks'][0]['petId'] = 3954
    elif corruption == 'stats':
        item['monster']['HP'] = 140
    if corruption == 'digest':
        item['records_sha256'] = 'corrupt'
    else:
        payload = {
            k: item[k]
            for k in ('monster', 'book', 'moves', 'soulmarks', 'effect_templates')
        }
        item['records_sha256'] = sha256(
            json.dumps(
                payload, ensure_ascii=False, sort_keys=True, separators=(',', ':')
            ).encode()
        ).hexdigest()
    directory = tmp_path / 'analyze/data/pet_supplements'
    directory.mkdir(parents=True)
    (directory / '4543.json').write_text(json.dumps(item), encoding='utf-8')
    monkeypatch.setattr(
        'solaris.analyze.source_supplements.files', lambda package: tmp_path
    )
    with pytest.raises(
        ValueError, match=r'Invalid reviewed|Incomplete reviewed|Supplement'
    ):
        reviewed_pet_supplements()
