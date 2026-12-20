"""Compare reviewed portrait inputs against two frozen official releases."""

from __future__ import annotations

import hashlib
import json
import math


def placements(tree):
    metadata = {'m_GameObject', 'm_Enabled', 'm_Script', 'm_Name', 'm_ObjectHideFlags'}
    fields = {'petIds', 'scales', 'offsetX', 'offsetY'}
    if set(tree) - metadata - fields:
        raise ValueError('Unknown placement schema or default')
    script = tree.get('m_Script')
    if not (
        isinstance(script, dict)
        and script.get('m_FileID') == 0
        and type(script.get('m_PathID')) is int
        and script['m_PathID'] != 0
        and tree.get('m_Name') == 'PetAnimTransformConfig'
        and tree.get('m_Enabled') == 1
    ):
        raise ValueError('Unproven placement script identity')
    if not all(isinstance(tree.get(k), list) for k in fields):
        raise ValueError('Invalid placement arrays')
    rows = {}
    for ident, *values in zip(
        *(tree[k] for k in ('petIds', 'scales', 'offsetX', 'offsetY')), strict=True
    ):
        if (
            type(ident) is not int
            or ident <= 0
            or ident in rows
            or not all(type(v) in (int, float) and math.isfinite(v) for v in values)
        ):
            raise ValueError('Ambiguous or invalid official placement record')
        rows[ident] = tuple(values)
    return rows


def bundle_ids(manifest, asset):
    indexes = manifest.asset_dependencies.get(asset)
    if not indexes:
        raise ValueError(f'Missing official asset: {asset}')
    return tuple(manifest.bundles[i].file_hash for i in indexes)


def unchanged_camera(old, new, asset, font_only):
    if bundle_ids(old, asset) == bundle_ids(new, asset):
        return True
    before = [old.bundles[i] for i in old.asset_dependencies[asset]]
    after = [new.bundles[i] for i in new.asset_dependencies[asset]]
    if len(before) != len(after) or before[0] != after[0]:
        return False
    return all(
        a == b or (a.name == b.name == 'game_font' and font_only(a) and font_only(b))
        for a, b in zip(before[1:], after[1:], strict=True)
    )


def camera_signature(env, asset):
    # Compare the camera and its transform chain, not unrelated UI siblings.
    objects = {o.path_id: o for o in env.objects}
    root = env.container[asset.lower()].path_id
    cameras = []
    for obj in objects.values():
        if obj.type.name != 'Camera':
            continue
        camera = obj.read_typetree()
        node = camera['m_GameObject']['m_PathID']
        chain = {}
        while node:
            if node in chain:
                raise ValueError('Recursive camera hierarchy')
            game = objects[node].read_typetree()
            transform = objects[
                game['m_Component'][0]['component']['m_PathID']
            ].read_typetree()
            for field in ('m_LocalPosition', 'm_LocalScale', 'm_LocalRotation'):
                if not transform[field]:
                    raise ValueError('Missing camera transform')
            chain[node] = (
                game['m_Name'],
                game['m_IsActive'],
                game['m_Layer'],
                {k: v for k, v in transform.items() if k != 'm_Children'},
            )
            parent = transform['m_Father']['m_PathID']
            node = (
                objects[parent].read_typetree()['m_GameObject']['m_PathID']
                if parent
                else 0
            )
        if root in chain:
            cameras.append((obj.path_id, camera, chain))
    if not cameras:
        raise ValueError('Missing camera in reviewed prefab')
    return json.dumps(sorted(cameras), sort_keys=True, allow_nan=False)


def portrait_pixels(env, path):
    images = []
    for key, obj in env.container.items():
        if key.casefold() == path.casefold() and obj.type.name in (
            'Sprite',
            'Texture2D',
        ):
            image = obj.deref_parse_as_object().image.convert('RGBA')
            images.append(
                (obj.type.name, image.size, hashlib.sha256(image.tobytes()).hexdigest())
            )
    return sorted(images)


def verify_rows(
    rows,
    aliases,
    old,
    new,
    models,
    reference_models,
    geometry,
    read_tree,
    body,
    font_only=lambda _: False,
    load_bundle=None,
):
    def require(condition, reason):
        if not condition:
            raise ValueError(reason)

    geometry_error = ''
    camera_error = ''
    transforms = None
    camera, placement = geometry
    try:
        if not unchanged_camera(old, new, camera, font_only):
            if load_bundle is None or camera_signature(
                load_bundle(old.assets[camera]), camera
            ) != camera_signature(load_bundle(new.assets[camera]), camera):
                camera_error = 'Camera inputs changed'
    except Exception as error:
        camera_error = f'Camera not proven: {error}'
    try:
        before, after = bundle_ids(old, placement), bundle_ids(new, placement)
        require(before[1:] == after[1:], 'Placement dependencies changed')
        previous_tree = read_tree(old, placement)
        current_tree = previous_tree if before == after else read_tree(new, placement)
        fields = {'petIds', 'scales', 'offsetX', 'offsetY'}
        require(
            {k: v for k, v in previous_tree.items() if k not in fields}
            == {k: v for k, v in current_tree.items() if k not in fields},
            'Placement metadata changed',
        )
        previous_rows, current_rows = (
            placements(previous_tree),
            placements(current_tree),
        )
        if json.dumps(previous_tree, sort_keys=True) != json.dumps(
            current_tree, sort_keys=True
        ):
            transforms = (previous_rows, current_rows)
    except Exception as error:
        geometry_error = f'Placement not proven: {error}'

    results = []
    for row in rows:
        ident = row['id']
        swap = row['replacement'].get('type') == 'desktop_reciprocal_swap'
        try:
            model = row['official_model']
            expected = row['apply_if']
            if not swap:
                require(not geometry_error, geometry_error)
            require(aliases.get(ident) == model['id'], 'Model alias changed or missing')
            if not swap and transforms is not None:
                prev, curr = transforms
                for key in {ident, model['id']}:
                    require(
                        key in prev and key in curr and prev[key] == curr[key],
                        f'Placement changed or implicit default unproven: {key}',
                    )
            asset = model['asset']
            require(
                models.get(asset)
                == reference_models.get(asset)
                == expected['model_bundle_hashes']
                and bool(models.get(asset)),
                'Model inputs changed or missing',
            )
            target = f'{body}{ident}.png'
            donor = row['replacement']['source']
            assets = [(target, expected['official_portrait_bundle_hash'])]
            if donor.get('package') == 'DefaultPackage':
                assets.append((donor['asset'], donor['bundle_hash']))
            for path, reviewed in assets:
                before, after = bundle_ids(old, path), bundle_ids(new, path)
                equivalent = before == after
                if (
                    not equivalent
                    and load_bundle
                    and before[0] == reviewed
                    and before[1:] == after[1:]
                ):
                    original = portrait_pixels(load_bundle(old.assets[path]), path)
                    pixels = (
                        expected['official_portrait_pixels_sha256']
                        if path == target
                        else row['replacement']['pixels_sha256']
                    )
                    equivalent = any(
                        item[2] == pixels for item in original
                    ) and original == portrait_pixels(
                        load_bundle(new.assets[path]), path
                    )
                require(
                    equivalent and before[0] == reviewed,
                    f'Portrait inputs changed: {path}',
                )
            if not swap:
                require(not camera_error, camera_error)
        except Exception as error:
            failures = dict.fromkeys(
                filter(None, [str(error), '' if swap else camera_error])
            )
            results.append(
                {'id': ident, 'status': 'disabled', 'reason': '; '.join(failures)}
            )
        else:
            results.append(
                {
                    'id': ident,
                    'status': 'verified',
                    'reason': 'Reviewed official inputs match',
                }
            )
    return results
