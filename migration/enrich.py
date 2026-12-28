"""Enrich only a freshly generated v2 database from original game inputs."""

import sys, os, json, sqlite3, shutil, hashlib, logging
from pathlib import Path
from dataclasses import asdict, replace

out = Path(sys.argv[1]).resolve()
raw = out / 'raw'
os.environ.update(
    SEERAPI_DATA_OFFICIAL_PACKAGE_CACHE_DIR=str(raw),
    SEERAPI_DATA_EFFECT_ICON_PNG_CACHE_DIR=str(raw / 'icons'),
    SEERAPI_DATA_EFFECT_ICON_PNG_RENDER_ENABLED='1'
    if os.getenv('SEERAPI_DATA_EFFECT_ICON_PNG_RENDER_FFDEC_JAR')
    else '0',
)
from engine import build_seerapi_data_db as e
from engine.render_asset_repository import AssetRepositorySnapshot
from engine.skin_image_resolution import SkinImageResolution
from mapping_registry import load_output_hashes

logging.basicConfig(level=logging.INFO)
target = out / 'v2/enhanced.tmp'
base = out / 'v2/native.sqlite'
shutil.copyfile(base, target)
with sqlite3.connect(base) as c:
    version = c.execute('select data_version from api_metadata').fetchone()[0]
c.close()


class Inputs:
    def download_bytes(self, url):
        if '/unity/' in url and 'raw.githubusercontent.com' in url:
            return (out / 'source/unity' / url.split('/')[-1]).read_bytes()
        return e.BUILD_HTTP.download_bytes(url)

    fetch_package_manifest = e.BUILD_HTTP.fetch_package_manifest


loader = replace(e._release_source_loader()._config, autocard_json_dir='')
opts = {}
if '--baseline' not in sys.argv:
    sys.path.insert(0, str(Path(__file__).parent / 'engine'))
    from official_preview_cycle import fetch_official_preview_cycle

    preview = fetch_official_preview_cycle(e.BUILD_HTTP).outputs()
    (raw / 'timing.json').write_text(json.dumps(preview))
    opts = dict(
        verified_game_dll_hash=preview['preview_dll_sha256'],
        code_evidence=preview['status_predicates'],
    )
src = e.ReleaseSourceLoader(Inputs(), loader, logger=e.logger, **opts)
vote_file = out / 'source/unity/pvpCostMode_vote.json'
legacy = None
if '--baseline' in sys.argv and vote_file.exists():
    records = json.loads(vote_file.read_bytes())['item']
    if records and all('previousresultpet' in row for row in records):
        legacy = records
cfg = src.fetch_config_package_data(legacy_votes=legacy)
if cfg.version != version:
    raise ValueError('wrong package')
cards = e.load_autocard_data(
    src.load_autocard_json,
    content_file=e.AUTOCARD_CONTENT_FILE,
    nature_file=e.AUTOCARD_NATURE_FILE,
    role_file=e.AUTOCARD_ROLE_FILE,
    buff_file=e.AUTOCARD_BUFF_FILE,
)
if '--baseline' in sys.argv:
    from engine.release_autocard_tables import (
        replace_autocard_tables,
        replace_autocard_chip_table,
        replace_autocard_season_effect_table,
    )
    from engine.release_config_tables import replace_config_package_tables
    from engine.release_reference_tables import replace_reference_tables
    from engine.release_peak_sources import replace_official_peak

    with sqlite3.connect(target) as conn:
        replace_official_peak(
            conn, cfg.peak, source_version=version, source_url=cfg.bundle_url
        )
        replace_config_package_tables(conn, cfg, [], now=0)
        replace_reference_tables(
            conn,
            item_exchange_prices=[],
            effect_descriptions=src.load_effect_descriptions(),
            special_effect_statuses=src.load_special_effect_statuses(),
            now=0,
        )
        replace_autocard_tables(conn, cards, 0)
        replace_autocard_chip_table(conn, cfg.autocard_chips, 0)
        replace_autocard_season_effect_table(conn, cfg.autocard_season_effects, 0)
    conn.close()
    target.replace(out / 'v2/enhanced.sqlite')
    sys.exit(0)


def facts(name, func):
    path = raw / name
    if not path.exists():
        path.write_text(json.dumps(func()), encoding='utf8')
    return json.loads(path.read_text(encoding='utf8'))


ctx = e._release_publication_context()
tree = AssetRepositorySnapshot(
    **facts(
        'tree.json', lambda: asdict(ctx.load_asset_repository_snapshots()['default'])
    )
)
skins = [
    SkinImageResolution(**r)
    for r in facts(
        'skin-resolved.json',
        lambda: [
            asdict(row)
            for row in e.build_classic_skin_image_resolutions(
                base,
                classic_skin_category_id=0,
                asset_probe=e.SKIN_IMAGE_ASSET_PROBE,
                logger=e.logger,
            )
        ],
    )
]
release = e.ReleasePublicationInput(
    cfg,
    cards,
    src.load_item_exchange_prices(),
    src.load_effect_descriptions(),
    src.load_special_effect_statuses(),
    src.load_pet_partner_data(),
    facts('preview.json', lambda: e.BUILD_HTTP.probe_image(e.WEEKLY_PREVIEW_IMAGE_URL)),
    skins,
)
if not all(
    (
        release.item_exchange_prices,
        release.effect_descriptions,
        release.special_effect_statuses,
        release.pet_partner_data.groups,
        skins,
    )
):
    raise ValueError('incomplete config')
e.publish_release_tables(
    target,
    release=release,
    context=replace(ctx, load_asset_repository_snapshots=lambda: {'default': tree}),
)
rules = Path(__file__).with_name('portrait_rules.json').read_bytes()
digest = hashlib.sha256(rules).hexdigest()
load_output_hashes(rules, digest)
with sqlite3.connect(target) as c:
    c.execute(
        'create table pet_portrait_mapping(display_id integer primary key,rule_json text not null)'
    )
    c.executemany(
        'insert into pet_portrait_mapping values(?,?)',
        [
            (r['display_id'], json.dumps(r, sort_keys=True))
            for r in json.loads(rules)['rows']
        ],
    )
    c.execute(
        'insert into seerapi_metadata values(?,?)', ('portrait_mapping_sha256', digest)
    )
    if err := c.execute('pragma foreign_key_check').fetchone():
        raise ValueError(err)
c.close()
import gc

gc.collect()
target.replace(out / 'v2/enhanced.sqlite')
