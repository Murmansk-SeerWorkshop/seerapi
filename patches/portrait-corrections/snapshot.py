"""Build, publish and read back a corrected portrait snapshot commit.

The corrected portraits live as ordinary Git blobs in
``Murmansk-SeerWorkshop/seer-unity-assets``. The snapshot tree is built from the audited
``base_revision`` and differs from it only by the audited body PNGs and the root
``portrait-assets.json`` manifest. Subsequent publications append to the
corrected branch so earlier published trees remain reachable.

The manifest *inside* the tree cannot carry its own commit SHA (that would be a
fixpoint), so it stores ``snapshot.revision = null``.  The published copy handed
to the database build is one generated only *after* the commit exists, with the
``revision``/``tree`` fields stamped in; both copies are verified against each
other, against the tag and through the public mirror.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from PIL import Image

FORMAT = 'seer-portrait-assets/1'
MANIFEST_PATH = 'portrait-assets.json'
BODY = 'newseer/assets/art/ui/assets/pet/body/'
REPOSITORY = 'Murmansk-SeerWorkshop/seer-unity-assets'
DATA_BRANCH = 'main'
RAW = 'https://raw.githubusercontent.com/{repository}/{ref}/{path}'
JSDELIVR = 'https://cdn.jsdelivr.net/gh/{repository}@{ref}/{path}'
COMMIT_API = 'https://api.github.com/repos/{repository}/commits/{ref}'
SHA1 = re.compile(r'[0-9a-f]{40}')
SHA256 = re.compile(r'[a-f0-9]{64}')
CONFIG = re.compile(r'[0-9]{14}')
REF = re.compile(r'[0-9a-f]{40}')
TAG = re.compile(r'portrait-corrected-[0-9]{8,14}(?:-[0-9a-f]{64})?')
IDENTITY = ('SeerAPI', 'seerapi@users.noreply.github.com')
LIMIT = 32 * 1024 * 1024
MAX_PIXELS = 16_000_000


class SnapshotError(ValueError):
    """The staged snapshot cannot be published as requested."""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SnapshotError(message)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def pixels(data: bytes, label: str) -> str:
    require(len(data) <= LIMIT, f'Oversized PNG: {label}')
    try:
        with Image.open(io.BytesIO(data)) as image:
            require(
                image.format == 'PNG' and image.width * image.height <= MAX_PIXELS,
                f'Invalid PNG: {label}',
            )
            return digest(image.convert('RGBA').tobytes())
    except OSError as error:
        raise SnapshotError(f'Invalid PNG: {label}: {error}') from error


def canonical_json(data: dict) -> bytes:
    return (
        json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + '\n'
    ).encode('utf-8')


def _git(
    args: list[str],
    cwd: Path,
    env: dict[str, str] | None = None,
    input_data: bytes | None = None,
) -> subprocess.CompletedProcess:
    return subprocess.run(
        ['git', '-c', 'core.quotePath=false', *args],
        cwd=cwd,
        env={**os.environ, **(env or {})},
        input=input_data,
        capture_output=True,
        check=False,
    )


def git_out(
    args: list[str],
    cwd: Path,
    env: dict[str, str] | None = None,
    input_data: bytes | None = None,
) -> str:
    result = _git(args, cwd, env, input_data)
    require(
        result.returncode == 0,
        'git '
        + ' '.join(args[:3])
        + ' failed: '
        + result.stderr.decode('utf-8', 'replace').strip()[:400],
    )
    return result.stdout.decode('ascii').strip()


def hash_blob(repo: Path, data: bytes) -> str:
    result = _git(
        ['hash-object', '--no-filters', '-w', '--stdin'], repo, input_data=data
    )
    require(result.returncode == 0, 'Cannot write Git blob')
    blob = result.stdout.decode('ascii').strip()
    require(SHA1.fullmatch(blob) is not None, 'Invalid Git blob id')
    return blob


def load_staging(staging: Path) -> tuple[dict, bytes]:
    staging = staging.resolve()
    manifest_path = staging / MANIFEST_PATH
    require(manifest_path.is_file(), f'Missing staged manifest: {manifest_path}')
    data = manifest_path.read_bytes()
    require(len(data) <= LIMIT, 'Staged manifest is too large')
    manifest = json.loads(data)
    require(manifest.get('format') == FORMAT, 'Unsupported staged manifest format')
    snapshot = manifest.get('snapshot')
    require(
        type(snapshot) is dict
        and snapshot.get('repository') == REPOSITORY
        and snapshot.get('revision') is None,
        'Staged manifest must carry repository and a null revision',
    )
    source = manifest.get('source')
    require(
        type(source) is dict
        and CONFIG.fullmatch(source.get('config', '')) is not None
        and SHA1.fullmatch(source.get('base_revision', '')) is not None,
        'Staged manifest has no frozen source identity',
    )
    entries = manifest.get('entries')
    if not isinstance(entries, dict):
        raise SnapshotError('Staged manifest must have an entries object')
    for key, entry in entries.items():
        if not isinstance(key, str) or not isinstance(entry, dict):
            raise SnapshotError(f'Invalid manifest entry for display ID {key!r}')
        ident = int(key)
        require(key == str(ident) and ident > 0, f'Invalid display ID: {key!r}')
        require(
            entry.get('path') == f'{BODY}{ident}.png'
            and SHA1.fullmatch(entry.get('blob_sha1', '')) is not None
            and SHA256.fullmatch(entry.get('sha256', '')) is not None
            and SHA256.fullmatch(entry.get('pixels_sha256', '')) is not None
            and type(entry.get('rule')) is str
            and bool(entry['rule']),
            f'Invalid manifest entry for display ID {ident}',
        )
        body = staging / 'body' / f'{ident}.png'
        require(body.is_file(), f'Missing staged body PNG: {body}')
        raw = body.read_bytes()
        require(digest(raw) == entry['sha256'], f'Staged PNG SHA256 mismatch: {ident}')
        require(
            pixels(raw, f'body/{ident}.png') == entry['pixels_sha256'],
            f'Staged PNG pixels mismatch: {ident}',
        )
        donor = entry.get('donor')
        if donor is not None:
            require(
                type(donor) is dict
                and type(donor.get('id')) is int
                and SHA1.fullmatch(donor.get('blob_sha1', '')) is not None
                and SHA256.fullmatch(donor.get('sha256', '')) is not None
                and SHA256.fullmatch(donor.get('pixels_sha256', '')) is not None,
                f'Invalid donor record for display ID {ident}',
            )
    return manifest, data


_TREE_CACHE: dict[tuple[str, str], list[tuple[str, str, str, str]]] = {}


def _tree_entries(repo: Path, tree: str) -> list[tuple[str, str, str, str]]:
    """List one tree without touching blob objects (offline in partial clones)."""
    key = (str(repo.resolve()), tree)
    cached = _TREE_CACHE.get(key)
    if cached is not None:
        return cached
    rows: list[tuple[str, str, str, str]] = []
    for line in git_out(['ls-tree', tree], repo).splitlines():
        meta, _, name = line.partition('\t')
        mode, kind, sha = meta.split()
        rows.append((mode, kind, sha, name))
    _TREE_CACHE[key] = rows
    return rows


def _put_path(
    repo: Path, tree: str | None, segments: Sequence[str], blob_sha: str
) -> str:
    """Replace or add one path using ``mktree``, never validating missing blobs."""
    rows = _tree_entries(repo, tree) if tree else []
    name = segments[0]
    if len(segments) == 1:
        kept = [row for row in rows if row[3] != name]
        kept.append(('100644', 'blob', blob_sha, name))
    else:
        current = next(
            (sha for _, kind, sha, entry in rows if entry == name and kind == 'tree'),
            None,
        )
        child = _put_path(repo, current, segments[1:], blob_sha)
        kept = [row for row in rows if row[3] != name]
        kept.append(('040000', 'tree', child, name))
    payload = ''.join(
        f'{mode} {kind} {sha}\t{entry}\n' for mode, kind, sha, entry in kept
    )
    return git_out(['mktree', '--missing'], repo, input_data=payload.encode('utf-8'))


def build_tree(
    repo: Path, base_revision: str, staging: Path, entries: dict, manifest_bytes: bytes
) -> str:
    """Return the root tree id of base + corrected bodies + manifest."""
    git_out(['cat-file', '-e', f'{base_revision}^{{commit}}'], repo)
    blobs = {
        str(key): hash_blob(repo, (staging / 'body' / f'{key}.png').read_bytes())
        for key in entries
    }
    for key, blob in blobs.items():
        require(blob == entries[key]['blob_sha1'], f'Staged blob id mismatch: {key}')
    manifest_blob = hash_blob(repo, manifest_bytes)
    tree = base_revision
    for ident in sorted(blobs):
        tree = _put_path(repo, tree, f'{BODY}{ident}.png'.split('/'), blobs[ident])
    return _put_path(repo, tree, MANIFEST_PATH.split('/'), manifest_blob)


def changed_paths(repo: Path, base_revision: str, tree: str) -> list[tuple[str, str]]:
    """Return (path, new blob id) for the base..tree diff."""
    out = _git(
        ['diff-tree', '-r', '-z', '--no-commit-id', '--raw', base_revision, tree], repo
    )
    require(out.returncode == 0, 'Cannot diff corrected tree')
    fields = out.stdout.split(b'\0')
    changed: list[tuple[str, str]] = []
    position = 0
    while position + 1 < len(fields):
        meta = fields[position]
        path = fields[position + 1].decode('utf-8', 'replace')
        require(meta.startswith(b':'), 'Malformed diff-tree record')
        parts = meta[1:].decode('ascii', 'replace').split()
        require(len(parts) == 5, 'Malformed diff-tree record')
        status = parts[4]
        require(status in {'A', 'M'}, f'Unsupported diff status for {path}: {status}')
        changed.append((path, parts[3]))
        position += 2
    return changed


def verify_tree_diff(
    repo: Path, base_revision: str, tree: str, entries: dict
) -> dict[str, str]:
    changed = changed_paths(repo, base_revision, tree)
    expected = {f'{BODY}{ident}.png' for ident in entries}
    paths = {path for path, _ in changed}
    require(
        paths == expected | {MANIFEST_PATH},
        'Corrected tree differs from the base beyond the audited paths: '
        + str(sorted(paths ^ (expected | {MANIFEST_PATH}))[:5]),
    )
    result = dict(changed)
    for ident in entries:
        path = f'{BODY}{ident}.png'
        require(
            result[path] == entries[ident]['blob_sha1'], f'Unexpected blob for {path}'
        )
    return result


def commit_tree(
    repo: Path, tree: str, parent: str, config: str, date: str, count: int
) -> str:
    message = (
        f'feat(assets): publish corrected pet portraits for {config}\n\n'
        f'{count} audited corrections; parent snapshot {parent}.\n'
    )
    env = {
        'GIT_AUTHOR_NAME': IDENTITY[0],
        'GIT_AUTHOR_EMAIL': IDENTITY[1],
        'GIT_COMMITTER_NAME': IDENTITY[0],
        'GIT_COMMITTER_EMAIL': IDENTITY[1],
        'GIT_AUTHOR_DATE': date,
        'GIT_COMMITTER_DATE': date,
    }
    out = _git(['commit-tree', tree, '-p', parent, '-m', message], repo, env)
    require(out.returncode == 0, 'Cannot create snapshot commit')
    commit = out.stdout.decode('ascii').strip()
    require(SHA1.fullmatch(commit) is not None, 'Invalid snapshot commit id')
    return commit


def revision_date(config: str) -> str:
    require(CONFIG.fullmatch(config) is not None, 'Invalid config timestamp')
    return (
        f'{config[0:4]}-{config[4:6]}-{config[6:8]}'
        f'T{config[8:10]}:{config[10:12]}:{config[12:14]}+00:00'
    )


def remote_ref(url: str, ref: str) -> str | None:
    result = subprocess.run(
        ['git', 'ls-remote', url, ref], capture_output=True, check=False, timeout=120
    )
    require(result.returncode == 0, 'Cannot list remote snapshot refs')
    for line in result.stdout.decode('utf-8', 'replace').splitlines():
        sha, _, name = line.partition('\t')
        if name == ref:
            require(SHA1.fullmatch(sha) is not None, 'Invalid remote ref id')
            return sha
    return None


def fetch_ref(repo: Path, url: str, ref: str) -> str:
    result = subprocess.run(
        ['git', 'fetch', '--no-tags', '--depth', '1', url, ref],
        cwd=repo,
        capture_output=True,
        check=False,
        timeout=600,
    )
    require(result.returncode == 0, 'Cannot fetch snapshot branch')
    return git_out(['rev-parse', 'FETCH_HEAD'], repo)


def fetch_tip(repo: Path, url: str, branch: str) -> str:
    return fetch_ref(repo, url, f'refs/heads/{branch}')


def require_fresh_base(repo: Path, url: str, base_revision: str) -> None:
    """Refuse to publish when upstream main advanced past the audited base."""
    tip = fetch_tip(repo, url, DATA_BRANCH)
    require(
        tip == base_revision,
        f'Assets main moved from {base_revision} to {tip}; '
        'rebase the materialized staging onto the new tip before publishing',
    )


def tree_of(repo: Path, revision: str) -> str:
    return git_out(['rev-parse', f'{revision}^{{tree}}'], repo)


def is_ancestor(repo: Path, ancestor: str, descendant: str) -> bool:
    result = subprocess.run(
        ['git', 'merge-base', '--is-ancestor', ancestor, descendant],
        cwd=repo,
        capture_output=True,
        check=False,
    )
    return result.returncode == 0


def _push(repo: Path, url: str, refspecs: list[str], token: str | None) -> None:
    result = subprocess.run(
        ['git', 'push', '--atomic', '--porcelain', url, *refspecs],
        cwd=repo,
        capture_output=True,
        check=False,
        timeout=600,
    )
    if result.returncode != 0:
        message = result.stderr.decode('utf-8', 'replace').strip()[:600]
        if token:
            message = message.replace(token, '***')
        raise SnapshotError(f'Cannot push snapshot: {message}')


def push_snapshot(
    repo: Path,
    url: str,
    commit: str,
    branch: str,
    tag: str,
    token: str | None,
    remote_branch: str | None,
) -> dict:
    require(TAG.fullmatch(tag) is not None, 'Invalid snapshot tag')
    remote_tag = remote_ref(url, f'refs/tags/{tag}')
    require(
        remote_tag is None or remote_tag == commit,
        f'Snapshot tag {tag} already exists; bump the tag before publishing',
    )
    if remote_branch == commit:
        if remote_tag != commit:
            _push(repo, url, [f'{commit}:refs/tags/{tag}'], token)
        return {'branch': 'unchanged', 'tag': 'unchanged' if remote_tag else 'created'}
    if remote_branch is not None:
        require(
            is_ancestor(repo, remote_branch, commit),
            f'Snapshot branch {branch} would not fast-forward; refusing to rewrite it',
        )
    refspecs = [f'{commit}:refs/heads/{branch}']
    if remote_tag != commit:
        refspecs.append(f'{commit}:refs/tags/{tag}')
    _push(repo, url, refspecs, token)
    return {'branch': 'updated', 'tag': 'unchanged' if remote_tag else 'created'}


def _get(url: str, limit: int = LIMIT) -> bytes:
    headers = {'User-Agent': 'seerapi-portrait-publisher'}
    token = os.environ.get('GH_TOKEN') or os.environ.get('SEERAPI_ASSET_TOKEN')
    if token and 'api.github.com' in url:
        headers['Authorization'] = f'Bearer {token}'
    request = Request(url, headers=headers)
    try:
        with urlopen(request, timeout=60) as response:
            require(response.status == 200, f'Unexpected HTTP status for {url}')
            data = response.read(limit + 1)
    except HTTPError as error:
        raise SnapshotError(f'HTTP {error.code} for {url}') from error
    except URLError as error:
        raise SnapshotError(f'Cannot fetch {url}: {error.reason}') from error
    require(len(data) <= limit, f'Oversized response: {url}')
    return data


def _fetch_readback(url: str, provider: str) -> bytes:
    """jsDelivr answers a transient 403 while indexing a fresh commit; retry after its TTL."""
    try:
        return _get(url)
    except SnapshotError as error:
        if provider != 'jsdelivr' or 'HTTP 403' not in str(error):
            raise
        time.sleep(70)
        return _get(url)


def readback_verify(
    repository: str, raw_ref: str, commit_ref: str, entries: dict, manifest_bytes: bytes
) -> list[dict]:
    results: list[dict] = []
    pairs = [(RAW, raw_ref, 'raw'), (JSDELIVR, commit_ref, 'jsdelivr')]
    for ident in sorted(entries):
        expected = entries[str(ident)]
        for template, ref, provider in pairs:
            url = template.format(repository=repository, ref=ref, path=expected['path'])
            data = _fetch_readback(url, provider)
            require(
                digest(data) == expected['sha256'], f'Readback SHA256 mismatch: {url}'
            )
            require(
                pixels(data, url) == expected['pixels_sha256'],
                f'Readback pixels mismatch: {url}',
            )
            results.append(
                {
                    'ident': ident,
                    'provider': provider,
                    'url': url,
                    'sha256': expected['sha256'],
                }
            )
    for template, ref, provider in pairs:
        url = template.format(repository=repository, ref=ref, path=MANIFEST_PATH)
        require(
            _fetch_readback(url, provider) == manifest_bytes,
            'Readback manifest mismatch',
        )
        results.append(
            {
                'ident': None,
                'provider': provider,
                'url': url,
                'sha256': digest(manifest_bytes),
            }
        )
    return results


def commit_api(repository: str, ref: str) -> str:
    data = json.loads(_get(COMMIT_API.format(repository=repository, ref=quote(ref))))
    sha = data.get('sha')
    require(
        SHA1.fullmatch(sha or '') is not None, 'GitHub API returned an invalid commit'
    )
    return sha


def build_snapshot(
    repo: Path, staging: Path, base_revision: str, date: str | None = None
) -> dict:
    manifest, manifest_bytes = load_staging(staging)
    require(
        manifest['source']['base_revision'] == base_revision,
        'Staged manifest was generated for a different official base revision',
    )
    entries = manifest['entries']
    git_out(['cat-file', '-e', f'{base_revision}^{{commit}}'], repo)
    tree = build_tree(repo, base_revision, staging, entries, manifest_bytes)
    verify_tree_diff(repo, base_revision, tree, entries)
    commit = commit_tree(
        repo,
        tree,
        base_revision,
        manifest['source']['config'],
        date or revision_date(manifest['source']['config']),
        len(entries),
    )
    return {
        'manifest': manifest,
        'manifest_bytes': manifest_bytes,
        'tree': tree,
        'commit': commit,
    }


def stamped(manifest: dict, commit: str, tag: str) -> bytes:
    data = json.loads(json.dumps(manifest))
    data['snapshot'] = {'repository': REPOSITORY, 'ref': tag, 'revision': commit}
    return canonical_json(data)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--staging', type=Path, required=True)
    parser.add_argument('--assets-repository', type=Path, required=True)
    parser.add_argument('--base-revision', required=True)
    parser.add_argument('--remote-url', default=f'https://github.com/{REPOSITORY}.git')
    parser.add_argument('--branch', default='portrait-corrected')
    parser.add_argument('--tag', required=True)
    parser.add_argument('--token-env', default='SEERAPI_ASSET_TOKEN')
    parser.add_argument('--no-push', action='store_true')
    parser.add_argument('--report', type=Path)
    parser.add_argument('--published-manifest', type=Path)
    args = parser.parse_args()

    token = os.environ.get(args.token_env) or None
    push_url = args.remote_url
    if push_url.startswith('https://github.com/') and token:
        push_url = push_url.replace('https://', f'https://x-access-token:{token}@', 1)
    if args.no_push:
        push_url = args.remote_url

    snapshot = build_snapshot(args.assets_repository, args.staging, args.base_revision)
    require(
        snapshot['manifest']['source']['base_revision'] == args.base_revision,
        'Staged manifest was generated for a different official base revision',
    )
    report = {
        'base_revision': args.base_revision,
        'tree': snapshot['tree'],
        'commit': snapshot['commit'],
        'entries': len(snapshot['manifest']['entries']),
        'tag': args.tag,
        'reused': False,
        'pushed': False,
    }
    readback: list[dict] = []
    if not args.no_push:
        require_fresh_base(args.assets_repository, push_url, args.base_revision)
        branch_tip = remote_ref(push_url, f'refs/heads/{args.branch}')
        tag_ref = f'refs/tags/{args.tag}'
        tagged = remote_ref(push_url, tag_ref)
        if tagged is not None:
            fetched = fetch_ref(args.assets_repository, push_url, tag_ref)
            require(
                fetched == tagged
                and tree_of(args.assets_repository, tagged) == snapshot['tree'],
                'Immutable snapshot tag does not match the audited tree',
            )
            snapshot['commit'] = tagged
            report.update(reused=True, commit=tagged)
        elif branch_tip is not None:
            fetch_tip(args.assets_repository, push_url, args.branch)
            if tree_of(args.assets_repository, branch_tip) == snapshot['tree']:
                report.update(reused=True, commit=branch_tip)
                snapshot['commit'] = branch_tip
            else:
                snapshot['commit'] = commit_tree(
                    args.assets_repository,
                    snapshot['tree'],
                    branch_tip,
                    snapshot['manifest']['source']['config'],
                    revision_date(snapshot['manifest']['source']['config']),
                    len(snapshot['manifest']['entries']),
                )
                report['commit'] = snapshot['commit']
        result = (
            {'branch': 'unchanged', 'tag': 'unchanged'}
            if tagged is not None
            else push_snapshot(
                args.assets_repository,
                push_url,
                snapshot['commit'],
                args.branch,
                args.tag,
                token,
                branch_tip,
            )
        )
        report.update(pushed=True, **result)
        manifest_bytes = stamped(snapshot['manifest'], snapshot['commit'], args.tag)
        readback = readback_verify(
            REPOSITORY,
            args.tag,
            snapshot['commit'],
            snapshot['manifest']['entries'],
            snapshot['manifest_bytes'],
        )
        report['remote_commit'] = commit_api(REPOSITORY, args.tag)
        require(
            report['remote_commit'] == snapshot['commit'],
            'Tag does not resolve to the snapshot commit',
        )
        report['tag_commit'] = commit_api(REPOSITORY, f'tags/{args.tag}')
        require(
            report['tag_commit'] == snapshot['commit'],
            'Tag ref does not resolve to the snapshot commit',
        )
        if args.published_manifest:
            args.published_manifest.parent.mkdir(parents=True, exist_ok=True)
            args.published_manifest.write_bytes(manifest_bytes)
            report['published_manifest_sha256'] = digest(manifest_bytes)
        report['readback'] = readback
    report['stamped_manifest_sha256'] = digest(
        stamped(snapshot['manifest'], snapshot['commit'], args.tag)
    )
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({k: v for k, v in report.items() if k != 'readback'}, indent=2))  # noqa: T201 - CLI output


if __name__ == '__main__':
    main()
