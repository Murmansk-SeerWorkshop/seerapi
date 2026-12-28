# SPDX-License-Identifier: MIT
"""Coordinate Flash and Unity effect-icon sources into publishable PNG facts."""

from __future__ import annotations

from dataclasses import replace
from functools import partial
import logging
from urllib.error import HTTPError, URLError

if __package__:
    from .effect_icon_build_types import (
        EffectIconAssetCheck,
        EffectIconBuildConfig,
        EffectIconPngRender,
        EffectIconPngResolution,
        UnityEffectIconPngLoad,
    )
    from .effect_icon_flash_sources import (
        BuildRequest,
        OpenUrl,
        download_effect_icon_asset,
        verify_effect_icon_assets,
    )
    from .effect_icon_png_renderer import (
        published_flash_check,
        render_effect_icon_png_assets,
    )
    from .effect_icon_source_paths import effect_icon_asset_url
    from .effect_icon_unity_sources import (
        DownloadBytes,
        FetchPackageManifest,
        load_unity_effect_icon_png_assets,
        missing_unity_effect_icon_png_load,
    )
else:
    from effect_icon_build_types import (  # type: ignore[import-not-found]
        EffectIconAssetCheck,
        EffectIconBuildConfig,
        EffectIconPngRender,
        EffectIconPngResolution,
        UnityEffectIconPngLoad,
    )
    from effect_icon_flash_sources import (  # type: ignore[import-not-found]
        BuildRequest,
        OpenUrl,
        download_effect_icon_asset,
        verify_effect_icon_assets,
    )
    from effect_icon_png_renderer import (  # type: ignore[import-not-found]
        published_flash_check,
        render_effect_icon_png_assets,
    )
    from effect_icon_source_paths import (  # type: ignore[import-not-found]
        effect_icon_asset_url,
    )
    from effect_icon_unity_sources import (  # type: ignore[import-not-found]
        DownloadBytes,
        FetchPackageManifest,
        load_unity_effect_icon_png_assets,
        missing_unity_effect_icon_png_load,
    )


def _short_error(error: Exception | str) -> str:
    return str(error).replace('\n', ' ')[:200]


def load_flash_effect_icon_png_assets(
    icon_ids: set[int],
    *,
    config: EffectIconBuildConfig,
    request: BuildRequest,
    open_url: OpenUrl,
    logger: logging.Logger,
    require_any: bool,
) -> tuple[dict[int, EffectIconAssetCheck], dict[int, EffectIconPngRender]]:
    """Verify and render Flash icons through the same path used by fallback shards."""

    if not icon_ids:
        return {}, {}
    cached: dict[int, EffectIconAssetCheck] = {}
    if config.incremental:
        for i in icon_ids:
            hit = published_flash_check(
                i, effect_icon_asset_url(i, config=config), config=config, logger=logger
            )
            if hit is not None:
                cached[i] = hit
        logger.info('Flash source checks reused: %d/%d', len(cached), len(icon_ids))
    checks = verify_effect_icon_assets(
        icon_ids - cached.keys(),
        config=config,
        request=request,
        open_url=open_url,
        logger=logger,
        require_any=require_any and not any(c.available for c in cached.values()),
    )
    for i, check in checks.items():
        if check.status in (404, 410) and config.incremental:
            marker = config.cache_dir / config.cache_version / f'{i}.missing'
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.touch()
    checks.update(cached)
    renders = render_effect_icon_png_assets(
        checks,
        config=config,
        download_effect_icon=partial(
            download_effect_icon_asset,
            config=config,
            request=request,
            open_url=open_url,
        ),
        logger=logger,
        require_any=require_any,
    )
    return checks, renders


def _missing_flash_effect_icon_png_assets(
    icon_ids: set[int],
    *,
    config: EffectIconBuildConfig,
    error: str,
) -> tuple[dict[int, EffectIconAssetCheck], dict[int, EffectIconPngRender]]:
    return (
        {
            icon_id: EffectIconAssetCheck(
                icon_id=icon_id,
                url=effect_icon_asset_url(icon_id, config=config),
                available=False,
                status=0,
                content_type='',
                content_length=None,
                error=error,
            )
            for icon_id in icon_ids
        },
        {
            icon_id: EffectIconPngRender(
                icon_id=icon_id,
                available=False,
                content_type='',
                content_length=None,
                data=None,
                error=error,
            )
            for icon_id in icon_ids
        },
    )


def _empty_resolution(*, prefer_flash: bool) -> EffectIconPngResolution:
    return EffectIconPngResolution(
        asset_checks={},
        png_renders={},
        preferred_source='flash' if prefer_flash else 'unity',
        unity_package_version='',
        unity_manifest_icon_count=0,
        unity_png_available_count=0,
        unity_missing_icon_ids=(),
        flash_png_available_count=0,
        flash_missing_icon_ids=(),
        unity_fallback_icon_count=0,
        swf_fallback_icon_count=0,
    )


def _load_unity_or_missing(
    icon_ids: set[int],
    *,
    config: EffectIconBuildConfig,
    fetch_package_manifest: FetchPackageManifest,
    download_bytes: DownloadBytes,
    logger: logging.Logger,
    failure_label: str,
) -> UnityEffectIconPngLoad:
    try:
        return load_unity_effect_icon_png_assets(
            icon_ids,
            config=config,
            fetch_package_manifest=fetch_package_manifest,
            download_bytes=download_bytes,
        )
    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as error:
        logger.warning('%s: %s', failure_label, _short_error(error))
        return missing_unity_effect_icon_png_load(
            icon_ids,
            config=config,
            error=f'Unity effect icon PNG loading failed: {_short_error(error)}',
        )


def resolve_effect_icon_png_assets(
    icon_ids: set[int],
    *,
    config: EffectIconBuildConfig,
    fetch_package_manifest: FetchPackageManifest,
    download_bytes: DownloadBytes,
    request: BuildRequest,
    open_url: OpenUrl,
    logger: logging.Logger,
) -> EffectIconPngResolution:
    """Apply the configured source preference and per-icon fallback policy."""

    if not icon_ids:
        return _empty_resolution(prefer_flash=config.prefer_flash)

    # Per-source misses are resolved by fallback; enforce completeness only on
    # the combined result, without discarding successful cached PNGs.
    source_config = replace(config, png_require_cached=False)

    unity = _load_unity_or_missing(
        icon_ids,
        config=config,
        fetch_package_manifest=fetch_package_manifest,
        download_bytes=download_bytes,
        logger=logger,
        failure_label='Unity icon loading failed',
    )
    flash_ids = (
        icon_ids
        if config.prefer_flash or config.png_render_enabled
        else icon_ids
        - {i for i, r in unity.png_renders.items() if r.available and r.data}
    )
    try:
        flash_checks, flash_renders = load_flash_effect_icon_png_assets(
            flash_ids,
            config=source_config,
            request=request,
            open_url=open_url,
            logger=logger,
            require_any=False,
        )
    except (OSError, RuntimeError, ValueError) as error:
        logger.warning('Flash icon loading failed: %s', _short_error(error))
        flash_checks, flash_renders = _missing_flash_effect_icon_png_assets(
            flash_ids,
            config=config,
            error=_short_error(error),
        )
    flash = {i: r.data for i, r in flash_renders.items() if r.available and r.data}
    native = {i: r.data for i, r in unity.png_renders.items() if r.available and r.data}
    use_flash = (
        (flash.keys() | (icon_ids - native.keys()))
        if config.prefer_flash
        else icon_ids - native.keys()
    )
    resolution = EffectIconPngResolution(
        asset_checks={
            i: flash_checks[i] if i in use_flash else unity.asset_checks[i]
            for i in icon_ids
        },
        png_renders={
            i: flash_renders[i] if i in use_flash else unity.png_renders[i]
            for i in icon_ids
        },
        preferred_source='flash' if config.prefer_flash else 'unity',
        unity_package_version=unity.package_version,
        unity_manifest_icon_count=unity.total_manifest_icon_count,
        unity_png_available_count=len(native),
        unity_missing_icon_ids=tuple(sorted(icon_ids - native.keys())),
        flash_png_available_count=len(flash),
        flash_missing_icon_ids=tuple(sorted(icon_ids - flash.keys())),
        unity_fallback_icon_count=len(native.keys() - flash.keys())
        if config.prefer_flash
        else 0,
        swf_fallback_icon_count=0 if config.prefer_flash else len(use_flash),
        flash_pngs=flash,
        unity_pngs=native,
        flash_lengths={i: check.content_length for i, check in flash_checks.items()},
        flash_not_found=tuple(
            sorted(i for i, c in flash_checks.items() if c.status in (404, 410))
        ),
    )
    return _validate_resolution(resolution, config=config)


def _validate_resolution(
    resolution: EffectIconPngResolution, *, config: EffectIconBuildConfig
) -> EffectIconPngResolution:
    if config.png_require_cached:
        missing = sorted(
            icon_id
            for icon_id, check in resolution.asset_checks.items()
            if (check.available or check.status == 0)
            and not resolution.png_renders[icon_id].available
        )
        if missing:
            preview = ', '.join(map(str, missing[:10]))
            raise ValueError(
                'Missing resolved effect icon PNGs: '
                + preview
                + (' ...' if len(missing) > 10 else '')
            )
    return resolution
