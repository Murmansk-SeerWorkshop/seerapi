# 配置图接入说明

目标主线 e3e1ac3c80e1107c40e78be394a6ad06f4a5fef3。此前配套 PR 为 Murmansk5000/seer-pet-config#51。

- 保留现有补丁列表和按展示 ID 的停用状态。展示分组用现有资源对应关系，不把映射的 display_id 当作精灵 ID。
- 同步时获取 portrait-mapping-index.json、portrait-mappings.json，验证索引绑定的正式数据库摘要与 verified 标记一致，再核对映射文件摘要。成功后原子保存规则及摘要，本地缓存不存映射生成的 PNG。
- 当前 CorrectionManifest.image、CorrectionStore.install/read/for_art 路径读取或持久化旧补丁 PNG。映射分支改为先选单条规则，再交给资源读取器取得未应用修正的目标、供体和当前模型证据。
- PetConfigService.check_portrait_correction、_with_portrait_patch 与渲染使用同一规则判定。Unity 以已校验 bundle 中 Sprite 引用的整张底层纹理为原图。历史 H5 使用规则的原始 URL。供体读取不得经过校正层。
- 断开 SeerAPI 后用缓存规则验收 823/824 独立启用、15829 从 H5 70 取得正确结果。移除供体时，确认回退未修正原图且可观察到原因。回归预览和导出，九青仍走独立资料补充。
- 旧协议保留到新客户端和正式入口验收通过。三处候选摘要已在本地校验，索引文件名和字段示例见 portrait-mapping-index.example.json。
