"""Contract tests for the deterministic corrected-snapshot commit builder."""

from __future__ import annotations

import hashlib
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys

from PIL import Image
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import snapshot

CONFIG = '20261207150635'


def run(repo: Path, *args: str, data: bytes | None = None) -> bytes:
    result = subprocess.run(
        ['git', *args], cwd=repo, input=data, capture_output=True, check=True
    )
    return result.stdout


@pytest.fixture
def assets(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / 'assets'
    repo.mkdir()
    run(repo, 'init', '-q')
    run(repo, 'config', 'user.email', 'test@example.test')
    run(repo, 'config', 'user.name', 'Test')
    base = tmp_path / 'base.png'
    Image.new('RGBA', (2, 2), (9, 9, 9, 255)).save(base)
    body = repo / snapshot.BODY
    body.mkdir(parents=True)
    (body / '1.png').write_bytes(base.read_bytes())
    run(repo, 'add', '-A')
    run(repo, 'commit', '-qm', 'base')
    return repo, run(repo, 'rev-parse', 'HEAD').decode().strip()


def make_staging(
    tmp_path: Path, repo: Path, ident: int = 5, revision: str | None = None
) -> tuple[Path, dict]:
    staging = tmp_path / 'staging'
    (staging / 'body').mkdir(parents=True)
    image = Image.new('RGBA', (2, 2), (1, 2, 3, 255))
    body = staging / 'body' / f'{ident}.png'
    image.save(body)
    raw = body.read_bytes()
    blob = (
        run(repo, 'hash-object', '--no-filters', '--stdin', data=raw).decode().strip()
    )
    manifest = {
        'format': snapshot.FORMAT,
        'snapshot': {
            'repository': snapshot.REPOSITORY,
            'ref': 'portrait-corrected-20261207',
            'revision': revision,
        },
        'source': {
            'config': CONFIG,
            'base_revision': run(repo, 'rev-parse', 'HEAD').decode().strip(),
        },
        'entries': {
            str(ident): {
                'path': f'{snapshot.BODY}{ident}.png',
                'blob_sha1': blob,
                'sha256': hashlib.sha256(raw).hexdigest(),
                'pixels_sha256': hashlib.sha256(
                    image.convert('RGBA').tobytes()
                ).hexdigest(),
                'rule': 'desktop_reciprocal_swap',
            }
        },
    }
    (staging / snapshot.MANIFEST_PATH).write_bytes(snapshot.canonical_json(manifest))
    return staging, manifest


def test_snapshot_commit_is_deterministic_and_minimal(
    tmp_path: Path, assets: tuple[Path, str]
) -> None:
    repo, base = assets
    staging, _ = make_staging(tmp_path, repo)
    first = snapshot.build_snapshot(repo, staging, base)
    second = snapshot.build_snapshot(repo, staging, base)
    assert first['commit'] == second['commit']
    assert first['tree'] == second['tree']
    changed = snapshot.changed_paths(repo, base, first['tree'])
    assert {path for path, _ in changed} == {
        f'{snapshot.BODY}5.png',
        snapshot.MANIFEST_PATH,
    }
    assert run(
        repo, 'show', '-s', '--format=%an <%ae>', first['commit']
    ).decode().strip() == ('SeerAPI <seerapi@users.noreply.github.com>')
    assert run(repo, 'show', '-s', '--format=%s', first['commit']).decode().strip() == (
        f'feat(assets): publish corrected pet portraits for {CONFIG}'
    )


def test_withdrawal_restores_official_bytes(tmp_path, assets):
    repo, base = assets
    staging, manifest = make_staging(tmp_path, repo, ident=1)
    old = snapshot.build_snapshot(repo, staging, base)
    path = snapshot.BODY + '1.png'
    original = run(repo, 'show', f'{base}:{path}')
    assert run(repo, 'show', f'{old["commit"]}:{path}') != original
    manifest['entries'] = {}
    (staging / snapshot.MANIFEST_PATH).write_bytes(snapshot.canonical_json(manifest))
    new = snapshot.build_snapshot(repo, staging, base)
    assert run(repo, 'show', f'{new["commit"]}:{path}') == original
    with pytest.raises(snapshot.SnapshotError, match='different official base'):
        snapshot.build_snapshot(repo, staging, old['commit'])


def test_tag_retry_is_idempotent(monkeypatch, tmp_path: Path):
    tag = 'portrait-corrected-' + CONFIG + '-' + 'e' * 64
    commit = 'a' * 40
    monkeypatch.setattr(snapshot, 'remote_ref', lambda *_: commit)
    assert snapshot.push_snapshot(
        tmp_path, '', commit, 'corrected', tag, None, commit
    ) == {
        'branch': 'unchanged',
        'tag': 'unchanged',
    }
    with pytest.raises(snapshot.SnapshotError, match='already exists'):
        snapshot.push_snapshot(tmp_path, '', 'b' * 40, 'corrected', tag, None, commit)


def test_tree_diff_rejects_unlisted_paths(
    tmp_path: Path, assets: tuple[Path, str]
) -> None:
    repo, base = assets
    staging, manifest = make_staging(tmp_path, repo)
    tree = snapshot.build_tree(
        repo,
        base,
        staging,
        manifest['entries'],
        (staging / snapshot.MANIFEST_PATH).read_bytes(),
    )
    with pytest.raises(snapshot.SnapshotError, match='beyond the audited paths'):
        snapshot.verify_tree_diff(repo, base, tree, {})


def test_staged_revision_must_be_null(tmp_path: Path, assets: tuple[Path, str]) -> None:
    repo, _ = assets
    staging, _ = make_staging(tmp_path, repo, revision='1' * 40)
    with pytest.raises(snapshot.SnapshotError, match='null revision'):
        snapshot.load_staging(staging)


def test_tampered_staged_bytes_are_rejected(
    tmp_path: Path, assets: tuple[Path, str]
) -> None:
    repo, base = assets
    staging, _ = make_staging(tmp_path, repo)
    (staging / 'body' / '5.png').write_bytes(b'not a png')
    with pytest.raises(snapshot.SnapshotError, match='SHA256 mismatch'):
        snapshot.build_snapshot(repo, staging, base)


def test_stamped_manifest_marks_the_commit() -> None:
    manifest = {'format': snapshot.FORMAT, 'entries': {}, 'source': {}}
    data = json.loads(
        snapshot.stamped(manifest, 'b' * 40, 'portrait-corrected-20261207')
    )
    assert data['snapshot'] == {
        'repository': snapshot.REPOSITORY,
        'ref': 'portrait-corrected-20261207',
        'revision': 'b' * 40,
    }
    assert set(data['snapshot']) == {'repository', 'ref', 'revision'}


def _png_bytes(color: tuple[int, int, int, int]) -> bytes:
    buffer = BytesIO()
    Image.new('RGBA', (2, 2), color).save(buffer, format='PNG')
    return buffer.getvalue()


def test_readback_uses_tag_for_raw_and_commit_for_jsdelivr(monkeypatch) -> None:
    png = _png_bytes((10, 20, 30, 255))
    entry = {
        'path': 'body/5.png',
        'sha256': snapshot.digest(png),
        'pixels_sha256': snapshot.pixels(png, 'body/5.png'),
    }
    manifest = b'{"format": "seer-portrait-assets/1"}'
    commit = 'a' * 40
    seen: list[str] = []

    def fake_get(url: str, limit: int = snapshot.LIMIT) -> bytes:
        seen.append(url)
        return png if url.endswith('body/5.png') else manifest

    monkeypatch.setattr(snapshot, '_get', fake_get)
    results = snapshot.readback_verify(
        'o/r', 'portrait-corrected-x', commit, {'5': entry}, manifest
    )
    raw = [
        url
        for url in seen
        if 'raw.githubusercontent.com' in url and url.endswith('body/5.png')
    ]
    jsdelivr = [
        url for url in seen if 'cdn.jsdelivr.net' in url and url.endswith('body/5.png')
    ]
    assert raw
    assert jsdelivr
    assert len(results) == 4
    assert all('/portrait-corrected-x/body/5.png' in url for url in raw)
    assert all(f'/gh/o/r@{commit}/body/5.png' in url for url in jsdelivr)


def test_readback_tampered_bytes_fail_closed(monkeypatch) -> None:
    png = _png_bytes((10, 20, 30, 255))
    entry = {
        'path': 'body/5.png',
        'sha256': snapshot.digest(png),
        'pixels_sha256': snapshot.pixels(png, 'body/5.png'),
    }

    def fake_get(url: str, limit: int = snapshot.LIMIT) -> bytes:
        return b'tampered'

    monkeypatch.setattr(snapshot, '_get', fake_get)
    with pytest.raises(snapshot.SnapshotError, match='Readback SHA256 mismatch'):
        snapshot.readback_verify('o/r', 'tag', 'a' * 40, {'5': entry}, b'{}')
