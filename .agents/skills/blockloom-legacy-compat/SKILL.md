---
name: blockloom-legacy-compat
description: 迭代 BlockLoom 天空、人模或生物的随包资产、持久属性、预设、驱动及绑定时，检查旧工程识别、显式升级和回归。
---

# BlockLoom 天空、人模、生物向后兼容

先遵守 [AGENTS.md](../../../AGENTS.md) 和[天空专属代码只读规则](../oxal-project/SKILL.md#天空专属代码只读)。映射与迁移留在对应业务模块，保持核心与总入口生命周期不变。归属和事务按[资源导入规范](../oxal-resource-import/SKILL.md)执行。

## 共用检查

1. 结合标记、集合结构、核心骨或节点契约确认身份。拒绝来源不明或归属冲突的数据，不按显示名接管或静默补写 `ASSET_ID`。旧键删改须有映射或迁移，旧工程和预设缺新字段时回退默认值。
2. 保留自定义材质、配色、约束、关键帧、Action 和 NLA。遇 `library`、`override_library` 或动画冲突时拒绝操作，提示本地化或解冲突。失败完整回滚。
3. 正式 `.blend` 用最低支持版 4.5 LTS 保存。按[多版本规则](../oxal-project/SKILL.md#多版本兼容)在 4.5、5.0、5.1、5.2、5.3 打开、保存、重开并验证驱动实际求值。下列专项至少在 4.5、5.3 隔离复验。
4. 人模与生物的骨架、控制器、四肢风格或 2D/3D 盔甲绑定改动，按 [FOX 原生 NLA 回归](../oxal-project/SKILL.md#fox-原生-nla-动作共享回归) 运行[指定脚本](../oxal-project/scripts/fox_nla_sharing_check.py)，两版均交完整回放 `.mp4`。

## 天空

- **升级**。v1–v5 直接激活可控，只有显式升级到 v6+ 才改结构。保留云层结构、光照模式、天空与天体配色和动画。测故障回滚及升级后保存、重开、再保存，无残留警告或失效驱动。
- **原生控制**。`OXAL天空控制器` 用户键按 `01·xx` 至 `10·xx` 分组，内部状态放 `99·xx`。[sky_schema.py](../../../business/sky/sky_schema.py) 双向映射分组键和历史键。全部新参数含轨道、光晕、天气、星空方向及极光各项均同步控制器，无插件打开 [oxal_sky.blend](../../../asset/sky/oxal_sky.blend) 可调节、打关键帧。
- **预设**。`.oxalsky` 兼读 v1–v4，导出最新格式（v5+）。导出、工程 10 槽保存及关键帧切换均覆盖全部新字段。
- **时间和显示**。日月、星空、极光共用 `99·01_计算时间`，任意速度跨 23.99 → 0.00 连续，停用自动时间不漂移。EEVEE Next 与 Cycles 下检查默认 `clip_end = 1000m` 的视口和相机，远景天体与极光完整可见，无云层透明排序冲突。保留 `Cloud.001` 材质、普通／高级／阴影互斥及阴影缓存确认逻辑。

## 人模

- [旧版识别](../../../business/human/human_compat.py)在注册期加载 `asset/human/LEGACY_MIGRATION.json`，禁止在 `draw` 读取。旧白珀保留网格、骨架、Action 和节点图，只以显式命令编辑二层厚度、盔甲、眼睛或粗细臂，不执行旧回调。
- [显式迁移](../../../business/human/human_migrate.py)支持已知旧版及 Beta 2.4.0、2.4.2–2.4.17。归档原实例和 ID，保留主骨架动画、皮肤及安全绑定。拒绝当前版、未知归属或父子动画冲突，并说明原因。
- 2.4.0–2.4.7 保留原头、动画和模板。新实例测真实 64×64、128×128 皮肤。2.4.2 披风与鞘翅互斥且归主骨架，[旧背饰修复](../../../business/human/human_back242.py)遇背饰动画或外部引用冲突时拒绝覆盖。
- 验证 [2.4.17 前腰甲边缘绑定](../../../business/human/armor_rim.py)、眼睛切换升级、头部挤压与头盔跟随、合并头部双层描边、分部位物理增删盔甲、附魔、原生动画及 Undo/Redo。

## 生物

- [托管升级](../../../business/asset/creature_upgrade.py)按 `CREATURE_VERSION` 和 `CREATURE_REVISION` 判定 `needs_upgrade`。在物体模式预检所有权和父子动画独立性。显式升级保留完整原集合，记录 `blockloom_upgraded_to` 防重复。
- 逐项迁移骨架变换、四肢风格、粗细臂、腿型、折叠臂、名称开关、脚腿固定、各部位盔甲开关与材质／纹饰／附魔、铜傀儡氧化、Action、NLA 和合法物品 `CHILD_OF`。共享、只读或带约束动画时拒绝覆盖并提示。
- 未登记 `ASSET_ID = "blockloom.creature"` 的旧生物不得按名接管。扩展兼容时沿用人模的版本目录与结构识别，提供无侵入原生编辑或显式归档迁移。
- 人形生物升级或切换形态后验证[盔甲路由](../../../business/human/creature_armor.py)、[资源包替换](../../../business/asset/creature_packs.py)、面部修复、眼部发光及回滚。四足另查[四足生物规范](../blockloom-quadruped-rig/SKILL.md)。
