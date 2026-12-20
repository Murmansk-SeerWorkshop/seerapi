# SPDX-License-Identifier: MIT
"""Bind one published corrected-portrait snapshot to a SeerAPI database build.

The corrected portrait bytes live in the immutable asset repository snapshot
published by the bake/publish pipeline. This module never downloads portrait
images: it proves that every corrected entry is a real blob of the declared
snapshot commit, rewrites the release-owned ``render_asset_manifest`` table so
consumers resolve ``pet_body`` (and every other default-snapshot kind) from that
snapshot, and records the content identities consumers verify.

The legacy ``pet_portrait_correction`` BLOB table is removed here: corrected
portraits are delivered through the normal asset system, never embedded in the
shipped database.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import subprocess
from time import monotonic

if __package__:
    from .build_seerapi_data_db import (
        RENDER_ASSET_MANIFEST_REPOSITORIES_KEY,
        RENDER_ASSET_MANIFEST_REVISION_KEY,
    )
    from .render_asset_manifest_build import render_asset_manifest_revision
    from .render_asset_manifest_types import RenderAssetManifestEntry
else:
    from build_seerapi_data_db import (  # type: ignore[import-not-found]
        RENDER_ASSET_MANIFEST_REPOSITORIES_KEY,
        RENDER_ASSET_MANIFEST_REVISION_KEY,
    )
    from render_asset_manifest_build import (  # type: ignore[import-not-found]
        render_asset_manifest_revision,
    )
    from render_asset_manifest_types import (  # type: ignore[import-not-found]
        RenderAssetManifestEntry,
    )


FORMAT = 'seer-portrait-assets/1'
SHA1_PATTERN = re.compile(r'^[0-9a-f]{40}$')
SHA256_PATTERN = re.compile(r'^[0-9a-f]{64}$')
ASSET_REPOSITORY = 'Murmansk-SeerWorkshop/seer-unity-assets'
LEGACY_CORRECTION_TABLE = 'pet_portrait_correction'
DEFAULT_SNAPSHOT_KIND = 'default'
PET_BODY_KIND = 'pet_body'


class PortraitSnapshotError(ValueError):
    """Raised when a snapshot cannot be bound to the build it declares."""


@dataclass(frozen=True, slots=True)
class PortraitEntry:
    display_id: str
    path: str
    blob_sha1: str
    sha256: str
    pixels_sha256: str
    rule: str
    fallback_urls: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PortraitSnapshot:
    repository: str
    ref: str
    revision: str
    base_revision: str
    config: str
    entries: tuple[PortraitEntry, ...]

    @classmethod
    def from_payload(
        cls,
        payload: Mapping[str, object],
        *,
        revision: str | None = None,
        ref: str | None = None,
    ) -> PortraitSnapshot:
        if payload.get('format') != FORMAT:
            raise PortraitSnapshotError(
                f'unexpected manifest format: {payload.get("format")!r}'
            )
        snapshot = payload.get('snapshot')
        source = payload.get('source')
        raw_entries = payload.get('entries')
        if not isinstance(snapshot, Mapping) or not isinstance(source, Mapping):
            raise PortraitSnapshotError(
                'manifest must contain snapshot and source objects'
            )
        if not isinstance(raw_entries, Mapping):
            raise PortraitSnapshotError('manifest must contain an entries object')
        repository = str(snapshot.get('repository', ''))
        declared_revision = str(snapshot.get('revision') or '')
        declared_ref = str(snapshot.get('ref') or '')
        resolved_revision = revision or declared_revision
        resolved_ref = ref or declared_ref
        base_revision = str(source.get('base_revision', ''))
        if repository != ASSET_REPOSITORY:
            raise PortraitSnapshotError(f'unexpected asset repository: {repository!r}')
        if not SHA1_PATTERN.fullmatch(resolved_revision):
            raise PortraitSnapshotError(
                'snapshot revision must be a full commit SHA (pass --revision to stamp one)'
            )
        if not SHA1_PATTERN.fullmatch(base_revision):
            raise PortraitSnapshotError(
                'snapshot base_revision must be a full commit SHA'
            )
        if resolved_revision == base_revision:
            raise PortraitSnapshotError(
                'corrected snapshot revision must differ from its base'
            )
        entries: list[PortraitEntry] = []
        for raw_key, raw_entry in sorted(
            raw_entries.items(), key=lambda item: int(item[0])
        ):
            display_id = str(raw_key)
            if not display_id.isdigit():
                raise PortraitSnapshotError(
                    f'entry key is not a display id: {display_id!r}'
                )
            if not isinstance(raw_entry, Mapping):
                raise PortraitSnapshotError(f'entry {display_id} is not an object')
            path = str(raw_entry.get('path', ''))
            blob_sha1 = str(raw_entry.get('blob_sha1', ''))
            sha256 = str(raw_entry.get('sha256', ''))
            pixels_sha256 = str(raw_entry.get('pixels_sha256', ''))
            expected_path = f'newseer/assets/art/ui/assets/pet/body/{display_id}.png'
            if path != expected_path:
                raise PortraitSnapshotError(
                    f'entry {display_id} has unexpected path {path!r}'
                )
            if not SHA1_PATTERN.fullmatch(blob_sha1):
                raise PortraitSnapshotError(f'entry {display_id} has invalid blob sha1')
            if not SHA256_PATTERN.fullmatch(sha256):
                raise PortraitSnapshotError(f'entry {display_id} has invalid sha256')
            if not SHA256_PATTERN.fullmatch(pixels_sha256):
                raise PortraitSnapshotError(
                    f'entry {display_id} has invalid pixels sha256'
                )
            fallback_urls = raw_entry.get('fallback_urls', [])
            if not isinstance(fallback_urls, list) or not all(
                isinstance(url, str) and url.startswith('https://')
                for url in fallback_urls
            ):
                raise PortraitSnapshotError(
                    f'entry {display_id} has invalid fallback URLs'
                )
            entries.append(
                PortraitEntry(
                    display_id=display_id,
                    path=path,
                    blob_sha1=blob_sha1,
                    sha256=sha256,
                    pixels_sha256=pixels_sha256,
                    rule=str(raw_entry.get('rule', '')),
                    fallback_urls=tuple(fallback_urls),
                )
            )
        return cls(
            repository=repository,
            ref=resolved_ref,
            revision=resolved_revision,
            base_revision=base_revision,
            config=str(source.get('config', '')),
            entries=tuple(entries),
        )

    def normalized(self) -> dict[str, object]:
        return {
            'format': FORMAT,
            'snapshot': {
                'repository': self.repository,
                'ref': self.ref,
                'revision': self.revision,
            },
            'source': {
                'base_revision': self.base_revision,
                'config': self.config,
            },
            'entries': {
                entry.display_id: {
                    'path': entry.path,
                    'blob_sha1': entry.blob_sha1,
                    'sha256': entry.sha256,
                    'pixels_sha256': entry.pixels_sha256,
                    'rule': entry.rule,
                }
                for entry in self.entries
            },
        }


@dataclass(frozen=True, slots=True)
class ApplyResult:
    rewritten_rows: int
    corrected_rows: int
    inserted_rows: int
    dropped_legacy_table: bool
    manifest_revision: str


def load_snapshot(
    path: Path,
    *,
    revision: str | None = None,
    ref: str | None = None,
) -> PortraitSnapshot:
    return PortraitSnapshot.from_payload(
        json.loads(path.read_text(encoding='utf-8')),
        revision=revision,
        ref=ref,
    )


def _read_metadata(connection: sqlite3.Connection) -> dict[str, str]:
    return dict(connection.execute('SELECT key, value FROM seerapi_metadata'))


def _default_snapshot(metadata: Mapping[str, str]) -> dict[str, object]:
    raw = metadata.get(RENDER_ASSET_MANIFEST_REPOSITORIES_KEY)
    if raw is None:
        raise PortraitSnapshotError(
            'database has no render asset repositories metadata'
        )
    repositories = json.loads(raw)
    if not isinstance(repositories, dict) or DEFAULT_SNAPSHOT_KIND not in repositories:
        raise PortraitSnapshotError('database has no default render asset snapshot')
    snapshot = repositories[DEFAULT_SNAPSHOT_KIND]
    if not isinstance(snapshot, dict):
        raise PortraitSnapshotError('default render asset snapshot is malformed')
    return snapshot


def _rewrite_source(
    source: str,
    *,
    repository: str,
    old_revision: str,
    new_revision: str,
) -> str | None:
    prefix = f'{repository}@{old_revision}:'
    if not source.startswith(prefix):
        return None
    return f'{repository}@{new_revision}:' + source[len(prefix) :]


def _source_parts(source: str) -> tuple[str, str] | None:
    """Split a ``repo@rev:path#blob:sha`` source into (path, blob sha)."""

    marker = '#blob:'
    if marker not in source or ':' not in source:
        return None
    path, blob = source.rsplit(marker, 1)
    return path.split(':', 1)[1], blob


def prior_metadata(path: Path | None, full: bool) -> dict[str, str]:
    if full or path is None or not path.is_file() or not path.stat().st_size:
        return {}
    conn = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)
    try:
        return _read_metadata(conn)
    finally:
        conn.close()


def verification_keys(snapshot: PortraitSnapshot, evidence: bytes) -> dict[str, str]:
    # This proof covers only the prepublication Git tree check. The independent
    # mirror readback and current official rule evaluation always run.
    scripts = Path(__file__).parent
    digest = hashlib.sha256(evidence)
    for file in (
        Path(__file__),
        scripts / 'verify_portrait_snapshot.py',
        scripts.parent / 'patches/portrait-corrections/refresh.py',
        scripts.parent / 'patches/portrait-corrections/placement_verification.py',
        scripts.parent / 'patches/portrait-corrections/materialize.py',
    ):
        digest.update(hashlib.sha256(file.read_bytes()).digest())
    keys = {}
    for entry in snapshot.entries:
        item = replace(snapshot, entries=(entry,)).normalized()
        proof = digest.copy()
        proof.update(json.dumps(item, sort_keys=True).encode())
        keys[entry.display_id] = proof.hexdigest()
    return keys


def reference_plan(sources, previous, snapshot):
    """Only immutable head/type blobs can supply previously decoded pixels."""
    try:
        refs = json.loads(previous.get('official_art_v1', '{}')).get('references', {})
    except (ValueError, AttributeError, TypeError):
        refs = {}
    if (
        not isinstance(refs, dict)
        or previous.get('portrait_asset_base_revision') != snapshot.base_revision
    ):
        refs = {}
    hits, paths = {}, set()
    for source in sources:
        new = _rewrite_source(
            source,
            repository=snapshot.repository,
            old_revision=snapshot.base_revision,
            new_revision=snapshot.revision,
        )
        if not new:
            continue
        path, sep, blob = new.partition(':')[2].partition('#blob:')
        if (
            not sep
            or not SHA1_PATTERN.fullmatch(blob)
            or not re.fullmatch(
                r'newseer/assets/art/ui/assets/(?:pet/head|pettype)/[a-zA-Z0-9_-]+\.png',
                path,
            )
        ):
            continue
        pixels = refs.get(new)
        if (
            isinstance(pixels, list)
            and len(pixels) == 3
            and all(type(n) is int and n > 0 for n in pixels[:2])
            and isinstance(pixels[2], str)
            and SHA256_PATTERN.fullmatch(pixels[2])
        ):
            hits[new] = pixels
        else:
            paths.add(path)
    return hits, sorted(paths)


def apply_snapshot(
    connection: sqlite3.Connection,
    snapshot: PortraitSnapshot,
    *,
    release_revision: str,
    verified_pixels=None,
) -> ApplyResult:
    """Rewrite every default-snapshot row onto the corrected snapshot commit."""

    metadata = _read_metadata(connection)
    default = _default_snapshot(metadata)
    repository = str(default.get('repository', ''))
    old_revision = str(default.get('revision', ''))
    if repository != snapshot.repository:
        raise PortraitSnapshotError(
            f'database default snapshot repository {repository!r} '
            f'does not match manifest repository {snapshot.repository!r}'
        )
    if not SHA1_PATTERN.fullmatch(old_revision):
        raise PortraitSnapshotError(
            'database default snapshot revision is not a commit SHA'
        )
    if old_revision != snapshot.base_revision:
        raise PortraitSnapshotError(
            f'database default snapshot revision {old_revision} '
            f'is not the manifest base revision {snapshot.base_revision}'
        )
    corrected = {entry.display_id: entry for entry in snapshot.entries}
    rows = list(
        connection.execute(
            'SELECT asset_kind, asset_key, sha256, release_revision, available, source '
            'FROM render_asset_manifest ORDER BY asset_kind, asset_key'
        )
    )
    entries: list[RenderAssetManifestEntry] = []
    rewritten = 0
    corrected_rows = 0
    seen: set[str] = set()
    for asset_kind, asset_key, sha256, row_release_revision, available, source in rows:
        kind = str(asset_kind)
        key = str(asset_key)
        new_source = _rewrite_source(
            str(source),
            repository=repository,
            old_revision=old_revision,
            new_revision=snapshot.revision,
        )
        if new_source is None:
            new_source = str(source)
        else:
            rewritten += 1
        row_sha256 = str(sha256)
        row_available = bool(available)
        entry = corrected.get(key) if kind == PET_BODY_KIND else None
        if entry is not None:
            parts = _source_parts(new_source)
            row_path = parts[0] if parts else None
            if row_path != entry.path:
                raise PortraitSnapshotError(
                    f'pet_body {key} source path {row_path!r} '
                    f'does not match manifest path {entry.path!r}'
                )
            new_source = (
                f'{repository}@{snapshot.revision}:{entry.path}#blob:{entry.blob_sha1}'
            )
            row_sha256 = entry.sha256
            row_available = True
            corrected_rows += 1
            seen.add(key)
        entries.append(
            RenderAssetManifestEntry(
                asset_kind=kind,
                asset_key=key,
                sha256=row_sha256,
                release_revision=str(row_release_revision),
                available=row_available,
                source=new_source,
            )
        )
    inserted_entries: list[RenderAssetManifestEntry] = [
        RenderAssetManifestEntry(
            asset_kind=PET_BODY_KIND,
            asset_key=display_id,
            sha256=entry.sha256,
            release_revision=release_revision,
            available=True,
            source=f'{repository}@{snapshot.revision}:{entry.path}#blob:{entry.blob_sha1}',
        )
        for display_id, entry in corrected.items()
        if display_id not in seen
    ]
    entries.extend(inserted_entries)
    bound = seen | {entry.asset_key for entry in inserted_entries}
    missing = set(corrected) - bound
    if missing:
        raise PortraitSnapshotError(
            'corrected entries were not bound to the manifest: '
            + ', '.join(sorted(missing))
        )
    entries.sort(key=lambda item: (item.asset_kind, item.asset_key))
    manifest_revision = render_asset_manifest_revision(tuple(entries))
    repositories = json.loads(metadata[RENDER_ASSET_MANIFEST_REPOSITORIES_KEY])
    repositories[DEFAULT_SNAPSHOT_KIND] = {
        'repository': repository,
        'revision': snapshot.revision,
    }
    dropped_legacy = False
    if connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (LEGACY_CORRECTION_TABLE,),
    ).fetchone():
        connection.execute(f'DROP TABLE {LEGACY_CORRECTION_TABLE}')
        dropped_legacy = True
    available_count = sum(1 for entry in entries if entry.available)
    updated_at_row = connection.execute(
        'SELECT updated_at FROM render_asset_manifest LIMIT 1'
    ).fetchone()
    updated_at = float(updated_at_row[0]) if updated_at_row else 0.0
    with connection:
        connection.executemany(
            'UPDATE render_asset_manifest SET sha256 = ?, available = ?, source = ? '
            'WHERE asset_kind = ? AND asset_key = ?',
            [
                (
                    entry.sha256,
                    int(entry.available),
                    entry.source,
                    entry.asset_kind,
                    entry.asset_key,
                )
                for entry in entries
            ],
        )
        connection.executemany(
            'INSERT INTO render_asset_manifest '
            '(asset_kind, asset_key, sha256, release_revision, available, source, updated_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?)',
            [
                (
                    entry.asset_kind,
                    entry.asset_key,
                    entry.sha256,
                    entry.release_revision,
                    int(entry.available),
                    entry.source,
                    updated_at,
                )
                for entry in inserted_entries
            ],
        )
        if __package__:
            from .official_art import build_art
        else:
            from official_art import build_art
        art = build_art(
            entries,
            metadata.get('effect_icon_unity_package_version', ''),
            verified_pixels=verified_pixels,
        )
        if verified_pixels is not None:
            facts = json.loads(art)
            if not verified_pixels.keys() <= (
                facts['references'].keys() | facts['rows'].keys()
            ):
                raise PortraitSnapshotError('Lost previously verified pixel references')
        connection.executemany(
            'INSERT INTO seerapi_metadata (key, value) VALUES (?, ?) '
            'ON CONFLICT(key) DO UPDATE SET value = excluded.value',
            [
                (RENDER_ASSET_MANIFEST_REVISION_KEY, manifest_revision),
                ('official_art_v1', art),
                (
                    RENDER_ASSET_MANIFEST_REPOSITORIES_KEY,
                    json.dumps(repositories, separators=(',', ':'), sort_keys=True),
                ),
                ('render_asset_manifest_count', str(len(entries))),
                ('render_asset_manifest_available_count', str(available_count)),
                ('portrait_asset_repository', repository),
                ('portrait_asset_ref', snapshot.ref),
                ('portrait_asset_revision', snapshot.revision),
                ('portrait_asset_base_revision', snapshot.base_revision),
                ('portrait_asset_config', snapshot.config),
                (
                    'render_asset_fallback_urls',
                    json.dumps(
                        {
                            PET_BODY_KIND: {
                                entry.display_id: entry.fallback_urls
                                for entry in snapshot.entries
                                if entry.fallback_urls
                            }
                        },
                        separators=(',', ':'),
                        sort_keys=True,
                    ),
                ),
            ],
        )
    return ApplyResult(
        rewritten_rows=rewritten,
        corrected_rows=corrected_rows,
        inserted_rows=len(inserted_entries),
        dropped_legacy_table=dropped_legacy,
        manifest_revision=manifest_revision,
    )


def verify_remote_tree(snapshot: PortraitSnapshot, *, download_json) -> None:
    """Prove every corrected entry is the recorded blob at the declared commit.

    The recursive tree endpoint truncates large repositories (this one has 42k+
    blobs), so every entry is read through the contents API at the exact commit;
    a missing or redirected response can never weaken the check.
    """

    for entry in snapshot.entries:
        url = (
            f'https://api.github.com/repos/{snapshot.repository}/contents/'
            f'{entry.path}?ref={snapshot.revision}'
        )
        payload = download_json(url)
        if not isinstance(payload, dict) or payload.get('type') != 'file':
            raise PortraitSnapshotError(
                f'snapshot {snapshot.revision} has no {entry.path}'
            )
        actual = str(payload.get('sha', ''))
        if actual != entry.blob_sha1:
            raise PortraitSnapshotError(
                f'snapshot {snapshot.revision} {entry.path} blob {actual} '
                f'does not match manifest blob {entry.blob_sha1}'
            )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, required=True)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument(
        '--revision', help='stamp this commit SHA when the tree manifest has none'
    )
    parser.add_argument(
        '--ref', help='stamp this ref/tag name when the tree manifest has none'
    )
    parser.add_argument('--json-report', type=Path)
    parser.add_argument('--previous', type=Path)
    parser.add_argument('--assets', type=Path)
    parser.add_argument('--evidence', type=Path)
    parser.add_argument('--full', action='store_true')
    parser.add_argument(
        '--verify-remote',
        action='store_true',
        help='prove every entry exists in the declared snapshot commit',
    )
    args = parser.parse_args(argv)
    snapshot = load_snapshot(args.manifest, revision=args.revision, ref=args.ref)
    previous = prior_metadata(args.previous, args.full)
    keys = {}
    started = monotonic()
    if args.verify_remote:
        from urllib.request import Request, urlopen

        def download_json(url: str) -> dict[str, object]:
            headers = {'Accept': 'application/vnd.github+json'}
            token = __import__('os').environ.get('SEERAPI_ASSET_READ_TOKEN')
            if token:
                headers['Authorization'] = f'Bearer {token}'
            request = Request(url, headers=headers)
            with urlopen(request, timeout=120) as response:
                return json.loads(response.read().decode('utf-8'))

        pending = snapshot.entries
        if args.evidence:
            keys = verification_keys(snapshot, args.evidence.read_bytes())
            try:
                old = json.loads(previous.get('portrait_tree_proofs_v1', '{}'))
            except ValueError:
                old = {}
            if isinstance(old, dict):
                pending = tuple(
                    e for e in pending if old.get(e.display_id) != keys[e.display_id]
                )
        verify_remote_tree(
            replace(snapshot, entries=pending), download_json=download_json
        )
        print(  # noqa: T201 - CI timing
            f'Git tree: checked {len(pending)}/{len(snapshot.entries)} in {monotonic() - started:.2f}s',
            flush=True,
        )
    with sqlite3.connect(args.database) as connection:
        hits = None
        if args.assets:
            started = monotonic()
            sources = connection.execute(
                'SELECT DISTINCT source FROM render_asset_manifest WHERE available=1'
            )
            hits, paths = reference_plan((r[0] for r in sources), previous, snapshot)
            if paths:
                subprocess.run(
                    [
                        'git',
                        '-C',
                        str(args.assets),
                        'restore',
                        '--source=' + snapshot.base_revision,
                        '--worktree',
                        '--pathspec-from-file=-',
                        '--pathspec-file-nul',
                    ],
                    input=b'\0'.join(p.encode() for p in paths),
                    check=True,
                )
            print(  # noqa: T201 - CI timing
                f'References: reused {len(hits)}, restored {len(paths)} in {monotonic() - started:.2f}s',
                flush=True,
            )
        started = monotonic()
        release_revision = dict(
            connection.execute('SELECT key, value FROM seerapi_metadata')
        ).get('config_package_version', '')
        if not release_revision:
            raise PortraitSnapshotError('database has no config_package_version')
        result = apply_snapshot(
            connection,
            snapshot,
            release_revision=release_revision,
            verified_pixels=hits,
        )
        if keys:
            connection.execute(
                "INSERT OR REPLACE INTO seerapi_metadata(key,value) VALUES ('portrait_tree_proofs_v1',?)",
                (json.dumps(keys, sort_keys=True),),
            )
        print(f'Database binding: {monotonic() - started:.2f}s', flush=True)  # noqa: T201
    report = {
        'snapshot': {'ref': snapshot.ref, 'revision': snapshot.revision},
        'base_revision': snapshot.base_revision,
        'entries': len(snapshot.entries),
        'rewritten_rows': result.rewritten_rows,
        'corrected_rows': result.corrected_rows,
        'inserted_rows': result.inserted_rows,
        'dropped_legacy_table': result.dropped_legacy_table,
        'manifest_revision': result.manifest_revision,
    }
    if args.json_report:
        args.json_report.write_text(
            json.dumps(report, indent=2) + '\n', encoding='utf-8'
        )
    print(json.dumps(report, separators=(',', ':')))  # noqa: T201 - CLI output
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
