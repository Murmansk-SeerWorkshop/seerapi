# SPDX-License-Identifier: MIT
"""Publish ConfigPackage identities only. Image delivery is independent."""

from __future__ import annotations

from collections.abc import Iterable
import sqlite3

SOULMARK_ICON_TABLE = 'soulmark_icon'


def replace_soulmark_icon_tables(
    conn: sqlite3.Connection,
    *,
    soulmark_icons: Iterable[tuple[int, int, int, int]],
    now: float,
) -> None:
    conn.execute('DROP TABLE IF EXISTS soulmark_icon_render_issue')
    conn.execute('DROP TABLE IF EXISTS soulmark_icon')
    conn.execute(
        """
        CREATE TABLE soulmark_icon (
            soulmark_id INTEGER NOT NULL,
            pet_id INTEGER NOT NULL,
            effect_id INTEGER NOT NULL,
            icon_id INTEGER NOT NULL,
            source TEXT NOT NULL,
            updated_at REAL NOT NULL,
            PRIMARY KEY (soulmark_id, pet_id, effect_id, icon_id)
        ) WITHOUT ROWID
        """
    )
    conn.executemany(
        "INSERT INTO soulmark_icon VALUES (?, ?, ?, ?, 'ConfigPackage/effectIcon.bytes', ?)",
        ((*identity, now) for identity in soulmark_icons),
    )
