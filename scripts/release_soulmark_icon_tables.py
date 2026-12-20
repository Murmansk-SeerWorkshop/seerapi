# SPDX-License-Identifier: MIT
"""SQLite writer for build-time soulmark icon facts and diagnostics."""

from __future__ import annotations

from collections.abc import Iterable
import sqlite3

if __package__:
    from .effect_icon_build_types import (
        EffectIconAssetCheck,
        EffectIconPngRender,
        SoulmarkIconRenderIssue,
    )
else:
    from effect_icon_build_types import (  # type: ignore[import-not-found]
        EffectIconAssetCheck,
        EffectIconPngRender,
        SoulmarkIconRenderIssue,
    )


SOULMARK_ICON_TABLE = "soulmark_icon"
SOULMARK_ICON_RENDER_ISSUE_TABLE = "soulmark_icon_render_issue"


def replace_soulmark_icon_tables(
    conn: sqlite3.Connection,
    *,
    soulmark_icons: Iterable[tuple[int, int, int, int]],
    asset_checks: dict[int, EffectIconAssetCheck],
    png_renders: dict[int, EffectIconPngRender],
    render_issues: Iterable[SoulmarkIconRenderIssue],
    now: float,
    flash_pngs: dict[int, bytes] | None = None,
    unity_pngs: dict[int, bytes] | None = None,
    flash_lengths: dict[int, int | None] | None = None,
) -> None:
    """Replace release-owned icon rows and failed-render diagnostics."""
    icon_rows = [
        (
            soulmark_id,
            pet_id,
            effect_id,
            icon_id,
            effect_icon_runtime_asset_url(asset_checks[icon_id]),
            int(asset_checks[icon_id].available),
            asset_checks[icon_id].status,
            asset_checks[icon_id].content_type,
            asset_checks[icon_id].content_length,
            asset_checks[icon_id].error,
            png_renders[icon_id].data,
            int(png_renders[icon_id].available),
            png_renders[icon_id].content_type,
            png_renders[icon_id].content_length,
            png_renders[icon_id].error,
            "ConfigPackage/effectIcon.bytes",
            now,
            (flash_pngs or {}).get(icon_id),
            (unity_pngs or {}).get(icon_id),
            (flash_lengths or {}).get(icon_id),
        )
        for soulmark_id, pet_id, effect_id, icon_id in soulmark_icons
    ]
    conn.execute(f"DROP TABLE IF EXISTS {SOULMARK_ICON_TABLE}")
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {SOULMARK_ICON_TABLE} (
            soulmark_id INTEGER NOT NULL,
            pet_id INTEGER NOT NULL,
            effect_id INTEGER NOT NULL,
            icon_id INTEGER NOT NULL,
            icon_asset_url TEXT,
            icon_asset_available INTEGER NOT NULL,
            icon_asset_status INTEGER NOT NULL,
            icon_asset_content_type TEXT NOT NULL,
            icon_asset_content_length INTEGER,
            icon_asset_error TEXT NOT NULL,
            icon_png BLOB,
            icon_png_available INTEGER NOT NULL,
            icon_png_content_type TEXT NOT NULL,
            icon_png_content_length INTEGER,
            icon_png_error TEXT NOT NULL,
            source TEXT NOT NULL,
            updated_at REAL NOT NULL,
            flash_icon_png BLOB,
            unity_icon_png BLOB,
            flash_asset_content_length INTEGER,
            PRIMARY KEY (soulmark_id, pet_id, effect_id, icon_id)
        )
        """
    )
    conn.executemany(
        f"""
        INSERT INTO {SOULMARK_ICON_TABLE}
            (
                soulmark_id, pet_id, effect_id, icon_id, icon_asset_url,
                icon_asset_available, icon_asset_status, icon_asset_content_type,
                icon_asset_content_length, icon_asset_error, icon_png,
                icon_png_available, icon_png_content_type, icon_png_content_length,
                icon_png_error, source, updated_at, flash_icon_png, unity_icon_png,
                flash_asset_content_length
            )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        icon_rows,
    )
    conn.execute(
        f"""
        CREATE INDEX IF NOT EXISTS idx_{SOULMARK_ICON_TABLE}_soulmark_id
        ON {SOULMARK_ICON_TABLE} (soulmark_id)
        """
    )
    conn.execute(f"DROP TABLE IF EXISTS {SOULMARK_ICON_RENDER_ISSUE_TABLE}")
    conn.execute(
        f"""
        CREATE TABLE {SOULMARK_ICON_RENDER_ISSUE_TABLE} (
            icon_id INTEGER NOT NULL,
            soulmark_id INTEGER NOT NULL,
            pet_id INTEGER NOT NULL,
            pet_name TEXT NOT NULL,
            effect_id INTEGER NOT NULL,
            icon_asset_status INTEGER NOT NULL,
            icon_asset_error TEXT NOT NULL,
            icon_png_error TEXT NOT NULL,
            updated_at REAL NOT NULL,
            PRIMARY KEY (icon_id, soulmark_id, pet_id, effect_id)
        )
        """
    )
    conn.executemany(
        f"""
        INSERT INTO {SOULMARK_ICON_RENDER_ISSUE_TABLE}
            (
                icon_id, soulmark_id, pet_id, pet_name, effect_id,
                icon_asset_status, icon_asset_error, icon_png_error, updated_at
            )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                issue.icon_id,
                issue.soulmark_id,
                issue.pet_id,
                issue.pet_name,
                issue.effect_id,
                issue.icon_asset_status,
                issue.icon_asset_error,
                issue.icon_png_error,
                now,
            )
            for issue in render_issues
        ],
    )
    conn.execute(
        f"""
        CREATE INDEX idx_{SOULMARK_ICON_RENDER_ISSUE_TABLE}_pet_id
        ON {SOULMARK_ICON_RENDER_ISSUE_TABLE} (pet_id)
        """
    )


def effect_icon_runtime_asset_url(check: EffectIconAssetCheck) -> str | None:
    """Keep retryable icon URLs while omitting confirmed missing assets."""
    return check.url if check.available or check.status == 0 else None


def verify_dual_icons(conn: sqlite3.Connection) -> None:
    """Check the final artifact, not just the source resolution in memory."""
    from io import BytesIO

    from PIL import Image

    metadata = dict(conn.execute("SELECT key, value FROM seerapi_metadata"))
    primary = metadata["effect_icon_primary_source"]
    if primary not in {"flash", "unity"}:
        raise ValueError("Unknown soulmark icon preference")
    seen: dict[str, set[int]] = {"flash": set(), "unity": set()}
    for icon_id, selected, available, flash, unity in conn.execute(
        "SELECT icon_id, icon_png, icon_png_available, flash_icon_png, unity_icon_png FROM soulmark_icon"
    ):
        expected = (flash or unity) if primary == "flash" else (unity or flash)
        if selected != expected or available != int(expected is not None):
            raise ValueError(f"Incorrect soulmark selection: {icon_id}")
        for kind, data in (("flash", flash), ("unity", unity)):
            if data is not None:
                with Image.open(BytesIO(data), formats=["PNG"]) as image:
                    image.load()
                seen[kind].add(icon_id)
    for kind, ids in seen.items():
        if not ids or len(ids) != int(
            metadata[f"effect_icon_{kind}_png_available_count"]
        ):
            raise ValueError(f"Invalid {kind} soulmark coverage: {len(ids)}")


if __name__ == "__main__":
    import sys

    with sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True) as database:
        verify_dual_icons(database)
