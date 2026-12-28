"""Offline acceptance report. Enhanced release is a fixture, never a publication."""

import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile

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


one, two = [out / v / 'base.sqlite' for v in ('v1', 'v2')]
if (out / 'v2/combined.sqlite').exists():
    two = out / 'v2/combined.sqlite'
a, b, f = map(read, [one, two, fixture])
for c in (a, b, f):
    check(c)
if not version(a) or not version(a) == version(b) == version(f):
    raise ValueError('mixed versions')
if set(tables) - names(f):
    raise ValueError('missing fixture tables')
target = out / 'v2-replay.sqlite'
if target.exists():
    raise FileExistsError(target)
with tempfile.NamedTemporaryFile(dir=out, delete=False) as handle:
    tmp = Path(handle.name)
shutil.copyfile(two, tmp)
db = sqlite3.connect(tmp.as_uri(), uri=True)
db.execute('pragma foreign_keys=on')
db.execute('attach database ? as fixture', (fixture.as_uri() + '?mode=ro',))
db.execute('attach database ? as generated', (one.as_uri() + '?mode=ro',))
results = {}
with db:
    db.execute('begin')
    db.execute('pragma defer_foreign_keys=on')
    from partner_contract_sources import parse_pet_partner_data
    from release_partner_tables import replace_pet_partner_tables

    partners = parse_pet_partner_data(
        (out / 'source/unity/partner_contracts.json').read_bytes(),
        schema_version=1,
        group_type='2',
        cost_item_id=1722827,
        cost_item_name='契约徽章',
        descriptions_reversed=True,
    )
    # Reuse only the build timestamp for deterministic comparison.
    replace_pet_partner_tables(
        db,
        partners,
        updated_at=f.execute(
            'select max(updated_at) from pet_partner_group'
        ).fetchone()[0],
    )
    if db.execute(
        'select m.pet_id from main.pet_partner_member m left join main.pet p on p.id=m.pet_id where p.id is null'
    ).fetchone():
        raise ValueError('dangling partner')
    for t, stage in tables.items():
        generated = stage == 'base' and rows(a, t) > 0
        src = 'generated' if generated else 'fixture'
        if t.startswith('pet_partner_'):
            src = 'partner_config'
        elif t not in names(b):
            ddl = db.execute(
                f"select sql from {src}.sqlite_master where type='table' and name=?",
                (t,),
            ).fetchone()[0]
            db.execute(ddl)
            db.execute(f'insert into main."{t}" select * from {src}."{t}"')
            for (sql,) in db.execute(
                f"select sql from {src}.sqlite_master where type='index' and tbl_name=? and sql is not null",
                (t,),
            ).fetchall():
                db.execute(sql)
        else:
            src = 'native'
        diff = []
        for left, right in [('main', 'fixture'), ('fixture', 'main')]:
            diff.append(
                db.execute(
                    f'select count(*) from (select * from {left}."{t}" except select * from {right}."{t}")'
                ).fetchone()[0]
            )
        info = list(db.execute(f'pragma main.table_info("{t}")'))
        keys = [r[1] for r in info if r[5]]

        def values(schema):
            idx = [i for i, r in enumerate(info) if r[2].upper() == 'JSON']
            for row in db.execute(f'select * from {schema}."{t}" order by id'):
                fields = list(row)
                for i in idx:
                    if fields[i] is not None:
                        fields[i] = json.loads(fields[i])
                yield fields

        equal = not any(diff) and rows(f, t) == rows(db, t)
        if not equal and t in ('dango_action', 'dango_level'):
            equal = list(values('main')) == list(values('fixture'))
        results[t] = {
            'source': src,
            'expected': rows(f, t),
            'actual': rows(db, t),
            'delta': diff,
            'keys': keys,
            'semantic_equal': equal,
        }
db.close()
with read(tmp) as d:
    check(d)
d.close()
tmp.rename(target)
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
    'fixture': sha(fixture),
    'v1': sha(one),
    'v2': sha(two),
    'core': core,
    'tables': results,
    'production_ready': False,
}


def save(name, lines):
    (out / (name + '.md')).write_text('\n'.join(lines) + '\n', encoding='utf8')


lines = [
    '# 同源构建与扩展回放',
    '',
    f'配置 {version(a)[0]}，补丁 {version(a)[1]}。基础库及回放库完整性、外键检查通过。',
    '',
    'generated 为同源 v1 生成器输出；fixture 为经校验的同版本发布库回放，不能证明 v2 独立再生成或功能通过。不得发布回放库。',
    '',
    '|基础表|v1|v2|丢失 ID|新增 ID|',
    '|---|---:|---:|---:|---:|',
]
for t, r in core.items():
    if r.get('missing'):
        lines.append(f'|{t}|存在|缺表|—|—|')
    elif r['v1'] != r['v2'] or r.get('lost') or r.get('new'):
        lines.append(
            f'|{t}|{r["v1"]}|{r["v2"]}|{len(r["lost"]) if "lost" in r else "—"}|{len(r["new"]) if "new" in r else "—"}|'
        )
lines += [
    '',
    'native 为 v2 分析器直接生成。多出与缺失按原始整行比较；Dango 的 JSON 数组按值复核，JSON null 与 SQL NULL 在业务比较中均按空值处理，存储差异仍列出。',
    '',
    '|扩展表|来源|基准|回放|多出行|缺失行|业务值相同|',
    '|---|---|---:|---:|---:|---:|---|',
]
for t, r in results.items():
    lines.append(
        f'|{t}|{r["source"]}|{r["expected"]}|{r["actual"]}|{r["delta"][0]}|{r["delta"][1]}|{r["semantic_equal"]}|'
    )
lines.insert(
    4,
    'partner_config 为官方伙伴配置重新生成（仅复用构建时间）。所有 fixture 行仅为快照回放。',
)
save('diff', lines)
(out / 'diff.json').write_text(
    json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8'
)
