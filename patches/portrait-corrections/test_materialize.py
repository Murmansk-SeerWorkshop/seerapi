"""Offline tests for the portrait snapshot materializer.

The fixtures build a throwaway bare git repository with ``git hash-object`` /
``git mktree`` / ``git commit-tree`` and generated PNG bodies, so these tests
never touch the network or a real asset checkout.
"""

from __future__ import annotations

from email.message import Message
import io
import json
import os
from pathlib import Path
import subprocess

import materialize
from PIL import Image
import pytest

BODY = materialize.BODY
DESKTOP_PREFIX = materialize.DESKTOP_ASSET_PREFIX
LEGACY_PREFIX = materialize.LEGACY_URL_PREFIX
DEFAULT_MANIFEST = '20261204160735'
PET_ANIM_MANIFEST = '20261203212642'
MODEL_HASHES = ['a' * 32, 'b' * 32, 'c' * 32]
WRONG_BUNDLE = 'e73d52e0e924dbfba95e2ff53b68df08'
DESKTOP_BUNDLE = 'f3b5c4722c4f46b2ebc49b2493a84929'
GIT_ENV = {
    'GIT_AUTHOR_NAME': 'fixture',
    'GIT_AUTHOR_EMAIL': 'fixture@example.invalid',
    'GIT_COMMITTER_NAME': 'fixture',
    'GIT_COMMITTER_EMAIL': 'fixture@example.invalid',
    'GIT_AUTHOR_DATE': '2026-01-01T00:00:00+0000',
    'GIT_COMMITTER_DATE': '2026-01-01T00:00:00+0000',
}


def png_bytes(color: tuple[int, int, int, int], size=(4, 4), compress_level=6) -> bytes:
    image = Image.new('RGBA', size, color)
    buffer = io.BytesIO()
    image.save(buffer, format='PNG', compress_level=compress_level)
    return bytes(buffer.getvalue())


def sprite(seed: int, *, size=(4, 4), level=6) -> bytes:
    color = (seed % 251, (seed * 7) % 251, (seed * 13) % 251, 255)
    return png_bytes(color, size, level)


def reencode(data: bytes, *, level=1) -> bytes:
    """Return the same pixels encoded differently (simulates an official re-encode)."""
    with Image.open(io.BytesIO(data)) as image:
        buffer = io.BytesIO()
        image.save(buffer, format='PNG', compress_level=level)
    return bytes(buffer.getvalue())


def git(repository: Path, *arguments: str, stdin: bytes | None = None) -> bytes:
    result = subprocess.run(
        ['git', *arguments],
        cwd=str(repository),
        input=stdin,
        capture_output=True,
        env={**os.environ, **GIT_ENV},
        check=False,
    )
    if result.returncode != 0:
        raise AssertionError(result.stderr.decode('utf-8', 'replace'))
    return result.stdout


def init_bare(repository: Path) -> None:
    repository.mkdir(parents=True)
    subprocess.run(
        ['git', 'init', '--bare', '--quiet', str(repository)],
        check=True,
        capture_output=True,
    )


def write_blob(repository: Path, data: bytes) -> str:
    return git(repository, 'hash-object', '-w', '--stdin', stdin=data).decode().strip()


def write_tree(repository: Path, node: dict) -> str:
    lines = []
    for name, child in sorted(node.items()):
        if isinstance(child, dict):
            lines.append(f'040000 tree {write_tree(repository, child)}\t{name}\n')
        else:
            lines.append(f'100644 blob {child}\t{name}\n')
    return git(repository, 'mktree', stdin=''.join(lines).encode()).decode().strip()


def make_tree(repository: Path, files: dict[str, bytes]) -> str:
    root: dict = {}
    for path, data in files.items():
        node = root
        parts = path.split('/')
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = write_blob(repository, data)
    return write_tree(repository, root)


def make_documents(specs: list[dict]) -> tuple[dict, dict]:
    corrections = []
    verified = []
    for spec in specs:
        rule_id = spec['id']
        kind = spec['type']
        source_id = spec['source_id']
        donor = spec['donor']
        if kind == 'desktop_reciprocal_swap':
            replacement = spec.get('replacement') or reencode(donor)
            source = {
                'package': 'DefaultPackage',
                'asset': f'{DESKTOP_PREFIX}{source_id}.png',
                'version': DEFAULT_MANIFEST,
                'bundle_hash': DESKTOP_BUNDLE,
                'original_png_sha256': materialize.sha256_of(replacement),
            }
        else:
            replacement = donor
            source = {
                'url': f'{LEGACY_PREFIX}{source_id}.png',
                'original_png_sha256': materialize.sha256_of(replacement),
            }
        replacement_pixels = materialize.png_pixels(replacement, 'fixture replacement')
        replacement_block = {
            'path': f'portraits/{rule_id}.png',
            'sha256': materialize.sha256_of(replacement),
            'pixels_sha256': replacement_pixels,
            'source_id': source_id,
            'type': kind,
            'source': source,
        }

        target = spec.get('target')
        if target is None:
            evidence_target = sprite(9000 + rule_id)
        else:
            evidence_target = spec.get('evidence_target') or target
            try:
                materialize.png_pixels(evidence_target, 'fixture target')
            except ValueError:
                evidence_target = sprite(9000 + rule_id)
        apply_pixels = materialize.png_pixels(evidence_target, 'fixture target')
        original_block = {
            'path': f'{rule_id}/{apply_pixels}.png',
            'version': DEFAULT_MANIFEST,
            'bundle': WRONG_BUNDLE,
            'pixels_sha256': apply_pixels,
            'bundle_hash': WRONG_BUNDLE,
            'sha256': materialize.sha256_of(evidence_target),
        }
        model = {
            'id': source_id,
            'asset': f'Assets/Pets/{source_id}.prefab',
            'hashes': list(MODEL_HASHES),
        }
        corrections.append(
            {
                'id': rule_id,
                'name': f'pet {rule_id}',
                'replacement': replacement_block,
                'apply_if': {
                    'official_portrait_pixels_sha256': apply_pixels,
                    'official_portrait_bundle_hash': WRONG_BUNDLE,
                    'model_bundle_hashes': list(MODEL_HASHES),
                },
                'official_model': model,
                'projection': {
                    'width': 96,
                    'left': 0.0,
                    'top': 0.0,
                    'official_mirror': False,
                    'pixels_sha256': replacement_pixels,
                },
                'projection_evidence': 'fixture',
            }
        )
        verified.append(
            {
                'id': rule_id,
                'name': f'pet {rule_id}',
                'original': original_block,
                'replacement': {
                    **replacement_block,
                    'input_path': f'input/{rule_id}.png',
                },
                'model': model,
                'model_frame': {
                    'path': f'model/{rule_id}.png',
                    'model_path': model['asset'],
                },
                'verification': 'fixture',
            }
        )
    reference = {
        'DefaultPackage': DEFAULT_MANIFEST,
        'PetAnimPackage': PET_ANIM_MANIFEST,
    }
    manifest = {
        'format': 'seer-portrait-calibration-patch',
        'version': 3,
        'reference_manifests': reference,
        'corrections': corrections,
    }
    evidence = {'reference_manifests': reference, 'verified': verified}
    return manifest, evidence


def build_fixture(tmp_path: Path, specs: list[dict], *, use_git: bool = True):
    rules_dir = tmp_path / 'rules'
    rules_dir.mkdir()
    manifest, evidence = make_documents(specs)
    (rules_dir / 'manifest.json').write_text(
        json.dumps(manifest, indent=2) + '\n', encoding='utf-8'
    )
    (rules_dir / 'evidence.json').write_text(
        json.dumps(evidence, indent=2) + '\n', encoding='utf-8'
    )

    files: dict[str, bytes] = {}
    for spec in specs:
        if spec.get('target') is not None:
            files[f'{BODY}/{spec["id"]}.png'] = spec['target']
        if spec['type'] == 'desktop_reciprocal_swap':
            files[f'{BODY}/{spec["source_id"]}.png'] = spec['donor']

    if use_git:
        repository = tmp_path / 'assets.git'
        init_bare(repository)
        tree = make_tree(repository, files)
        revision = (
            git(repository, 'commit-tree', tree, '-m', 'fixture').decode().strip()
        )
        return repository, revision, rules_dir
    tree_dir = tmp_path / 'assets'
    for path, data in files.items():
        target = tree_dir / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return tree_dir, 'a' * 40, rules_dir


def run_build(
    tmp_path: Path,
    specs: list[dict],
    *,
    use_git: bool = True,
    offline: bool = False,
    output=None,
):
    repository, revision, rules_dir = build_fixture(tmp_path, specs, use_git=use_git)
    output = output or (tmp_path / 'baked')
    result = materialize.build(
        rules_dir=rules_dir,
        assets=repository,
        revision=revision,
        output=output,
        offline=offline,
    )
    return result, output, rules_dir, revision


def read_document(output: Path) -> dict:
    return json.loads((output / 'portrait-assets.json').read_text(encoding='utf-8'))


def read_report(output: Path) -> dict:
    return json.loads((output / 'report.json').read_text(encoding='utf-8'))


def read_index(output: Path) -> dict:
    return json.loads((output / 'index.json').read_text(encoding='utf-8'))


def snapshot(directory: Path) -> dict[str, bytes]:
    return {
        path.relative_to(directory).as_posix(): path.read_bytes()
        for path in sorted(directory.rglob('*'))
        if path.is_file()
    }


def swap_specs() -> list[dict]:
    # Real reciprocal swaps: body/<id> holds the wrong official portrait and its
    # sibling body/<source_id> holds the art <id> needs.
    return [
        {
            'id': 1289,
            'type': 'desktop_reciprocal_swap',
            'source_id': 1287,
            'donor': sprite(7002),
            'target': sprite(7001),
        },
        {
            'id': 1287,
            'type': 'desktop_reciprocal_swap',
            'source_id': 1289,
            'donor': sprite(7001),
            'target': sprite(7002),
        },
    ]


def test_desktop_swap_carries_donor_bytes(tmp_path: Path) -> None:
    specs = swap_specs()
    result, output, _rules, revision = run_build(tmp_path, specs)

    assert result['corrected'] == 2
    assert result['already_correct'] == 0
    assert result['missing_target'] == 0
    assert result['new_objects'] == 0

    document = read_document(output)
    assert document['format'] == 'seer-portrait-assets/1'
    assert document['snapshot'] == {
        'repository': 'Murmansk-SeerWorkshop/seer-unity-assets',
        'ref': None,
        'revision': None,
        'tree': None,
    }
    assert document['source'] == {
        'config': DEFAULT_MANIFEST,
        'base_revision': revision,
    }
    assert list(document['entries']) == ['1287', '1289']

    donor = sprite(7002)
    entry = document['entries']['1289']
    assert entry['path'] == f'{BODY}/1289.png'
    assert entry['blob_sha1'] == materialize.blob_sha1(donor)
    assert entry['sha256'] == materialize.sha256_of(donor)
    assert entry['pixels_sha256'] == materialize.png_pixels(donor, 'donor')
    assert entry['rule'] == 'desktop_reciprocal_swap'
    assert entry['donor']['id'] == 1287
    assert entry['donor']['sha256'] == materialize.sha256_of(donor)

    # The donor bytes are copied verbatim: no re-encoding.
    assert (output / 'body/1289.png').read_bytes() == donor
    assert (output / 'body/1287.png').read_bytes() == sprite(7001)

    index = read_index(output)
    assert index['new_objects'] == []
    assert len(index['reused_objects']) == 2
    assert {entry['new_object'] for entry in index['changed']} == {False}


def test_already_correct_writes_no_entry(tmp_path: Path) -> None:
    donor = sprite(1287)
    specs = [
        {
            'id': 1289,
            'type': 'desktop_reciprocal_swap',
            'source_id': 1287,
            'donor': donor,
            'target': donor,
            'evidence_target': sprite(7001),
        }
    ]
    result, output, _rules, _revision = run_build(tmp_path, specs)

    assert result['corrected'] == 0
    assert result['already_correct'] == 1
    assert read_document(output)['entries'] == {}
    assert read_report(output)['entries'][0]['decision'] == 'already_correct'
    assert not (output / 'body/1289.png').exists()
    assert read_index(output)['changed'] == []


def test_changed_apply_if_pixels_is_skipped(tmp_path: Path) -> None:
    specs = [
        {
            'id': 1289,
            'type': 'desktop_reciprocal_swap',
            'source_id': 1287,
            'donor': sprite(1287),
            'target': sprite(7001),
            'evidence_target': sprite(7003),
        }
    ]
    result, output, _rules, _revision = run_build(tmp_path, specs)

    assert result['skipped'] == 1
    assert read_document(output)['entries'] == {}
    entry = read_report(output)['entries'][0]
    assert entry['decision'] == 'skipped'
    assert 're-audit 1289' in entry['reason']
    assert not (output / 'body/1289.png').exists()


def test_historical_byte_drift_is_accepted(tmp_path: Path) -> None:
    original = sprite(7001)
    specs = [
        {
            'id': 1289,
            'type': 'desktop_reciprocal_swap',
            'source_id': 1287,
            'donor': sprite(7002),
            'target': reencode(original),
            'evidence_target': original,
        }
    ]
    result, output, _rules, _revision = run_build(tmp_path, specs)

    assert result['corrected'] == 1
    assert read_report(output)['entries'][0]['decision'] == 'corrected'
    # The current donor bytes are written, not the historical evidence bytes.
    assert (output / 'body/1289.png').read_bytes() == sprite(7002)


def test_corrupt_official_portrait_is_skipped(tmp_path: Path) -> None:
    specs = [
        {
            'id': 1289,
            'type': 'desktop_reciprocal_swap',
            'source_id': 1287,
            'donor': sprite(1287),
            'target': b'not a png',
        }
    ]
    result, output, _rules, _revision = run_build(tmp_path, specs)

    assert result['skipped'] == 1
    entry = read_report(output)['entries'][0]
    assert 'not a decodable PNG' in entry['reason']
    assert read_document(output)['entries'] == {}


def test_donor_pixel_mismatch_aborts(tmp_path: Path) -> None:
    specs = [
        {
            'id': 1289,
            'type': 'desktop_reciprocal_swap',
            'source_id': 1287,
            'donor': sprite(1287),
            'replacement': sprite(8001),
            'target': sprite(7001),
        }
    ]
    repository, revision, rules_dir = build_fixture(tmp_path, specs)
    output = tmp_path / 'baked'
    with pytest.raises(ValueError, match='desktop donor pixels changed'):
        materialize.build(
            rules_dir=rules_dir,
            assets=repository,
            revision=revision,
            output=output,
        )
    assert not output.exists()


def test_h5_missing_target_is_synthesized(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h5 = sprite(70, size=(6, 6))
    specs = [
        {
            'id': 15829,
            'type': 'official_legacy_shared_model',
            'source_id': 70,
            'donor': h5,
            'target': None,
        }
    ]
    monkeypatch.setattr(materialize, 'fetch', lambda url: h5)
    result, output, _rules, _revision = run_build(tmp_path, specs)

    assert result['corrected'] == 1
    assert result['missing_target'] == 1
    assert result['new_objects'] == 1
    document = read_document(output)
    assert list(document['entries']) == ['15829']
    entry = document['entries']['15829']
    assert entry['path'] == f'{BODY}/15829.png'
    assert entry['rule'] == 'official_legacy_shared_model'
    assert entry['donor']['id'] == 70
    assert (output / 'body/15829.png').read_bytes() == h5

    report_entry = read_report(output)['entries'][0]
    assert report_entry['target'] == 'missing'
    assert report_entry['probed'] == [f'{BODY}/15829.png', f'{LEGACY_PREFIX}70.png']
    assert report_entry['evidence']['original']['sha256']
    assert report_entry['new_object'] is True
    assert read_index(output)['new_objects'] == [
        {'display_id': 15829, 'blob_sha1': materialize.blob_sha1(h5)}
    ]


def test_h5_historical_byte_drift_is_accepted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h5 = sprite(70, size=(6, 6))
    drift = reencode(h5)
    specs = [
        {
            'id': 15829,
            'type': 'official_legacy_shared_model',
            'source_id': 70,
            'donor': h5,
            'target': None,
        }
    ]
    monkeypatch.setattr(materialize, 'fetch', lambda url: drift)
    result, output, _rules, _revision = run_build(tmp_path, specs)

    assert result['corrected'] == 1
    entry = read_document(output)['entries']['15829']
    assert entry['sha256'] == materialize.sha256_of(drift)
    assert (output / 'body/15829.png').read_bytes() == drift


def test_15829_present_is_replaced_in_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h5 = sprite(70, size=(6, 6))
    specs = [
        {
            'id': 15829,
            'type': 'official_legacy_shared_model',
            'source_id': 70,
            'donor': h5,
            'target': sprite(15829),
        }
    ]
    monkeypatch.setattr(materialize, 'fetch', lambda url: h5)
    result, output, _rules, _revision = run_build(tmp_path, specs)

    assert result['corrected'] == 1
    assert result['missing_target'] == 0
    entry = read_document(output)['entries']['15829']
    assert 'target_missing' not in entry
    report_entry = read_report(output)['entries'][0]
    assert report_entry['target'] == 'present'
    assert (output / 'body/15829.png').read_bytes() == h5


def test_offline_refuses_h5_donor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h5 = sprite(70, size=(6, 6))
    specs = [
        {
            'id': 15829,
            'type': 'official_legacy_shared_model',
            'source_id': 70,
            'donor': h5,
            'target': None,
        }
    ]
    repository, revision, rules_dir = build_fixture(tmp_path, specs)

    def forbidden(url: str) -> bytes:
        raise AssertionError('offline run must not fetch')

    monkeypatch.setattr(materialize, 'fetch', forbidden)
    with pytest.raises(ValueError, match='offline'):
        materialize.build(
            rules_dir=rules_dir,
            assets=repository,
            revision=revision,
            output=tmp_path / 'baked',
            offline=True,
        )


def test_missing_target_requires_shared_model(tmp_path: Path) -> None:
    specs = [
        {
            'id': 15829,
            'type': 'official_legacy_own_id',
            'source_id': 15829,
            'donor': sprite(15829),
            'target': None,
        }
    ]
    repository, revision, rules_dir = build_fixture(tmp_path, specs)
    with pytest.raises(ValueError, match='does not share a legacy model'):
        materialize.build(
            rules_dir=rules_dir,
            assets=repository,
            revision=revision,
            output=tmp_path / 'baked',
        )


def test_safe_join_rejects_traversal(tmp_path: Path) -> None:
    for relative in (
        '../evil.png',
        'body/../../evil.png',
        'C:/evil.png',
        'body\\evil.png',
        '/abs.png',
        'body//x.png',
    ):
        with pytest.raises(ValueError, match=r'unsafe output path|output path escapes'):
            materialize.safe_join(tmp_path / 'out', relative)
    assert materialize.safe_join(tmp_path / 'out', 'body/1289.png') == (
        (tmp_path / 'out' / 'body' / '1289.png').resolve()
    )


def test_revision_is_pinned(tmp_path: Path) -> None:
    specs = swap_specs()
    repository, _revision, rules_dir = build_fixture(tmp_path, specs)
    with pytest.raises(ValueError, match='40-hex'):
        materialize.build(
            rules_dir=rules_dir,
            assets=repository,
            revision='main',
            output=tmp_path / 'baked',
        )
    with pytest.raises(RuntimeError):
        materialize.build(
            rules_dir=rules_dir,
            assets=repository,
            revision='0' * 40,
            output=tmp_path / 'baked',
        )


def test_repeated_runs_are_byte_identical(tmp_path: Path) -> None:
    specs = swap_specs()
    repository, revision, rules_dir = build_fixture(tmp_path, specs)
    output = tmp_path / 'baked'
    for _ in range(2):
        materialize.build(
            rules_dir=rules_dir,
            assets=repository,
            revision=revision,
            output=output,
        )
    first = snapshot(output)
    materialize.build(
        rules_dir=rules_dir,
        assets=repository,
        revision=revision,
        output=output,
    )
    second = snapshot(output)
    assert first == second
    assert 'portrait-assets.json' in first
    assert 'body/1289.png' in first


def test_verification_subset_then_empty(tmp_path, monkeypatch):
    specs = swap_specs()
    for spec in specs:
        spec['replacement'] = spec['donor']
    repository, revision, rules_dir = build_fixture(tmp_path, specs)
    monkeypatch.setattr(materialize, 'fetch', lambda _: swap_specs()[0]['donor'])
    output = tmp_path / 'baked'
    report = tmp_path / 'verification.json'
    for active in ([1289], []):
        data = {
            'format': 'seer-portrait-verification',
            'version': 1,
            'config_version': DEFAULT_MANIFEST,
            'active_ids': active,
            'default_version': DEFAULT_MANIFEST,
            'model_version': PET_ANIM_MANIFEST,
            'manifest_sha256': materialize.sha256_of(
                (rules_dir / 'manifest.json').read_bytes()
            ),
            'evidence_sha256': materialize.sha256_of(
                (rules_dir / 'evidence.json').read_bytes()
            ),
            'results': [
                {'id': ident, 'status': 'verified' if ident in active else 'disabled'}
                for ident in (1289, 1287)
            ],
        }
        report.write_text(json.dumps(data))
        materialize.build(
            rules_dir=rules_dir,
            assets=repository,
            revision=revision,
            output=output,
            verification_report=report,
        )
        assert set(read_document(output)['entries']) == set(map(str, active))
        assert {p.stem for p in (output / 'body').iterdir()} == set(map(str, active))
        if active:
            assert read_document(output)['entries']['1289']['fallback_urls']

            def timeout(_):
                raise TimeoutError('donor timeout')

            monkeypatch.setattr(materialize, 'fetch', timeout)
            materialize.build(
                rules_dir=rules_dir,
                assets=repository,
                revision=revision,
                output=output,
                verification_report=report,
            )
            assert not read_document(output)['entries']
            outcomes = json.loads((output / 'report.json').read_bytes())[
                'verification'
            ]['results']
            assert [
                (r['materialization'], r['materialization_reason']) for r in outcomes
            ] == [('verified_not_baked', 'donor timeout'), ('disabled', None)]
    data['active_ids'] = [1287]
    with pytest.raises(ValueError, match='inconsistent'):
        materialize.verified_subset(data, DEFAULT_MANIFEST, {1287, 1289})


@pytest.mark.parametrize(
    'failure', ['404', 'timeout', 'corrupt', 'missing', 'wrong_bytes']
)
def test_one_bad_donor_does_not_mask_verified_peer(tmp_path, monkeypatch, failure):
    specs = [
        {
            'id': i,
            'source_id': i,
            'type': 'official_legacy_own_id',
            'donor': sprite(i),
            'target': sprite(i + 1),
        }
        for i in (19, 92)
    ]
    repository, revision, rules_dir = build_fixture(tmp_path, specs, use_git=False)
    report = tmp_path / 'verification.json'
    report.write_text(
        json.dumps(
            {
                'format': 'seer-portrait-verification',
                'version': 1,
                'default_version': DEFAULT_MANIFEST,
                'config_version': DEFAULT_MANIFEST,
                'model_version': PET_ANIM_MANIFEST,
                'active_ids': [19, 92],
                'results': [{'id': s['id'], 'status': 'verified'} for s in specs],
                'manifest_sha256': materialize.sha256_of(
                    (rules_dir / 'manifest.json').read_bytes()
                ),
                'evidence_sha256': materialize.sha256_of(
                    (rules_dir / 'evidence.json').read_bytes()
                ),
            }
        )
    )
    if failure == 'missing':
        (repository / BODY / '19.png').unlink()

    def failing_source(url):
        if url.endswith('/92.png'):
            return specs[1]['donor']
        if failure == 'timeout':
            raise TimeoutError('timeout')
        if failure == '404':
            raise materialize.urllib.error.HTTPError(
                url, 404, 'Not Found', Message(), None
            )
        return sprite(66) if failure == 'wrong_bytes' else b'not PNG'

    monkeypatch.setattr(materialize, 'fetch', failing_source)
    output = tmp_path / 'baked'
    materialize.build(
        rules_dir=rules_dir,
        assets=repository,
        revision=revision,
        output=output,
        verification_report=report,
    )
    assert list(read_document(output)['entries']) == ['92']
    results = json.loads((output / 'report.json').read_bytes())['verification'][
        'results'
    ]
    assert [r['materialization'] for r in results] == ['verified_not_baked', 'baked']
    assert results[0]['materialization_reason']


def test_retracted_rule_removes_stale_body(tmp_path: Path) -> None:
    specs = swap_specs()
    repository, revision, rules_dir = build_fixture(tmp_path, specs)
    output = tmp_path / 'baked'
    materialize.build(
        rules_dir=rules_dir, assets=repository, revision=revision, output=output
    )
    assert (output / 'body/1287.png').exists()

    remaining = [specs[0]]
    manifest, evidence = make_documents(remaining)
    (rules_dir / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
    (rules_dir / 'evidence.json').write_text(json.dumps(evidence), encoding='utf-8')
    materialize.build(
        rules_dir=rules_dir, assets=repository, revision=revision, output=output
    )

    assert not (output / 'body/1287.png').exists()
    assert (output / 'body/1289.png').exists()
    assert list(read_document(output)['entries']) == ['1289']


def test_failure_keeps_previous_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    specs = swap_specs()
    repository, revision, rules_dir = build_fixture(tmp_path, specs)
    output = tmp_path / 'baked'
    materialize.build(
        rules_dir=rules_dir, assets=repository, revision=revision, output=output
    )
    before = snapshot(output)

    broken = dict(specs[1])
    broken['donor'] = sprite(6001)
    broken['replacement'] = sprite(8002)
    manifest, evidence = make_documents([specs[0], broken])
    (rules_dir / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
    (rules_dir / 'evidence.json').write_text(json.dumps(evidence), encoding='utf-8')
    with pytest.raises(ValueError, match='desktop donor pixels changed'):
        materialize.build(
            rules_dir=rules_dir,
            assets=repository,
            revision=revision,
            output=output,
        )
    assert snapshot(output) == before


def test_plain_tree_source_mode(tmp_path: Path) -> None:
    specs = swap_specs()
    repository, revision, rules_dir = build_fixture(tmp_path, specs, use_git=False)
    output = tmp_path / 'baked'
    result = materialize.build(
        rules_dir=rules_dir,
        assets=repository,
        revision=revision,
        output=output,
    )
    assert result['corrected'] == 2
    report = read_report(output)
    assert report['mode'] == 'tree'
    index = read_index(output)
    assert {entry['new_object'] for entry in index['changed']} == {None}


def test_manifest_evidence_ids_must_match(tmp_path: Path) -> None:
    specs = swap_specs()
    rules_dir = tmp_path / 'rules'
    rules_dir.mkdir()
    manifest, evidence = make_documents(specs)
    evidence['verified'] = evidence['verified'][:1]
    (rules_dir / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
    (rules_dir / 'evidence.json').write_text(json.dumps(evidence), encoding='utf-8')
    with pytest.raises(ValueError, match='id sets differ'):
        materialize.build(
            rules_dir=rules_dir,
            assets=tmp_path,
            revision='0' * 40,
            output=tmp_path / 'baked',
        )


def test_cli_summary_line(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    specs = swap_specs()
    repository, revision, rules_dir = build_fixture(tmp_path, specs)
    output = tmp_path / 'baked'
    code = materialize.main(
        [
            '--assets',
            str(repository),
            '--revision',
            revision,
            '--output',
            str(output),
            '--rules-dir',
            str(rules_dir),
        ]
    )
    captured = capsys.readouterr()
    assert code == 0
    assert 'corrected=2' in captured.out
    assert 'already_correct=0' in captured.out
    assert 'missing_target=0' in captured.out
    assert f'output={output.resolve()}' in captured.out


def test_cli_failure_exit_code(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = materialize.main(
        [
            '--assets',
            str(tmp_path / 'missing'),
            '--revision',
            '0' * 40,
            '--output',
            str(tmp_path / 'baked'),
        ]
    )
    captured = capsys.readouterr()
    assert code == 1
    assert captured.err.startswith('error:')
