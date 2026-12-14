import hashlib
import json
from pathlib import Path

import pytest

from solaris.parse import snapshot


class ExampleParser:
    @classmethod
    def source_config_filename(cls) -> str:
        return 'example.bytes'

    @classmethod
    def parsed_config_filename(cls) -> str:
        return 'example.json'

    def parse(self, data):
        return json.loads(data)


@pytest.fixture
def setup_snapshot(monkeypatch, tmp_path):
    monkeypatch.setattr(snapshot, 'import_parser_classes', lambda: [ExampleParser])
    output = tmp_path / 'unity'
    output.mkdir()
    for name, data in {
        '.version': 'old',
        '.somua-version': 'old',
        '.parser-revision': 'old',
        'example.json': '{}',
        'fork-only.json': 'keep',
    }.items():
        (output / name).write_text(data)
    return output


def publish(output, data):
    snapshot.publish_unity_snapshot(
        data, output, version='20261113190033', parser_revision='a' * 40
    )


def test_complete_snapshot_updates_markers_and_preserves_fork_files(setup_snapshot):
    parsed = snapshot.parse_unity_snapshot({'example.bytes': b'{"data":[]}'})
    publish(setup_snapshot, parsed)
    assert (setup_snapshot / 'fork-only.json').read_text() == 'keep'
    assert json.loads((setup_snapshot / 'example.json').read_text()) == {'data': []}
    assert (setup_snapshot / '.version').read_text().strip() == '20261113190033'
    assert (setup_snapshot / '.somua-version').read_text() == (
        setup_snapshot / '.version'
    ).read_text()
    assert (setup_snapshot / '.parser-revision').read_text().strip() == 'a' * 40


@pytest.mark.parametrize(
    'assets', [{}, {'example.bytes': b'broken'}, {'example.bytes': b'{"value":NaN}'}]
)
def test_parse_failure_does_not_touch_live_outputs(setup_snapshot, assets):
    before = {p.name: p.read_bytes() for p in setup_snapshot.iterdir()}
    with pytest.raises(ValueError, match='Unity snapshot'):
        snapshot.parse_unity_snapshot(assets)
    assert before == {p.name: p.read_bytes() for p in setup_snapshot.iterdir()}


@pytest.mark.parametrize(
    'data', [{}, {'gems.json': {}}, {'example.json': {'bad': object()}}]
)
def test_partial_or_invalid_export_cannot_advance_versions(setup_snapshot, data):
    with pytest.raises((ValueError, TypeError)):
        publish(setup_snapshot, data)
    assert (setup_snapshot / '.version').read_text() == 'old'
    assert (setup_snapshot / 'example.json').read_text() == '{}'


def test_failed_directory_promotion_restores_old_snapshot(setup_snapshot, monkeypatch):
    original = Path.rename

    def rename(path, target):
        if path.name == 'candidate':
            raise OSError('promotion failed')
        return original(path, target)

    monkeypatch.setattr(Path, 'rename', rename)
    with pytest.raises(OSError, match='promotion failed'):
        publish(setup_snapshot, {'example.json': {'data': []}})
    assert (setup_snapshot / '.version').read_text() == 'old'
    assert (setup_snapshot / 'fork-only.json').read_text() == 'keep'


@pytest.mark.parametrize('name', ['../escape', '.version', 'example.json'])
def test_extras_cannot_escape_or_override_required_outputs(setup_snapshot, name):
    with pytest.raises(ValueError, match=r'Snapshot filenames|Extra snapshot'):
        snapshot.publish_unity_snapshot(
            {'example.json': {}},
            setup_snapshot,
            version='20261113190033',
            parser_revision='a' * 40,
            extra_files={name: b'bad'},
        )
    assert (setup_snapshot / '.version').read_text() == 'old'


def test_current_inventory_always_includes_every_somua_table_and_gems():
    sources = snapshot.required_unity_sources()
    assert 'gems.bytes' in sources
    assert {
        name.removesuffix('.json') + '.bytes' for name in snapshot.SOMUA_RESOURCES
    } <= sources
    assert len(sources) > 294
    assert 'SomuaFilterConfig.bytes' in sources


def test_verified_inventory_retirement_removes_stale_outputs(
    setup_snapshot, monkeypatch
):
    bundle = b'verified test bundle'

    class RetiredParser(ExampleParser):
        @classmethod
        def source_config_filename(cls):
            return 'autocardEffect.bytes'

        @classmethod
        def parsed_config_filename(cls):
            return 'autocardEffect.json'

    monkeypatch.setattr(
        snapshot, 'import_parser_classes', lambda: [ExampleParser, RetiredParser]
    )
    stale = setup_snapshot / 'autocardEffect.json'
    stale.write_text('old data')
    book = setup_snapshot / 'autoCardbook.json'
    book.write_text('old data')
    assets = dict.fromkeys(snapshot.CRITICAL_TABLES, b'irrelevant')
    assets['example.bytes'] = b'{"data":[]}'
    with pytest.raises(ValueError, match='missing required'):
        snapshot.parse_unity_snapshot(assets)
    with pytest.raises(ValueError, match=r'example\.bytes'):
        snapshot.parse_unity_snapshot(
            {k: v for k, v in assets.items() if k != 'example.bytes'},
            bundle_data=bundle,
            complete_inventory=True,
        )
    with pytest.raises(ValueError, match='partially present'):
        snapshot.parse_unity_snapshot(
            {**assets, 'autocardEffect.bytes': b'{}'},
            bundle_data=bundle,
            complete_inventory=True,
        )
    parsed = snapshot.parse_unity_snapshot(
        assets, bundle_data=bundle, complete_inventory=True
    )
    with pytest.raises(ValueError, match='Incomplete'):
        publish(setup_snapshot, dict(parsed))
    with pytest.raises(ValueError, match='Extra snapshot'):
        snapshot.publish_unity_snapshot(
            parsed,
            setup_snapshot,
            version='20261211145553',
            parser_revision='a' * 40,
            extra_files={'autocardEffect.json': b'old'},
        )
    snapshot.publish_unity_snapshot(
        parsed,
        setup_snapshot,
        version='20261211145553',
        parser_revision='a' * 40,
    )
    assert not stale.exists()
    assert not book.exists()
    assert (setup_snapshot / 'fork-only.json').read_text() == 'keep'
    assert 'autocardEffect.bytes' in snapshot.required_unity_sources()


def test_complete_inventory_contract_and_historical_wiki(monkeypatch):
    assets = dict.fromkeys(snapshot.CRITICAL_TABLES, b'x')
    assert (
        snapshot._inventory_retired_sources(assets, b'new package')
        == snapshot.LEGACY_TABLES
    )
    for count in (1, 2, 3):
        with pytest.raises(ValueError, match='partially present'):
            snapshot._inventory_retired_sources(
                {
                    **assets,
                    **dict.fromkeys(sorted(snapshot.LEGACY_TABLES)[:count], b'x'),
                },
                b'new',
            )
    for missing in snapshot.CRITICAL_TABLES:
        with pytest.raises(ValueError, match='critical'):
            snapshot._inventory_retired_sources(
                {k: v for k, v in assets.items() if k != missing}, b'new'
            )
    legacy = {**assets, **dict.fromkeys(snapshot.LEGACY_TABLES, b'x')}
    assert snapshot._inventory_retired_sources(legacy, b'historical') == frozenset()
    legacy.pop('autoCardBuffWiki.bytes')
    with pytest.raises(ValueError, match='critical'):
        snapshot._inventory_retired_sources(legacy, b'unknown')
    monkeypatch.setattr(
        snapshot, '_HISTORICAL_BUNDLE_SHA256', hashlib.sha256(b'historical').hexdigest()
    )
    assert snapshot._inventory_retired_sources(legacy, b'historical') == frozenset()
    legacy.pop('moves.bytes')
    with pytest.raises(ValueError, match='critical'):
        snapshot._inventory_retired_sources(legacy, b'historical')


def test_present_legacy_source_is_still_parsed(setup_snapshot, monkeypatch):
    class LegacyParser(ExampleParser):
        @classmethod
        def source_config_filename(cls):
            return 'autocardCondition.bytes'

        @classmethod
        def parsed_config_filename(cls):
            return 'autocardCondition.json'

    monkeypatch.setattr(snapshot, 'import_parser_classes', lambda: [LegacyParser])
    assert snapshot.parse_unity_snapshot(
        {'autocardCondition.bytes': b'{"data":[1]}'}
    ) == {'autocardCondition.json': {'data': [1]}}
    with pytest.raises(ValueError, match='parse/validate failed'):
        snapshot.parse_unity_snapshot({'autocardCondition.bytes': b'invalid'})


def test_complete_legacy_inventory_parses_present_sources(setup_snapshot, monkeypatch):
    class LegacyParser(ExampleParser):
        @classmethod
        def source_config_filename(cls):
            return 'autocardCondition.bytes'

        @classmethod
        def parsed_config_filename(cls):
            return 'autocardCondition.json'

    monkeypatch.setattr(snapshot, 'import_parser_classes', lambda: [LegacyParser])
    assets = dict.fromkeys(snapshot.CRITICAL_TABLES | snapshot.LEGACY_TABLES, b'{}')
    assets['autocardCondition.bytes'] = b'{"data":[1]}'
    parsed = snapshot.parse_unity_snapshot(
        assets, bundle_data=b'new', complete_inventory=True
    )
    assert parsed['autocardCondition.json'] == {'data': [1]}
    (setup_snapshot / 'autoCardbook.json').write_text('stale')
    publish(setup_snapshot, parsed)
    assert not (setup_snapshot / 'autoCardbook.json').exists()
    assets['autocardCondition.bytes'] = b'bad'
    with pytest.raises(ValueError, match='parse/validate failed'):
        snapshot.parse_unity_snapshot(
            assets, bundle_data=b'new', complete_inventory=True
        )
