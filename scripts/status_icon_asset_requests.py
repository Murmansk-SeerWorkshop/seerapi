"""Inventory ordinary status icons for the render asset manifest."""

from __future__ import annotations

import sqlite3

if __package__:
    from .render_asset_manifest_types import (
        RemoteRenderAssetCandidate,
        RemoteRenderAssetRequest,
    )
else:
    from render_asset_manifest_types import (
        RemoteRenderAssetCandidate,
        RemoteRenderAssetRequest,
    )


def status_icon_requests(
    connection: sqlite3.Connection, status_ids: tuple[int, ...]
) -> tuple[RemoteRenderAssetRequest, ...]:
    keys = {('sign_buff', str(status_id)) for status_id in status_ids}
    if connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='special_effect_status_variant'"
    ).fetchone():
        keys.update(
            ('sign_buff', str(row[0]))
            for row in connection.execute(
                'SELECT DISTINCT icon_key FROM special_effect_status_variant'
            )
            if row[0] is not None and str(row[0]) != '0'
        )
    requests = []
    for kind, key in sorted(keys):
        path = f'newseer/assets/art/ui/assets/battleeffect/signbuff/{key}.png'
        requests.append(
            RemoteRenderAssetRequest(
                kind, key, (RemoteRenderAssetCandidate(kind, path),), False
            )
        )
    return tuple(requests)
