# SPDX-License-Identifier: MIT
"""Build the published SeerAPI runtime SQLite database.

IronsBot downloads this database as its main data source. The upstream SeerAPI
database is used as build input here; runtime extension fields are merged into
the final SQLite file before it is published.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, replace
from functools import partial
import hashlib
import io
import json
import logging
import os
from pathlib import Path
import shutil
import sqlite3
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen

if __package__:
    from .autocard_sources import AutocardData, load_autocard_data
    from .config_package_sources import (
        AutocardSeasonEffect,
        PackageManifestData,
        SkinShopPrice,
        SkinStorePrice,
        SoulmarkIcon,
        parse_autocard_season_effects,
        parse_effect_icons,
        parse_items_tip,
        parse_mintmark_quality,
        parse_package_manifest,
        parse_skin_shop,
        parse_skin_store_pool,
    )
    from .effect_icon_build import (
        load_flash_effect_icon_png_assets,
        resolve_effect_icon_png_assets,
    )
    from .effect_icon_build_types import (
        EffectIconAssetCheck,
        EffectIconBuildConfig,
        EffectIconPngRender,
        SoulmarkIconRenderIssue,
    )
    from .effect_icon_png_renderer import (
        effect_icon_png_cache_metadata_path,
        effect_icon_png_cache_path,
        save_effect_icon_png_cache,
    )
    from .effect_icon_source_paths import (
        effect_icon_asset_url as _effect_icon_asset_url,
    )
    from .effect_icon_unity_sources import (
        unity_effect_icon_swf_fallback_icon_ids,
    )
    from .effect_metadata_sources import (
        EffectDescription,
        SpecialEffectStatus,
        parse_effect_descriptions,
        parse_special_effect_statuses,
    )
    from .item_exchange_sources import (
        ItemExchangePrice,
        parse_commodity_shop,
        parse_special_skill_shop,
    )
    from .partner_contract_sources import (
        PetPartnerData,
        parse_pet_partner_data,
    )
    from .render_asset_manifest_build import (
        RenderAssetManifestConfig,
        RenderAssetManifestEntry,
        build_render_asset_manifest,
        collect_remote_asset_manifest,
    )
    from .render_asset_repository import (
        RenderAssetRepository,
        load_asset_repository_snapshot,
    )
else:
    # GitHub Actions invokes this file directly as ``python scripts/...``.
    from autocard_sources import (  # type: ignore[import-not-found]
        AutocardData,
        load_autocard_data,
    )
    from config_package_sources import (  # type: ignore[import-not-found]
        AutocardSeasonEffect,
        PackageManifestData,
        SkinShopPrice,
        SkinStorePrice,
        SoulmarkIcon,
        parse_autocard_season_effects,
        parse_effect_icons,
        parse_items_tip,
        parse_mintmark_quality,
        parse_package_manifest,
        parse_skin_shop,
        parse_skin_store_pool,
    )
    from effect_icon_build import (  # type: ignore[import-not-found]
        load_flash_effect_icon_png_assets,
        resolve_effect_icon_png_assets,
    )
    from effect_icon_build_types import (  # type: ignore[import-not-found]
        EffectIconAssetCheck,
        EffectIconBuildConfig,
        EffectIconPngRender,
        SoulmarkIconRenderIssue,
    )
    from effect_icon_png_renderer import (  # type: ignore[import-not-found]
        effect_icon_png_cache_metadata_path,
        effect_icon_png_cache_path,
        save_effect_icon_png_cache,
    )
    from effect_icon_source_paths import (  # type: ignore[import-not-found]
        effect_icon_asset_url as _effect_icon_asset_url,
    )
    from effect_icon_unity_sources import (  # type: ignore[import-not-found]
        unity_effect_icon_swf_fallback_icon_ids,
    )
    from effect_metadata_sources import (  # type: ignore[import-not-found]
        EffectDescription,
        SpecialEffectStatus,
        parse_effect_descriptions,
        parse_special_effect_statuses,
    )
    from item_exchange_sources import (  # type: ignore[import-not-found]
        ItemExchangePrice,
        parse_commodity_shop,
        parse_special_skill_shop,
    )
    from partner_contract_sources import (  # type: ignore[import-not-found]
        PetPartnerData,
        parse_pet_partner_data,
    )
    from render_asset_manifest_build import (  # type: ignore[import-not-found]
        RenderAssetManifestConfig,
        RenderAssetManifestEntry,
        build_render_asset_manifest,
        collect_remote_asset_manifest,
    )
    from render_asset_repository import (  # type: ignore[import-not-found]
        RenderAssetRepository,
        load_asset_repository_snapshot,
    )

from solaris.analyze.output.pet_soulmark_display_facts import (
    replace_pet_soulmark_display_facts,
)

ROOT = Path(__file__).resolve().parent.parent
OUTPUT_DB = ROOT / os.environ.get("SEERAPI_DATA_OUTPUT", "seerapi-data.sqlite")
UPSTREAM_SEERAPI_URL = os.environ.get(
    "IRONSBOT_DATA_UPSTREAM_SEERAPI_URL",
    "https://github.com/Murmansk-Seer/api-data/releases/download/latest/seerapi-data.sqlite",
)
UPSTREAM_SEERAPI_PATH = os.environ.get("IRONSBOT_DATA_UPSTREAM_SEERAPI_PATH", "")
CONFIG_PACKAGE_BASE_URL = os.environ.get(
    "IRONSBOT_DATA_CONFIG_PACKAGE_BASE_URL",
    "https://newseer.61.com/Assets/StandaloneWindows64/ConfigPackage/",
)
PACKAGE_NAME = "ConfigPackage"
CONFIG_BUNDLE_NAME = "pgame_configs_bytes"
DEFAULT_PACKAGE_BASE_URL = os.environ.get(
    "IRONSBOT_DATA_DEFAULT_PACKAGE_BASE_URL",
    "https://newseer.61.com/Assets/StandaloneWindows64/DefaultPackage/",
)
DEFAULT_PACKAGE_NAME = "DefaultPackage"
UNITY_EFFECT_ICON_ASSET_PREFIX = "Assets/Art/Ui/assets/effectIcon/"
UNITY_EFFECT_ICON_ASSET_SUFFIX = ".png"
UNITY_EFFECT_ICON_PNG_ENABLED = os.environ.get(
    "IRONSBOT_DATA_EFFECT_ICON_UNITY_PNG_ENABLED",
    "1",
).lower() not in {"0", "false", "no", "off"}
EFFECT_ICON_PREFER_FLASH = os.environ.get(
    "IRONSBOT_DATA_EFFECT_ICON_PREFER_FLASH",
    "1",
).lower() in {"1", "true", "yes", "on"}
MINTMARK_BYTES_NAME = "mintmark.bytes"
SKIN_STORE_POOL_BYTES_NAME = "skinStorePool.bytes"
SKIN_SHOP_BYTES_NAME = "skin_shop.bytes"
ITEMS_TIP_BYTES_NAME = "itemsTip.bytes"
EFFECT_ICON_BYTES_NAME = "effectIcon.bytes"
AUTOCARD_SEASON_EFFECT_BYTES_NAME = "autocardSeasonEffect.bytes"
EFFECT_ICON_ASSET_BASE_URL = os.environ.get(
    "IRONSBOT_DATA_EFFECT_ICON_ASSET_BASE_URL",
    "https://seer.61.com/resource/effectIcon/",
)
EFFECT_ICON_ASSET_SUFFIX = os.environ.get(
    "IRONSBOT_DATA_EFFECT_ICON_ASSET_SUFFIX",
    ".swf",
)
EFFECT_ICON_ASSET_VERIFY_TIMEOUT_SECONDS = float(
    os.environ.get("IRONSBOT_DATA_EFFECT_ICON_ASSET_VERIFY_TIMEOUT_SECONDS", "15")
)
EFFECT_ICON_ASSET_VERIFY_WORKERS = max(
    1,
    int(os.environ.get("IRONSBOT_DATA_EFFECT_ICON_ASSET_VERIFY_WORKERS", "16")),
)
EFFECT_ICON_PNG_RENDER_ENABLED = os.environ.get(
    "IRONSBOT_DATA_EFFECT_ICON_PNG_RENDER_ENABLED",
    "1",
).lower() not in {"0", "false", "no", "off"}
EFFECT_ICON_PNG_REQUIRE_CACHED = os.environ.get(
    "IRONSBOT_DATA_EFFECT_ICON_PNG_REQUIRE_CACHED",
    "0",
).lower() in {"1", "true", "yes", "on"}
EFFECT_ICON_PNG_RENDER_JAVA_COMMAND = os.environ.get(
    "IRONSBOT_DATA_EFFECT_ICON_PNG_RENDER_JAVA_COMMAND",
    "java",
)
EFFECT_ICON_PNG_RENDER_FFDEC_JAR = Path(
    os.environ.get(
        "IRONSBOT_DATA_EFFECT_ICON_PNG_RENDER_FFDEC_JAR",
        "ffdec.jar",
    )
)
EFFECT_ICON_PNG_RENDER_ZOOM = max(
    1,
    int(os.environ.get("IRONSBOT_DATA_EFFECT_ICON_PNG_RENDER_ZOOM", "6")),
)
EFFECT_ICON_PNG_RENDER_TIMEOUT_SECONDS = float(
    os.environ.get("IRONSBOT_DATA_EFFECT_ICON_PNG_RENDER_TIMEOUT_SECONDS", "60")
)
EFFECT_ICON_PNG_COMPOSITE_RENDER_TIMEOUT_SECONDS = float(
    os.environ.get(
        "IRONSBOT_DATA_EFFECT_ICON_PNG_COMPOSITE_RENDER_TIMEOUT_SECONDS",
        "45",
    )
)
EFFECT_ICON_PNG_SHAPE_RENDER_TIMEOUT_SECONDS = float(
    os.environ.get(
        "IRONSBOT_DATA_EFFECT_ICON_PNG_SHAPE_RENDER_TIMEOUT_SECONDS",
        "30",
    )
)
EFFECT_ICON_PNG_RENDER_WORKERS = max(
    1,
    int(os.environ.get("IRONSBOT_DATA_EFFECT_ICON_PNG_RENDER_WORKERS", "2")),
)
EFFECT_ICON_PNG_CACHE_VERSION = os.environ.get(
    "IRONSBOT_DATA_EFFECT_ICON_PNG_CACHE_VERSION",
    "ffdec-original-timeline-sprite-v1",
)
EFFECT_ICON_PNG_CACHE_DIR = Path(
    os.environ.get(
        "IRONSBOT_DATA_EFFECT_ICON_PNG_CACHE_DIR",
        str(ROOT / ".cache" / "effect-icon-png"),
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
    composite_render_timeout_seconds=(
        EFFECT_ICON_PNG_COMPOSITE_RENDER_TIMEOUT_SECONDS
    ),
    shape_render_timeout_seconds=EFFECT_ICON_PNG_SHAPE_RENDER_TIMEOUT_SECONDS,
    render_workers=EFFECT_ICON_PNG_RENDER_WORKERS,
    cache_version=EFFECT_ICON_PNG_CACHE_VERSION,
    cache_dir=EFFECT_ICON_PNG_CACHE_DIR,
    max_png_dimension=EFFECT_ICON_PNG_MAX_DIMENSION,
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


CONFIG_TEXT_ASSETS = {
    MINTMARK_BYTES_NAME,
    SKIN_STORE_POOL_BYTES_NAME,
    SKIN_SHOP_BYTES_NAME,
    ITEMS_TIP_BYTES_NAME,
    EFFECT_ICON_BYTES_NAME,
    AUTOCARD_SEASON_EFFECT_BYTES_NAME,
}
MINTMARK_QUALITY_TABLE = "mintmark_quality"
SKIN_STORE_PRICE_TABLE = "skin_store_price"
SKIN_SHOP_PRICE_TABLE = "skin_shop_price"
SKIN_ITEM_TIP_TABLE = "skin_item_tip"
ITEM_EXCHANGE_PRICE_TABLE = "item_exchange_price"
EFFECT_DESCRIPTION_TABLE = "effect_description"
SPECIAL_EFFECT_STATUS_TABLE = "special_effect_status"
SOULMARK_ICON_TABLE = "soulmark_icon"
SOULMARK_ICON_RENDER_ISSUE_TABLE = "soulmark_icon_render_issue"
RENDER_ASSET_MANIFEST_TABLE = "render_asset_manifest"
RENDER_ASSET_MANIFEST_CONTRACT_VERSION = "2"
RENDER_ASSET_MANIFEST_CONTRACT_VERSION_KEY = "render_asset_manifest_contract_version"
RENDER_ASSET_MANIFEST_REVISION_KEY = "render_asset_manifest_revision"
RENDER_ASSET_MANIFEST_SCOPES_KEY = "render_asset_manifest_complete_scopes"
RENDER_ASSET_MANIFEST_ASSET_REPOSITORY_KEY = (
    "render_asset_manifest_asset_repository"
)
RENDER_ASSET_MANIFEST_ASSET_REPOSITORY_REVISION_KEY = (
    "render_asset_manifest_asset_repository_revision"
)
PET_INFO_RENDER_ASSET_SCOPE = "pet_info"
TYPE_MATCHUP_RENDER_ASSET_SCOPE = "type_matchup"
PEAK_POOL_RENDER_ASSET_SCOPE = "peak_pool"
NEW_CONTENT_STANDARD_RENDER_ASSET_SCOPE = "new_content_standard"
RENDER_ASSET_REPOSITORY = "Murmansk-Seer/seer-unity-assets"
RENDER_ASSET_REPOSITORY_GIT_URL = os.environ.get(
    "IRONSBOT_DATA_RENDER_ASSET_REPOSITORY_GIT_URL",
    f"https://github.com/{RENDER_ASSET_REPOSITORY}.git",
)
RENDER_ASSET_REPOSITORY_REF = os.environ.get(
    "IRONSBOT_DATA_RENDER_ASSET_REPOSITORY_REF",
    "main",
)
RENDER_ASSET_REPOSITORY_COMMIT_URL = os.environ.get(
    "IRONSBOT_DATA_RENDER_ASSET_REPOSITORY_COMMIT_URL",
    "https://api.github.com/repos/"
    f"{RENDER_ASSET_REPOSITORY}/commits/{RENDER_ASSET_REPOSITORY_REF}",
)
RENDER_ASSET_REPOSITORY_TREE_URL_TEMPLATE = os.environ.get(
    "IRONSBOT_DATA_RENDER_ASSET_REPOSITORY_TREE_URL_TEMPLATE",
    "https://api.github.com/repos/"
    f"{RENDER_ASSET_REPOSITORY}/git/trees/{{revision}}?recursive=1",
)
RENDER_ASSET_REPOSITORY_CONFIG = RenderAssetRepository(
    name=RENDER_ASSET_REPOSITORY,
    git_url=RENDER_ASSET_REPOSITORY_GIT_URL,
    ref=RENDER_ASSET_REPOSITORY_REF,
    commit_url=RENDER_ASSET_REPOSITORY_COMMIT_URL,
    tree_url_template=RENDER_ASSET_REPOSITORY_TREE_URL_TEMPLATE,
)
SKIN_IMAGE_RESOLUTION_TABLE = "skin_image_resolution"
RENDER_ASSET_MANIFEST_CONFIG = RenderAssetManifestConfig(
    asset_repository_name=RENDER_ASSET_REPOSITORY,
    manifest_contract_version=RENDER_ASSET_MANIFEST_CONTRACT_VERSION,
    manifest_contract_version_key=RENDER_ASSET_MANIFEST_CONTRACT_VERSION_KEY,
    manifest_revision_key=RENDER_ASSET_MANIFEST_REVISION_KEY,
    manifest_scopes_key=RENDER_ASSET_MANIFEST_SCOPES_KEY,
    manifest_asset_repository_key=RENDER_ASSET_MANIFEST_ASSET_REPOSITORY_KEY,
    manifest_asset_repository_revision_key=(
        RENDER_ASSET_MANIFEST_ASSET_REPOSITORY_REVISION_KEY
    ),
    pet_info_scope=PET_INFO_RENDER_ASSET_SCOPE,
    type_matchup_scope=TYPE_MATCHUP_RENDER_ASSET_SCOPE,
    peak_pool_scope=PEAK_POOL_RENDER_ASSET_SCOPE,
    new_content_standard_scope=NEW_CONTENT_STANDARD_RENDER_ASSET_SCOPE,
    special_effect_status_table=SPECIAL_EFFECT_STATUS_TABLE,
    skin_image_resolution_table=SKIN_IMAGE_RESOLUTION_TABLE,
)
PET_PARTNER_GROUP_TABLE = "pet_partner_group"
PET_PARTNER_MEMBER_TABLE = "pet_partner_member"
PET_PARTNER_UPGRADE_TABLE = "pet_partner_upgrade"
AUTOCARD_CARD_TABLE = "autocard_card"
AUTOCARD_ROLE_TABLE = "autocard_role"
AUTOCARD_ROLE_RAW_TABLE = "autocard_role_raw"
AUTOCARD_NATURE_TABLE = "autocard_nature"
AUTOCARD_BUFF_TABLE = "autocard_buff"
AUTOCARD_SEASON_EFFECT_TABLE = "autocard_season_effect"
AUTOCARD_JSON_DIR = os.environ.get("IRONSBOT_DATA_AUTOCARD_JSON_DIR", "")
AUTOCARD_JSON_BASE_URL = os.environ.get(
    "IRONSBOT_DATA_AUTOCARD_JSON_BASE_URL",
    "https://raw.githubusercontent.com/Murmansk-Seer/seer-unity-config-parser/main/json/",
)
AUTOCARD_CONTENT_FILE = "autocardContent.json"
AUTOCARD_NATURE_FILE = "autocardNature.json"
AUTOCARD_ROLE_FILE = "autocardRole.json"
AUTOCARD_BUFF_FILE = "autocardBuff.json"
WEEKLY_PREVIEW_IMAGE_URL = (
    "https://raw.githubusercontent.com/Murmansk-Seer/"
    "seer-unity-preview-img-dumper/main/img/preview.png"
)
WEEKLY_PREVIEW_SOURCE_URL = (
    "https://github.com/Murmansk-Seer/seer-unity-preview-img-dumper"
)
BATTLEPASS_SHOP_URL = os.environ.get(
    "IRONSBOT_DATA_BATTLEPASS_SHOP_URL",
    "https://raw.githubusercontent.com/Murmansk-Seer/"
    "config-sources/main/unity/battlepassShop.json",
)
ACTIVITY_SHOP_URL = os.environ.get(
    "IRONSBOT_DATA_ACTIVITY_SHOP_URL",
    "https://raw.githubusercontent.com/Murmansk-Seer/"
    "config-sources/main/unity/Activity_ShopConfig.json",
)
SPECIAL_SKILL_SHOP_URL = os.environ.get(
    "IRONSBOT_DATA_SPECIAL_SKILL_SHOP_URL",
    "https://raw.githubusercontent.com/Murmansk-Seer/"
    "config-sources/main/unity/spHideMovesShop.json",
)
UNITY_ITEM_CATALOG_URL = os.environ.get(
    "IRONSBOT_DATA_UNITY_ITEM_CATALOG_URL",
    "https://raw.githubusercontent.com/Murmansk-Seer/"
    "config-sources/main/unity/itemsOptimizeCatItems17.json",
)
EFFECT_DESCRIPTION_URL = os.environ.get(
    "IRONSBOT_DATA_EFFECT_DESCRIPTION_URL",
    "https://raw.githubusercontent.com/Murmansk-Seer/"
    "config-sources/main/unity/effectDes.json",
)
SPECIAL_EFFECT_STATUS_URL = os.environ.get(
    "IRONSBOT_DATA_SPECIAL_EFFECT_STATUS_URL",
    "https://raw.githubusercontent.com/Murmansk-Seer/"
    "config-sources/main/unity/signIconFight.json",
)
PARTNER_CONTRACTS_URL = os.environ.get(
    "IRONSBOT_DATA_PARTNER_CONTRACTS_URL",
    "https://raw.githubusercontent.com/Murmansk-Seer/"
    "config-sources/main/unity/partner_contracts.json",
)
PARTNER_CONTRACTS_SCHEMA_VERSION = 1
# ``partner_contracts.json`` v1 was generated with its two upgrade description
# keys reversed: ``before_description`` contains the strengthened text and
# ``after_description`` contains the original text. Normalize the source at the
# publishing boundary so every consumer of ``seerapi-data.sqlite`` sees the
# documented before/after meaning.
PARTNER_CONTRACTS_V1_DESCRIPTIONS_REVERSED = True
PET_PARTNER_UPGRADE_NORMALIZED_SOURCE = (
    "ConfigPackage/partnerEffectUpgrade.bytes#normalized-v1"
)
# ``partner.bytes`` uses two unrelated group types. Only type 2 is the
# contract/bond system paid with Contract Badges; type 1 is the elemental king
# inheritance system and has a different, currently unmodelled, currency.
PARTNER_CONTRACT_GROUP_TYPE = "2"
CONTRACT_BADGE_ITEM_ID = 1722827
CONTRACT_BADGE_ITEM_NAME = "契约徽章"
BATTLEPASS_SHOP_SOURCE_KEY = "battlepass_shop"
BATTLEPASS_SHOP_SOURCE_NAME = "战令商店"
ACTIVITY_SHOP_SOURCE_KEY = "activity_shop"
ACTIVITY_SHOP_SOURCE_NAME = "活动商店"
SPECIAL_SKILL_SHOP_SOURCE_KEY = "special_skill_shop"
SPECIAL_SKILL_SHOP_SOURCE_NAME = "微光秘境"
HTTP_TIMEOUT_SECONDS = 180
HTTP_RETRY_ATTEMPTS = int(os.environ.get("IRONSBOT_DATA_HTTP_RETRY_ATTEMPTS", "3"))
HTTP_RETRY_BACKOFF_SECONDS = float(
    os.environ.get("IRONSBOT_DATA_HTTP_RETRY_BACKOFF_SECONDS", "2")
)
PET_IMAGE_ASSET_BASE_URL = os.environ.get(
    "IRONSBOT_DATA_PET_IMAGE_ASSET_BASE_URL",
    "https://newseer.61.com/web/monster/",
)
PET_IMAGE_ASSET_VERIFY_TIMEOUT_SECONDS = float(
    os.environ.get("IRONSBOT_DATA_PET_IMAGE_ASSET_VERIFY_TIMEOUT_SECONDS", "15")
)
PET_IMAGE_ASSET_VERIFY_WORKERS = max(
    1,
    int(os.environ.get("IRONSBOT_DATA_PET_IMAGE_ASSET_VERIFY_WORKERS", "8")),
)
CLASSIC_SKIN_CATEGORY_ID = 0
PET_IMAGE_ASSET_KINDS = ("head", "body")
logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ConfigPackageData:
    version: str
    bundle_url: str
    mintmark_quality: dict[int, int]
    skin_store_prices: list["SkinStorePrice"]
    skin_shop_prices: list["SkinShopPrice"]
    skin_item_tips: dict[int, str]
    soulmark_icons: list["SoulmarkIcon"]
    autocard_season_effects: list["AutocardSeasonEffect"]


@dataclass(frozen=True, slots=True)
class PetImageAssetCheck:
    kind: str
    resource_id: int
    url: str
    available: bool
    status: int
    content_type: str
    content_length: int | None
    error: str


@dataclass(frozen=True, slots=True)
class ClassicSkinImageSource:
    skin_id: int
    name: str
    resource_id: int


@dataclass(frozen=True, slots=True)
class PetImageSource:
    pet_id: int
    name: str
    resource_id: int


@dataclass(frozen=True, slots=True)
class SkinImageResolution:
    skin_id: int
    head_resource_id: int
    body_resource_id: int
    head_resolution: str
    body_resolution: str
    source_pet_id: int | None


def _request(
    url: str,
    *,
    method: str | None = None,
    headers: dict[str, str] | None = None,
) -> Request:
    request_headers = {"User-Agent": "IronsBot data builder"}
    if headers:
        request_headers.update(headers)
    return Request(
        url,
        headers=request_headers,
        method=method,
    )


def _urlopen_with_retries(request: Request):
    attempts = max(1, HTTP_RETRY_ATTEMPTS)
    last_error: Exception | None = None

    for attempt in range(1, attempts + 1):
        try:
            return urlopen(request, timeout=HTTP_TIMEOUT_SECONDS)
        except HTTPError as e:
            last_error = e
            if e.code < 500 and e.code != 429:
                raise
        except (URLError, TimeoutError, OSError) as e:
            last_error = e

        if attempt >= attempts:
            break

        delay = HTTP_RETRY_BACKOFF_SECONDS * attempt
        logger.warning(
            "HTTP request failed (%s/%s): %s; retrying in %.1fs",
            attempt,
            attempts,
            last_error,
            delay,
        )
        time.sleep(delay)

    if last_error is not None:
        raise last_error
    raise RuntimeError("HTTP request failed without an exception")


def _download_bytes(url: str) -> bytes:
    with _urlopen_with_retries(_request(url)) as response:
        return response.read()


def _download_file(url: str, path: Path) -> None:
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.unlink(missing_ok=True)
    with (
        _urlopen_with_retries(_request(url)) as response,
        tmp_path.open("wb") as output,
    ):
        shutil.copyfileobj(response, output)
    tmp_path.replace(path)


def _copy_or_download_upstream_database(path: Path) -> None:
    """Populate *path* from a locally verified DB when supplied, else download."""
    if UPSTREAM_SEERAPI_PATH:
        source = Path(UPSTREAM_SEERAPI_PATH).expanduser()
        if not source.is_file():
            raise FileNotFoundError(
                "Verified upstream SeerAPI database does not exist: "
                f"{source}"
            )
        if source.resolve() != path.resolve():
            shutil.copy2(source, path)
        return
    _download_file(UPSTREAM_SEERAPI_URL, path)


def _probe_weekly_preview_image() -> dict[str, str]:
    try:
        with _urlopen_with_retries(
            _request(WEEKLY_PREVIEW_IMAGE_URL, method="HEAD")
        ) as response:
            headers = response.headers
            return {
                "weekly_preview_status": str(response.status),
                "weekly_preview_content_type": headers.get_content_type()
                or "image/png",
                "weekly_preview_content_length": headers.get(
                    "Content-Length",
                    "",
                ),
                "weekly_preview_probe_error": "",
            }
    except (HTTPError, URLError, TimeoutError, OSError) as e:
        logger.warning("Weekly preview image probe skipped: %s", e)
        return {
            "weekly_preview_status": "",
            "weekly_preview_content_type": "",
            "weekly_preview_content_length": "",
            "weekly_preview_probe_error": str(e)[:200],
        }


def _fetch_package_manifest(
    base_url: str,
    package_name: str,
) -> tuple[str, PackageManifestData]:
    normalized_base_url = base_url.rstrip("/") + "/"
    version_url = urljoin(
        normalized_base_url,
        f"PackageManifest_{package_name}.version",
    )
    version = _download_bytes(f"{version_url}?t={int(time.time())}").decode().strip()
    manifest_url = urljoin(
        normalized_base_url,
        f"PackageManifest_{package_name}_{version}.bytes",
    )
    manifest = parse_package_manifest(_download_bytes(manifest_url))
    return version, manifest


def _extract_text_assets(bundle_data: bytes, wanted: set[str]) -> dict[str, bytes]:
    import UnityPy

    result: dict[str, bytes] = {}
    env = UnityPy.load(io.BytesIO(bundle_data))
    for obj in env.objects:
        if obj.type.name != "TextAsset":
            continue
        data = obj.read()
        name = str(data.m_Name)
        normalized_name = name if name.endswith(".bytes") else f"{name}.bytes"
        if normalized_name not in wanted:
            continue
        script = data.m_Script
        result[normalized_name] = (
            script
            if isinstance(script, bytes)
            else script.encode("utf-8", "surrogateescape")
        )
        if len(result) == len(wanted):
            break

    missing = wanted.difference(result)
    if missing:
        raise ValueError(
            f"ConfigPackage text assets missing: {sorted(missing)}"
        )
    return result


def _pet_image_asset_url(kind: str, resource_id: int) -> str:
    if kind not in PET_IMAGE_ASSET_KINDS:
        raise ValueError(f"unsupported pet image asset kind: {kind}")
    base_url = PET_IMAGE_ASSET_BASE_URL.rstrip("/") + "/"
    return urljoin(base_url, f"{kind}/{resource_id}.png")


def _is_png_asset_content(content_type: str, header: bytes = b"") -> bool:
    normalized_content_type = content_type.lower().split(";", maxsplit=1)[0]
    return normalized_content_type == "image/png" or header.startswith(
        b"\x89PNG\r\n\x1a\n"
    )


def _probe_pet_image_asset_range(
    kind: str,
    resource_id: int,
    url: str,
    *,
    prior_error: str = "",
) -> PetImageAssetCheck:
    try:
        request = _request(url, method="GET", headers={"Range": "bytes=0-15"})
        with urlopen(request, timeout=PET_IMAGE_ASSET_VERIFY_TIMEOUT_SECONDS) as response:
            content_type = response.headers.get_content_type()
            content_length = _parse_content_length(response.headers.get("Content-Length"))
            header = response.read(16)
            available = response.status in (200, 206) and _is_png_asset_content(
                content_type,
                header,
            )
            return PetImageAssetCheck(
                kind=kind,
                resource_id=resource_id,
                url=url,
                available=available,
                status=response.status,
                content_type=content_type,
                content_length=content_length,
                error=(
                    ""
                    if available
                    else prior_error
                    or f"unexpected ranged response: {response.status} {content_type}"
                ),
            )
    except HTTPError as error:
        return PetImageAssetCheck(
            kind=kind,
            resource_id=resource_id,
            url=url,
            available=False,
            status=error.code,
            content_type=error.headers.get_content_type(),
            content_length=_parse_content_length(error.headers.get("Content-Length")),
            error="" if error.code == 404 else _short_error(error),
        )
    except (URLError, TimeoutError, OSError) as error:
        return PetImageAssetCheck(
            kind=kind,
            resource_id=resource_id,
            url=url,
            available=False,
            status=0,
            content_type="",
            content_length=None,
            error=prior_error or _short_error(error),
        )


def _verify_pet_image_asset(
    kind: str,
    resource_id: int,
) -> PetImageAssetCheck:
    url = _pet_image_asset_url(kind, resource_id)
    # The official static host serves reliable ranged GET responses but may
    # silently stall HEAD requests. Probe one PNG header instead of turning a
    # build into hundreds of 15-second HEAD timeouts.
    attempts = max(1, HTTP_RETRY_ATTEMPTS)
    prior_error = ""
    for attempt in range(1, attempts + 1):
        check = _probe_pet_image_asset_range(
            kind,
            resource_id,
            url,
            prior_error=prior_error,
        )
        if not _is_transient_pet_image_asset_failure(check):
            return check
        if attempt >= attempts:
            return check

        prior_error = check.error
        delay = HTTP_RETRY_BACKOFF_SECONDS * attempt
        logger.warning(
            "Classic skin image probe failed (%s/%s): %s/%s (%s); retrying in %.1fs",
            attempt,
            attempts,
            kind,
            resource_id,
            check.error or f"HTTP {check.status}",
            delay,
        )
        time.sleep(delay)
    raise AssertionError("unreachable")


def _verify_pet_image_assets(
    asset_keys: set[tuple[str, int]],
) -> dict[tuple[str, int], PetImageAssetCheck]:
    if not asset_keys:
        return {}

    logger.info(
        "Validating classic skin image assets: %s image resources",
        len(asset_keys),
    )
    checks: dict[tuple[str, int], PetImageAssetCheck] = {}
    worker_count = min(PET_IMAGE_ASSET_VERIFY_WORKERS, len(asset_keys))
    with ThreadPoolExecutor(max_workers=worker_count) as executor:
        futures = {
            executor.submit(_verify_pet_image_asset, kind, resource_id): (
                kind,
                resource_id,
            )
            for kind, resource_id in sorted(asset_keys)
        }
        for future in as_completed(futures):
            kind, resource_id = futures[future]
            try:
                checks[(kind, resource_id)] = future.result()
            except Exception as error:
                checks[(kind, resource_id)] = PetImageAssetCheck(
                    kind=kind,
                    resource_id=resource_id,
                    url=_pet_image_asset_url(kind, resource_id),
                    available=False,
                    status=0,
                    content_type="",
                    content_length=None,
                    error=_short_error(error),
                )
    transient_failures = [
        check
        for check in checks.values()
        if check.status == 0 or check.status >= 500
    ]
    if transient_failures:
        sample = ", ".join(
            f"{check.kind}/{check.resource_id} ({check.status}: {check.error})"
            for check in transient_failures[:5]
        )
        logger.warning(
            "Classic skin image asset verification still has transient failures; "
            "affected image kinds will remain unverified: %s",
            sample,
        )
    return checks


def _is_transient_pet_image_asset_failure(check: PetImageAssetCheck) -> bool:
    return check.status == 0 or check.status == 429 or check.status >= 500


def _is_confirmed_missing_pet_image_asset(check: PetImageAssetCheck) -> bool:
    return not check.available and not _is_transient_pet_image_asset_failure(check)


def _download_pet_image_asset_hash(check: PetImageAssetCheck) -> str | None:
    if not check.available:
        return None
    try:
        with urlopen(
            _request(check.url, method="GET"),
            timeout=PET_IMAGE_ASSET_VERIFY_TIMEOUT_SECONDS,
        ) as response:
            data = response.read()
            if response.status != 200 or not _is_png_asset_content(
                response.headers.get_content_type(),
                data[:16],
            ):
                return None
    except (HTTPError, URLError, TimeoutError, OSError):
        return None
    return hashlib.sha256(data).hexdigest()


def _source_asset_keys_for_classic_skin_fallbacks(
    skins: tuple[ClassicSkinImageSource, ...],
    pets: tuple[PetImageSource, ...],
    direct_checks: dict[tuple[str, int], PetImageAssetCheck],
) -> set[tuple[str, int]]:
    candidates_by_name: dict[str, list[PetImageSource]] = {}
    for pet in pets:
        candidates_by_name.setdefault(pet.name, []).append(pet)

    asset_keys: set[tuple[str, int]] = set()
    for skin in skins:
        missing_kinds = tuple(
            kind
            for kind in PET_IMAGE_ASSET_KINDS
            if _is_confirmed_missing_pet_image_asset(
                direct_checks[(kind, skin.resource_id)]
            )
        )
        candidates = candidates_by_name.get(skin.name, [])
        for candidate in candidates:
            asset_keys.update(
                (kind, candidate.resource_id) for kind in missing_kinds
            )
            if len(candidates) > 1 and missing_kinds:
                asset_keys.update(
                    (kind, candidate.resource_id)
                    for kind in PET_IMAGE_ASSET_KINDS
                    if direct_checks[(kind, skin.resource_id)].available
                )
    return asset_keys


def _content_hash_keys_for_classic_skin_fallbacks(
    skins: tuple[ClassicSkinImageSource, ...],
    pets: tuple[PetImageSource, ...],
    checks: dict[tuple[str, int], PetImageAssetCheck],
) -> set[tuple[str, int]]:
    candidates_by_name: dict[str, list[PetImageSource]] = {}
    for pet in pets:
        candidates_by_name.setdefault(pet.name, []).append(pet)

    asset_keys: set[tuple[str, int]] = set()
    for skin in skins:
        candidates = candidates_by_name.get(skin.name, [])
        if len(candidates) < 2:
            continue
        missing_kinds = tuple(
            kind
            for kind in PET_IMAGE_ASSET_KINDS
            if _is_confirmed_missing_pet_image_asset(
                checks[(kind, skin.resource_id)]
            )
        )
        if not missing_kinds:
            continue
        counterpart_kinds = tuple(
            kind
            for kind in PET_IMAGE_ASSET_KINDS
            if checks[(kind, skin.resource_id)].available
        )
        for counterpart_kind in counterpart_kinds:
            asset_keys.add((counterpart_kind, skin.resource_id))
            asset_keys.update(
                (counterpart_kind, candidate.resource_id)
                for candidate in candidates
                if checks.get((counterpart_kind, candidate.resource_id))
                and checks[(counterpart_kind, candidate.resource_id)].available
            )
    return asset_keys


def _resolve_classic_skin_image_resources(
    skins: tuple[ClassicSkinImageSource, ...],
    pets: tuple[PetImageSource, ...],
    checks: dict[tuple[str, int], PetImageAssetCheck],
    asset_hashes: dict[tuple[str, int], str],
) -> list[SkinImageResolution]:
    candidates_by_name: dict[str, list[PetImageSource]] = {}
    for pet in pets:
        candidates_by_name.setdefault(pet.name, []).append(pet)

    resolutions: list[SkinImageResolution] = []
    for skin in skins:
        direct_by_kind = {
            kind: checks[(kind, skin.resource_id)]
            for kind in PET_IMAGE_ASSET_KINDS
        }
        resource_ids = {
            kind: skin.resource_id if check.available else 0
            for kind, check in direct_by_kind.items()
        }
        resolution_names = {
            kind: (
                "direct_skin"
                if check.available
                else "unverified"
                if _is_transient_pet_image_asset_failure(check)
                else "unresolved"
            )
            for kind, check in direct_by_kind.items()
        }
        candidates = candidates_by_name.get(skin.name, [])
        resolved_source_ids: set[int] = set()

        for kind in PET_IMAGE_ASSET_KINDS:
            if resource_ids[kind] > 0 or resolution_names[kind] != "unresolved":
                continue
            source: PetImageSource | None = None
            resolution_name = "unresolved"
            if len(candidates) == 1:
                candidate = candidates[0]
                source_check = checks.get((kind, candidate.resource_id))
                if source_check is not None and source_check.available:
                    source = candidate
                    resolution_name = "unique_name_source"
            elif len(candidates) > 1:
                counterpart_kind = next(
                    (
                        other_kind
                        for other_kind in PET_IMAGE_ASSET_KINDS
                        if direct_by_kind[other_kind].available
                    ),
                    None,
                )
                expected_hash = (
                    asset_hashes.get((counterpart_kind, skin.resource_id))
                    if counterpart_kind is not None
                    else None
                )
                if expected_hash and counterpart_kind is not None:
                    matches = [
                        candidate
                        for candidate in candidates
                        if asset_hashes.get(
                            (counterpart_kind, candidate.resource_id)
                        )
                        == expected_hash
                        and checks.get((kind, candidate.resource_id)) is not None
                        and checks[(kind, candidate.resource_id)].available
                    ]
                    if len(matches) == 1:
                        source = matches[0]
                        resolution_name = "content_verified_source"
            if source is not None:
                resource_ids[kind] = source.resource_id
                resolution_names[kind] = resolution_name
                resolved_source_ids.add(source.pet_id)

        source_pet_id = (
            next(iter(resolved_source_ids))
            if len(resolved_source_ids) == 1
            else None
        )
        resolutions.append(
            SkinImageResolution(
                skin_id=skin.skin_id,
                head_resource_id=resource_ids["head"],
                body_resource_id=resource_ids["body"],
                head_resolution=resolution_names["head"],
                body_resolution=resolution_names["body"],
                source_pet_id=source_pet_id,
            )
        )
    return resolutions


def _build_classic_skin_image_resolutions(
    db_path: Path,
) -> list[SkinImageResolution]:
    with sqlite3.connect(db_path) as conn:
        skin_rows = conn.execute(
            """
            SELECT id, name, resource_id
            FROM pet_skin
            WHERE category_id = ?
            ORDER BY id
            """,
            (CLASSIC_SKIN_CATEGORY_ID,),
        ).fetchall()
        skins = tuple(
            ClassicSkinImageSource(
                skin_id=int(skin_id),
                name=str(name).strip(),
                resource_id=int(resource_id),
            )
            for skin_id, name, resource_id in skin_rows
            if int(resource_id) > 0 and str(name).strip()
        )
        skin_names = {skin.name for skin in skins}
        pet_rows = conn.execute(
            """
            SELECT id, name, resource_id
            FROM pet
            WHERE resource_id > 0
            ORDER BY id
            """
        ).fetchall()
        pets = tuple(
            PetImageSource(
                pet_id=int(pet_id),
                name=str(name).strip(),
                resource_id=int(resource_id),
            )
            for pet_id, name, resource_id in pet_rows
            if str(name).strip() in skin_names
        )

    direct_keys = {
        (kind, skin.resource_id)
        for skin in skins
        for kind in PET_IMAGE_ASSET_KINDS
    }
    checks = _verify_pet_image_assets(direct_keys)
    source_keys = _source_asset_keys_for_classic_skin_fallbacks(
        skins,
        pets,
        checks,
    )
    checks.update(_verify_pet_image_assets(source_keys - checks.keys()))

    hash_asset_keys = _content_hash_keys_for_classic_skin_fallbacks(
        skins,
        pets,
        checks,
    )
    asset_hashes = {
        asset_key: asset_hash
        for asset_key in hash_asset_keys
        for check in (checks[asset_key],)
        if check.available
        and (asset_hash := _download_pet_image_asset_hash(check)) is not None
    }
    resolutions = _resolve_classic_skin_image_resources(
        skins,
        pets,
        checks,
        asset_hashes,
    )
    fallback_count = sum(
        1
        for resolution in resolutions
        if resolution.head_resolution != "direct_skin"
        or resolution.body_resolution != "direct_skin"
    )
    unresolved_count = sum(
        1
        for resolution in resolutions
        if resolution.head_resolution in {"unresolved", "unverified"}
        or resolution.body_resolution in {"unresolved", "unverified"}
    )
    logger.info(
        "Resolved classic skin images: %s rows, %s with fallback, %s unresolved",
        len(resolutions),
        fallback_count,
        unresolved_count,
    )
    return resolutions


def _parse_content_length(value: str | None) -> int | None:
    if not value:
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _short_error(error: Exception | str) -> str:
    return str(error).replace("\n", " ")[:200]


def _effect_icon_runtime_asset_url(
    check: EffectIconAssetCheck,
) -> str | None:
    if check.available or check.status == 0:
        return check.url
    return None


def _collect_soulmark_icon_render_issues(
    soulmark_icons: list[tuple[int, int, int, int]],
    asset_checks: dict[int, EffectIconAssetCheck],
    png_renders: dict[int, EffectIconPngRender],
    pet_names: dict[int, str],
) -> list[SoulmarkIconRenderIssue]:
    """Return every pet/soulmark whose verified icon did not yield a PNG."""
    issues: list[SoulmarkIconRenderIssue] = []
    for soulmark_id, pet_id, effect_id, icon_id in soulmark_icons:
        png_render = png_renders[icon_id]
        if png_render.available:
            continue
        asset_check = asset_checks[icon_id]
        issues.append(
            SoulmarkIconRenderIssue(
                icon_id=icon_id,
                soulmark_id=soulmark_id,
                pet_id=pet_id,
                pet_name=pet_names.get(pet_id, f"未知精灵#{pet_id}"),
                effect_id=effect_id,
                icon_asset_status=asset_check.status,
                icon_asset_error=asset_check.error,
                icon_png_error=png_render.error,
            )
        )
    return issues


def _effect_icon_ids(config_data: ConfigPackageData) -> list[int]:
    return sorted({item.icon_id for item in config_data.soulmark_icons})


def _replace_render_asset_manifest(
    conn: sqlite3.Connection,
    entries: tuple[RenderAssetManifestEntry, ...],
    *,
    now: float,
) -> None:
    """Replace release-owned render material facts atomically with the build."""

    conn.execute(f"DROP TABLE IF EXISTS {RENDER_ASSET_MANIFEST_TABLE}")
    conn.execute(
        f"""
        CREATE TABLE {RENDER_ASSET_MANIFEST_TABLE} (
            asset_kind TEXT NOT NULL,
            asset_key TEXT NOT NULL,
            sha256 TEXT NOT NULL,
            release_revision TEXT NOT NULL,
            available INTEGER NOT NULL,
            source TEXT NOT NULL,
            updated_at REAL NOT NULL,
            PRIMARY KEY (asset_kind, asset_key)
        )
        """
    )
    conn.executemany(
        f"""
        INSERT INTO {RENDER_ASSET_MANIFEST_TABLE}
            (
                asset_kind,
                asset_key,
                sha256,
                release_revision,
                available,
                source,
                updated_at
            )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                entry.asset_kind,
                entry.asset_key,
                entry.sha256,
                entry.release_revision,
                int(entry.available),
                entry.source,
                now,
            )
            for entry in entries
        ],
    )


def _seed_effect_icon_png_cache_from_database(db_path: Path) -> int:
    if not db_path.is_file():
        logger.info("No previous IronsBot database to seed effect icon PNG cache")
        return 0
    try:
        with sqlite3.connect(db_path) as conn:
            metadata_row = conn.execute(
                """
                SELECT value
                FROM ironsbot_metadata
                WHERE key = 'effect_icon_png_cache_version'
                """
            ).fetchone()
            if metadata_row is None or metadata_row[0] != EFFECT_ICON_PNG_CACHE_VERSION:
                logger.info(
                    "Previous effect icon PNG cache uses a different renderer version; "
                    "not seeding it"
                )
                return 0
            rows = conn.execute(
                f"""
                SELECT
                    icon_id,
                    icon_png,
                    icon_asset_content_length,
                    icon_asset_content_type
                FROM {SOULMARK_ICON_TABLE}
                WHERE icon_png_available = 1
                  AND icon_png IS NOT NULL
                  AND icon_asset_content_length IS NOT NULL
                GROUP BY icon_id
                """
            ).fetchall()
    except sqlite3.Error as error:
        logger.warning(
            "Unable to seed effect icon PNG cache from %s: %s",
            db_path,
            _short_error(error),
        )
        return 0

    seeded_count = 0
    for icon_id, png_data, content_length, content_type in rows:
        if not isinstance(png_data, bytes):
            continue
        check = EffectIconAssetCheck(
            icon_id=int(icon_id),
            url=_effect_icon_asset_url(int(icon_id), config=EFFECT_ICON_BUILD_CONFIG),
            available=True,
            status=200,
            content_type=str(content_type),
            content_length=int(content_length),
            error="",
        )
        if save_effect_icon_png_cache(
            int(icon_id),
            png_data,
            check,
            config=EFFECT_ICON_BUILD_CONFIG,
            logger=logger,
        ):
            seeded_count += 1
    logger.info(
        "Seeded %s effect icon PNGs from previous IronsBot database",
        seeded_count,
    )
    return seeded_count


def _export_effect_icon_png_cache_shard(
    icon_ids: list[int],
    output_dir: Path,
) -> int:
    exported_count = 0
    target_dir = output_dir / EFFECT_ICON_PNG_CACHE_VERSION
    target_dir.mkdir(parents=True, exist_ok=True)
    for icon_id in icon_ids:
        source_path = effect_icon_png_cache_path(
            icon_id,
            config=EFFECT_ICON_BUILD_CONFIG,
        )
        metadata_path = effect_icon_png_cache_metadata_path(
            icon_id,
            config=EFFECT_ICON_BUILD_CONFIG,
        )
        if not source_path.is_file() or not metadata_path.is_file():
            continue
        shutil.copy2(source_path, target_dir / source_path.name)
        shutil.copy2(metadata_path, target_dir / metadata_path.name)
        exported_count += 1
    logger.info(
        "Exported %s effect icon PNG cache entries to %s",
        exported_count,
        output_dir,
    )
    return exported_count


def _render_effect_icon_png_cache_shard(
    *,
    shard_index: int,
    shard_count: int,
    output_dir: Path,
) -> tuple[int, int]:
    if shard_count <= 0:
        raise ValueError("Effect icon shard count must be positive")
    if shard_index < 0 or shard_index >= shard_count:
        raise ValueError(
            f"Effect icon shard index must be in 0..{shard_count - 1}"
        )

    config_data = _fetch_config_package_data()
    icon_ids = set(_effect_icon_ids(config_data))
    fallback_icon_ids = unity_effect_icon_swf_fallback_icon_ids(
        icon_ids,
        config=_effect_icon_source_config(),
        fetch_package_manifest=_fetch_package_manifest,
        logger=logger,
    )
    shard_icon_ids = fallback_icon_ids[shard_index::shard_count]
    logger.info(
        "Rendering SWF fallback effect icon cache shard %s/%s: %s icons",
        shard_index + 1,
        shard_count,
        len(shard_icon_ids),
    )
    _checks, renders = load_flash_effect_icon_png_assets(
        set(shard_icon_ids),
        config=EFFECT_ICON_BUILD_CONFIG,
        request=_request,
        open_url=urlopen,
        logger=logger,
        require_any=False,
    )
    _export_effect_icon_png_cache_shard(shard_icon_ids, output_dir)
    return len(shard_icon_ids), sum(
        1 for render in renders.values() if render.available
    )


def _fetch_config_package_data() -> ConfigPackageData:
    base_url = CONFIG_PACKAGE_BASE_URL.rstrip("/") + "/"
    version, manifest = _fetch_package_manifest(base_url, PACKAGE_NAME)
    for bundle in manifest.bundles:
        if bundle.name == CONFIG_BUNDLE_NAME:
            break
    else:
        if len(manifest.bundles) != 1:
            raise ValueError("ConfigPackage bundle not found")
        bundle = manifest.bundles[0]
    bundle_url = urljoin(base_url, bundle.file_hash)
    bundle_data = _download_bytes(bundle_url)
    assets = _extract_text_assets(bundle_data, CONFIG_TEXT_ASSETS)
    return ConfigPackageData(
        version=version,
        bundle_url=bundle_url,
        mintmark_quality=parse_mintmark_quality(assets[MINTMARK_BYTES_NAME]),
        skin_store_prices=parse_skin_store_pool(assets[SKIN_STORE_POOL_BYTES_NAME]),
        skin_shop_prices=parse_skin_shop(assets[SKIN_SHOP_BYTES_NAME]),
        skin_item_tips=parse_items_tip(assets[ITEMS_TIP_BYTES_NAME]),
        soulmark_icons=parse_effect_icons(assets[EFFECT_ICON_BYTES_NAME]),
        autocard_season_effects=parse_autocard_season_effects(
            assets[AUTOCARD_SEASON_EFFECT_BYTES_NAME]
        ),
    )


def _load_item_exchange_prices() -> list[ItemExchangePrice]:
    try:
        currency_names = _parse_unity_item_names(
            _download_bytes(UNITY_ITEM_CATALOG_URL)
        )
    except (
        HTTPError,
        URLError,
        TimeoutError,
        OSError,
        UnicodeDecodeError,
        json.JSONDecodeError,
    ) as error:
        logger.warning("Official Unity item names skipped: %s", _short_error(error))
        currency_names = {}

    sources = (
        (
            BATTLEPASS_SHOP_SOURCE_NAME,
            BATTLEPASS_SHOP_URL,
            partial(
                parse_commodity_shop,
                source_key=BATTLEPASS_SHOP_SOURCE_KEY,
                source_name=BATTLEPASS_SHOP_SOURCE_NAME,
            ),
        ),
        (
            ACTIVITY_SHOP_SOURCE_NAME,
            ACTIVITY_SHOP_URL,
            partial(
                parse_commodity_shop,
                source_key=ACTIVITY_SHOP_SOURCE_KEY,
                source_name=ACTIVITY_SHOP_SOURCE_NAME,
            ),
        ),
        (
            SPECIAL_SKILL_SHOP_SOURCE_NAME,
            SPECIAL_SKILL_SHOP_URL,
            partial(
                parse_special_skill_shop,
                source_key=SPECIAL_SKILL_SHOP_SOURCE_KEY,
                source_name=SPECIAL_SKILL_SHOP_SOURCE_NAME,
            ),
        ),
    )
    prices: list[ItemExchangePrice] = []
    for source_name, source_url, parser in sources:
        try:
            prices.extend(
                replace(
                    price,
                    currency_name=currency_names.get(price.currency_item_id, ""),
                )
                for price in parser(_download_bytes(source_url))
            )
        except (
            HTTPError,
            URLError,
            TimeoutError,
            OSError,
            UnicodeDecodeError,
            json.JSONDecodeError,
        ) as error:
            logger.warning(
                "Item exchange price source skipped (%s): %s",
                source_name,
                _short_error(error),
            )
    return prices


def _load_effect_descriptions() -> list[EffectDescription]:
    try:
        return parse_effect_descriptions(_download_bytes(EFFECT_DESCRIPTION_URL))
    except (
        HTTPError,
        URLError,
        TimeoutError,
        OSError,
        UnicodeDecodeError,
        json.JSONDecodeError,
    ) as error:
        logger.warning(
            "Effect description source skipped: %s",
            _short_error(error),
        )
        return []


def _load_special_effect_statuses() -> list[SpecialEffectStatus]:
    try:
        return parse_special_effect_statuses(
            _download_bytes(SPECIAL_EFFECT_STATUS_URL)
        )
    except (
        HTTPError,
        URLError,
        TimeoutError,
        OSError,
        UnicodeDecodeError,
        json.JSONDecodeError,
    ) as error:
        logger.warning(
            "Special effect status source skipped: %s",
            _short_error(error),
        )
        return []


def _load_autocard_json(filename: str) -> tuple[dict[str, object], str]:
    if AUTOCARD_JSON_DIR:
        path = Path(AUTOCARD_JSON_DIR) / filename
        if path.exists():
            return (
                json.loads(path.read_text(encoding="utf-8")),
                str(path),
            )

    base_url = AUTOCARD_JSON_BASE_URL.rstrip("/") + "/"
    url = urljoin(base_url, filename)
    return (
        json.loads(_download_bytes(url).decode("utf-8-sig")),
        url,
    )


def _item_int(item: dict[str, object], *names: str) -> int:
    for name in names:
        if name not in item:
            continue
        try:
            return int(item.get(name, 0) or 0)
        except (TypeError, ValueError):
            return 0
    return 0


def _item_text(item: dict[str, object], *names: str) -> str:
    for name in names:
        value = item.get(name)
        if value is not None:
            return str(value)
    return ""


def _parse_unity_item_names(data: bytes) -> dict[int, str]:
    """Read exchange-currency labels from the official Unity item catalog."""

    raw = json.loads(data.decode("utf-8-sig"))
    if not isinstance(raw, dict):
        raise ValueError("Unity item catalog root must be an object")
    items_root = raw.get("root")
    if not isinstance(items_root, dict):
        raise ValueError("Unity item catalog has no root object")
    rows = items_root.get("items")
    if not isinstance(rows, list):
        raise ValueError("Unity item catalog has no items list")

    item_names: dict[int, str] = {}
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        item_id = _item_int(row, "id")
        item_name = _item_text(row, "name").strip()
        if item_id <= 0 or not item_name:
            continue
        existing_name = item_names.setdefault(item_id, item_name)
        if existing_name != item_name:
            raise ValueError(
                f"Unity item catalog has conflicting name for item {item_id} "
                f"at index {index}"
            )
    return item_names


def _load_pet_partner_data() -> PetPartnerData:
    try:
        return parse_pet_partner_data(
            _download_bytes(PARTNER_CONTRACTS_URL),
            schema_version=PARTNER_CONTRACTS_SCHEMA_VERSION,
            group_type=PARTNER_CONTRACT_GROUP_TYPE,
            cost_item_id=CONTRACT_BADGE_ITEM_ID,
            cost_item_name=CONTRACT_BADGE_ITEM_NAME,
            descriptions_reversed=PARTNER_CONTRACTS_V1_DESCRIPTIONS_REVERSED,
        )
    except (
        HTTPError,
        URLError,
        TimeoutError,
        OSError,
        UnicodeDecodeError,
        json.JSONDecodeError,
        ValueError,
    ) as error:
        raise RuntimeError(
            "Unable to load official ConfigPackage partner contracts: "
            f"{_short_error(error)}"
        ) from error


def _dump_json(item: dict[str, object]) -> str:
    return json.dumps(item, ensure_ascii=False, separators=(",", ":"))


def _quick_check(path: Path) -> None:
    with sqlite3.connect(path) as conn:
        result = conn.execute("PRAGMA quick_check").fetchone()
    if not result or result[0] != "ok":
        raise sqlite3.DatabaseError(
            f"SQLite quick_check failed: {result}"
        )


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {
        str(row[1])
        for row in conn.execute(f'PRAGMA table_info("{table}")').fetchall()
    }


def _replace_autocard_role_table(
    conn: sqlite3.Connection,
    data: AutocardData,
    updated_at: float,
) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS autocard_element_type (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL
        )
        """
    )
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {AUTOCARD_ROLE_TABLE} (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            description TEXT NOT NULL,
            health INTEGER NOT NULL,
            skill_desc TEXT NOT NULL,
            is_passive_skill BOOLEAN NOT NULL,
            skill_cost INTEGER,
            skill_game_limit INTEGER,
            skill_round_limit INTEGER,
            element_type_id INTEGER NOT NULL,
            FOREIGN KEY (element_type_id) REFERENCES autocard_element_type(id)
        )
        """
    )
    columns = _table_columns(conn, AUTOCARD_ROLE_TABLE)
    official_columns = {
        "id",
        "name",
        "description",
        "health",
        "skill_desc",
        "is_passive_skill",
        "skill_cost",
        "skill_game_limit",
        "skill_round_limit",
        "element_type_id",
    }
    if columns != official_columns:
        raise RuntimeError(
            "Unsupported autocard_role schema; expected official columns, got: "
            + ", ".join(sorted(columns))
        )

    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {AUTOCARD_ROLE_RAW_TABLE} (
            role_id INTEGER PRIMARY KEY,
            pic_id INTEGER NOT NULL,
            skill_id INTEGER NOT NULL,
            skill_name TEXT NOT NULL,
            skill_upgrade TEXT NOT NULL,
            raw_json TEXT NOT NULL,
            source TEXT NOT NULL,
            updated_at REAL NOT NULL,
            FOREIGN KEY (role_id) REFERENCES {AUTOCARD_ROLE_TABLE}(id)
        )
        """
    )
    raw_columns = _table_columns(conn, AUTOCARD_ROLE_RAW_TABLE)
    expected_raw_columns = {
        "role_id",
        "pic_id",
        "skill_id",
        "skill_name",
        "skill_upgrade",
        "raw_json",
        "source",
        "updated_at",
    }
    if raw_columns != expected_raw_columns:
        raise RuntimeError(
            "Unsupported autocard_role_raw schema; expected sidecar columns, got: "
            + ", ".join(sorted(raw_columns))
        )

    element_type_rows = [
        (_item_int(item, "id"), _item_text(item, "name"))
        for item in data.natures
        if _item_int(item, "id") > 0
    ]
    role_items = [
        item
        for item in data.roles
        if 0 < _item_int(item, "id") < 10000
    ]
    official_role_rows: list[tuple[object, ...]] = []
    raw_role_rows: list[tuple[object, ...]] = []
    for item in role_items:
        id_ = _item_int(item, "id")
        nature = _item_int(item, "nature")
        element_type_id = nature or 999
        is_passive_skill = not bool(
            _item_int(item, "skillType", "skill_type")
        )
        skill_cost = None
        skill_game_limit = None
        skill_round_limit = None
        if not is_passive_skill:
            skill_cost = _item_int(item, "skillCostNum", "skill_cost_num")
            skill_game_limit = _item_int(
                item, "skillGameLimit", "skill_game_limit"
            )
            skill_round_limit = _item_int(
                item, "skillRoundLimit", "skill_round_limit"
            )
        official_role_rows.append(
            (
                id_,
                _item_text(item, "name"),
                _item_text(item, "desc"),
                _item_int(item, "health"),
                _item_text(item, "skillTxt", "skill_txt"),
                int(is_passive_skill),
                skill_cost,
                skill_game_limit,
                skill_round_limit,
                element_type_id,
            )
        )
        raw_role_rows.append(
            (
                id_,
                _item_int(item, "picID", "pic_id"),
                _item_int(item, "skillID", "skill_id"),
                _item_text(item, "skillName", "skill_name"),
                _item_text(item, "skillUpgrade", "skill_upgrade"),
                _dump_json(item),
                data.source,
                updated_at,
            )
        )

    conn.execute(f"DELETE FROM {AUTOCARD_ROLE_RAW_TABLE}")
    conn.execute(f"DELETE FROM {AUTOCARD_ROLE_TABLE}")
    if element_type_rows:
        placeholders = ", ".join("?" for _ in element_type_rows)
        conn.execute(
            f"DELETE FROM autocard_element_type WHERE id NOT IN ({placeholders})",
            tuple(id_ for id_, _ in element_type_rows),
        )
    conn.executemany(
        """
        INSERT INTO autocard_element_type (id, name)
        VALUES (?, ?)
        ON CONFLICT(id) DO UPDATE SET name = excluded.name
        """,
        element_type_rows,
    )
    conn.executemany(
        f"""
        INSERT INTO {AUTOCARD_ROLE_TABLE} (
            id,
            name,
            description,
            health,
            skill_desc,
            is_passive_skill,
            skill_cost,
            skill_game_limit,
            skill_round_limit,
            element_type_id
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        official_role_rows,
    )
    conn.executemany(
        f"""
        INSERT INTO {AUTOCARD_ROLE_RAW_TABLE} (
            role_id,
            pic_id,
            skill_id,
            skill_name,
            skill_upgrade,
            raw_json,
            source,
            updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        raw_role_rows,
    )

    conn.execute(
        f"""
        CREATE INDEX IF NOT EXISTS idx_{AUTOCARD_ROLE_TABLE}_name
        ON {AUTOCARD_ROLE_TABLE} (name)
        """
    )


def _replace_autocard_tables(
    conn: sqlite3.Connection,
    data: AutocardData,
    updated_at: float,
) -> None:
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {AUTOCARD_CARD_TABLE} (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            type INTEGER NOT NULL,
            nature INTEGER NOT NULL,
            attack INTEGER NOT NULL,
            health INTEGER NOT NULL,
            level INTEGER NOT NULL,
            cost INTEGER NOT NULL,
            compose INTEGER NOT NULL,
            card_text TEXT NOT NULL,
            description TEXT NOT NULL,
            raw_json TEXT NOT NULL,
            source TEXT NOT NULL,
            updated_at REAL NOT NULL
        )
        """
    )
    conn.execute(f"DELETE FROM {AUTOCARD_CARD_TABLE}")
    conn.executemany(
        f"""
        INSERT INTO {AUTOCARD_CARD_TABLE}
            (
                id,
                name,
                type,
                nature,
                attack,
                health,
                level,
                cost,
                compose,
                card_text,
                description,
                raw_json,
                source,
                updated_at
            )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                _item_int(item, "id"),
                _item_text(item, "name"),
                _item_int(item, "type"),
                _item_int(item, "nature"),
                _item_int(item, "attack"),
                _item_int(item, "health"),
                _item_int(item, "level"),
                _item_int(item, "cost"),
                _item_int(item, "compose"),
                _item_text(item, "cardTxt", "card_txt"),
                _item_text(item, "des"),
                _dump_json(item),
                data.source,
                updated_at,
            )
            for item in data.cards
            if _item_int(item, "id") > 0
        ],
    )
    conn.execute(
        f"""
        CREATE INDEX IF NOT EXISTS idx_{AUTOCARD_CARD_TABLE}_name
        ON {AUTOCARD_CARD_TABLE} (name)
        """
    )

    _replace_autocard_role_table(conn, data, updated_at)

    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {AUTOCARD_NATURE_TABLE} (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            raw_json TEXT NOT NULL,
            source TEXT NOT NULL,
            updated_at REAL NOT NULL
        )
        """
    )
    conn.execute(f"DELETE FROM {AUTOCARD_NATURE_TABLE}")
    conn.executemany(
        f"""
        INSERT INTO {AUTOCARD_NATURE_TABLE}
            (id, name, raw_json, source, updated_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        [
            (
                _item_int(item, "id"),
                _item_text(item, "name"),
                _dump_json(item),
                data.source,
                updated_at,
            )
            for item in data.natures
            if _item_int(item, "id") > 0
        ],
    )

    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {AUTOCARD_BUFF_TABLE} (
            id INTEGER PRIMARY KEY,
            object TEXT NOT NULL,
            param TEXT NOT NULL,
            param_description TEXT NOT NULL,
            is_death_effect INTEGER NOT NULL,
            is_place_effect INTEGER NOT NULL,
            effect_icon TEXT NOT NULL,
            raw_json TEXT NOT NULL,
            source TEXT NOT NULL,
            updated_at REAL NOT NULL
        )
        """
    )
    conn.execute(f"DELETE FROM {AUTOCARD_BUFF_TABLE}")
    conn.executemany(
        f"""
        INSERT INTO {AUTOCARD_BUFF_TABLE}
            (
                id,
                object,
                param,
                param_description,
                is_death_effect,
                is_place_effect,
                effect_icon,
                raw_json,
                source,
                updated_at
            )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                _item_int(item, "id"),
                _item_text(item, "object"),
                _item_text(item, "param"),
                _item_text(item, "paramDes", "param_des"),
                _item_int(item, "IsDeathEffect", "is_death_effect"),
                _item_int(item, "IsPlaceEffect", "is_place_effect"),
                _item_text(item, "effectIcon", "effect_icon"),
                _dump_json(item),
                data.source,
                updated_at,
            )
            for item in data.buffs
            if _item_int(item, "id") > 0
        ],
    )


def _replace_autocard_season_effect_table(
    conn: sqlite3.Connection,
    effects: list[AutocardSeasonEffect],
    updated_at: float,
) -> None:
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {AUTOCARD_SEASON_EFFECT_TABLE} (
            id INTEGER PRIMARY KEY,
            sanctuary_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            description TEXT NOT NULL,
            buff_id TEXT NOT NULL,
            buff_param TEXT NOT NULL,
            count_buff_id TEXT NOT NULL,
            count_type INTEGER NOT NULL,
            count_num INTEGER NOT NULL,
            unlock_round INTEGER NOT NULL,
            pic_id INTEGER NOT NULL,
            season_id INTEGER NOT NULL,
            stage INTEGER NOT NULL,
            raw_json TEXT NOT NULL,
            source TEXT NOT NULL,
            updated_at REAL NOT NULL
        )
        """
    )
    conn.execute(f"DELETE FROM {AUTOCARD_SEASON_EFFECT_TABLE}")
    conn.executemany(
        f"""
        INSERT INTO {AUTOCARD_SEASON_EFFECT_TABLE}
            (
                id,
                sanctuary_id,
                name,
                description,
                buff_id,
                buff_param,
                count_buff_id,
                count_type,
                count_num,
                unlock_round,
                pic_id,
                season_id,
                stage,
                raw_json,
                source,
                updated_at
            )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                item.effect_id,
                item.sanctuary_id,
                item.name,
                item.description,
                item.buff_id,
                item.buff_param,
                item.count_buff_id,
                item.count_type,
                item.count_num,
                item.unlock_round,
                item.pic_id,
                item.season_id,
                item.stage,
                _dump_json(
                    {
                        "id": item.effect_id,
                        "sanctuary_id": item.sanctuary_id,
                        "name": item.name,
                        "description": item.description,
                        "buff_id": item.buff_id,
                        "buff_param": item.buff_param,
                        "count_buff_id": item.count_buff_id,
                        "count_type": item.count_type,
                        "count_num": item.count_num,
                        "unlock_round": item.unlock_round,
                        "pic_id": item.pic_id,
                        "season_id": item.season_id,
                        "stage": item.stage,
                    }
                ),
                "ConfigPackage/autocardSeasonEffect.bytes",
                updated_at,
            )
            for item in effects
        ],
    )
    conn.execute(
        f"""
        CREATE INDEX IF NOT EXISTS
            idx_{AUTOCARD_SEASON_EFFECT_TABLE}_sanctuary
        ON {AUTOCARD_SEASON_EFFECT_TABLE}
            (sanctuary_id, unlock_round, id)
        """
    )


def _replace_pet_partner_tables(
    conn: sqlite3.Connection,
    data: PetPartnerData,
    updated_at: float,
) -> None:
    """Replace contract-partner tables derived from official game config."""

    conn.execute(f"DROP TABLE IF EXISTS {PET_PARTNER_UPGRADE_TABLE}")
    conn.execute(f"DROP TABLE IF EXISTS {PET_PARTNER_MEMBER_TABLE}")
    conn.execute(f"DROP TABLE IF EXISTS {PET_PARTNER_GROUP_TABLE}")
    conn.execute(
        f"""
        CREATE TABLE {PET_PARTNER_GROUP_TABLE} (
            group_id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            cost_item_id INTEGER NOT NULL,
            cost_item_name TEXT NOT NULL,
            cost_item_quantity INTEGER NOT NULL,
            required_pet_count INTEGER NOT NULL,
            source TEXT NOT NULL,
            updated_at REAL NOT NULL
        )
        """
    )
    conn.execute(
        f"""
        CREATE TABLE {PET_PARTNER_MEMBER_TABLE} (
            group_id INTEGER NOT NULL,
            pet_id INTEGER NOT NULL,
            display_order INTEGER NOT NULL,
            PRIMARY KEY (group_id, pet_id)
        )
        """
    )
    conn.execute(
        f"""
        CREATE TABLE {PET_PARTNER_UPGRADE_TABLE} (
            pet_id INTEGER PRIMARY KEY,
            group_id INTEGER NOT NULL,
            before_description TEXT NOT NULL,
            after_description TEXT NOT NULL,
            skill_id INTEGER,
            source TEXT NOT NULL,
            updated_at REAL NOT NULL
        )
        """
    )
    conn.executemany(
        f"""
        INSERT INTO {PET_PARTNER_GROUP_TABLE}
            (
                group_id,
                name,
                cost_item_id,
                cost_item_name,
                cost_item_quantity,
                required_pet_count,
                source,
                updated_at
            )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                group.group_id,
                group.name,
                group.cost_item_id,
                group.cost_item_name,
                group.cost_item_quantity,
                len(group.member_pet_ids),
                "ConfigPackage/partner.bytes",
                updated_at,
            )
            for group in data.groups
        ],
    )
    conn.executemany(
        f"""
        INSERT INTO {PET_PARTNER_MEMBER_TABLE}
            (group_id, pet_id, display_order)
        VALUES (?, ?, ?)
        """,
        [
            (group.group_id, pet_id, display_order)
            for group in data.groups
            for display_order, pet_id in enumerate(group.member_pet_ids, start=1)
        ],
    )
    group_id_by_pet = {
        pet_id: group.group_id
        for group in data.groups
        for pet_id in group.member_pet_ids
    }
    conn.executemany(
        f"""
        INSERT INTO {PET_PARTNER_UPGRADE_TABLE}
            (
                pet_id,
                group_id,
                before_description,
                after_description,
                skill_id,
                source,
                updated_at
            )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                upgrade.pet_id,
                group_id_by_pet[upgrade.pet_id],
                upgrade.before_description,
                upgrade.after_description,
                upgrade.skill_id,
                PET_PARTNER_UPGRADE_NORMALIZED_SOURCE,
                updated_at,
            )
            for upgrade in data.upgrades
            if upgrade.pet_id in group_id_by_pet
        ],
    )
    conn.execute(
        f"""
        CREATE INDEX idx_{PET_PARTNER_MEMBER_TABLE}_pet_id
        ON {PET_PARTNER_MEMBER_TABLE} (pet_id)
        """
    )
    conn.execute(
        f"""
        CREATE INDEX idx_{PET_PARTNER_UPGRADE_TABLE}_group_id
        ON {PET_PARTNER_UPGRADE_TABLE} (group_id)
        """
    )


def _merge_ironsbot_tables(
    db_path: Path,
    *,
    config_data: ConfigPackageData,
    autocard_data: AutocardData,
    item_exchange_prices: list[ItemExchangePrice],
    effect_descriptions: list[EffectDescription],
    special_effect_statuses: list[SpecialEffectStatus],
    pet_partner_data: PetPartnerData,
    weekly_preview_probe: dict[str, str],
    skin_image_resolutions: list[SkinImageResolution] | None = None,
) -> None:
    now = time.time()
    skin_image_resolutions = skin_image_resolutions or []
    asset_repository_snapshot = load_asset_repository_snapshot(
        RENDER_ASSET_REPOSITORY_CONFIG,
        _download_bytes,
        logger=logger,
    )
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {MINTMARK_QUALITY_TABLE} (
                mintmark_id INTEGER PRIMARY KEY,
                quality INTEGER NOT NULL,
                source TEXT NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )
        conn.execute(f"DELETE FROM {MINTMARK_QUALITY_TABLE}")
        conn.executemany(
            f"""
            INSERT INTO {MINTMARK_QUALITY_TABLE}
                (mintmark_id, quality, source, updated_at)
            VALUES (?, ?, ?, ?)
            """,
            [
                (mintmark_id, quality, "ConfigPackage/mintmark.bytes", now)
                for mintmark_id, quality in sorted(
                    config_data.mintmark_quality.items()
                )
            ],
        )
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {SKIN_STORE_PRICE_TABLE} (
                row_index INTEGER PRIMARY KEY,
                skin_id INTEGER NOT NULL,
                pool_id INTEGER NOT NULL,
                price INTEGER NOT NULL,
                original_price INTEGER NOT NULL,
                discount_rate INTEGER NOT NULL,
                selected_price INTEGER NOT NULL,
                ticket_id INTEGER NOT NULL,
                ticket_num INTEGER NOT NULL,
                start_time INTEGER NOT NULL,
                end_time INTEGER NOT NULL,
                source TEXT NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )
        conn.execute(f"DELETE FROM {SKIN_STORE_PRICE_TABLE}")
        conn.executemany(
            f"""
            INSERT INTO {SKIN_STORE_PRICE_TABLE}
                (
                    row_index,
                    skin_id,
                    pool_id,
                    price,
                    original_price,
                    discount_rate,
                    selected_price,
                    ticket_id,
                    ticket_num,
                    start_time,
                    end_time,
                    source,
                    updated_at
                )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    index,
                    item.skin_id,
                    item.pool_id,
                    item.price,
                    item.original_price,
                    item.discount_rate,
                    item.selected_price,
                    item.ticket_id,
                    item.ticket_num,
                    item.start_time,
                    item.end_time,
                    "ConfigPackage/skinStorePool.bytes",
                    now,
                )
                for index, item in enumerate(config_data.skin_store_prices, start=1)
            ],
        )
        conn.execute(
            f"""
            CREATE INDEX IF NOT EXISTS idx_{SKIN_STORE_PRICE_TABLE}_skin_id
            ON {SKIN_STORE_PRICE_TABLE} (skin_id)
            """
        )
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {SKIN_SHOP_PRICE_TABLE} (
                skin_id INTEGER PRIMARY KEY,
                resource_id INTEGER NOT NULL,
                card_price INTEGER NOT NULL,
                diamond_price INTEGER NOT NULL,
                original_price INTEGER NOT NULL,
                source TEXT NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )
        conn.execute(f"DELETE FROM {SKIN_SHOP_PRICE_TABLE}")
        conn.executemany(
            f"""
            INSERT INTO {SKIN_SHOP_PRICE_TABLE}
                (
                    skin_id,
                    resource_id,
                    card_price,
                    diamond_price,
                    original_price,
                    source,
                    updated_at
                )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    item.skin_id,
                    item.resource_id,
                    item.card_price,
                    item.diamond_price,
                    item.original_price,
                    "ConfigPackage/skin_shop.bytes",
                    now,
                )
                for item in config_data.skin_shop_prices
            ],
        )
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {SKIN_ITEM_TIP_TABLE} (
                item_id INTEGER PRIMARY KEY,
                description TEXT NOT NULL,
                source TEXT NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )
        conn.execute(f"DELETE FROM {SKIN_ITEM_TIP_TABLE}")
        conn.executemany(
            f"""
            INSERT INTO {SKIN_ITEM_TIP_TABLE}
                (item_id, description, source, updated_at)
            VALUES (?, ?, ?, ?)
            """,
            [
                (item_id, description, "ConfigPackage/itemsTip.bytes", now)
                for item_id, description in sorted(
                    config_data.skin_item_tips.items()
                )
            ],
        )
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {SKIN_IMAGE_RESOLUTION_TABLE} (
                skin_id INTEGER PRIMARY KEY,
                head_resource_id INTEGER NOT NULL,
                body_resource_id INTEGER NOT NULL,
                head_resolution TEXT NOT NULL,
                body_resolution TEXT NOT NULL,
                source_pet_id INTEGER,
                source TEXT NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )
        conn.execute(f"DELETE FROM {SKIN_IMAGE_RESOLUTION_TABLE}")
        conn.executemany(
            f"""
            INSERT INTO {SKIN_IMAGE_RESOLUTION_TABLE}
                (
                    skin_id,
                    head_resource_id,
                    body_resource_id,
                    head_resolution,
                    body_resolution,
                    source_pet_id,
                    source,
                    updated_at
                )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    resolution.skin_id,
                    resolution.head_resource_id,
                    resolution.body_resource_id,
                    resolution.head_resolution,
                    resolution.body_resolution,
                    resolution.source_pet_id,
                    "official pet image assets",
                    now,
                )
                for resolution in skin_image_resolutions
            ],
        )
        conn.execute(
            f"""
            CREATE INDEX IF NOT EXISTS idx_{SKIN_IMAGE_RESOLUTION_TABLE}_source_pet_id
            ON {SKIN_IMAGE_RESOLUTION_TABLE} (source_pet_id)
            """
        )
        conn.execute(f"DROP TABLE IF EXISTS {ITEM_EXCHANGE_PRICE_TABLE}")
        conn.execute(
            f"""
            CREATE TABLE {ITEM_EXCHANGE_PRICE_TABLE} (
                source_key TEXT NOT NULL,
                source_name TEXT NOT NULL,
                source_entry_id INTEGER NOT NULL,
                item_id INTEGER NOT NULL,
                item_name TEXT NOT NULL,
                item_quantity INTEGER NOT NULL,
                currency_item_id INTEGER NOT NULL,
                currency_name TEXT NOT NULL,
                amount INTEGER NOT NULL,
                purchase_limit INTEGER,
                start_time INTEGER NOT NULL,
                end_time INTEGER NOT NULL,
                updated_at REAL NOT NULL,
                PRIMARY KEY (source_key, source_entry_id)
            )
            """
        )
        conn.executemany(
            f"""
            INSERT INTO {ITEM_EXCHANGE_PRICE_TABLE}
                (
                    source_key,
                    source_name,
                    source_entry_id,
                    item_id,
                    item_name,
                    item_quantity,
                    currency_item_id,
                    currency_name,
                    amount,
                    purchase_limit,
                    start_time,
                    end_time,
                    updated_at
                )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    item.source_key,
                    item.source_name,
                    item.source_entry_id,
                    item.item_id,
                    item.item_name,
                    item.item_quantity,
                    item.currency_item_id,
                    item.currency_name,
                    item.amount,
                    item.purchase_limit,
                    item.start_time,
                    item.end_time,
                    now,
                )
                for item in item_exchange_prices
            ],
        )
        conn.execute(
            f"""
            CREATE INDEX IF NOT EXISTS idx_{ITEM_EXCHANGE_PRICE_TABLE}_item_id
            ON {ITEM_EXCHANGE_PRICE_TABLE} (item_id)
            """
        )
        conn.execute(f"DROP TABLE IF EXISTS {EFFECT_DESCRIPTION_TABLE}")
        conn.execute(
            f"""
            CREATE TABLE {EFFECT_DESCRIPTION_TABLE} (
                effect_id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                description TEXT NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )
        conn.executemany(
            f"""
            INSERT INTO {EFFECT_DESCRIPTION_TABLE}
                (effect_id, name, description, updated_at)
            VALUES (?, ?, ?, ?)
            """,
            [
                (
                    effect.effect_id,
                    effect.name,
                    effect.description,
                    now,
                )
                for effect in effect_descriptions
            ],
        )
        conn.execute(
            f"""
            CREATE INDEX IF NOT EXISTS idx_{EFFECT_DESCRIPTION_TABLE}_name
            ON {EFFECT_DESCRIPTION_TABLE} (name)
            """
        )
        conn.execute(f"DROP TABLE IF EXISTS {SPECIAL_EFFECT_STATUS_TABLE}")
        conn.execute(
            f"""
            CREATE TABLE {SPECIAL_EFFECT_STATUS_TABLE} (
                status_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                description TEXT NOT NULL,
                show_monster_id INTEGER NOT NULL,
                updated_at REAL NOT NULL,
                PRIMARY KEY (status_id, name)
            )
            """
        )
        conn.executemany(
            f"""
            INSERT INTO {SPECIAL_EFFECT_STATUS_TABLE}
                (status_id, name, description, show_monster_id, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            [
                (
                    status.status_id,
                    status.name,
                    status.description,
                    status.show_monster_id,
                    now,
                )
                for status in special_effect_statuses
            ],
        )
        conn.execute(
            f"""
            CREATE INDEX idx_{SPECIAL_EFFECT_STATUS_TABLE}_name
            ON {SPECIAL_EFFECT_STATUS_TABLE} (name)
            """
        )
        remote_asset_manifest = collect_remote_asset_manifest(
            conn,
            asset_repository_snapshot,
            release_revision=config_data.version,
            config=RENDER_ASSET_MANIFEST_CONFIG,
        )
        deduplicated_soulmark_icons = sorted(
            {
                (
                    item.soulmark_id,
                    item.pet_id,
                    item.effect_id,
                    item.icon_id,
                )
                for item in config_data.soulmark_icons
            }
        )
        effect_icon_resolution = resolve_effect_icon_png_assets(
            {icon_id for _, _, _, icon_id in deduplicated_soulmark_icons},
            config=_effect_icon_source_config(),
            fetch_package_manifest=_fetch_package_manifest,
            download_bytes=_download_bytes,
            request=_request,
            open_url=urlopen,
            logger=logger,
        )
        effect_icon_asset_checks = effect_icon_resolution.asset_checks
        effect_icon_png_renders = effect_icon_resolution.png_renders
        render_asset_manifest_build = build_render_asset_manifest(
            remote_asset_manifest,
            {
                icon_id: (
                    render.data if render.available and render.data is not None else None
                )
                for icon_id, render in effect_icon_png_renders.items()
                if icon_id in effect_icon_asset_checks
            },
            asset_repository_snapshot,
            release_revision=config_data.version,
            effect_icon_source_version=EFFECT_ICON_PNG_CACHE_VERSION,
            config=RENDER_ASSET_MANIFEST_CONFIG,
        )
        render_asset_manifest = render_asset_manifest_build.entries
        issue_pet_ids = sorted(
            {
                pet_id
                for _, pet_id, _, icon_id in deduplicated_soulmark_icons
                if not effect_icon_png_renders[icon_id].available
            }
        )
        pet_names: dict[int, str] = {}
        if issue_pet_ids:
            placeholders = ", ".join("?" for _ in issue_pet_ids)
            pet_names = {
                int(pet_id): str(name)
                for pet_id, name in conn.execute(
                    f"SELECT id, name FROM pet WHERE id IN ({placeholders})",
                    issue_pet_ids,
                )
            }
        soulmark_icon_render_issues = _collect_soulmark_icon_render_issues(
            deduplicated_soulmark_icons,
            effect_icon_asset_checks,
            effect_icon_png_renders,
            pet_names,
        )
        soulmark_icon_rows = []
        for soulmark_id, pet_id, effect_id, icon_id in deduplicated_soulmark_icons:
            asset_check = effect_icon_asset_checks[icon_id]
            png_render = effect_icon_png_renders[icon_id]
            soulmark_icon_rows.append(
                (
                    soulmark_id,
                    pet_id,
                    effect_id,
                    icon_id,
                    _effect_icon_runtime_asset_url(asset_check),
                    int(asset_check.available),
                    asset_check.status,
                    asset_check.content_type,
                    asset_check.content_length,
                    asset_check.error,
                    png_render.data,
                    int(png_render.available),
                    png_render.content_type,
                    png_render.content_length,
                    png_render.error,
                    "ConfigPackage/effectIcon.bytes",
                    now,
                )
            )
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
                PRIMARY KEY (soulmark_id, pet_id, effect_id, icon_id)
            )
            """
        )
        conn.executemany(
            f"""
            INSERT INTO {SOULMARK_ICON_TABLE}
                (
                    soulmark_id,
                    pet_id,
                    effect_id,
                    icon_id,
                    icon_asset_url,
                    icon_asset_available,
                    icon_asset_status,
                    icon_asset_content_type,
                    icon_asset_content_length,
                    icon_asset_error,
                    icon_png,
                    icon_png_available,
                    icon_png_content_type,
                    icon_png_content_length,
                    icon_png_error,
                    source,
                    updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            soulmark_icon_rows,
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
                    icon_id,
                    soulmark_id,
                    pet_id,
                    pet_name,
                    effect_id,
                    icon_asset_status,
                    icon_asset_error,
                    icon_png_error,
                    updated_at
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
                for issue in soulmark_icon_render_issues
            ],
        )
        conn.execute(
            f"""
            CREATE INDEX idx_{SOULMARK_ICON_RENDER_ISSUE_TABLE}_pet_id
            ON {SOULMARK_ICON_RENDER_ISSUE_TABLE} (pet_id)
            """
        )
        _replace_render_asset_manifest(
            conn,
            render_asset_manifest,
            now=now,
        )
        _replace_autocard_tables(conn, autocard_data, now)
        _replace_autocard_season_effect_table(
            conn,
            config_data.autocard_season_effects,
            now,
        )
        _replace_pet_partner_tables(conn, pet_partner_data, now)
        soulmark_display = replace_pet_soulmark_display_facts(conn, now=now)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ironsbot_metadata (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )
        metadata = {
            "built_at": str(int(now)),
            "upstream_seerapi_url": UPSTREAM_SEERAPI_URL,
            "config_package_base_url": CONFIG_PACKAGE_BASE_URL,
            "config_package_version": config_data.version,
            "config_bundle_url": config_data.bundle_url,
            "effect_icon_asset_base_url": EFFECT_ICON_ASSET_BASE_URL,
            "effect_icon_asset_suffix": EFFECT_ICON_ASSET_SUFFIX,
            "effect_icon_prefer_flash": str(int(EFFECT_ICON_PREFER_FLASH)),
            "effect_icon_primary_source": effect_icon_resolution.preferred_source,
            "effect_icon_unity_png_enabled": str(int(UNITY_EFFECT_ICON_PNG_ENABLED)),
            "effect_icon_unity_package_base_url": DEFAULT_PACKAGE_BASE_URL,
            "effect_icon_unity_package_version": (
                effect_icon_resolution.unity_package_version
            ),
            "effect_icon_unity_manifest_icon_count": str(
                effect_icon_resolution.unity_manifest_icon_count
            ),
            "effect_icon_unity_png_available_count": str(
                effect_icon_resolution.unity_png_available_count
            ),
            "effect_icon_unity_png_missing_count": str(
                len(effect_icon_resolution.unity_missing_icon_ids)
            ),
            "effect_icon_unity_png_missing_ids": ",".join(
                str(icon_id) for icon_id in effect_icon_resolution.unity_missing_icon_ids
            ),
            "effect_icon_flash_png_available_count": str(
                effect_icon_resolution.flash_png_available_count
            ),
            "effect_icon_flash_png_missing_count": str(
                len(effect_icon_resolution.flash_missing_icon_ids)
            ),
            "effect_icon_flash_png_missing_ids": ",".join(
                str(icon_id) for icon_id in effect_icon_resolution.flash_missing_icon_ids
            ),
            "effect_icon_unity_fallback_icon_count": str(
                effect_icon_resolution.unity_fallback_icon_count
            ),
            "effect_icon_swf_fallback_icon_count": str(
                effect_icon_resolution.swf_fallback_icon_count
            ),
            "effect_icon_swf_fallback_icon_ids": ",".join(
                str(icon_id) for icon_id in effect_icon_resolution.unity_missing_icon_ids
            ),
            "effect_icon_asset_checked_count": str(len(effect_icon_asset_checks)),
            "effect_icon_asset_available_count": str(
                sum(1 for check in effect_icon_asset_checks.values() if check.available)
            ),
            "effect_icon_asset_missing_count": str(
                sum(
                    1
                    for check in effect_icon_asset_checks.values()
                    if not check.available
                )
            ),
            "effect_icon_png_render_enabled": str(
                int(EFFECT_ICON_PNG_RENDER_ENABLED)
            ),
            "effect_icon_png_renderer": "ffdec-swf+unity-defaultpackage-png",
            "effect_icon_png_resolution_order": (
                "ffdec-swf,unity-defaultpackage-png"
                if EFFECT_ICON_PREFER_FLASH
                else "unity-defaultpackage-png,ffdec-swf"
            ),
            "effect_icon_png_render_java_command": (
                EFFECT_ICON_PNG_RENDER_JAVA_COMMAND
            ),
            "effect_icon_png_render_ffdec_jar": str(
                EFFECT_ICON_PNG_RENDER_FFDEC_JAR
            ),
            "effect_icon_png_cache_version": EFFECT_ICON_PNG_CACHE_VERSION,
            "effect_icon_png_render_zoom": str(EFFECT_ICON_PNG_RENDER_ZOOM),
            "effect_icon_png_render_checked_count": str(
                len(effect_icon_png_renders)
            ),
            "effect_icon_png_render_available_count": str(
                sum(
                    1
                    for render in effect_icon_png_renders.values()
                    if render.available
                )
            ),
            "effect_icon_png_render_missing_count": str(
                sum(
                    1
                    for render in effect_icon_png_renders.values()
                    if not render.available
                )
            ),
            "effect_icon_png_render_issue_row_count": str(
                len(soulmark_icon_render_issues)
            ),
            **render_asset_manifest_build.metadata,
            "mintmark_quality_count": str(len(config_data.mintmark_quality)),
            "skin_store_price_count": str(len(config_data.skin_store_prices)),
            "skin_shop_price_count": str(len(config_data.skin_shop_prices)),
            "skin_item_tip_count": str(len(config_data.skin_item_tips)),
            "skin_image_resolution_count": str(len(skin_image_resolutions)),
            "skin_image_resolution_fallback_count": str(
                sum(
                    1
                    for resolution in skin_image_resolutions
                    if resolution.head_resolution != "direct_skin"
                    or resolution.body_resolution != "direct_skin"
                )
            ),
            "skin_image_resolution_unresolved_count": str(
                sum(
                    1
                    for resolution in skin_image_resolutions
                    if resolution.head_resolution in {"unresolved", "unverified"}
                    or resolution.body_resolution in {"unresolved", "unverified"}
                )
            ),
            "item_exchange_price_count": str(len(item_exchange_prices)),
            "item_exchange_price_source_urls": "\n".join(
                (
                    BATTLEPASS_SHOP_URL,
                    ACTIVITY_SHOP_URL,
                    SPECIAL_SKILL_SHOP_URL,
                    UNITY_ITEM_CATALOG_URL,
                )
            ),
            "effect_description_count": str(len(effect_descriptions)),
            "effect_description_source_url": EFFECT_DESCRIPTION_URL,
            "special_effect_status_count": str(len(special_effect_statuses)),
            "special_effect_status_source_url": SPECIAL_EFFECT_STATUS_URL,
            "pet_soulmark_display_count": str(soulmark_display.display_rows),
            "pet_soulmark_display_addition_count": str(soulmark_display.addition_rows),
            "pet_partner_group_count": str(len(pet_partner_data.groups)),
            "pet_partner_upgrade_count": str(len(pet_partner_data.upgrades)),
            "pet_partner_source_url": PARTNER_CONTRACTS_URL,
            "soulmark_icon_count": str(len(soulmark_icon_rows)),
            "autocard_card_count": str(len(autocard_data.cards)),
            "autocard_role_count": str(len(autocard_data.roles)),
            "autocard_nature_count": str(len(autocard_data.natures)),
            "autocard_buff_count": str(len(autocard_data.buffs)),
            "autocard_season_effect_count": str(
                len(config_data.autocard_season_effects)
            ),
            "autocard_source": autocard_data.source,
            "weekly_preview_image_url": WEEKLY_PREVIEW_IMAGE_URL,
            "weekly_preview_source_url": WEEKLY_PREVIEW_SOURCE_URL,
            **weekly_preview_probe,
        }
        conn.executemany(
            """
            INSERT INTO ironsbot_metadata (key, value)
            VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            sorted(metadata.items()),
        )
        conn.commit()


def _parse_cli_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--seed-effect-icon-cache",
        type=Path,
        metavar="DATABASE",
        help="restore matching effect icon PNGs from a previous IronsBot SQLite database",
    )
    parser.add_argument(
        "--render-effect-icon-shard",
        type=int,
        metavar="INDEX",
        help="render one zero-based effect icon cache shard instead of building SQLite",
    )
    parser.add_argument(
        "--effect-icon-shard-count",
        type=int,
        default=1,
        metavar="COUNT",
        help="total shard count used with --render-effect-icon-shard",
    )
    parser.add_argument(
        "--export-effect-icon-cache-shard",
        type=Path,
        metavar="DIRECTORY",
        help="output directory for the rendered shard cache",
    )
    arguments = parser.parse_args()
    if arguments.render_effect_icon_shard is None:
        if (
            arguments.effect_icon_shard_count != 1
            or arguments.export_effect_icon_cache_shard is not None
        ):
            parser.error(
                "--effect-icon-shard-count and --export-effect-icon-cache-shard "
                "require --render-effect-icon-shard"
            )
    elif arguments.export_effect_icon_cache_shard is None:
        parser.error(
            "--render-effect-icon-shard requires --export-effect-icon-cache-shard"
        )
    return arguments


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    arguments = _parse_cli_args()
    if arguments.seed_effect_icon_cache is not None:
        _seed_effect_icon_png_cache_from_database(arguments.seed_effect_icon_cache)
        return
    if arguments.render_effect_icon_shard is not None:
        icon_count, available_count = _render_effect_icon_png_cache_shard(
            shard_index=arguments.render_effect_icon_shard,
            shard_count=arguments.effect_icon_shard_count,
            output_dir=arguments.export_effect_icon_cache_shard,
        )
        logger.info(
            "Rendered effect icon cache shard: %s icons, %s available",
            icon_count,
            available_count,
        )
        return
    OUTPUT_DB.parent.mkdir(parents=True, exist_ok=True)
    if UPSTREAM_SEERAPI_PATH:
        logger.info(
            "Using verified upstream SeerAPI database: %s",
            UPSTREAM_SEERAPI_PATH,
        )
    else:
        logger.info("Downloading upstream SeerAPI database: %s", UPSTREAM_SEERAPI_URL)
    _copy_or_download_upstream_database(OUTPUT_DB)
    _quick_check(OUTPUT_DB)

    logger.info("Loading official ConfigPackage: %s", CONFIG_PACKAGE_BASE_URL)
    config_data = _fetch_config_package_data()
    if not config_data.mintmark_quality:
        raise ValueError("mintmark Quality map is empty")
    logger.info(
        "Loading autocard JSON data: %s",
        AUTOCARD_JSON_DIR or AUTOCARD_JSON_BASE_URL,
    )
    autocard_data = load_autocard_data(
        _load_autocard_json,
        content_file=AUTOCARD_CONTENT_FILE,
        nature_file=AUTOCARD_NATURE_FILE,
        role_file=AUTOCARD_ROLE_FILE,
        buff_file=AUTOCARD_BUFF_FILE,
    )
    logger.info("Loading official item exchange prices")
    item_exchange_prices = _load_item_exchange_prices()
    logger.info("Loading official named effect descriptions")
    effect_descriptions = _load_effect_descriptions()
    logger.info("Loading official special effect statuses")
    special_effect_statuses = _load_special_effect_statuses()
    logger.info("Loading official contract-partner data")
    pet_partner_data = _load_pet_partner_data()
    logger.info("Resolving classic skin image resources")
    skin_image_resolutions = _build_classic_skin_image_resolutions(OUTPUT_DB)
    logger.info("Probing weekly preview image: %s", WEEKLY_PREVIEW_IMAGE_URL)
    weekly_preview_probe = _probe_weekly_preview_image()

    _merge_ironsbot_tables(
        OUTPUT_DB,
        config_data=config_data,
        autocard_data=autocard_data,
        item_exchange_prices=item_exchange_prices,
        effect_descriptions=effect_descriptions,
        special_effect_statuses=special_effect_statuses,
        pet_partner_data=pet_partner_data,
        weekly_preview_probe=weekly_preview_probe,
        skin_image_resolutions=skin_image_resolutions,
    )
    _quick_check(OUTPUT_DB)
    size_mb = OUTPUT_DB.stat().st_size / 1024 / 1024
    logger.info(
        (
            "Built %s (%.2f MB), mintmark_quality rows: %s, "
            "skin shop rows: %s, exchange price rows: %s, effect descriptions: %s, "
            "special effect statuses: %s, "
            "soulmark icons: %s, classic skin image rows: %s, "
            "contract partners: %s, autocard cards: %s"
        ),
        OUTPUT_DB,
        size_mb,
        len(config_data.mintmark_quality),
        len(config_data.skin_shop_prices),
        len(item_exchange_prices),
        len(effect_descriptions),
        len(special_effect_statuses),
        len(config_data.soulmark_icons),
        len(skin_image_resolutions),
        len(pet_partner_data.groups),
        len(autocard_data.cards),
    )


if __name__ == "__main__":
    main()
