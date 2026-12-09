"""Compare reviewed portrait inputs against two frozen official releases."""

from __future__ import annotations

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
):
    def require(condition, reason):
        if not condition:
            raise ValueError(reason)

    geometry_error = ''
    camera_error = ''
    transforms = None
    try:
        camera, placement = geometry
        if not unchanged_camera(old, new, camera, font_only):
            camera_error = 'Camera inputs changed'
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
    except (ValueError, KeyError, TypeError, OSError) as error:
        geometry_error = f'Placement not proven: {error}'

    results = []
    for row in rows:
        ident = row['id']
        try:
            model = row['official_model']
            expected = row['apply_if']
            require(not geometry_error, geometry_error)
            require(aliases.get(ident) == model['id'], 'Model alias changed or missing')
            if transforms is not None:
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
                require(
                    before == after and after[0] == reviewed,
                    f'Portrait inputs changed: {path}',
                )
            require(not camera_error, camera_error)
        except (ValueError, KeyError, TypeError) as error:
            failures = dict.fromkeys(filter(None, [str(error), camera_error]))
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
