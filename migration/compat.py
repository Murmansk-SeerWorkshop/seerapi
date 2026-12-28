"""Exercise IronsBot's real release validator and SQL without starting the bot."""

from pathlib import Path
import runpy
import sqlite3
import sys

from sqlalchemy import create_engine

out, fixture, bot = [Path(p).resolve() for p in sys.argv[1:]]
folder = bot / 'ironsbot/integrations/seer_data'
validate = runpy.run_path(str(folder / 'release_contract.py'))[
    'validate_published_seerapi_release'
]
sql = (
    (folder / 'pet_info_repository.py')
    .read_text(encoding='utf8')
    .split('def _load_partner(', 1)[1]
    .split('"""')[1]
)


def read(p):
    return sqlite3.connect(p.as_uri() + '?mode=ro', uri=True)


pid = read(fixture).execute('select min(pet_id) from pet_partner_member').fetchone()[0]


def test(p):
    engine = create_engine('sqlite://', creator=lambda: read(p))
    result = {}
    try:
        validate(engine)
        result['发布库加载'] = '通过'
    except Exception as e:
        result['发布库加载'] = str(e)
    finally:
        engine.dispose()
    with read(p) as c:
        for key, query in {
            f'伙伴查询 {pid}': sql,
            '13311 旧技能关联': 'select skill_id from skillinpetorm where pet_id=13311',
            '异常状态旧表': 'select id from battle_effect',
            '属性克制旧表': 'select * from elementtyperelationorm',
            '新增内容': 'select * from new_content_item',
            '九青 4543': 'select name from pet where id=4543',
        }.items():
            try:
                result[key] = (
                    str(len(c.execute(query, {'pet_id': pid}).fetchall())) + ' 行'
                )
            except sqlite3.Error as e:
                result[key] = str(e)
        link = (
            'skill_in_pet'
            if c.execute('select api_version from api_metadata').fetchone()[0] == 'v2'
            else 'skillinpetorm'
        )
        result['13311 按版本查询技能'] = (
            str(
                len(
                    c.execute(
                        f'select distinct skill_id from {link} where pet_id=13311'
                    ).fetchall()
                )
            )
            + ' 个'
        )
    return result


paths = {
    '组织发布库': fixture,
    'v2 基础库': out / 'v2/base.sqlite',
    'v2 回放库': out / 'v2-replay.sqlite',
}
if (out / 'v2/combined.sqlite').exists():
    paths['v2 基础库'] = out / 'v2/combined.sqlite'
data = {n: test(p) for n, p in paths.items() if p.exists()}
lines = [
    '# IronsBot 兼容性报告',
    '',
    '**禁止直接切换生产库。** 离线运行发布校验函数和伙伴查询原始 SQL；其他行为表级探针，不等同于机器人命令端到端测试。',
    '',
    '|检查|' + '|'.join(data) + '|',
    '|---|' + '---|' * len(data),
]
for k in data['组织发布库']:
    lines.append(
        '|' + k + '|' + '|'.join(r[k].replace('\n', ' ') for r in data.values()) + '|'
    )
lines += [
    '',
    '## 影响与修复建议',
    '',
    '- P0：database.py:395 调用 release_contract.py:161。缺少真实表、元数据或指纹不一致会拒绝加载。迁移后按实际结构重新生成发布清单，不能复制旧指纹或跳过校验。',
    '- P1：pet_info_repository.py:342 的伙伴查询直接连接 skillinpetorm。按版本改用 skill_in_pet，逐个比对伙伴升级技能及激活道具。',
    '- P1：异常状态与属性克制旧表分别迁至 abnormal_effect 和 element_type_relation。需结合机器人 ORM 验证字段和关联，表名差异本身不能证明全部命令失败。',
    '- P1：保留 4543 的历史补充数据，避免 15xxx 战斗实体误入新增列表。回放的新增数量不能证明周内追加或周五换周正确。',
    '- 未验证：运行中机器人热替换及失败回退、消息渲染、完整查询链。未连接生产环境，未修改 IronsBot。',
]
(out / 'IronsBot.md').write_text('\n'.join(lines) + '\n', encoding='utf8')
