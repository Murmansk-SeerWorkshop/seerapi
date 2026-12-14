"""Fail-closed checks for rebinding a v5 portrait publication."""

from email.message import Message
import hashlib
import json
import sys
from types import SimpleNamespace
from urllib.error import HTTPError, URLError

import pytest
import refresh
from refresh import ROOT, check_aliases, check_baseline, source_revision


def test_source_requires_the_official_repository_exact_id_and_pinned_blob():
    commit, blob = 'a' * 40, 'b' * 40
    source = f'Murmansk-SeerWorkshop/seer-unity-assets@{commit}:newseer/assets/art/ui/assets/pet/body/823.png#blob:{blob}'
    assert source_revision(source, 823) == commit
    with pytest.raises(ValueError, match='Missing pinned'):
        source_revision(source, 824)
    with pytest.raises(ValueError, match='Missing pinned'):
        source_revision(source.replace('Murmansk-Seer', 'other-owner'), 823)


def test_shared_model_must_still_be_explicitly_linked():
    rows = [{'id': 15829, 'official_model': {'id': 70}}]
    check_aliases(rows, {15829: 70})
    with pytest.raises(ValueError, match='mapping changed'):
        check_aliases(rows, {15829: 15829})


def test_snapshot_evidence_rejects_new_model_and_donor_bundle(monkeypatch):
    donor_path = f'{refresh.BODY}1287.png'
    paths = {asset: SimpleNamespace(file_hash='geometry') for asset in refresh.GEOMETRY}
    paths[f'{refresh.BODY}1289.png'] = SimpleNamespace(file_hash='target')
    paths[donor_path] = SimpleNamespace(file_hash='donor')
    model_asset = 'Assets/Pets/1289.prefab'
    models = {model_asset: ['model']}
    rows = [
        {
            'id': 1289,
            'official_model': {'id': 1289, 'asset': model_asset},
            'apply_if': {
                'official_portrait_bundle_hash': 'target',
                'model_bundle_hashes': ['model'],
            },
            'replacement': {
                'source': {
                    'package': 'DefaultPackage',
                    'asset': donor_path,
                    'bundle_hash': 'donor',
                }
            },
        }
    ]
    monkeypatch.setattr(refresh, 'package', lambda *_: b'fixture')
    monkeypatch.setattr(
        refresh, 'parse_package_manifest', lambda _: SimpleNamespace(assets=paths)
    )
    monkeypatch.setattr(refresh, 'model_dependencies', lambda *_: models)
    args = (rows, 'current', 'models', {1289: 1289}, 'previous')
    refresh.check_snapshot_evidence(*args)
    paths[donor_path] = SimpleNamespace(file_hash='changed')
    with pytest.raises(ValueError, match='donor bundle changed'):
        refresh.check_snapshot_evidence(*args)
    models[model_asset] = ['changed']
    with pytest.raises(ValueError, match='model bundle changed'):
        refresh.check_snapshot_evidence(*args)


def test_released_manifest_must_match_reviewed_git_rows(tmp_path):
    manifest = json.loads((ROOT / 'manifest.json').read_bytes())
    manifest['corrections'].pop()
    path = tmp_path / 'manifest.json'
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='reviewed Git rules'):
        check_baseline(tmp_path / 'unused.sqlite', path, 'a' * 40)


@pytest.mark.parametrize(
    ('error', 'expected_attempts'),
    [
        (URLError(TimeoutError()), 3),
        (HTTPError('https://example.test', 404, 'Not found', Message(), None), 1),
    ],
)
def test_only_transient_download_errors_retry(monkeypatch, error, expected_attempts):
    attempts = []

    def fail(*_args, **_kwargs):
        attempts.append(True)
        raise error

    monkeypatch.setattr(refresh, 'urlopen', fail)
    monkeypatch.setattr(refresh, 'sleep', lambda _: None)
    with pytest.raises(type(error)):
        refresh.download('https://example.test')
    assert len(attempts) == expected_attempts


@pytest.mark.parametrize('version', ['unavailable', '20261210211401'])
def test_cli_portrait_failure_disables_all_but_bad_game_config_stops(
    monkeypatch, tmp_path, version
):
    config = tmp_path / 'ConfigPackage'
    config.mkdir()
    (config / 'PackageManifest_ConfigPackage_20261210221232.bytes').write_bytes(
        b'manifest'
    )
    raw = b'config'
    h = hashlib.md5(raw).hexdigest()
    (config / h).write_bytes(raw)
    report = tmp_path / 'report.json'
    monkeypatch.setattr(
        sys,
        'argv',
        [
            'refresh',
            '--config-version',
            '20261210221232',
            '--default-version',
            '20261210223319',
            '--model-version',
            version,
            '--report',
            str(report),
            '--package-cache',
            str(tmp_path),
        ],
    )
    monkeypatch.setattr(
        refresh,
        'parse_package_manifest',
        lambda *_: SimpleNamespace(
            bundles=[
                SimpleNamespace(
                    name='pgame_configs_bytes', file_size=len(raw), file_hash=h
                )
            ]
        ),
    )
    monkeypatch.setattr(
        refresh, 'extract_text_assets', lambda *_: {'monsters.bytes': b''}
    )
    monkeypatch.setattr(
        refresh,
        'MonstersParser',
        lambda: SimpleNamespace(parse=lambda _: {'monsters': {'monster': []}}),
    )

    def missing(*_):
        raise FileNotFoundError('historical package')

    monkeypatch.setattr(refresh, 'package', missing)
    refresh.main()
    data = json.loads(report.read_bytes())
    assert data['active_ids'] == []
    assert data['results']
    expected = 'unavailable' if version == 'unavailable' else 'historical package'
    assert all(
        r['status'] == 'disabled' and expected in r['reason'] for r in data['results']
    )
    (config / h).write_bytes(b'bad')
    with pytest.raises(ValueError, match='integrity'):
        refresh.main()
    assert not report.exists()
