"""Inventory of ID-bound state and glossary icons for the client contract."""

from __future__ import annotations

import json
import re
import sqlite3

if __package__:
    from .render_asset_manifest_types import (
        RemoteRenderAssetCandidate,
        RemoteRenderAssetRequest,
    )
    from .status_icon_asset_requests import status_icon_requests
else:
    from render_asset_manifest_types import (
        RemoteRenderAssetCandidate,
        RemoteRenderAssetRequest,
    )
    from status_icon_asset_requests import status_icon_requests


_INDEXED_ICON = re.compile(r'([0-9]{1,10})_([0-9]{1,10})')


def _explicit_suffixes(raw: object) -> set[int]:
    if not isinstance(raw, list):
        return set()
    icons: dict[int, set[int]] = {}
    for entry in raw:
        parsed = _INDEXED_ICON.fullmatch(entry) if isinstance(entry, str) else None
        if parsed is None:
            continue
        value, suffix = int(parsed[1]), int(parsed[2])
        if value <= 2**31 - 1 and suffix <= 2**31 - 1:
            icons.setdefault(value, set()).add(suffix)
    return {
        suffix
        for choices in icons.values()
        if len(choices) == 1
        for suffix in choices
        if suffix > 0
    }


def effect_icon_requests(
    connection: sqlite3.Connection, status_ids: tuple[int, ...]
) -> tuple[RemoteRenderAssetRequest, ...]:
    keys = {
        (request.asset_kind, request.asset_key)
        for request in status_icon_requests(connection, status_ids)
    }
    for table, column, kind in (
        ('special_effect_glossary_icon', 'icon_id', 'abnormal'),
    ):
        exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
        if exists:
            keys.update(
                (kind, str(row[0]))
                for row in connection.execute(f'SELECT DISTINCT {column} FROM {table}')
                if row[0] is not None and str(row[0]) != '0'
            )
    if connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='special_effect_status_config'"
    ).fetchone():
        values: dict[int, list[int]] = {}
        if connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='special_effect_status_variant'"
        ).fetchone():
            for sid, value in connection.execute(
                'SELECT status_id,variant_value FROM special_effect_status_variant'
            ):
                values.setdefault(sid, []).append(value)
        for sid, raw in connection.execute(
            'SELECT status_id,config_json FROM special_effect_status_config'
        ):
            cfg = json.loads(raw)
            # The client selects the icon by value even when sp_tips is empty.
            # An inventory request is only asset availability, not a card match.
            keys.update(
                ('sign_buff', f'{sid}_{suffix}')
                for suffix in _explicit_suffixes(cfg.get('sp_icon'))
                if sid > 0
            )
            if (
                len(values.get(sid, ())) >= 2
                and not cfg.get('sp_icon')
                and not cfg.get('show_monster')
                and cfg.get('class_name') in (None, '', '*')
            ):
                keys.update(('sign_buff', f'{sid}_{v}') for v in values[sid])
    requests = []
    for kind, key in sorted(keys):
        folder = 'signbuff' if kind == 'sign_buff' else 'abnormal'
        path = f'newseer/assets/art/ui/assets/battleeffect/{folder}/{key}.png'
        requests.append(
            RemoteRenderAssetRequest(
                kind, key, (RemoteRenderAssetCandidate(kind, path),), False
            )
        )
    return tuple(requests)
