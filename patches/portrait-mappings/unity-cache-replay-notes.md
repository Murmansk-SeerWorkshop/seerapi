# Unity 缓存独立复验

从 F 盘原始 Unity bundle 按资源键解码，不读取旧补丁 PNG。31 个目标键和 24 个 Unity 供体键均能定位并解码。原样 UnityPy 输出只有 2 个目标像素指纹匹配，24 个供体中只有 2 个同时匹配 PNG 字节和像素指纹。该结果只能证明资源键存在和少量样本等价，不能作为其余规则的上线证据。下一步需找回旧审计的精确提取流程，核对原图导出、像素预处理及版本绑定。此复验不改变原先冻结的期望指纹。

已找回原始审计目录（配置图工程 build/static-portrait-features/portrait-pair-history-review）。用冻结的旧构建脚本校验审计输入并重建，全部 31 条输出字节与正式 Release / SQLite 冻结摘要完全一致，见 historical-audit-replay-proof.json。单独使用当前 UnityPy 环境直接解码缓存 bundle 仍只有 2 条 Unity 供体等价。历史审计回放与新运行时解码需分别验收。

独立逐像素对照：18 条尺寸不同，9 条同尺寸且 alpha 和可见 RGB 一致，另 4 条同尺寸但可见像素不同。对 Sprite 裁切四边逐一试验 floor/ceil/round 后，只有 9 条达到可见像素一致，其中 2 条完整 RGBA 一致。不能以裁切取整或忽略透明 RGB 解释其余差异，也不应修改验收指纹来放行。

已定位差异：旧导出读取 Sprite 所引用的底层整张纹理，UnityPy 的 Sprite.image 会裁切。读取 m_RD.texture.read().image 后，先核对缓存 bundle 的 MD5，再核对输出。31 个目标像素 SHA-256 全匹配，24 个 Unity 供体的 PNG 文件和像素 SHA-256 全匹配。此项证明冻结原始 bundle 可等价回放，尚未证明当前公网 Unity 供体可用。生产加载器与配置图应按底层纹理提取契约实现。

官方公网回读：从 newseer.61.com 的 DefaultPackage 下载了冻结规则所需的全部 16 个原始 bundle，逐文件 MD5 匹配。用新版纹理模块处理下载内容，31 个目标像素以及 24 个 Unity 供体 PNG 和像素摘要均匹配。该结果验证冻结供体目前可下载，不表示当前官方清单仍适用每条冻结规则。

核对公网现行清单：DefaultPackage 20261207150635 的 31 个目标包哈希全部与冻结规则一致；PetAnimPackage 20261203212642 的 31 个目标 prefab 资源及依赖哈希集合全部一致。证据保留原清单 SHA-256。裸 .version 请求曾读到较旧版本，采用带查询参数的新鲜 PackageManifest_*.version 响应，再读取带版本的清单。

HTTP 解析器回放：用冻结清单构造 31 条规则，目标与 Unity 供体取自已从官方 CDN 回读校验的原始包，7 个 H5 供体在回放时以其官方地址重新下载。当前官方包与模型记录通过校验后，31 个展示 ID 均返回 HTTP 200，输出文件 SHA-256 与独立旧基线一致，无待复核事件。此回放覆盖处理器本身，未启动公网服务。
