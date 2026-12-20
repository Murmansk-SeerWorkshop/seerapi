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
from materialize import checked_rules, load_documents
from PIL import Image
from placement_verification import verify_rows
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
    parser = argparse.ArgumentParser(
        description='Verify portrait rules before materialization'
    )
    parser.add_argument('--report', required=True, type=Path)
    parser.add_argument('--default-version', required=True)
    parser.add_argument('--config-version', required=True)
    parser.add_argument('--model-version')
    parser.add_argument('--package-cache', required=True, type=Path)
    args = parser.parse_args()
    args.report.unlink(missing_ok=True)
    require(
        PACKAGE_VERSION.fullmatch(args.config_version) is not None,
        'Invalid frozen ConfigPackage version',
    )
    manifest, evidence, manifest_bytes, evidence_bytes = load_documents(ROOT)
    checked_rules(manifest, evidence)
    rows = manifest['corrections']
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
    model_version = args.model_version or 'unavailable'
    reference = manifest['reference_manifests']
    inputs = {f'ConfigPackage/{bundle.file_hash}': digest(raw)}

    def frozen(name, version):
        require(
            PACKAGE_VERSION.fullmatch(version) is not None, 'Invalid official version'
        )
        path = args.package_cache / name / f'PackageManifest_{name}_{version}.bytes'
        data = path.read_bytes() if path.is_file() else package(name, version)
        inputs[f'{name}/{path.name}'] = digest(data)
        return data

    def load_bundle(bundle):
        import UnityPy

        require(
            re.fullmatch('[0-9a-f]{32}', bundle.file_hash) is not None,
            'Invalid placement bundle hash',
        )
        path = args.package_cache / 'DefaultPackage' / bundle.file_hash
        raw = (
            path.read_bytes()
            if path.is_file()
            else download(f'{OFFICIAL}/DefaultPackage/{bundle.file_hash}')
        )
        require(
            len(raw) == bundle.file_size
            and hashlib.md5(raw).hexdigest() == bundle.file_hash,
            'Official placement bundle integrity mismatch',
        )
        inputs[f'DefaultPackage/{bundle.file_hash}'] = digest(raw)
        return UnityPy.load(BytesIO(raw))

    def font_only(bundle):
        env = load_bundle(bundle)
        if not env.container or not all(
            k.lower().startswith('assets/game/font/') for k in env.container
        ):
            return False
        for obj in env.objects:
            kind = obj.type.name
            if kind == 'MonoScript':
                if obj.read_typetree().get('m_ClassName') != 'TMP_FontAsset':
                    return False
            elif kind == 'MonoBehaviour':
                script = obj.read().m_Script
                if script.m_FileID or script.read().m_ClassName != 'TMP_FontAsset':
                    return False
            elif kind not in {'Font', 'Texture2D', 'Material', 'AssetBundle'}:
                return False
        return True

    def read_tree(manifest, asset):
        env = load_bundle(manifest.assets[asset])
        matches = [
            obj
            for key, obj in env.container.items()
            if key.casefold() == asset.casefold()
        ]
        require(len(matches) == 1, 'Missing or ambiguous official placement asset')
        return matches[0].read_typetree()

    # Only portrait-specific evidence acquisition/decoding is recoverable.
    # The frozen game config and the reviewed documents above remain hard gates.
    try:
        if args.model_version is None:
            model_version = (
                download(
                    f'{OFFICIAL}/PetAnimPackage/PackageManifest_PetAnimPackage.version?t={time_ns()}'
                )
                .decode('ascii')
                .strip()
            )
        require(model_version != 'unavailable', 'Official PetAnimPackage unavailable')
        wanted = {r['official_model']['asset'] for r in rows}
        results = verify_rows(
            rows,
            {x['id']: x.get('real_id') or x['id'] for x in monsters},
            parse_package_manifest(
                frozen('DefaultPackage', reference['DefaultPackage']),
                include_dependencies=True,
            ),
            parse_package_manifest(
                frozen('DefaultPackage', args.default_version),
                include_dependencies=True,
            ),
            model_dependencies(frozen('PetAnimPackage', model_version), wanted),
            model_dependencies(
                frozen('PetAnimPackage', reference['PetAnimPackage']), wanted
            ),
            GEOMETRY,
            read_tree,
            BODY,
            font_only,
            load_bundle,
        )
    except Exception as error:
        results = [
            {
                'id': r['id'],
                'status': 'disabled',
                'reason': f'Portrait evidence unavailable: {type(error).__name__}: {error}',
            }
            for r in rows
        ]
    if rows and not any(r['status'] == 'verified' for r in results):
        print(  # noqa: T201
            '::warning::No reviewed portrait corrections verified; inspect verification.json'
        )
    report = {
        'format': 'seer-portrait-verification',
        'version': 1,
        'default_version': args.default_version,
        'config_version': args.config_version,
        'model_version': model_version,
        'reference_versions': reference,
        'official_inputs_sha256': inputs,
        'manifest_sha256': digest(manifest_bytes),
        'evidence_sha256': digest(evidence_bytes),
        'active_ids': sorted(r['id'] for r in results if r['status'] == 'verified'),
        'results': results,
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    temp = args.report.with_suffix(f'.{time_ns()}.tmp')
    temp.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8'
    )
    temp.replace(args.report)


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
