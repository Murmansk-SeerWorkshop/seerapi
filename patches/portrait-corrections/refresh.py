"""Recheck every released portrait against the current verified v5 inputs."""

from __future__ import annotations

import argparse
import hashlib
from io import BytesIO
import json
from pathlib import Path
import re
import sqlite3
from time import sleep, time_ns
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

from build import LIMIT, ROOT, digest
from build_http import extract_text_assets
from config_package_sources import BytesReader, parse_package_manifest
from PIL import Image
from publication import PACKAGE_VERSION, require

from solaris.parse.parsers.monsters import MonstersParser

OFFICIAL = 'https://newseer.61.com/Assets/StandaloneWindows64'
MIRROR = 'Murmansk-SeerWorkshop/seer-unity-assets'
BODY = 'Assets/Art/Ui/assets/pet/body/'
GEOMETRY = (
    'Assets/Game/UI/petBag/mainPanel/MainPanelMiddlePart.prefab',
    'Assets/Game/Configs/clientCustom/PetAnimTransformConfig.asset',
)
REF = re.compile(r'[0-9a-f]{40}')


def download(url: str) -> bytes:
    for attempt in range(3):
        try:
            with urlopen(url, timeout=25) as response:
                content = response.read(LIMIT + 1)
            require(len(content) <= LIMIT, f'Oversized official resource: {url}')
            return content
        except HTTPError as error:
            if attempt == 2 or error.code not in {408, 429, 500, 502, 503, 504}:
                raise
        except URLError as error:
            if attempt == 2 or not isinstance(
                error.reason, (TimeoutError, ConnectionError)
            ):
                raise
        except (TimeoutError, ConnectionError):
            if attempt == 2:
                raise
        sleep(2**attempt)
    raise AssertionError('Unreachable download retry state')


def package(name: str, version: str) -> bytes:
    require(
        PACKAGE_VERSION.fullmatch(version) is not None,
        'Invalid official manifest version',
    )
    return download(f'{OFFICIAL}/{name}/PackageManifest_{name}_{version}.bytes')


def model_dependencies(data: bytes, wanted: set[str]) -> dict[str, list[str]]:
    bundles = parse_package_manifest(data).bundles
    reader = BytesReader(data)
    reader.read_u32()
    reader.read_text()
    for _ in range(3):
        reader.read_bool()
    reader.read_i32()
    reader.read_text()
    reader.read_text()
    found = {}
    for _ in range(reader.read_i32()):
        asset = reader.read_text()
        owner = reader.read_i32()
        dependencies = [reader.read_i32() for _ in range(reader.read_u16())]
        if asset in wanted:
            indexes = tuple(dict.fromkeys((owner, *dependencies)))
            require(
                asset not in found
                and all(0 <= index < len(bundles) for index in indexes),
                f'Invalid model dependency record: {asset}',
            )
            found[asset] = [bundles[index].file_hash for index in indexes]
    return found


def source_revision(value: str, ident: int) -> str:
    prefix = f'{MIRROR}@'
    path = f'newseer/assets/art/ui/assets/pet/body/{ident}.png'
    match = re.fullmatch(
        re.escape(prefix)
        + r'([0-9a-f]{40}):'
        + re.escape(path)
        + r'#blob:[0-9a-f]{40}',
        value,
    )
    require(match is not None, f'Missing pinned v5 portrait source: {ident}')
    assert match is not None
    return match[1]


def check_aliases(rows: list[dict], aliases: dict[int, int]) -> None:
    for row in rows:
        ident = row['id']
        require(
            ident in aliases and aliases[ident] == row['official_model']['id'],
            f'Official model mapping changed or missing: {ident}',
        )


def check_snapshot_evidence(
    rows: list[dict],
    default_version: str,
    model_version: str,
    aliases: dict[int, int],
    reference_default_version: str,
) -> None:
    """Check active output entries against the current package identities."""
    if not rows:
        return
    check_aliases(rows, aliases)
    previous = parse_package_manifest(
        package('DefaultPackage', reference_default_version)
    )
    current = parse_package_manifest(package('DefaultPackage', default_version))
    models = model_dependencies(
        package('PetAnimPackage', model_version),
        {row['official_model']['asset'] for row in rows},
    )
    for asset in GEOMETRY:
        require(
            current.assets[asset].file_hash == previous.assets[asset].file_hash,
            f'Official camera or placement changed: {asset}',
        )
    for row in rows:
        ident = row['id']
        expected = row['apply_if']
        require(
            models.get(row['official_model']['asset'])
            == expected['model_bundle_hashes'],
            f'Official model bundle changed: {ident}',
        )
        original = current.assets.get(f'{BODY}{ident}.png')
        require(
            original is not None
            and original.file_hash == expected['official_portrait_bundle_hash'],
            f'Official portrait bundle changed: {ident}',
        )
        donor = row['replacement']['source']
        if donor.get('package') == 'DefaultPackage':
            bundle = current.assets.get(donor['asset'])
            require(
                bundle is not None and bundle.file_hash == donor['bundle_hash'],
                f'Official donor bundle changed: {ident}',
            )


def main() -> None:
    parser = argparse.ArgumentParser(description=check_snapshot_evidence.__doc__)
    parser.add_argument('--snapshot', required=True, type=Path)
    parser.add_argument('--default-version', required=True)
    parser.add_argument('--config-version', required=True)
    parser.add_argument('--package-cache', required=True, type=Path)
    args = parser.parse_args()
    require(
        PACKAGE_VERSION.fullmatch(args.config_version) is not None,
        'Invalid frozen ConfigPackage version',
    )
    rules = json.loads((ROOT / 'manifest.json').read_bytes())
    entries = json.loads(args.snapshot.read_bytes())['entries']
    rows = [row for row in rules['corrections'] if str(row['id']) in entries]
    require(
        len(rows) == len(entries), 'Snapshot contains an unreviewed corrected entry'
    )
    for row in rows:
        entry = entries[str(row['id'])]
        replacement = row['replacement']
        require(
            entry['pixels_sha256'] == replacement['pixels_sha256']
            and entry['rule'] == replacement['type']
            and entry['donor']['id'] == replacement['source_id'],
            f'Snapshot output or donor differs from the reviewed rule: {row["id"]}',
        )
    if not rows:
        return
    config = args.package_cache / 'ConfigPackage'
    package_manifest = parse_package_manifest(
        (
            config / f'PackageManifest_ConfigPackage_{args.config_version}.bytes'
        ).read_bytes()
    )
    bundle = next(
        (
            item
            for item in package_manifest.bundles
            if item.name == 'pgame_configs_bytes'
        ),
        None,
    )
    if bundle is None or re.fullmatch(r'[0-9a-f]{32}', bundle.file_hash) is None:
        raise ValueError('Missing frozen ConfigPackage bundle identity')
    raw = (config / bundle.file_hash).read_bytes()
    require(
        len(raw) == bundle.file_size
        and hashlib.md5(raw).hexdigest() == bundle.file_hash,
        'Frozen ConfigPackage bundle failed integrity check',
    )
    monsters = MonstersParser().parse(
        extract_text_assets(raw, {'monsters.bytes'})['monsters.bytes']
    )['monsters']['monster']
    model_version = (
        download(
            f'{OFFICIAL}/PetAnimPackage/PackageManifest_PetAnimPackage.version?t={time_ns()}'
        )
        .decode('ascii')
        .strip()
    )
    check_snapshot_evidence(
        rows,
        args.default_version,
        model_version,
        {x['id']: x.get('real_id') or x['id'] for x in monsters},
        rules['reference_manifests']['DefaultPackage'],
    )


def check_baseline(database: Path, manifest: Path, config_commit: str) -> None:
    require(
        REF.fullmatch(config_commit) is not None,
        'Missing frozen config source revision',
    )
    data = json.loads(manifest.read_bytes())
    expected_manifest = json.loads((ROOT / 'manifest.json').read_bytes())
    expected_manifest['format'] = 'seer-portrait-corrections'
    expected_manifest['version'] = 1
    for row in expected_manifest['corrections']:
        row['replacement']['path'] = f'portrait-{row["id"]}.png'
    require(
        data == expected_manifest, 'Released manifest differs from reviewed Git rules'
    )
    rows = data['corrections']
    with sqlite3.connect(f'{database.resolve().as_uri()}?mode=ro', uri=True) as conn:
        metadata = dict(conn.execute('SELECT key, value FROM seerapi_metadata'))
        originals = dict(
            conn.execute(
                'SELECT asset_key, source FROM render_asset_manifest '
                "WHERE asset_kind = 'pet_body' AND available = 1"
            )
        )
    if not rows:
        return  # Explicit retirement has no substitutions to apply.
    raw_config = f'https://raw.githubusercontent.com/Murmansk-SeerWorkshop/config-sources/{config_commit}/unity'
    version = download(f'{raw_config}/.version').decode('ascii').strip()
    require(
        version == metadata['config_package_version'],
        'Config snapshot does not match v5',
    )
    monsters = json.loads(download(f'{raw_config}/monsters.json'))['monsters'][
        'monster'
    ]
    check_aliases(rows, {x['id']: x.get('real_id') or x['id'] for x in monsters})
    reference = data['reference_manifests']
    before = parse_package_manifest(
        package('DefaultPackage', reference['DefaultPackage'])
    )
    current = parse_package_manifest(
        package('DefaultPackage', metadata['effect_icon_unity_package_version'])
    )
    for asset in GEOMETRY:
        require(
            current.assets[asset].file_hash == before.assets[asset].file_hash,
            f'Official camera or placement changed: {asset}',
        )
    model_version = (
        download(
            f'{OFFICIAL}/PetAnimPackage/PackageManifest_PetAnimPackage.version?t={time_ns()}'
        )
        .decode('ascii')
        .strip()
    )
    models = model_dependencies(
        package('PetAnimPackage', model_version),
        {row['official_model']['asset'] for row in rows},
    )
    revisions = {
        source_revision(originals[str(row['id'])], row['id'])
        for row in rows
        if str(row['id']) in originals
    }
    for row in rows:
        ident = row['id']
        expected = row['apply_if']
        require(
            models.get(row['official_model']['asset'])
            == expected['model_bundle_hashes'],
            f'Official model bundle changed: {ident}',
        )
        original = current.assets[f'{BODY}{ident}.png']
        require(
            original.file_hash == expected['official_portrait_bundle_hash'],
            f'Official portrait bundle changed; re-audit {ident} before publishing',
        )
        source = originals.get(str(ident))
        if source:
            revision = source_revision(source, ident)
        else:
            require(
                row['replacement']['type'] == 'official_legacy_shared_model'
                and len(revisions) == 1,
                f'Ambiguous or missing official portrait provenance: {ident}',
            )
            revision = next(iter(revisions))
        raw = download(
            f'https://raw.githubusercontent.com/{MIRROR}/{revision}'
            f'/newseer/assets/art/ui/assets/pet/body/{ident}.png'
        )
        if source:
            blob = hashlib.sha1(f'blob {len(raw)}\0'.encode() + raw).hexdigest()
            require(source.endswith(f'#blob:{blob}'), f'Git blob mismatch: {ident}')
        with Image.open(BytesIO(raw)) as img:
            pixels = digest(img.convert('RGBA').tobytes())
        require(
            pixels == expected['official_portrait_pixels_sha256'],
            f'Official pixels changed; re-audit {ident} before publishing',
        )


if __name__ == '__main__':
    main()
