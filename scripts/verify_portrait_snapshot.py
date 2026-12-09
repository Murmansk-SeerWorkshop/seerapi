# SPDX-License-Identifier: MIT
"""Read back one corrected portrait snapshot from its public mirrors.

This is the release gate between "the corrected commit was pushed" and "the
database may point consumers at it". It downloads every corrected entry from
the primary raw mirror and from jsDelivr, and proves:

* the bytes are the ones the manifest declares (SHA-256),
* the PNG decodes and its RGBA pixels are the declared pixels,
* the corrected pixels differ from the official original at ``base_revision``
  (so a mirror serving an old/uncorrected file is rejected),
* both mirrors agree.

Any mismatch fails the build: a manifest is never published ahead of the bytes
it describes.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Sequence
import hashlib
import io
import json
from pathlib import Path
import sys

if __package__:
    from .apply_portrait_snapshot import (
        PortraitSnapshot,
        PortraitSnapshotError,
        load_snapshot,
    )
else:
    from apply_portrait_snapshot import (  # type: ignore[import-not-found]
        PortraitSnapshot,
        PortraitSnapshotError,
        load_snapshot,
    )


MIRROR_RAW = 'raw'
MIRROR_JSDELIVR = 'jsdelivr'
RAW_URL = 'https://raw.githubusercontent.com/{repository}/{revision}/{path}'
JSDELIVR_URL = 'https://cdn.jsdelivr.net/gh/{repository}@{revision}/{path}'


class SnapshotReadbackError(ValueError):
    """Raised when a public mirror cannot prove the declared corrected bytes."""


def _png_pixels_sha256(data: bytes) -> str:
    try:
        from PIL import Image
    except ImportError as error:  # pragma: no cover - CI installs Pillow
        raise SnapshotReadbackError(
            'Pillow is required to verify portrait pixels'
        ) from error
    try:
        with Image.open(io.BytesIO(data)) as image:
            converted = image.convert('RGBA')
    except OSError as error:
        raise SnapshotReadbackError(
            f'portrait is not a decodable PNG: {error}'
        ) from error
    width, height = converted.size
    if width <= 0 or height <= 0:
        raise SnapshotReadbackError('portrait has empty dimensions')
    return hashlib.sha256(converted.tobytes()).hexdigest()


def _url(template: str, *, repository: str, revision: str, path: str) -> str:
    return template.format(repository=repository, revision=revision, path=path)


def verify_entry(
    snapshot: PortraitSnapshot,
    *,
    entry_id: str,
    fetch_bytes: Callable[[str], bytes],
    compare_base: bool = True,
    cache: dict[str, bytes] | None = None,
) -> dict[str, object]:
    entry = next(
        (item for item in snapshot.entries if item.display_id == entry_id), None
    )
    if entry is None:
        raise SnapshotReadbackError(f'snapshot has no entry for display id {entry_id}')
    store = cache if cache is not None else {}
    mirrors: dict[str, str] = {}
    failure: dict[str, str] = {}
    for name, template in ((MIRROR_RAW, RAW_URL), (MIRROR_JSDELIVR, JSDELIVR_URL)):
        url = _url(
            template,
            repository=snapshot.repository,
            revision=snapshot.revision,
            path=entry.path,
        )
        try:
            data = store.get(url)
            if data is None:
                data = fetch_bytes(url)
                store[url] = data
        except OSError as error:
            failure[name] = f'fetch failed: {error}'
            continue
        actual_sha256 = hashlib.sha256(data).hexdigest()
        if actual_sha256 != entry.sha256:
            failure[name] = (
                f'bytes sha256 {actual_sha256} != manifest {entry.sha256} '
                f'(mirror served a different encoding or an uncorrected file)'
            )
            continue
        try:
            pixels_sha256 = _png_pixels_sha256(data)
        except SnapshotReadbackError as error:
            failure[name] = str(error)
            continue
        if pixels_sha256 != entry.pixels_sha256:
            failure[name] = (
                f'pixels sha256 {pixels_sha256} != manifest {entry.pixels_sha256}'
            )
            continue
        mirrors[name] = actual_sha256
    if compare_base:
        try:
            base_data = store.get(entry.path)
            if base_data is None:
                base_url = _url(
                    RAW_URL,
                    repository=snapshot.repository,
                    revision=snapshot.base_revision,
                    path=entry.path,
                )
                base_data = fetch_bytes(base_url)
                store[entry.path] = base_data
            base_pixels = _png_pixels_sha256(base_data)
        except (OSError, SnapshotReadbackError) as error:
            failure['base'] = f'cannot read base original: {error}'
            base_pixels = None
        if base_pixels is not None and base_pixels == entry.pixels_sha256:
            failure['base'] = (
                'corrected pixels equal the official original; correction is not installed'
            )
    if failure:
        raise SnapshotReadbackError(
            f'entry {entry_id} failed readback: '
            + '; '.join(f'{name}: {reason}' for name, reason in sorted(failure.items()))
        )
    return {
        'display_id': entry.display_id,
        'path': entry.path,
        'mirrors': sorted(mirrors),
    }


def verify_snapshot(
    snapshot: PortraitSnapshot,
    *,
    fetch_bytes: Callable[[str], bytes],
    compare_base: bool = True,
    subset: Sequence[str] | None = None,
) -> dict[str, object]:
    cache: dict[str, bytes] = {}
    selected = (
        [entry.display_id for entry in snapshot.entries]
        if subset is None
        else list(subset)
    )
    unknown = set(selected) - {entry.display_id for entry in snapshot.entries}
    if unknown:
        raise SnapshotReadbackError(
            'unknown display ids: ' + ', '.join(sorted(unknown))
        )
    verified: list[dict[str, object]] = []
    errors: list[str] = []
    for display_id in selected:
        try:
            verified.append(
                verify_entry(
                    snapshot,
                    entry_id=display_id,
                    fetch_bytes=fetch_bytes,
                    compare_base=compare_base,
                    cache=cache,
                )
            )
        except SnapshotReadbackError as error:
            errors.append(str(error))
    if errors:
        raise SnapshotReadbackError(
            f'{len(errors)} portrait(s) failed readback: ' + '; '.join(errors)
        )
    return {
        'snapshot': {'ref': snapshot.ref, 'revision': snapshot.revision},
        'base_revision': snapshot.base_revision,
        'verified': len(verified),
        'mirrors': {MIRROR_RAW: True, MIRROR_JSDELIVR: True},
        'entries': verified,
    }


def _default_fetch_bytes(url: str) -> bytes:
    from urllib.request import Request, urlopen

    request = Request(url, headers={'User-Agent': 'seerapi-build/1.0'})
    with urlopen(request, timeout=120) as response:
        return response.read()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--revision')
    parser.add_argument('--ref')
    parser.add_argument('--only', nargs='*')
    parser.add_argument('--json-report', type=Path)
    parser.add_argument('--no-compare-base', action='store_true')
    args = parser.parse_args(argv)
    snapshot = load_snapshot(args.manifest, revision=args.revision, ref=args.ref)
    report = verify_snapshot(
        snapshot,
        fetch_bytes=_default_fetch_bytes,
        compare_base=not args.no_compare_base,
        subset=args.only,
    )
    if args.json_report:
        args.json_report.write_text(
            json.dumps(report, indent=2) + '\n', encoding='utf-8'
        )
    print(  # noqa: T201 - CLI output
        json.dumps(
            {key: report[key] for key in ('snapshot', 'verified')},
            separators=(',', ':'),
        )
    )
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (SnapshotReadbackError, PortraitSnapshotError) as error:
        print(f'error: {error}', file=sys.stderr)  # noqa: T201 - CLI output
        raise SystemExit(1) from error
