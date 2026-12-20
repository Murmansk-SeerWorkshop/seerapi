# SPDX-License-Identifier: MIT
import hashlib
import json
from types import SimpleNamespace

import pytest

from scripts import official_art


def test_verified_sprite_uses_extracted_region(monkeypatch):
    unity = pytest.importorskip('UnityPy')
    from PIL import Image

    class Sprite:
        image = Image.new('RGBA', (3, 2), 'blue')

    path = 'assets/art/ui/assets/pettype/1.png'
    obj = SimpleNamespace(
        type=SimpleNamespace(name='Sprite'), deref_parse_as_object=Sprite
    )
    monkeypatch.setattr(unity.classes, 'Sprite', Sprite)
    monkeypatch.setattr(unity, 'load', lambda _: SimpleNamespace(container={path: obj}))
    rows, ambiguous = official_art.verified_rows(b'fixture', {path})
    assert not ambiguous
    assert rows[path][2:] == (3, 2, hashlib.sha256(Sprite.image.tobytes()).hexdigest())


def test_version_and_coverage(tmp_path, monkeypatch):
    version = '20261216000000'
    data = b'fixture'
    name = hashlib.md5(data, usedforsecurity=False).hexdigest()
    (tmp_path / name).write_bytes(data)
    manifest = tmp_path / f'PackageManifest_DefaultPackage_{version}.bytes'
    manifest.write_bytes(
        b'OOY\0\x05\x001.5.2' + bytes(9) + b'DefaultPackage\x0e\x00' + version.encode()
    )
    path = 'assets/game/ui/autocard/s2chip/1.png'
    info = SimpleNamespace(file_size=len(data), file_hash=name)
    monkeypatch.setattr(
        official_art,
        'parse_package_manifest',
        lambda *a, **kw: SimpleNamespace(assets={path: info}),
    )
    monkeypatch.setattr(
        official_art,
        'verified_rows',
        lambda *a: ({path: ('a' * 40, 'b' * 64, 100, 100, 'c' * 64)}, set()),
    )
    entries = [
        SimpleNamespace(
            asset_kind='chip',
            available=True,
            source=f'repo@rev:newseer/{p}#blob:{blob}',
        )
        for p, blob in [
            (path, 'a' * 40),
            (path, 'd' * 40),
            ('assets/missing.png', 'b' * 40),
        ]
    ]
    result = json.loads(official_art.build_art(entries, version, tmp_path))
    assert result['counts']['chip'] == {'verified': 1, 'ambiguous': 1, 'missing': 1}
    assert list(result['rows']) == [entries[0].source]
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv('SEER_DEFAULT_PACKAGE_DIR', raising=False)
    monkeypatch.delenv('SEERAPI_DATA_OFFICIAL_PACKAGE_CACHE_DIR', raising=False)
    cache = tmp_path / '.cache/official-packages/DefaultPackage'
    cache.mkdir(parents=True)
    (cache / manifest.name).write_bytes(manifest.read_bytes())
    (cache / 'PackageManifest_DefaultPackage.version').write_text(version)
    cold = json.loads(official_art.build_art(entries, ''))
    assert cold['version'] == version
    assert cold['locations'] == {path: [name, len(data)]}
    assert not cold['rows']
    assert not json.loads(official_art.build_art(entries, '20261217000000', tmp_path))[
        'rows'
    ]
    manifest.write_bytes(b'wrong version')
    with pytest.raises(ValueError, match='Wrong DefaultPackage'):
        official_art.build_art(entries, version, tmp_path)


def test_missing_bundle_keeps_only_blob_verified_pixels(tmp_path, monkeypatch):
    from PIL import Image

    monkeypatch.setenv('SEER_RENDER_REFERENCE_DIR', str(tmp_path))
    path = tmp_path / 'newseer/assets/a.png'
    path.parent.mkdir(parents=True)
    image = Image.new('RGBA', (3, 2), 'red')
    image.save(path)
    data = path.read_bytes()
    blob = hashlib.sha1(
        b'blob %d\0' % len(data) + data, usedforsecurity=False
    ).hexdigest()
    source = 'repo@rev:newseer/assets/a.png#blob:' + blob
    entry = SimpleNamespace(asset_kind='chip', available=True, source=source)
    result = json.loads(official_art.build_art([entry], '20261216000000', tmp_path))
    assert result['references'][source] == [
        3,
        2,
        hashlib.sha256(image.tobytes()).hexdigest(),
    ]
    path.unlink()
    warm = official_art.build_art(
        [entry], '20261216000000', tmp_path, verified_pixels=result['references']
    )
    assert json.loads(warm) == result
    Image.new('RGBA', (3, 2), 'blue').save(path)
    assert not json.loads(official_art.build_art([entry], '20261216000000', tmp_path))[
        'references'
    ]
