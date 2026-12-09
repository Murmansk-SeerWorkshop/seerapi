# 立绘校正规则与历史证据

此目录记录展示 ID、官方素材来源、证据和预期像素。`candidate.json` 与发布校验脚本提供旧客户端所用映射产物，也为现有规则提供可复核的来源。

当前构建流程由 `../portrait-corrections/materialize.py` 生成成品，正式数据发布附带 `portrait-assets.json`，并将成品路径、内容指纹和独立备源写入 SQLite 及清单。客户端按展示 ID 下载成品。参见[成品构建](../portrait-corrections/README.md)。
