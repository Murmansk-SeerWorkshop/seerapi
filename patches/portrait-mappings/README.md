# 立绘校正规则与历史证据

此目录记录展示 ID、官方素材来源、证据和预期像素。`candidate.json` 与发布校验脚本提供旧客户端所用映射产物，也为现有规则提供可复核的来源。

当前构建流程由 `../portrait-corrections/materialize.py` 生成成品，正式数据发布附带 `portrait-assets.json`，并将成品路径、内容指纹和独立备源写入 SQLite 及清单。客户端按展示 ID 下载成品。参见[成品构建](../portrait-corrections/README.md)。

发布时，`candidate.json` 是待核验的规则全集，不是当期生效清单。给
`build_mapping_publication.py` 传入 `--snapshot-manifest` 和已应用该快照的 SQLite；
它只发布成品清单 `entries` 中的规则，允许零条。规则的 `expected` 保留历史来源的
指纹，`materialized` 记录本期分发 PNG 的字节、RGBA 和 Git blob 指纹。不同编码
可以有相同像素，但独立备源必须与本期分发文件逐字节一致。发布器核对配置、基线、
快照提交、备用 URL 全集及数据库素材指纹，再生成绑定最终数据库摘要的索引。
