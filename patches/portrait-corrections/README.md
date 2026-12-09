# Temporary Seer portrait corrections / 临时立绘修正

SeerAPI materializes verified portrait corrections into an immutable asset
snapshot. The `seerapi-data-latest` release publishes the matching
`portrait-assets.json` and binds the runtime asset manifest to the same commit.
Clients fetch the normal path for the requested display ID. The original
material remains available at the published `source.base_revision`.

SeerAPI 将已核验的立绘校正生成到固定素材快照。`seerapi-data-latest` 发布对应的
`portrait-assets.json`，数据库素材清单指向同一提交。客户端按展示 ID 取图，原图仍可
从 `source.base_revision` 指定的官方素材快照读取。

`materialize.py` verifies the rule inputs and builds the corrected staging tree.
`snapshot.py` publishes its immutable revision, and the database workflow
checks the published bytes before binding the snapshot into SQLite. The rule
manifests remain available for provenance and for older consumers during
migration.

- [立绘错误报告及对照图索引](REPORT.md)
- [逐项证据与指纹](entries.md) · [结构化证据](evidence.json)
- [来源清单](manifest.json) · [按需导出脚本](build.py)
- [正式 Release 和 API 共用发布索引](PUBLICATION.md)

## Export and use / 导出与使用

Use Python 3.10+ with Pillow. Collect the source PNG files as documented in
[the report](REPORT.md), then export to an empty directory outside the checkout:

```sh
python patches/portrait-corrections/build.py --assets /path/to/official-portrait-audit --output /path/to/output
```

The output is a provider-neutral `seer-portrait-corrections` v1
`manifest.json`, 31 flat `portrait-<display-id>.png` assets, and `SHA256SUMS`.
The source manifest in Git is build input, not a downloadable patch source.
Neither PNG nor ZIP is committed. Use a new output directory to export a subset
with repeated `--id` arguments.

A compatible calculator can open the generated directory or fetch
`manifest.json` over HTTPS and resolve each PNG relative to it. The manifest
carries file and decoded-pixel hashes and the official input fingerprints.
Any HTTPS publisher can host the same layout. The calculator need not
call SeerAPI; applying a subset is a consumer operation.
