"""Bind reviewed portrait rules to independently verified PNGs, not prior DB rows."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
import hashlib, json
import io
from PIL import Image
from urllib.request import urlopen
from engine.build_seerapi_data_db import RENDER_ASSET_REPOSITORY_CONFIG, logger
from engine.render_asset_repository import (
    AssetRepositorySnapshot,
    _load_asset_repository_snapshot_from_git,
)
from engine.render_asset_manifest_types import RenderAssetManifestEntry


def resolve(raw, c, base, version):
    path = raw / 'corrected.json'
    if not path.exists():
        tree = _load_asset_repository_snapshot_from_git(
            replace(RENDER_ASSET_REPOSITORY_CONFIG, ref='portrait-corrected'),
            logger=logger,
        )
        if not tree:
            raise ValueError('missing corrected tree')
        path.write_text(json.dumps(asdict(tree)), encoding='utf8')
    tree = AssetRepositorySnapshot(**json.loads(path.read_bytes()))

    def git_hash(data):
        return hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest()

    manifest = raw / 'portrait-assets.json'
    if not manifest.exists():
        with urlopen(
            f'https://raw.githubusercontent.com/{tree.repository}/{tree.revision}/portrait-assets.json',
            timeout=30,
        ) as response:
            manifest.write_bytes(response.read())
    data = manifest.read_bytes()
    if git_hash(data) != tree.blobs_by_path['portrait-assets.json']:
        raise ValueError('wrong portrait manifest')
    source = json.loads(data)
    if (
        source['source']['config'] != version
        or source['source']['base_revision'] != base.revision
    ):
        raise ValueError('different portrait revision')
    rules = [
        json.loads(row[0])
        for row in c.execute('select rule_json from pet_portrait_mapping')
    ]

    def check(rule):
        key = str(rule['display_id'])
        name = 'newseer/assets/art/ui/assets/pet/body/' + key + '.png'
        blob = tree.blobs_by_path[name]
        url = f'https://raw.githubusercontent.com/{tree.repository}/{tree.revision}/{name}'
        local = raw / (blob + '.png')
        if not local.exists():
            with urlopen(url, timeout=30) as response:
                data = response.read()
        else:
            data = local.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        item = source['entries'][key]
        with Image.open(io.BytesIO(data)) as image:
            pixels = hashlib.sha256(image.convert('RGBA').tobytes()).hexdigest()
        if not (
            digest == item['sha256']
            and git_hash(data) == blob == item['blob_sha1']
            and pixels
            == item['pixels_sha256']
            == rule['expected']['decoded_rgba_pixels_sha256']
            and item['donor']['id'] == rule['donor']['source_id']
            and item['rule'] == rule['donor']['type']
        ):
            raise ValueError('portrait mismatch: ' + key)
        rule['materialized'] = {
            'png_bytes_sha256': digest,
            'decoded_rgba_pixels_sha256': pixels,
            'blob_sha1': blob,
        }
        if not local.exists():
            local.write_bytes(data)
        return RenderAssetManifestEntry(
            'pet_body',
            key,
            digest,
            version,
            True,
            f'{tree.repository}@{tree.revision}:{name}#blob:{blob}',
        )

    with ThreadPoolExecutor(5) as pool:
        entries = list(pool.map(check, rules))
    c.executemany(
        'update pet_portrait_mapping set rule_json=? where display_id=?',
        [(json.dumps(r, sort_keys=True), r['display_id']) for r in rules],
    )
    from pathlib import Path

    payload = json.loads(Path(__file__).with_name('portrait_rules.json').read_bytes())
    payload['rows'] = rules
    mapping_hash = hashlib.sha256(
        (json.dumps(payload, ensure_ascii=False, indent=2) + '\n').encode()
    ).hexdigest()
    return (
        tree,
        entries,
        {
            'portrait_mapping_sha256': mapping_hash,
            'portrait_tree_proofs_v1': json.dumps(
                {
                    str(r['display_id']): hashlib.sha256(
                        Path(__file__).read_bytes()
                        + data
                        + json.dumps(r, sort_keys=True).encode()
                    ).hexdigest()
                    for r in rules
                },
                sort_keys=True,
            ),
            'render_asset_fallback_urls': json.dumps(
                {
                    'pet_body': {
                        k: v['fallback_urls']
                        for k, v in source['entries'].items()
                        if v.get('fallback_urls')
                    }
                },
                sort_keys=True,
                separators=(',', ':'),
            ),
            'portrait_asset_repository': tree.repository,
            'portrait_asset_ref': 'portrait-corrected',
            'portrait_asset_revision': tree.revision,
            'portrait_asset_base_revision': base.revision,
            'portrait_asset_config': version,
        },
    )
