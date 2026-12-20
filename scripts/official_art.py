# SPDX-License-Identifier: MIT
"""Build official_art_v1 from a local, versioned DefaultPackage mirror."""

from collections import Counter, defaultdict
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re

if __package__:
    from .config_package_sources import parse_package_manifest
else:
    from config_package_sources import parse_package_manifest


def verified_rows(data, paths):
    import UnityPy
    from UnityPy.classes import Sprite, Texture2D

    rows = {}
    ambiguous = set()
    sha = hashlib.sha256(data).hexdigest()
    for path, obj in UnityPy.load(data).container.items():
        path = path.lower()
        if path not in paths or obj.type.name not in {'Texture2D', 'Sprite'}:
            continue
        if path in rows:
            ambiguous.add(path)
            continue
        texture = obj.deref_parse_as_object()
        if not isinstance(texture, (Texture2D, Sprite)):
            continue
        image = texture.image.convert('RGBA')
        output = BytesIO()
        image.save(output, format='PNG')
        png = output.getvalue()
        blob = hashlib.sha1(
            b'blob %d\0' % len(png) + png, usedforsecurity=False
        ).hexdigest()
        rows[path] = (
            blob,
            sha,
            *image.size,
            hashlib.sha256(image.tobytes()).hexdigest(),
        )
    return rows, ambiguous


def reference_roots():
    roots = [
        Path('seer-unity-assets'),
        Path('../seer-unity-assets'),
        Path('.cache/seer-unity-assets'),
    ]
    if root := os.getenv('SEER_RENDER_REFERENCE_DIR'):
        roots.insert(0, Path(root))
    if runner := os.getenv('RUNNER_TEMP'):
        roots.extend(
            Path(runner) / 'corrected-portraits' / name for name in ('staged', 'assets')
        )
    return [root.resolve() for root in roots if root.is_dir()]


def reference_pixels(source, roots):
    """A differently encoded PNG is equivalent only after checking its Git identity."""
    if not roots:
        return None
    from PIL import Image

    path, _, expected = source.partition(':')[2].partition('#blob:')
    for base in roots:
        if base.name == 'staged':
            if not path.startswith('newseer/assets/art/ui/assets/pet/body/'):
                continue
            file = (base / 'body' / Path(path).name).resolve()
        else:
            file = (base / path).resolve()
        if not file.is_relative_to(base) or not file.is_file():
            continue
        png = file.read_bytes()
        if (
            hashlib.sha1(
                b'blob %d\0' % len(png) + png, usedforsecurity=False
            ).hexdigest()
            != expected
        ):
            continue
        with Image.open(BytesIO(png)) as im:
            return [*im.size, hashlib.sha256(im.convert('RGBA').tobytes()).hexdigest()]
    return None


def build_art(entries, version, directory=None, *, verified_pixels=None):
    cache = Path(
        os.getenv('SEERAPI_DATA_OFFICIAL_PACKAGE_CACHE_DIR')
        or '.cache/official-packages'
    )
    root = Path(
        directory or os.getenv('SEER_DEFAULT_PACKAGE_DIR') or cache / 'DefaultPackage'
    )
    pointer = root / 'PackageManifest_DefaultPackage.version'
    if not version and pointer.is_file():
        version = pointer.read_text().strip()
    roots = reference_roots()
    locations = {}
    rows = {}
    counts = defaultdict(lambda: {'verified': 0, 'ambiguous': 0, 'missing': 0})
    # Audited IronsBot catalog, DefaultPackage manifest SHA256
    # 32054a3e1d93c6dcd035a64b737eb213b078f96590065060ec4ed412c09f5c35.
    seed = {}
    if version == '20261120150210':
        seed = json.loads(
            Path(__file__).with_name('official_art_20261120150210.json').read_text()
        )
    references = {}
    groups = defaultdict(list)
    index = {}
    conflicts = set()
    if re.fullmatch(r'[0-9]{14}', version or ''):
        manifest = root / f'PackageManifest_DefaultPackage_{version}.bytes'
        if manifest.is_file():
            data = manifest.read_bytes()
            if (
                not data.startswith(b'OOY\0\x05\x001.5.2')
                or data[20:34] != b'DefaultPackage'
                or data[36:50] != version.encode()
            ):
                raise ValueError('Wrong DefaultPackage manifest')
            assets = parse_package_manifest(data, include_dependencies=True).assets
            conflicts = {
                p for p, n in Counter(p.lower() for p in assets).items() if n > 1
            }
            index = {p.lower(): info for p, info in assets.items()}
    for entry in entries:
        counts[entry.asset_kind]['missing'] += 1
        source = entry.source
        path = source.partition(':')[2].partition('#')[0]
        if (
            not entry.available
            or not path.startswith('newseer/assets/')
            or not path.endswith('.png')
        ):
            continue
        path = path.removeprefix('newseer/').lower()
        if source not in references:
            pixels = (verified_pixels or {}).get(source) or reference_pixels(
                source, roots
            )
            if pixels:
                references[source] = pixels
        if path in conflicts:
            counts[entry.asset_kind]['missing'] -= 1
            counts[entry.asset_kind]['ambiguous'] += 1
        elif (
            known := seed.get(source.partition(':')[2].removeprefix('newseer/'))
        ) and not index:
            rows[source] = known
            counts[entry.asset_kind]['verified'] += 1
            counts[entry.asset_kind]['missing'] -= 1
        elif path in index:
            info = index[path]
            if (
                re.fullmatch('[0-9a-f]{32}', info.file_hash)
                and 0 < info.file_size <= 134217728
            ):
                locations[path] = [info.file_hash, info.file_size]
            groups[info.file_hash, info.file_size].append((entry, path))
    for (name, size), items in groups.items():
        if not re.fullmatch('[0-9a-f]{32}', name) or not 0 < size <= 134217728:
            continue
        file = root / name
        if not file.is_file() or file.stat().st_size != size:
            continue
        data = file.read_bytes()
        if hashlib.md5(data, usedforsecurity=False).hexdigest() != name:
            continue
        decoded, ambiguous = verified_rows(data, {p for _, p in items})
        for entry, path in items:
            if path not in decoded:
                continue
            blob, *evidence = decoded[path]
            count = counts[entry.asset_kind]
            count['missing'] -= 1
            known = seed.get(entry.source.partition(':')[2].removeprefix('newseer/'))
            if path in ambiguous or not (
                entry.source.endswith('#blob:' + blob)
                or known == [name, size, *evidence]
                or references.get(entry.source) == evidence[1:]
            ):
                count['ambiguous'] += 1
                continue
            rows[entry.source] = [name, size, *evidence]
            count['verified'] += 1
    return json.dumps(
        {
            'version': version,
            'locations': locations,
            'rows': rows,
            'counts': counts,
            'references': {k: v for k, v in references.items() if k not in rows},
        },
        sort_keys=True,
        separators=(',', ':'),
    )
