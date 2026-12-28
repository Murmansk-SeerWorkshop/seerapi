"""Batch render already fetched SWFs with the pinned renderer."""

import subprocess, sys, shutil, tempfile, sqlite3
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from engine.build_seerapi_data_db import EFFECT_ICON_BUILD_CONFIG as config
from engine.effect_icon_png_renderer import _select_visible_png

out = Path(sys.argv[1]).resolve()
raw = out / 'raw'
import os

jar = Path(
    os.environ.get(
        'SEERAPI_DATA_EFFECT_ICON_PNG_RENDER_FFDEC_JAR', out / 'ffdec/ffdec.jar'
    )
).resolve(strict=True)
sprites = raw / 'sprites'
sprites.mkdir(exist_ok=True)


def batch(files):
    if not files:
        return
    with tempfile.TemporaryDirectory() as folder:
        for f in files:
            shutil.copyfile(f, Path(folder) / f.name)
        subprocess.run(
            [
                'java',
                '-Xmx768m',
                '-jar',
                jar,
                '-zoom',
                '6',
                '-ignorebackground',
                '-format',
                'sprite:png',
                '-export',
                'sprite',
                sprites,
                folder,
            ],
            stdout=subprocess.DEVNULL,
            check=True,
        )


files = list((raw / 'swf').glob('*.swf'))
pending = (
    []
    if '--reviewed' in sys.argv
    else [f for f in files if not any((sprites / f.name).rglob('*.png'))]
)
with ThreadPoolExecutor(2) as pool:
    list(pool.map(batch, [pending[i : i + 40] for i in range(0, len(pending), 40)]))
if '--stage' in sys.argv:
    sys.exit(0)
from engine.effect_icon_png_renderer import (
    _render_shape_effect_icon_png as shape,
    _render_full_effect_icon_png as sprite,
)
from dataclasses import replace


# Reviewed exports: use a single-file pass for nested timelines.
def reviewed(i):
    with tempfile.TemporaryDirectory() as d:
        return (shape if i == 512 else sprite)(
            raw / 'swf' / f'{i}.swf', Path(d), config=replace(config, ffdec_jar=jar)
        )


if '--reviewed' in sys.argv:
    rows = [(reviewed(i), i) for i in (512, 1726)]
    with sqlite3.connect(
        (out / 'v2/enhanced.sqlite').as_uri() + '?mode=rw', uri=True
    ) as db:
        db.executemany(
            'update soulmark_icon set flash_icon_png=? where icon_id=?', rows
        )
    sys.exit()
images = {}
for f in files:
    try:
        png = _select_visible_png(
            sprites / f.name, config=config, prefer_item_sprite=True
        )
    except ValueError:
        from dataclasses import replace
        from engine.effect_icon_png_renderer import _render_shape_effect_icon_png

        with tempfile.TemporaryDirectory() as temp:
            png = _render_shape_effect_icon_png(
                f, Path(temp), config=replace(config, ffdec_jar=jar)
            )
    if int(f.stem) in (512, 1726):
        png = reviewed(int(f.stem))
    images[int(f.stem)] = (png, f.stat().st_size)
with sqlite3.connect((out / 'v2/enhanced.sqlite').as_uri() + '?mode=rw', uri=True) as c:
    ids = {r[0] for r in c.execute('select distinct icon_id from soulmark_icon')}
    missing = sorted(ids - images.keys())
    print(len(images), missing)
    if (
        set(missing)
        != {
            int(i)
            for i in c.execute(
                "select value from seerapi_metadata where key='effect_icon_flash_not_found_ids'"
            )
            .fetchone()[0]
            .split(',')
            if i
        }
        or images.keys() - ids
        or c.execute(
            'select count(*) from soulmark_icon where flash_icon_png is not null'
        ).fetchone()[0]
        > 0
    ):
        raise ValueError('expected fresh matching build')
    c.executemany(
        'update soulmark_icon set flash_icon_png=?, flash_asset_content_length=? where icon_id=?',
        [(png, size, i) for i, (png, size) in images.items()],
    )
    for k, v in {
        'flash_png_available_count': len(images),
        'flash_png_missing_count': len(missing),
        'flash_png_missing_ids': ','.join(map(str, missing)),
        'png_render_enabled': 1,
        'png_render_ffdec_jar': jar.name,
    }.items():
        c.execute(
            'update seerapi_metadata set value=? where key=?',
            (str(v), 'effect_icon_' + k),
        )
