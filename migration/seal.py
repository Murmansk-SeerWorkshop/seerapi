"""Generate the week index from two source builds and seal the real v2 schema."""

import sys, subprocess, json, sqlite3, hashlib, time
from pathlib import Path
from engine.render_asset_repository import AssetRepositorySnapshot
from engine.render_asset_manifest_build import (
    collect_remote_asset_manifest,
    build_render_asset_manifest,
)
from engine.release_render_manifest_tables import replace_render_asset_manifest_table
from engine.build_seerapi_data_db import RENDER_ASSET_MANIFEST_CONFIG

out, prior = [Path(x).resolve() for x in sys.argv[1:]]
root = Path(__file__).parent
current = out / 'v2/enhanced.sqlite'
baseline = prior / 'v2/enhanced.sqlite'
cycle = out / 'raw/cycle.json'
if not cycle.exists():
    subprocess.run(
        [
            sys.executable,
            root / 'engine/maintenance_cycle.py',
            '--state',
            out / 'raw/no-state.json',
            '--output',
            cycle,
        ],
        check=True,
    )
state = json.loads(cycle.read_bytes())
notice = state['current']
if not notice or state['status'] != 'confirmed':
    raise ValueError('maintenance not confirmed')
if not baseline.is_file() or not current.is_file() or prior == out:
    raise ValueError('expected separate source builds')
if (prior / 'source/unity/.version').read_text().strip() >= (
    out / 'source/unity/.version'
).read_text().strip():
    raise ValueError('invalid baseline order')
rev = subprocess.check_output(
    ['git', '-C', root, 'rev-parse', 'HEAD'], text=True
).strip()
subprocess.run(
    [
        sys.executable,
        root / 'engine/build_new_content_index.py',
        '--current',
        current,
        '--previous',
        baseline,
        '--baseline',
        baseline,
        '--current-git-sha',
        rev,
        '--maintenance-mode',
        '--maintenance-state',
        cycle,
        '--maintenance-start',
        notice['start'],
        '--maintenance-source',
        notice['source'],
        '--maintenance-notice-id',
        str(notice['notice_id']),
        '--maintenance-status',
        state['status'],
        '--maintenance-cycle-id',
        state['update_cycle_id'],
    ],
    check=True,
)
with sqlite3.connect(current) as c:
    meta = dict(c.execute('select key,value from seerapi_metadata'))
    if meta['update_cycle_status'] != 'ready':
        raise ValueError('cycle not ready')
    trees = {
        'default': AssetRepositorySnapshot(
            **json.loads((out / 'raw/tree.json').read_bytes())
        )
    }
    config = RENDER_ASSET_MANIFEST_CONFIG
    version = meta['config_package_version']
    from portraits import resolve
    from engine.render_asset_manifest_build import render_asset_manifest_revision

    trees['default'], extra, portrait_meta = resolve(
        out / 'raw', c, trees['default'], version
    )
    remote = collect_remote_asset_manifest(
        c, trees, release_revision=version, config=config
    )
    icons = dict(
        c.execute(
            'select distinct icon_id, icon_png from soulmark_icon where icon_png_available=1'
        )
    )
    manifest = build_render_asset_manifest(
        remote,
        icons,
        trees,
        release_revision=version,
        effect_icon_source_version=meta['effect_icon_png_cache_version'],
        config=config,
    )
    by_key = {(r.asset_kind, r.asset_key): r for r in (*manifest.entries, *extra)}
    entries = tuple(by_key.values())
    replace_render_asset_manifest_table(c, entries, updated_at=time.time())
    from engine.official_art import build_art
    from art_refs import references

    manifest.metadata['official_art_v1'] = build_art(
        entries,
        meta['effect_icon_unity_package_version'],
        out / 'raw/DefaultPackage',
        verified_pixels=references(entries, out / 'raw'),
    )
    manifest.metadata.update(portrait_meta)
    manifest.metadata.update(json.loads((out / 'raw/timing.json').read_bytes()))
    manifest.metadata.update(
        {
            'render_asset_manifest_count': str(len(entries)),
            'render_asset_manifest_available_count': str(
                sum(r.available for r in entries)
            ),
            config.manifest_revision_key: render_asset_manifest_revision(entries),
            'new_content_cycle_status': meta['update_cycle_status'],
        }
    )
    tables = [
        r[0]
        for r in c.execute(
            "select name from sqlite_master where type='table' and name not like 'sqlite_%' order by name"
        )
    ]
    inventory = json.loads((root / 'tables.json').read_text())
    if missing := set(inventory) - set(tables):
        raise ValueError(missing)
    for t in inventory:
        if (
            t
            not in {
                'unresolved_pet_reference',
                'soulmark_icon_render_issue',
                'pet_special_effect_issue',
                'new_content_item',
            }
            and not c.execute(f'select 1 from "{t}" limit 1').fetchone()
        ):
            raise ValueError(t)
    if (
        c.execute(
            'select count(*) from new_content_category_state where comparison_ready=1'
        ).fetchone()[0]
        != 15
    ):
        raise ValueError('incomplete categories')
    ddl = c.execute(
        "select type,name,tbl_name,coalesce(sql,'') from sqlite_master where name not like 'sqlite_%' and type in ('table','index','trigger') order by type,name"
    ).fetchall()
    fingerprint = hashlib.sha256(
        json.dumps(ddl, separators=(',', ':'), ensure_ascii=False).encode()
    ).hexdigest()
    metadata = {
        **manifest.metadata,
        'upstream_seerapi_url': 'git+https://github.com/Murmansk-SeerWorkshop/config-sources@'
        + json.loads((out / 'inputs.json').read_bytes())['refs']['config-sources'],
        'seerapi_schema_fingerprint': fingerprint,
        'seerapi_schema_tables': json.dumps(tables, separators=(',', ':')),
    }
    c.executemany(
        'insert or replace into seerapi_metadata(key,value) values(?,?)',
        metadata.items(),
    )
    if (
        c.execute('pragma integrity_check').fetchall() != [('ok',)]
        or c.execute('pragma foreign_key_check').fetchone()
    ):
        raise ValueError('SQLite integrity failure')
c.close()
