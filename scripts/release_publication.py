# SPDX-License-Identifier: MIT
"""Final SQLite publication transaction for the SeerAPI release build."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import json
import logging
from pathlib import Path
import sqlite3
import time
from typing import Any

from solaris.analyze.output.pet_soulmark_display_facts import (
    replace_pet_soulmark_display_facts,
)
from solaris.analyze.output.pet_special_effect_facts import (
    replace_pet_special_effect_facts,
)

if __package__:
    from .autocard_sources import AutocardData
    from .client_effect_sources import replace_client_effect_tables
    from .effect_metadata_sources import EffectDescription, SpecialEffectStatus
    from .item_exchange_sources import ItemExchangePrice
    from .partner_contract_sources import PetPartnerData
    from .pet_form_sources import replace_pet_form_tables
    from .release_autocard_tables import (
        replace_autocard_chip_table,
        replace_autocard_season_effect_table,
        replace_autocard_tables,
    )
    from .release_build_types import ConfigPackageData
    from .release_config_tables import replace_config_package_tables
    from .release_metadata import build_release_metadata, replace_release_metadata
    from .release_partner_tables import replace_pet_partner_tables
    from .release_peak_sources import replace_official_peak
    from .release_reference_tables import replace_reference_tables
    from .release_render_manifest_tables import (
        replace_render_asset_manifest_table,
    )
    from .release_soulmark_icon_tables import replace_soulmark_icon_tables
    from .render_asset_manifest_build import (
        build_render_asset_manifest,
        collect_remote_asset_manifest,
    )
    from .skin_image_resolution import SkinImageResolution
else:
    from autocard_sources import AutocardData  # type: ignore[import-not-found]
    from client_effect_sources import replace_client_effect_tables
    from effect_metadata_sources import (  # type: ignore[import-not-found]
        EffectDescription,
        SpecialEffectStatus,
    )
    from item_exchange_sources import (
        ItemExchangePrice,  # type: ignore[import-not-found]
    )
    from partner_contract_sources import (
        PetPartnerData,  # type: ignore[import-not-found]
    )
    from pet_form_sources import replace_pet_form_tables
    from release_autocard_tables import (  # type: ignore[import-not-found]
        replace_autocard_chip_table,
        replace_autocard_season_effect_table,
        replace_autocard_tables,
    )
    from release_build_types import ConfigPackageData  # type: ignore[import-not-found]
    from release_config_tables import (
        replace_config_package_tables,  # type: ignore[import-not-found]
    )
    from release_metadata import (  # type: ignore[import-not-found]
        build_release_metadata,
        replace_release_metadata,
    )
    from release_partner_tables import (
        replace_pet_partner_tables,  # type: ignore[import-not-found]
    )
    from release_peak_sources import replace_official_peak
    from release_reference_tables import (  # type: ignore[import-not-found]
        replace_reference_tables,
    )
    from release_render_manifest_tables import (  # type: ignore[import-not-found]
        replace_render_asset_manifest_table,
    )
    from release_soulmark_icon_tables import (
        replace_soulmark_icon_tables,  # type: ignore[import-not-found]
    )
    from render_asset_manifest_build import (  # type: ignore[import-not-found]
        build_render_asset_manifest,
        collect_remote_asset_manifest,
    )
    from skin_image_resolution import (
        SkinImageResolution,  # type: ignore[import-not-found]
    )


@dataclass(frozen=True, slots=True)
class ReleasePublicationInput:
    """Completed source facts that are published in one SQLite transaction."""

    config_data: ConfigPackageData
    autocard_data: AutocardData
    item_exchange_prices: list[ItemExchangePrice]
    effect_descriptions: list[EffectDescription]
    special_effect_statuses: list[SpecialEffectStatus]
    pet_partner_data: PetPartnerData
    weekly_preview_probe: dict[str, str]
    skin_image_resolutions: list[SkinImageResolution]


@dataclass(frozen=True, slots=True)
class ReleasePublicationContext:
    """Narrow adapters and immutable settings needed by publication."""

    load_asset_repository_snapshots: Callable[[], Mapping[str, Any]]
    render_asset_manifest_config: Any
    metadata_context: Any
    logger: logging.Logger


def _export_diagnostics(
    conn: sqlite3.Connection, directory: Path, preview: Mapping[str, str]
) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    rows = conn.execute('SELECT * FROM pet_special_effect_issue ORDER BY rowid')
    columns = [column[0] for column in rows.description]
    with (directory / 'pet_special_effect_issue.jsonl').open(
        'w', encoding='utf-8'
    ) as output:
        for row in rows:
            print(json.dumps(dict(zip(columns, row)), ensure_ascii=False), file=output)
    (directory / 'weekly_preview_probe.json').write_text(
        json.dumps(preview, ensure_ascii=False, indent=2), encoding='utf-8'
    )
    conn.execute('DROP TABLE pet_special_effect_issue')


def publish_release_tables(
    db_path: Path,
    *,
    release: ReleasePublicationInput,
    context: ReleasePublicationContext,
    diagnostics_dir: Path,
) -> None:
    """Publish all SeerAPI extension tables from already loaded release facts."""
    now = time.time()
    asset_repository_snapshots = context.load_asset_repository_snapshots()
    with sqlite3.connect(db_path) as conn:
        if release.config_data.peak is not None:
            replace_official_peak(
                conn,
                release.config_data.peak,
                source_version=release.config_data.version,
                source_url=release.config_data.bundle_url,
            )
        replace_config_package_tables(
            conn,
            release.config_data,
            release.skin_image_resolutions,
            now=now,
        )
        replace_reference_tables(
            conn,
            item_exchange_prices=release.item_exchange_prices,
            effect_descriptions=release.effect_descriptions,
            special_effect_statuses=release.special_effect_statuses,
            now=now,
        )
        replace_pet_form_tables(
            conn,
            release.config_data.pet_form_resources,
            release.config_data.pet_form_members,
        )
        # Client references must precede asset inventory and effect facts.
        if release.config_data.client_effect_data is not None:
            replace_client_effect_tables(conn, release.config_data.client_effect_data)
        soulmark_icons = sorted(
            {
                (item.soulmark_id, item.pet_id, item.effect_id, item.icon_id)
                for item in release.config_data.soulmark_icons
            }
        )
        replace_soulmark_icon_tables(
            conn,
            soulmark_icons=soulmark_icons,
            now=now,
        )
        remote_asset_manifest = collect_remote_asset_manifest(
            conn,
            asset_repository_snapshots,
            release_revision=release.config_data.version,
            config=context.render_asset_manifest_config,
        )
        render_manifest_build = build_render_asset_manifest(
            remote_asset_manifest,
            asset_repository_snapshots,
            config=context.render_asset_manifest_config,
        )
        replace_render_asset_manifest_table(
            conn,
            render_manifest_build.entries,
            updated_at=now,
        )
        replace_autocard_tables(conn, release.autocard_data, now)
        replace_autocard_chip_table(conn, release.config_data.autocard_chips, now)
        replace_autocard_season_effect_table(
            conn,
            release.config_data.autocard_season_effects,
            now,
        )
        replace_pet_partner_tables(conn, release.pet_partner_data, updated_at=now)
        available_sign_buff_keys = frozenset(
            entry.asset_key
            for entry in render_manifest_build.entries
            if entry.asset_kind == 'sign_buff' and entry.available
        )
        special_effect_facts = replace_pet_special_effect_facts(
            conn,
            now=now,
            available_icon_keys=available_sign_buff_keys,
        )
        _export_diagnostics(conn, diagnostics_dir, release.weekly_preview_probe)
        soulmark_display = replace_pet_soulmark_display_facts(conn, now=now)
        metadata = build_release_metadata(
            context=context.metadata_context,
            built_at=now,
            config_data=release.config_data,
            render_manifest_metadata=render_manifest_build.metadata,
            skin_image_resolutions=release.skin_image_resolutions,
            item_exchange_prices=release.item_exchange_prices,
            effect_descriptions=release.effect_descriptions,
            special_effect_statuses=release.special_effect_statuses,
            special_effect_facts=special_effect_facts,
            soulmark_display=soulmark_display,
            pet_partner_data=release.pet_partner_data,
            soulmark_icon_count=len(soulmark_icons),
            autocard_data=release.autocard_data,
        )
        if __package__:
            from .official_art import build_art
        else:
            from official_art import build_art
        metadata['official_art_v1'] = build_art(
            render_manifest_build.entries,
            metadata['default_package_version'],
        )
        replace_release_metadata(conn, metadata)
        conn.commit()
