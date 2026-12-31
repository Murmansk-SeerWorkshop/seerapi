# SPDX-License-Identifier: MIT
"""Optional legacy conversion and shard tools, never imported by the DB build."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from dataclasses import replace
import logging
import os
from pathlib import Path
from urllib.request import urlopen

if __package__:
    from .build_seerapi_data_db import BUILD_HTTP, ROOT, _release_source_loader, logger
    from .effect_icon_build import (
        load_flash_effect_icon_png_assets,
    )
    from .effect_icon_build_types import (
        EffectIconBuildConfig,
    )
    from .effect_icon_cache_cli import (
        add_effect_icon_cache_cli_arguments,
        export_effect_icon_png_cache_shard,
        plan_effect_icon_png_cache_shard,
        render_effect_icon_png_cache_shard,
        seed_effect_icon_png_cache_from_database,
        validate_effect_icon_cache_cli_arguments,
        write_effect_icon_cache_shard_plan,
    )
    from .effect_icon_source_paths import (
        effect_icon_asset_url as _effect_icon_asset_url,
    )
    from .release_soulmark_icon_tables import (
        SOULMARK_ICON_TABLE,
    )
else:
    from build_seerapi_data_db import BUILD_HTTP, ROOT, _release_source_loader, logger
    from effect_icon_build import (  # type: ignore[import-not-found]
        load_flash_effect_icon_png_assets,
    )
    from effect_icon_build_types import (  # type: ignore[import-not-found]
        EffectIconBuildConfig,
    )
    from effect_icon_cache_cli import (  # type: ignore[import-not-found]
        add_effect_icon_cache_cli_arguments,
        export_effect_icon_png_cache_shard,
        plan_effect_icon_png_cache_shard,
        render_effect_icon_png_cache_shard,
        seed_effect_icon_png_cache_from_database,
        validate_effect_icon_cache_cli_arguments,
        write_effect_icon_cache_shard_plan,
    )
    from effect_icon_source_paths import (  # type: ignore[import-not-found]
        effect_icon_asset_url as _effect_icon_asset_url,
    )
    from release_soulmark_icon_tables import (  # type: ignore[import-not-found]
        SOULMARK_ICON_TABLE,
    )

DEFAULT_PACKAGE_BASE_URL = os.environ.get(
    'SEERAPI_DATA_DEFAULT_PACKAGE_BASE_URL',
    'https://newseer.61.com/Assets/StandaloneWindows64/DefaultPackage/',
)
DEFAULT_PACKAGE_NAME = 'DefaultPackage'
UNITY_EFFECT_ICON_ASSET_PREFIX = 'Assets/Art/Ui/assets/effectIcon/'
UNITY_EFFECT_ICON_ASSET_SUFFIX = '.png'
UNITY_EFFECT_ICON_PNG_ENABLED = os.environ.get(
    'SEERAPI_DATA_EFFECT_ICON_UNITY_PNG_ENABLED',
    '1',
).lower() not in {'0', 'false', 'no', 'off'}
EFFECT_ICON_PREFER_FLASH = os.environ.get(
    'SEERAPI_DATA_EFFECT_ICON_PREFER_FLASH',
    '0',
).lower() in {'1', 'true', 'yes', 'on'}
EFFECT_ICON_ASSET_BASE_URL = os.environ.get(
    'SEERAPI_DATA_EFFECT_ICON_ASSET_BASE_URL',
    'https://seer.61.com/resource/effectIcon/',
)
EFFECT_ICON_ASSET_SUFFIX = os.environ.get(
    'SEERAPI_DATA_EFFECT_ICON_ASSET_SUFFIX',
    '.swf',
)
EFFECT_ICON_ASSET_VERIFY_TIMEOUT_SECONDS = float(
    os.environ.get('SEERAPI_DATA_EFFECT_ICON_ASSET_VERIFY_TIMEOUT_SECONDS', '15')
)
EFFECT_ICON_ASSET_VERIFY_WORKERS = max(
    1,
    int(os.environ.get('SEERAPI_DATA_EFFECT_ICON_ASSET_VERIFY_WORKERS', '16')),
)
EFFECT_ICON_PNG_RENDER_ENABLED = os.environ.get(
    'SEERAPI_DATA_EFFECT_ICON_PNG_RENDER_ENABLED',
    '1',
).lower() not in {'0', 'false', 'no', 'off'}
EFFECT_ICON_PNG_REQUIRE_CACHED = os.environ.get(
    'SEERAPI_DATA_EFFECT_ICON_PNG_REQUIRE_CACHED',
    '0',
).lower() in {'1', 'true', 'yes', 'on'}
EFFECT_ICON_PNG_RENDER_JAVA_COMMAND = os.environ.get(
    'SEERAPI_DATA_EFFECT_ICON_PNG_RENDER_JAVA_COMMAND',
    'java',
)
EFFECT_ICON_PNG_RENDER_FFDEC_JAR = Path(
    os.environ.get(
        'SEERAPI_DATA_EFFECT_ICON_PNG_RENDER_FFDEC_JAR',
        'ffdec.jar',
    )
)
EFFECT_ICON_PNG_RENDER_ZOOM = max(
    1,
    int(os.environ.get('SEERAPI_DATA_EFFECT_ICON_PNG_RENDER_ZOOM', '6')),
)
EFFECT_ICON_PNG_RENDER_TIMEOUT_SECONDS = float(
    os.environ.get('SEERAPI_DATA_EFFECT_ICON_PNG_RENDER_TIMEOUT_SECONDS', '60')
)
EFFECT_ICON_PNG_COMPOSITE_RENDER_TIMEOUT_SECONDS = float(
    os.environ.get(
        'SEERAPI_DATA_EFFECT_ICON_PNG_COMPOSITE_RENDER_TIMEOUT_SECONDS',
        '45',
    )
)
EFFECT_ICON_PNG_SHAPE_RENDER_TIMEOUT_SECONDS = float(
    os.environ.get(
        'SEERAPI_DATA_EFFECT_ICON_PNG_SHAPE_RENDER_TIMEOUT_SECONDS',
        '30',
    )
)
EFFECT_ICON_PNG_RENDER_WORKERS = max(
    1,
    int(os.environ.get('SEERAPI_DATA_EFFECT_ICON_PNG_RENDER_WORKERS', '2')),
)
EFFECT_ICON_PNG_CACHE_VERSION = os.environ.get(
    'SEERAPI_DATA_EFFECT_ICON_PNG_CACHE_VERSION',
    'ffdec-original-timeline-sprite-v1',
)
EFFECT_ICON_PNG_CACHE_DIR = Path(
    os.environ.get(
        'SEERAPI_DATA_EFFECT_ICON_PNG_CACHE_DIR',
        str(ROOT / '.cache' / 'effect-icon-png'),
    )
)
EFFECT_ICON_PNG_MAX_DIMENSION = 1024
EFFECT_ICON_BUILD_CONFIG = EffectIconBuildConfig(
    unity_asset_prefix=UNITY_EFFECT_ICON_ASSET_PREFIX,
    unity_asset_suffix=UNITY_EFFECT_ICON_ASSET_SUFFIX,
    unity_png_enabled=UNITY_EFFECT_ICON_PNG_ENABLED,
    default_package_base_url=DEFAULT_PACKAGE_BASE_URL,
    default_package_name=DEFAULT_PACKAGE_NAME,
    effect_icon_asset_base_url=EFFECT_ICON_ASSET_BASE_URL,
    effect_icon_asset_suffix=EFFECT_ICON_ASSET_SUFFIX,
    asset_verify_timeout_seconds=EFFECT_ICON_ASSET_VERIFY_TIMEOUT_SECONDS,
    asset_verify_workers=EFFECT_ICON_ASSET_VERIFY_WORKERS,
    prefer_flash=EFFECT_ICON_PREFER_FLASH,
    png_render_enabled=EFFECT_ICON_PNG_RENDER_ENABLED,
    png_require_cached=EFFECT_ICON_PNG_REQUIRE_CACHED,
    java_command=EFFECT_ICON_PNG_RENDER_JAVA_COMMAND,
    ffdec_jar=EFFECT_ICON_PNG_RENDER_FFDEC_JAR,
    render_zoom=EFFECT_ICON_PNG_RENDER_ZOOM,
    render_timeout_seconds=EFFECT_ICON_PNG_RENDER_TIMEOUT_SECONDS,
    composite_render_timeout_seconds=(EFFECT_ICON_PNG_COMPOSITE_RENDER_TIMEOUT_SECONDS),
    shape_render_timeout_seconds=EFFECT_ICON_PNG_SHAPE_RENDER_TIMEOUT_SECONDS,
    render_workers=EFFECT_ICON_PNG_RENDER_WORKERS,
    cache_version=EFFECT_ICON_PNG_CACHE_VERSION,
    cache_dir=EFFECT_ICON_PNG_CACHE_DIR,
    max_png_dimension=EFFECT_ICON_PNG_MAX_DIMENSION,
    incremental=os.environ.get('SEERAPI_ICON_INCREMENTAL') == '1',
    previous_database=Path(os.environ['SEERAPI_ICON_PREVIOUS_DB'])
    if os.environ.get('SEERAPI_ICON_PREVIOUS_DB')
    else None,
)


def _effect_icon_source_config() -> EffectIconBuildConfig:
    """Resolve source flags at call time for CLI and isolated build tests."""

    return replace(
        EFFECT_ICON_BUILD_CONFIG,
        unity_png_enabled=UNITY_EFFECT_ICON_PNG_ENABLED,
        default_package_base_url=DEFAULT_PACKAGE_BASE_URL,
        default_package_name=DEFAULT_PACKAGE_NAME,
        prefer_flash=EFFECT_ICON_PREFER_FLASH,
    )


def _parse_cli_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    add_effect_icon_cache_cli_arguments(parser)
    arguments = parser.parse_args()
    validate_effect_icon_cache_cli_arguments(parser, arguments)
    return arguments


def _release_effect_icon_ids() -> set[int]:
    return {
        item.icon_id
        for item in _release_source_loader().fetch_config_package_data().soulmark_icons
    }


def _export_effect_icon_cache(icon_ids: Sequence[int], output_dir: Path) -> int:
    return export_effect_icon_png_cache_shard(
        icon_ids,
        output_dir,
        cache_version=EFFECT_ICON_PNG_CACHE_VERSION,
        config=EFFECT_ICON_BUILD_CONFIG,
        logger=logger,
    )


def main() -> None:
    logging.basicConfig(level=logging.INFO, format='%(message)s')
    arguments = _parse_cli_args()
    if arguments.seed_effect_icon_cache is not None:
        seed_effect_icon_png_cache_from_database(
            arguments.seed_effect_icon_cache,
            cache_version=EFFECT_ICON_PNG_CACHE_VERSION,
            icon_table=SOULMARK_ICON_TABLE,
            config=EFFECT_ICON_BUILD_CONFIG,
            effect_icon_url=lambda icon_id: _effect_icon_asset_url(
                icon_id,
                config=EFFECT_ICON_BUILD_CONFIG,
            ),
            logger=logger,
        )
        return
    if arguments.plan_effect_icon_shard is not None:
        inspect_config = replace(
            EFFECT_ICON_BUILD_CONFIG,
            incremental=EFFECT_ICON_BUILD_CONFIG.incremental
            and not arguments.refresh_effect_icon_cache,
            png_render_enabled=False,
            png_require_cached=False,
        )
        plan = plan_effect_icon_png_cache_shard(
            shard_index=arguments.plan_effect_icon_shard,
            shard_count=arguments.effect_icon_shard_count,
            output_dir=arguments.export_effect_icon_cache_shard,
            fetch_icon_ids=_release_effect_icon_ids,
            find_fallback_icon_ids=sorted,
            inspect_icons=lambda icon_ids: load_flash_effect_icon_png_assets(
                icon_ids,
                config=inspect_config,
                request=BUILD_HTTP.request,
                open_url=urlopen,
                logger=logger,
                require_any=False,
            ),
            export_cache=_export_effect_icon_cache,
            logger=logger,
            refresh=arguments.refresh_effect_icon_cache,
        )
        write_effect_icon_cache_shard_plan(
            plan,
            arguments.effect_icon_shard_plan_output,
        )
        return
    if arguments.render_effect_icon_shard is not None:
        icon_count, available_count = render_effect_icon_png_cache_shard(
            shard_index=arguments.render_effect_icon_shard,
            shard_count=arguments.effect_icon_shard_count,
            output_dir=arguments.export_effect_icon_cache_shard,
            shard_icon_ids=arguments.effect_icon_shard_ids,
            repair_icon_ids=arguments.effect_icon_repair_ids,
            render_icons=lambda icon_ids: load_flash_effect_icon_png_assets(
                icon_ids,
                config=EFFECT_ICON_BUILD_CONFIG,
                request=BUILD_HTTP.request,
                open_url=urlopen,
                logger=logger,
                require_any=False,
            )[1],
            export_cache=_export_effect_icon_cache,
            logger=logger,
        )
        logger.info(
            'Rendered effect icon cache shard: %s icons, %s available',
            icon_count,
            available_count,
        )
        return
    raise SystemExit('Specify a cache operation.')


if __name__ == '__main__':
    main()
