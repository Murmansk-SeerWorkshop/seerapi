import json
from pathlib import Path
import subprocess

import pytest

from scripts import extract_effect_definition_lineage as lineage


def xml(*rows):
    from xml.etree.ElementTree import Element, SubElement, tostring

    root = Element('root')
    for row in rows:
        SubElement(root, 'item', row)
    return tostring(root, encoding='utf-8')


def test_full_table_uniqueness_and_exact_match():
    g = {'id': '3', 'kinddes': 'Gate', 'desc': 'Complete definition', 'monster': '8,9'}
    s = {'id': '4', 'dec': 'Gate', 'Des': 'Complete definition', 'className': '*'}
    assert lineage.extract_rows(xml(g), xml(s)) == [
        {
            'glossary_id': 3,
            'pet_id': 8,
            'status_id': 4,
            'name': 'Gate',
            'definition': 'Complete definition',
        },
        {
            'glossary_id': 3,
            'pet_id': 9,
            'status_id': 4,
            'name': 'Gate',
            'definition': 'Complete definition',
        },
    ]
    assert not lineage.extract_rows(xml(g, {**g, 'id': '5', 'monster': ''}), xml(s))
    assert not lineage.extract_rows(xml(g), xml(s, {**s, 'id': '5', 'dec': 'Other'}))
    assert not lineage.extract_rows(xml(g), xml({**s, 'Des': 'Complete definition '}))
    assert not lineage.extract_rows(xml({**g, 'desc': ''}), xml({**s, 'Des': ''}))


@pytest.mark.parametrize(
    'field', ['spDes', 'SpDes', 'spicon', 'sptips', 'showmonster', 'frame', 'showtime']
)
def test_rejects_status_restrictions(field):
    g = {'id': '3', 'kinddes': 'Gate', 'desc': 'Definition', 'monster': '8'}
    s = {'id': '4', 'dec': 'Gate', 'Des': 'Definition', 'className': '*', field: '1'}
    assert not lineage.extract_rows(xml(g), xml(s))


@pytest.mark.parametrize('scope', ['', '0', '8,0', '8,8', '8, 9', '8_9'])
def test_rejects_invalid_scope(scope):
    g = {'id': '3', 'kinddes': 'Gate', 'desc': 'Definition', 'monster': scope}
    s = {'id': '4', 'dec': 'Gate', 'Des': 'Definition', 'className': '*'}
    assert not lineage.extract_rows(xml(g), xml(s))


def test_special_class_is_not_unrestricted():
    g = {'id': '3', 'kinddes': 'Gate', 'desc': 'Definition', 'monster': '8'}
    s = {'id': '4', 'dec': 'Gate', 'Des': 'Definition', 'className': 'SignBuffView_4'}
    assert not lineage.extract_rows(xml(g), xml(s))


def test_verified_sources_reject_tampering(monkeypatch):
    objects = [b'bad commit', b'bad content']
    monkeypatch.setattr(subprocess, 'check_output', lambda *_args: objects.pop(0))
    with pytest.raises(ValueError, match='commit'):
        lineage.verified_sources(Path('.'))
    objects[:] = [lineage.COMMIT.encode(), b'bad content']
    with pytest.raises(ValueError, match='hash mismatch'):
        lineage.verified_sources(Path('.'))


def test_packaged_artifact_shape():
    from importlib.resources import files

    data = (
        files('solaris.analyze.output')
        .joinpath('data/effect_definition_lineage_flash_41199aa.json')
        .read_text(encoding='utf-8')
    )
    document = json.loads(data)
    assert document['origin'] == {'commit': lineage.COMMIT, 'files': lineage.FILES}
    assert document['rows']
    assert all(
        set(row) == {'glossary_id', 'pet_id', 'status_id', 'name', 'definition'}
        for row in document['rows']
    )
