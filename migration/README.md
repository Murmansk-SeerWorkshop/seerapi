# v2 独立构建与只读验收

仅在 v2 隔离工作目录运行，不发布、不部署、不启动机器人。构建不读取旧 SQLite、旧索引或旧图标缓存。

## 构建（Windows，Python 3.12）

同级需要 config-sources、patch-sources、api-data Git 仓库。后两者取本地 origin/main，使用可信的补丁和 scripts/patch_unity_only_skills.py。先确认引用版本。需要联网访问官方包、公告、资源仓库与图片服务。

```powershell
uv sync --frozen --package seerapi-solaris --python 3.12
uv pip install -r migration/requirements.txt
.venv/Scripts/python migration/build.py ../new-run 9f90d45 8847a36
```

参数依次为不存在的输出目录、目标配置提交、官方本轮维护前的最后一版配置提交。示例对应 2026-12-25 周期，后续须更换两个版本，不支持用当前公告回算任意历史周。两版都从源码生成，baseline 仅构建周更新所需数据。配置包跟随 unity/.version；DefaultPackage、官方公告和资源使用在线版本。立绘校验要求 portrait-corrected 与资源树和目标配置一致。保留原始规则及经审核的 4543 补充配置。

检查 inputs.json、baseline/inputs.json、v2/build.log、raw/。只有退出码为 0 才可使用 v2/enhanced.sqlite。封存时检查 73 表清单、15 个可比分类、外键和完整性。默认用 Unity 主图，缺图时检查 Flash；如需双份图，在构建前设置 SEERAPI_DATA_EFFECT_ICON_PNG_RENDER_FFDEC_JAR 指向可信 FFDec 并安装 Java。备用图数量必须另验。

## 可选对照（不属于生成步骤）

准备同配置、同补丁的组织发布库和同路径追加 .sha256 的校验文件。

```powershell
.venv/Scripts/python migration/report.py ../new-run D:/reference/seerapi-data.sqlite ../IronsBot
.venv/Scripts/python migration/compat.py ../new-run D:/reference/seerapi-data.sqlite ../IronsBot
```

diff.md、diff.json 对比扩展数据和核心表，IronsBot.md 离线运行发布校验及 SQL 探针。报告不能证明线上兼容，禁止直接替换生产库。

## Flash 完整构建和字段验收

同级需准备 seer-unity-assets.git 裸仓库供 Git 对象只读查询。安装 Java 21，解压 FFDec 26.2.1（ZIP SHA256 0333b56998a55bd83f4e0deb678a811fcdc45607582b4f5dd438309c8c3ad5ce），将 SEERAPI_DATA_EFFECT_ICON_PNG_RENDER_FFDEC_JAR 指向 ffdec.jar 后运行上述 build.py。使用新目录隔离 SWF 和渲染产物；批量进程异常时可在同一目录重试 render_flash.py。仅使用官方 SWF，旧库不参与渲染。

已完成 Unity 构建时可单独运行：
```powershell
.venv/Scripts/python migration/fetch_flash.py ../new-run
.venv/Scripts/python migration/render_flash.py ../new-run
.venv/Scripts/python migration/report.py ../new-run D:/reference/seerapi-data.sqlite ../IronsBot
.venv/Scripts/python migration/fields.py ../new-run D:/reference/seerapi-data.sqlite
```

fields.md 和差异图仅用于验收。立绘证明绑定 v2 校验代码和当前资源，不复用 v1 缓存键。
