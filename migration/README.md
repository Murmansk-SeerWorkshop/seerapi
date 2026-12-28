# v2 离线迁移验收

仅在隔离工作目录内运行。没有发布、部署或机器人写入步骤。当前是迁移实验，**不要把回放库上传到 Release**。

## Windows / Python 3.12

在 v2 仓库根目录使用 `uv sync --frozen --package seerapi-solaris --python 3.12`。同级目录应有组织 v1 工作目录 `seerapi`（已安装对应版本的 .venv/Scripts/solaris.exe），以及本地 config-sources、patch-sources、api-data 仓库。先确认三个仓库 origin/main 和两个 Solaris 环境都对应目标版本。只使用可信的代码和组织发布库，SQLite 旁需有同名追加 .sha256 的校验文件。

```powershell
.venv/Scripts/python migration/build.py ../new-run D:/snapshot/seerapi-data.sqlite ../IronsBot
```

输出目录必须不存在。导出固定提交、准备公共补丁、并行运行两版生成器，再自动执行 report.py 和 compat.py。每次使用独立的数据库副本。失败时看 v1/build.log 和 v2/build.log。

- inputs.json：源提交和输入文件摘要。两版读取同一份经技能补丁处理的快照，v2 增加文件别名。
- diff.md、diff.json：核心表结构、数量、ID 差异和扩展表双向行差异。自增 ID 漂移不等于实体丢失。业务比较对两张 Dango 表区分原始 JSON 与规范化后结果。
- IronsBot.md：只读运行真实发布校验、伙伴 SQL 和表级探针。不会启动机器人。
- v2-replay.sqlite：只用于研究。native 和 partner_config 来自配置；fixture 由同版本已校验发布库导入，含原有资源清单、历史和指纹，不代表 v2 可以独立更新这些表。

成功退出只表示完成比较且扩展行值对齐。核心差异、快照依赖、加载失败及未测试行为仍阻止生产切换。不要跳过机器人表清单或指纹检查。
