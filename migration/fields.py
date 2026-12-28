"""Read-only field audit on complete primary keys."""

import sys, sqlite3, hashlib, io, json
from pathlib import Path
from PIL import Image
from collections import Counter

out, ref = map(lambda p: Path(p).resolve(), sys.argv[1:])
report = json.loads((out / 'diff.json').read_bytes())


def read(path, version):
    with path.open('rb') as f:
        if hashlib.file_digest(f, 'sha256').hexdigest() != report[version]:
            raise ValueError('rerun report.py')
    return sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)


a, b = read(ref, 'v1'), read(out / 'v2/enhanced.sqlite', 'v2')
lines = [
    '# 六表逐字段核对',
    '',
    '按完整主键对齐。字段差异仅统计共有键；单侧记录单列。PNG 比较尺寸及解码后 RGBA。',
]


def pixels(data):
    with Image.open(io.BytesIO(data)) as im:
        return im.size, im.convert('RGBA').tobytes()


for t in [
    'soulmark_icon',
    'new_content_item',
    'new_content_source_snapshot',
    'render_asset_manifest',
    'new_content_release',
    'seerapi_metadata',
]:

    def load(c):
        cols = list(c.execute(f'pragma table_info({t})'))
        primary = [r[1] for r in sorted(cols, key=lambda r: r[5]) if r[5]]
        names = [r[1] for r in cols]
        return primary, {
            tuple(row[names.index(k)] for k in primary): dict(zip(names, row))
            for row in c.execute(f'select * from {t}')
        }

    key, x = load(a)
    assert key
    other, y = load(b)
    assert key == other
    both = x.keys() & y.keys()
    lines += [
        '',
        f'## {t}',
        '',
        f'主键：{", ".join(key)}。共有 {len(both)}，仅 v1 {len(x) - len(both)}，仅 v2 {len(y) - len(both)}。',
        '',
        '|字段|值不同|其中像素不同|',
        '|---|---:|---:|',
    ]
    for field in next(iter(x.values())):
        changes = [k for k in both if x[k][field] != y[k][field]]
        pix = '—'
        if field.endswith('_png'):
            pix = sum(
                pixels(x[k][field]) != pixels(y[k][field])
                for k in changes
                if x[k][field] and y[k][field]
            )
            lines.append(
                f'|{field} 空值变化|{sum((x[k][field] is None) != (y[k][field] is None) for k in changes)}|—|'
            )
        lines.append(f'|{field}|{len(changes)}|{pix}|')
        if (
            changes
            and field not in key
            and t
            in (
                'new_content_source_snapshot',
                'render_asset_manifest',
                'seerapi_metadata',
            )
        ):
            lines.append(
                f'|↳ {field} 分组：'
                + ', '.join(
                    f'{k}: {v}'
                    for k, v in sorted(Counter(k[0] for k in changes).items())
                )
                + '| | |'
            )
    if x.keys() != y.keys():
        for label, d in [
            ('仅 v1', x.keys() - y.keys()),
            ('仅 v2', y.keys() - x.keys()),
        ]:
            if d:
                lines += [
                    '',
                    label
                    + '：'
                    + ', '.join(
                        f'{k}: {v}' for k, v in sorted(Counter(k[0] for k in d).items())
                    ),
                ]
lines += ['', '## Flash 像素差异（左 v1，右 v2）', '']
for i, p in a.execute(
    'select distinct icon_id,flash_icon_png from soulmark_icon where flash_icon_png is not null'
):
    row = b.execute(
        'select flash_icon_png from soulmark_icon where icon_id=?', (i,)
    ).fetchone()
    if not row or not row[0]:
        raise ValueError(f'missing Flash {i}')
    q = row[0]
    if p != q and pixels(p) != pixels(q):
        lines.append(f'### {i}')
        for name, data in [('v1', p), ('v2', q)]:
            path = out / f'{i}-{name}.png'
            path.write_bytes(data)
            lines.append(f'![{name}]({path.name})')


def art(c):
    return json.loads(
        c.execute(
            "select value from seerapi_metadata where key='official_art_v1'"
        ).fetchone()[0]
    )


left, right = art(a), art(b)
lines += ['', '## 官方资源校验', '']
for field in ['references', 'locations']:
    v, w = left[field], right[field]
    lines.append(
        f'- {field}: {len(v)} → {len(w)}，旧键缺失或值变化 {sum(w.get(k) != val for k, val in v.items())}'
    )
(out / 'fields.md').write_text('\n'.join(lines) + '\n', encoding='utf8')
