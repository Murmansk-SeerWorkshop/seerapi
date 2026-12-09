# 展示 ID 立绘契约草案

映射清单使用独立的格式标识和版本，按展示 ID 建唯一键。每行包含 display_id、origin、donor、apply_if、expected、official_model 及已有摆放证据。origin 与 donor 指向原始资源。Unity 资源记录包名、资源键、适用版本与 bundle 哈希；历史 H5 资源记录原始 URL 及文件摘要。文件 SHA-256 与解码像素 SHA-256 分列，像素算法复用原清单算法。

按展示 ID 取图的路径候选为 /v1/portraits/{display_id}.png。源与供体定位由服务端注册表决定，请求参数只有展示 ID。修正状态以 X-Seer-Portrait-Status 暴露，取值 corrected、original、official-correct 或 uncorrected。未修正结果采用 no-store，陌生指纹记录待复核。权威目录明确不存在时返回 404，已知来源暂不可用或无法判定时返回 503。互换供体只调用原图读取器。

旧资产退役前，需验证实际部署域名上的路径、客户端缓存清单后断开 SeerAPI 的行为、三个发布面的同代摘要，以及 IronsBot 现役读取契约。当前未验证 api.seerapi.com 的管理权限，GitHub Pages 只承担静态清单。
