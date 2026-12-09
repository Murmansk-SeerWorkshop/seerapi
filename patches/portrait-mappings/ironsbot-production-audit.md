# IronsBot 生产立绘读取检查

Unraid 的运行中容器镜像标记为 fbeed987010d0827a359d6915f20bce60ed7f2be。容器内查询模块规格，未发现 ironsbot.integrations.seer_data.portrait_corrections。对该镜像对应的 Git 源码检查，未发现旧 pet_portrait_correction 表或 Release 补丁文件引用。

实际路径为 ironsbot/integrations/http/seer_images.py 的 prepare、_fetch_pet_info_portrait 与 _cnb_url_for，读取冻结资源快照对应的仓库立绘，并校验 Git blob 或已登记像素证据。有独立的 CNB 回退。纯映射发布必须保留此处仍使用的基础快照、路径和校验来源。

本地候选 98a8d111 含 BLOB 优先分支，和生产镜像不是同一版本。若该候选进入生产，旧 BLOB 退役前须复查。当前检查只覆盖生产公共运行源码和对应容器模块，不代替私有扩展及候选库联测。
