"""Offline acceptance report. Enhanced release is a fixture, never a publication."""

import hashlib
import json
from pathlib import Path
from collections import Counter
import sqlite3
import subprocess
import sys


out, fixture, bot = [Path(p).resolve() for p in sys.argv[1:]]
repo = Path(__file__).resolve().parents[1]
refs = json.loads((out / 'inputs.json').read_text())['refs']
refs[repo.name] = subprocess.check_output(
    ['git', '-C', repo, 'rev-parse', 'HEAD'], text=True
).strip()
tables = json.loads(Path(__file__).with_name('tables.json').read_text())
if len(tables) != 73:
    raise ValueError('incomplete inventory')


def read(p):
    return sqlite3.connect(p.as_uri() + '?mode=ro', uri=True)


def sha(p):
    with p.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


if sha(fixture) != Path(str(fixture) + '.sha256').read_text().split()[0]:
    raise ValueError('fixture checksum')


def names(c):
    return {
        r[0] for r in c.execute("select name from sqlite_master where type='table'")
    }


def cols(c, t):
    return [r[1] for r in c.execute(f'pragma table_info("{t}")')]


def version(c):
    return c.execute('select data_version,patch_version from api_metadata').fetchone()


def check(c):
    if (
        c.execute('pragma integrity_check').fetchall() != [('ok',)]
        or c.execute('pragma foreign_key_check').fetchone()
    ):
        raise ValueError('integrity or FK failure')


def rows(c, t):
    return c.execute(f'select count(*) from "{t}"').fetchone()[0]


one = fixture
two = out / 'v2/enhanced.sqlite'
a, b = read(one), read(two)
for db in [a, b]:
    check(db)
if version(a) != version(b):
    raise ValueError('source mismatch')
results = {}
for t in tables:
    if t not in names(b):
        raise ValueError(t)

    def digest_rows(c):
        fields = [
            r
            for r in c.execute(f'pragma table_info("{t}")')
            if r[1] not in ('updated_at', 'generated_at')
        ]
        columns = ','.join('"' + r[1] + '"' for r in fields)
        for values in c.execute(f'select {columns} from "{t}"'):
            normalized = []
            for col, v in zip(fields, values):
                if isinstance(v, bytes):
                    v = {'bytes': hashlib.sha256(v).hexdigest()}
                elif (
                    col[2].upper() == 'JSON' or col[1] == 'raw_json'
                ) and v is not None:
                    v = json.loads(v)
                normalized.append(v)
            yield hashlib.sha256(
                json.dumps(normalized, sort_keys=True).encode()
            ).digest()

    left, right = Counter(digest_rows(a)), Counter(digest_rows(b))
    results[t] = {
        'v1': rows(a, t),
        'v2': rows(b, t),
        'removed': sum((left - right).values()),
        'added': sum((right - left).values()),
        'equal': left == right and cols(a, t) == cols(b, t),
    }
mapping = {
    'skillinpetorm': 'skill_in_pet',
    'elementtyperelationorm': 'element_type_relation',
    'battle_effect': 'abnormal_effect',
    'battle_effect_type': 'abnormal_effect_type',
    'battleeffectcategorylink': 'abnormaleffectcategorylink',
}
core = {}
for t in sorted(names(a) - tables.keys()):
    u = mapping.get(t, t)
    if u not in names(b):
        core[t] = {'missing': True}
        continue
    x, y = set(cols(a, t)), set(cols(b, u))
    rec = core[t] = {
        'target': u,
        'v1': rows(a, t),
        'v2': rows(b, u),
        'removed': sorted(x - y),
        'added': sorted(y - x),
    }
    if 'id' in x & y:

        def ids(c, n):
            return {r[0] for r in c.execute(f'select id from "{n}"')}

        old_ids, new_ids = ids(a, t), ids(b, u)
        rec.update(lost=sorted(old_ids - new_ids), new=sorted(new_ids - old_ids))
report = {
    'version': version(a),
    'inputs': refs,
    'v1': sha(one),
    'v2': sha(two),
    'core': core,
    'tables': results,
    'production_ready': False,
}


def save(name, lines):
    (out / (name + '.md')).write_text('\n'.join(lines) + '\n', encoding='utf8')


lines = [
    '# SeerAPI v2 独立生成差异报告',
    '',
    f'配置 {version(b)[0]}。73 张扩展表均从原始输入生成，发布库只读用于比较。完整性和外键检查均通过。',
    '',
    '按字段顺序比较，去除 updated_at / generated_at，JSON 类型按值比较，二进制按 SHA256 比较。减少和增加按整行计算，字段变化会同时计入两列。',
    '',
    '|表名|v1|v2|减少|增加|一致|',
    '|---|---:|---:|---:|---:|---|',
]
for t, r in results.items():
    lines.append(
        f'|{t}|{r["v1"]}|{r["v2"]}|{r["removed"]}|{r["added"]}|{"是" if r["equal"] else "否"}|'
    )
lines += ['', '## 核心表变动', '', '|v1 表|v2 表|v1 行|v2 行|', '|---|---|---:|---:|']
for t, r in core.items():
    if r.get('missing') or r['target'] != t or r['v1'] != r['v2']:
        lines.append(
            f'|{t}|{r.get("target", "已移除")}|{rows(a, t)}|{r.get("v2", "—")}|'
        )
lines += ['', '## 资源和周更新核对', '', '|指标|v1|v2|', '|---|---:|---:|']
for label, sql in [
    ('主图可用', 'select sum(icon_png_available) from soulmark_icon'),
    ('Flash 备用图', 'select count(flash_icon_png) from soulmark_icon'),
    ('Unity 图', 'select count(unity_icon_png) from soulmark_icon'),
    ('可用资源', 'select sum(available) from render_asset_manifest'),
    ('皮肤更新', 'select count(*) from new_content_item where category="pet_skin"'),
]:
    lines.append(
        f'|{label}|{a.execute(sql).fetchone()[0]}|{b.execute(sql).fetchone()[0]}|'
    )
lines += [
    '',
    '## 使用边界',
    '',
    '新增索引以同版本生成器重算两份源配置，不继承旧发布库本周累计的转换差异。资源及发布元数据按本次构建重建。未通过全部运行时验证前禁止替换生产库。',
]
save('diff', lines)
(out / 'diff.json').write_text(
    json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8'
)
