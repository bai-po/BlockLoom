"""Native asset library controls; drawing never reads files or mutates scenes."""

import json
import logging
from functools import lru_cache
from typing import Any, cast

import bpy
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    FloatProperty,
    IntProperty,
    PointerProperty,
    StringProperty,
)
from bpy.types import Object, PropertyGroup, UIList

from ..business.asset.asset_camera_facing import PROPERTY as CAMERA_FACING
from ..business.asset.asset_camera_facing import available as can_upgrade_camera_facing
from ..business.asset.asset_effects import CONTROL_LABELS
from ..business.asset.asset_poses import POSES
from ..business.asset.asset_rigs import ALIASES, control_bone_name
from ..business.asset.asset_states import stage_caption, stage_label
from ..business.asset.assets import IDENTIFIER, root_of, roots
from ..core.runtime import mutation_allowed
from ..module import assets
from ..util.resources import INSTANCE, VERSION
from . import asset_rail, character_wrist, common

logger = logging.getLogger(__name__)
STATE_PROPERTY = "oxal_mc_studio_assets_ui"
_enum_cache = {}
_display_cache = {}
_shape_cache = {}
_DESTINATIONS = (("ORIGIN", "原点导入", "", 0), ("CURSOR", "游标导入", "", 1), ("SLOT", "物品栏导入", "", 2), ("DISPLAY", "展示位导入", "", 3))
_destination_cache = {}
_POTION_ITEMS = (("poison","剧毒","",0),)
_SPAWNER_ITEMS = (("pig","猪","",0),("none","无","",1))


def slot_phase_items(_self, context):
    from ..business.asset.asset_slot_states import ITEMS
    active = root_of(getattr(context, "object", None)) if context else None
    return ITEMS[:4] if active is None or active.get(IDENTIFIER) != "minecraft:crossbow" else ITEMS


def spawner_items(self,context):
    return _SPAWNER_ITEMS


def publish_spawner_items(rows):
    global _SPAWNER_ITEMS
    _SPAWNER_ITEMS = tuple((row["key"],row["display"],"",index) for index,row in enumerate(rows))


def potion_items(self,context):
    return _POTION_ITEMS


def publish_potion_items(rows):
    global _POTION_ITEMS
    if not rows:
        return
    _POTION_ITEMS = tuple((row["key"],row["display"],"",index) for index,row in enumerate(sorted(rows,key=lambda row:row["key"] != "poison")))
_DISPLAY_SLOTS = (("1", "槽 1", "", 0), ("2", "槽 2", "", 1), ("3", "槽 3", "", 2))
_STAGE_HINTS = {
    "minecraft:nether_wart": "阶段 1 和 2 的原版外观相同",
    "minecraft:nether_wart_block": "调整生长阶段请选「下界疣」",
    "minecraft:carrot": "调整生长阶段请选「胡萝卜植株」",
    "minecraft:potato": "调整生长阶段请选「马铃薯植株」",
    "minecraft:beetroot": "调整生长阶段请选「甜菜根植株」",
    "minecraft:cocoa_beans": "调整生长阶段请选「可可果」",
    "minecraft:glow_berries": "调整结果状态请选「洞穴藤蔓」",
    "minecraft:sweet_berries": "调整生长阶段请选「甜浆果丛」",
    "minecraft:carrots": "同外观分组  0–1 / 2–3 / 4–6 / 7",
    "minecraft:potatoes": "同外观分组  0–1 / 2–3 / 4–6 / 7",
    "minecraft:chorus_flower": "阶段 0–4 同形，5 枯萎",
    "minecraft:mangrove_propagule": "开启悬挂后可见生长变化",
    "minecraft:pitcher_crop": "阶段 3 起长出上半部",
    "minecraft:pitcher_plant": "调整生长阶段请选「瓶子草植株」",
    "minecraft:torchflower": "查看幼苗请选「火把花植株」",
    "minecraft:torchflower_crop": "成熟形态请选「火把花」",
    "minecraft:farmland": "湿度 0–6 同形，7 湿润",
    "minecraft:bee_nest": "蜂蜜量达到 5 时外观变化",
    "minecraft:beehive": "蜂蜜量达到 5 时外观变化",
}
_STATE_LABELS = {
    "copper_golem_pose":"雕像姿势",
    "facing": "朝向",
    "face": "安装面",
    "attachment": "安装方式",
    "locked": "锁定",
    "axis": "轴向",
    "waterlogged": "含水",
    "powered": "充能",
    "lit": "点燃",
    "open": "开启",
    "half": "部分",
    "type": "类型",
    "shape": "形状",
    "hinge": "门轴",
    "part": "部分",
    "age": "生长阶段",
    "level": "等级",
    "rotation": "旋转",
    "north": "北侧",
    "south": "南侧",
    "east": "东侧",
    "west": "西侧",
    "up": "上侧",
    "down": "下侧",
}
_STATE_LABELS.update(banner_mode="旗面样式", banner_base="旗底颜色", banner_layers="图层数")
for _i in range(1, 7):
    _STATE_LABELS[f"banner_pattern_{_i}"] = f"第 {_i} 层图案"
    _STATE_LABELS[f"banner_dye_{_i}"] = f"第 {_i} 层颜色"
_BANNER_LABELS = {'white': '白色', 'orange': '橙色', 'magenta': '品红色', 'light_blue': '淡蓝色', 'yellow': '黄色', 'lime': '黄绿色', 'pink': '粉红色', 'gray': '灰色', 'light_gray': '淡灰色', 'cyan': '青色', 'purple': '紫色', 'blue': '蓝色', 'brown': '棕色', 'green': '绿色', 'red': '红色', 'black': '黑色', 'border': '方框边', 'bricks': '砖纹', 'circle': '圆形', 'creeper': '苦力怕盾徽', 'cross': '斜十字', 'curly_border': '波纹边', 'diagonal_left': '右上三角', 'diagonal_right': '左上三角', 'diagonal_up_left': '右下三角', 'diagonal_up_right': '左下三角', 'flow': '涡流', 'flower': '花朵盾徽', 'globe': '地球', 'gradient': '自上渐淡', 'gradient_up': '自下渐淡', 'guster': '旋风', 'half_horizontal': '上半方形', 'half_horizontal_bottom': '下半方形', 'half_vertical': '右半方形', 'half_vertical_right': '左半方形', 'mojang': 'Mojang徽标', 'piglin': '猪鼻', 'rhombus': '菱形', 'skull': '头颅盾徽', 'small_stripes': '竖条纹', 'square_bottom_left': '右底方', 'square_bottom_right': '左底方', 'square_top_left': '右顶方', 'square_top_right': '左顶方', 'straight_cross': '正十字', 'stripe_bottom': '底横条', 'stripe_center': '中竖条', 'stripe_downleft': '左斜条', 'stripe_downright': '右斜条', 'stripe_left': '右竖条', 'stripe_middle': '中横条', 'stripe_right': '左竖条', 'stripe_top': '顶横条', 'triangle_bottom': '底三角', 'triangle_top': '顶三角', 'triangles_bottom': '底波纹', 'triangles_top': '顶波纹'}
_VALUE_LABELS = {
    "custom": "自定义", "ominous": "不祥旗帜", "wall": "挂墙", "floor": "落地", "ceiling": "天花板",
    "single_wall": "单侧墙", "double_wall": "双侧墙",
    "low": "低", "tall": "高", "none": "无",
    "standing":"站立", "sitting":"坐姿", "running":"奔跑", "star":"星形",
    "true": "开",
    "false": "关",
    "north": "北",
    "south": "南",
    "east": "东",
    "west": "西",
    "up": "上",
    "down": "下",
    "top": "顶部",
    "bottom": "底部",
    "upper": "上半",
    "lower": "下半",
    "left": "左",
    "right": "右",
    "straight": "直线",
    "inner_left": "内角左",
    "inner_right": "内角右",
    "outer_left": "外角左",
    "outer_right": "外角右",
    "head": "床头",
    "foot": "床尾",
    "double": "双层",
}
CATEGORIES = (
    ("ALL", "全部", ""),
    ("building_blocks", "建筑方块", ""),
    ("colored_blocks", "染色方块", ""),
    ("natural_blocks", "自然方块", ""),
    ("functional_blocks", "功能方块", ""),
    ("redstone_blocks", "红石方块", ""),
    ("tools_and_utilities", "工具与实用物品", ""),
    ("combat", "战斗用品", ""),
    ("food_and_drinks", "食物与饮品", ""),
    ("ingredients", "原材料", ""),
    ("spawn_eggs", "刷怪蛋", ""),
    ("op_blocks", "管理员用品", ""),
)


class OXALMCSTUDIO_PG_asset_row(PropertyGroup):
    identifier: StringProperty()
    label: StringProperty()
    has_preview: BoolProperty(options={"SKIP_SAVE"})
    schema_json: StringProperty(default="{}")
    defaults_json: StringProperty(default="{}")
    shape_schema_json: StringProperty(default="{}")
    mining_supported: BoolProperty(default=False)


def variant_items(self, context):
    return _enum_cache.get(self.options_key, (("", "无", ""),))


def _submit_variant_edit(state, context):
    if context is None or context.window_manager is None or not state.variant_instance:
        return
    active = root_of(context.object)
    if active is None or active.get(INSTANCE) != state.variant_instance:
        return
    operation = cast(Any, bpy.ops).oxal_mc_studio.asset_action
    if operation.poll():
        operation("EXEC_DEFAULT", action="REBUILD")


def variant_changed(self, context):
    if context is not None and context.window_manager is not None:
        state = getattr(context.window_manager, STATE_PROPERTY)
        if any(row.as_pointer() == self.as_pointer() for row in state.variants):
            _submit_variant_edit(state, context)


def variant_layout_changed(self, context):
    _submit_variant_edit(self, context)


def mining_cracks_changed(self, context):
    if not self.mining_cracks or context is None or context.window_manager is None:
        return
    if not 0 <= self.index < len(self.rows):
        return
    root = root_of(context.object)
    from ..business.asset import asset_mining

    if (root is None or root.get(IDENTIFIER) != self.rows[self.index].identifier
            or root.get(asset_mining.MARK) or not asset_mining.supports_instance(root)):
        return
    operation = cast(Any, bpy.ops).oxal_mc_studio.asset_action
    if operation.poll():
        operation("EXEC_DEFAULT", action="ADD_MINING")


class OXALMCSTUDIO_PG_asset_variant(PropertyGroup):
    key: StringProperty()
    options_key: StringProperty()
    value: EnumProperty(name="状态", items=variant_items, update=variant_changed)


def populate_variants(state, schema, values=None, *, identifier=""):
    state.variants.clear()
    for key, options in schema.items():
        # A four-position rail can represent ice cracks or plant growth.
        token = (identifier + ":" if stage_label(identifier, key) else "") + key + ":" + "|".join(options)
        if token not in _enum_cache:
            _enum_cache[token] = tuple(
                (value, stage_caption(identifier, key, value, options)
                 or (_BANNER_LABELS.get(value) if key.startswith("banner_") else None)
                 or _VALUE_LABELS.get(value, value), "") for value in options
            )
        row = state.variants.add()
        row.key = key
        row.options_key = token
        default = (
            "false"
            if "false" in options
            else "north"
            if "north" in options
            else options[0]
        )
        row.value = (values or {}).get(key, default)


def selected_changed(self, context):
    self.variant_instance = ""
    self.variant_identifier = ""
    self.shape_schema_json = "{}"
    self.shape_choice = "0"
    if 0 <= self.index < len(self.rows):
        row = self.rows[self.index]
        self.shape_schema_json = row.shape_schema_json
        self.shape_choice = "0"
        populate_variants(
            self, json.loads(row.schema_json), json.loads(row.defaults_json), identifier=row.identifier
        )
    else:
        self.variants.clear()


def catalog_changed(self, context):
    """A committed UI edit uses the same explicit submission as its button."""
    if context is None or context.scene is None or context.window_manager is None:
        return
    state = getattr(context.window_manager, STATE_PROPERTY, None)
    if state is None or state.as_pointer() != self.as_pointer():
        return
    operation = cast(Any, bpy.ops).oxal_mc_studio.asset_action
    if operation.poll():
        operation("EXEC_DEFAULT", action="CATALOG")


def library_changed(self, context):
    if not self.library_open or context is None or context.scene is None:
        return
    operation = cast(Any, bpy.ops).oxal_mc_studio.asset_action
    if operation.poll():
        operation("EXEC_DEFAULT", action="CATALOG_OPEN")


def shape_choices(self, context):
    from ..business.asset.asset_catalog import shape_items
    values = {row.key: row.value for row in self.variants}
    token = self.shape_schema_json + json.dumps(values, sort_keys=True)
    if token not in _shape_cache:
        _shape_cache[token] = shape_items(json.loads(self.shape_schema_json), values)
    return _shape_cache[token]


def publish_shapes(state, specification, value=0):
    state.shape_schema_json = json.dumps(specification)
    choices = shape_choices(state, None)
    selected = str(value)
    state.shape_choice = selected if selected in {row[0] for row in choices} else choices[0][0]


def publish_variant_editor(state, result):
    # A tool result populates the editor; it is not a new user edit.
    state.variant_instance = ""
    populate_variants(state, result["variants"], result.get("state", {}),
                      identifier=result.get("variant_identifier", ""))
    state.shape = result.get("shape", 0)
    publish_shapes(state, result.get("shape_schema", {}), result.get("shape", 0))
    state.complete_structure = result.get("complete_structure", True)
    state.variant_identifier = result.get("variant_identifier", "")
    if "spawn_entity" in result:
        state.spawn_entity = result["spawn_entity"]
    if "potion_key" in result:
        state.potion_key = result["potion_key"]
    state.variant_instance = result.get("variant_instance", "")


def destination_items(self, context):
    from ..business.asset.asset_targets import selected_targets
    available = selected_targets(context) if context is not None else {}
    token = tuple(key for key in ("SLOT", "DISPLAY") if key in available)
    if token not in _destination_cache:
        _destination_cache[token] = tuple(item for item in _DESTINATIONS if item[0] in {"ORIGIN", "CURSOR", *token})
    return _destination_cache[token]


def display_items(self, context):
    scene = getattr(context, "scene", None)
    if scene is None:
        return (("NONE", "请选择展示框或木展示架", ""),)
    values = [("NONE", "请选择展示框或木展示架", "", 0)]
    values.extend(
        (root[INSTANCE], root.name, "", int(root[INSTANCE][:7], 16) + 1)
        for root in roots(scene)
        if root.get("oxal_mc_studio_display_slots")
    )
    _display_cache[scene.session_uid] = tuple(values)
    return _display_cache[scene.session_uid]


def display_target_changed(self, context):
    self.display_slot = "1"


def display_slot_items(self, context):
    scene = getattr(context, "scene", None)
    if scene is None:
        return _DISPLAY_SLOTS[:1]
    target = next(
        (
            root
            for root in roots(scene)
            if root[INSTANCE] == self.display_target
        ),
        None,
    )
    active = root_of(context.object)
    if active is not None and active.get("oxal_mc_studio_display_slots"):
        target = active
    count = int(target.get("oxal_mc_studio_display_slots", 1)) if target else 1
    return _DISPLAY_SLOTS[:count]




@lru_cache(maxsize=1)
def _creature_choices():
    from ..business.asset.creatures import catalog, display_name

    return tuple((name, display_name(name), "minecraft:" + name.rsplit(" · ", 1)[-1])
                 for name in catalog())


def _creature_items(self, context):
    return _creature_choices()


@lru_cache(maxsize=1)
def _creature_categories():
    from ..business.asset.creatures import GROUPS

    return (("ALL", "全部", ""), *((group, group, "") for group in GROUPS))


def _creature_category_items(self, context):
    return _creature_categories()


def _open_creature_catalog(state, context):
    from ..business.asset.creatures import categories

    if not state.creature_open:
        return
    rows = state.creature_rows
    selected = rows[state.creature_index].identifier if 0 <= state.creature_index < len(rows) else ""
    query = state.creature_search.strip().casefold()
    rows.clear()
    selected_index = 0
    for identifier, label, game_id in _creature_choices():
        if state.creature_category not in ("ALL", *categories(identifier)) or query not in (label + " " + game_id).casefold():
            continue
        row = rows.add()
        row.identifier, row.name, row.label = identifier, label + " " + game_id, label
        assets.load_creature_icon(identifier)
        if identifier == selected:
            selected_index = len(rows) - 1
    state.creature_index = selected_index


def _refresh_particle_rows(state, context):
    from ..business.asset.asset_catalog import filtered

    rows = state.particle_rows
    selected = rows[state.particle_index].identifier if 0 <= state.particle_index < len(rows) else ""
    rows.clear()
    index = 0
    matches = filtered(state.particle_search, state.particle_category, particles=True)
    if not state.particle_show_items:
        matches = [entry for entry in matches if not entry.identifier.startswith("minecraft:")]
    for entry in sorted(matches, key=lambda entry: entry.identifier.startswith("minecraft:")):
        row = rows.add()
        row.identifier, row.label, row.name = entry.identifier, entry.label, entry.label
        assets.load_particle_icon(entry.identifier)
        if entry.identifier == selected:
            index = len(rows) - 1
    state.particle_index = index


class OXALMCSTUDIO_PG_assets_ui(PropertyGroup):
    variant_instance: StringProperty(default="",options={"SKIP_SAVE"})
    variant_identifier: StringProperty(default="", options={"SKIP_SAVE"})
    library_open: BoolProperty(name="原版方块物品", update=library_changed, options={"SKIP_SAVE"})
    particle_show_items: BoolProperty(name="显示自带粒子的物品", default=False, update=_refresh_particle_rows, options={"SKIP_SAVE"})
    particle_open: BoolProperty(name="粒子资产", update=_refresh_particle_rows, options={"SKIP_SAVE"})
    particle_category: EnumProperty(name="分类", items=(("ALL","全部",""),("weather","天气",""),
                                ("emitter","原生粒子发生器",""), ("original","自带粒子的原版物品",""),
                                ("equipment","装备效果",""), ("basic","基础",""), ("water","水体",""), ("magic","魔法与药水",""),
                                ("combat","战斗",""), ("physics","物理",""), ("environment","环境","")), update=_refresh_particle_rows, options={"SKIP_SAVE"})
    particle_search: StringProperty(name="搜索粒子", update=_refresh_particle_rows, options={"SKIP_SAVE"})
    particle_rows: CollectionProperty(type=OXALMCSTUDIO_PG_asset_row, options={"SKIP_SAVE"})
    particle_index: IntProperty(default=0, min=0, options={"SKIP_SAVE"})
    binding_open: BoolProperty(name="展示框 / 木展示架绑定")
    enchant_open: BoolProperty(name="附魔效果")
    image_open: BoolProperty(name="导入图片资产")
    packs_open: BoolProperty(name="资源包管理")
    rows: CollectionProperty(type=OXALMCSTUDIO_PG_asset_row, options={"SKIP_SAVE"})
    index: IntProperty(default=0, min=0, update=selected_changed)
    variants: CollectionProperty(type=OXALMCSTUDIO_PG_asset_variant, options={"SKIP_SAVE"})
    packs: CollectionProperty(type=OXALMCSTUDIO_PG_asset_row, options={"SKIP_SAVE"})
    pack_index: IntProperty(default=0, min=0)
    category: EnumProperty(name="分类", items=CATEGORIES, default="ALL", update=catalog_changed, options={"SKIP_SAVE"})
    search: StringProperty(name="搜索物品", update=catalog_changed, options={"SKIP_SAVE"})
    catalog_requested: StringProperty(default="", options={"SKIP_SAVE"})
    catalog_loaded: StringProperty(default="", options={"SKIP_SAVE"})
    page: IntProperty(default=0, min=0, options={"SKIP_SAVE"})
    pages: IntProperty(default=1, min=1, options={"SKIP_SAVE"})
    total: IntProperty(default=0, min=0, options={"SKIP_SAVE"})
    special: BoolProperty(name="特殊模型", default=True)
    mining_cracks: BoolProperty(
        name="添加挖掘裂纹",
        description="勾选时给已选中的同款方块直接添加裂纹；之后新导入的方块也带裂纹",
        update=mining_cracks_changed,
    )
    shape: IntProperty(name="造型编号", min=0)
    shape_schema_json: StringProperty(default="{}", options={"SKIP_SAVE"})
    shape_choice: EnumProperty(name="世界造型", items=shape_choices, default=0, update=variant_layout_changed)
    complete_structure: BoolProperty(
        name="完整结构",
        default=True,
        description="门、床和双格植物导入完整结构；关闭后仅导入所选部分",
        update=variant_layout_changed,
    )
    destination: EnumProperty(
        name="导入位置",
        items=destination_items,
        default=0,
    )
    display_target: EnumProperty(
        name="展示目标", items=display_items, update=display_target_changed
    )
    display_slot: EnumProperty(
        name="展示槽",
        items=display_slot_items,
    )
    display_rotation: IntProperty(name="展示物旋转（0–7）", min=0, max=7)
    quantity: IntProperty(name="数量",default=1,min=1,max=64)
    potion_key: EnumProperty(name="药水预设",items=potion_items,default=0)
    spawn_entity: EnumProperty(name="刷怪笼生物",items=spawner_items,default=0)
    stand_pose: EnumProperty(name="盔甲架姿态",items=tuple((key,label,"") for key,label in POSES),default="RESET")
    slot_phase: EnumProperty(name="持物形态",items=slot_phase_items,default=0)
    book_target: PointerProperty(name="玩家目标", type=Object)
    replace_occupied: BoolProperty(name="替换占用槽",default=False)
    image_kind: EnumProperty(
        name="资产类型",
        items=(("ITEM", "物品", ""), ("BLOCK", "方块", "")),
        default="ITEM",
    )
    compositor_open: BoolProperty(name="合成器描边")
    blockloom_outline_lighting: BoolProperty(name="定向边光", options={"SKIP_SAVE"})
    blockloom_outline_distance: BoolProperty(name="距离与主体权重", options={"SKIP_SAVE"})
    creature_field: EnumProperty(name="基础功能", items=(
        ("arm_mode", "胳膊", ""), ("leg_mode", "腿", ""),
        ("leg_fixed", "腿部固定", ""), ("foot_fixed", "脚腕固定", "")))
    creature_arm_mode: EnumProperty(name="胳膊", items=(("SLIM", "3格", ""), ("WIDE", "4格", "")))
    creature_leg_mode: EnumProperty(name="腿", items=(("NORMAL", "常规弯曲", ""), ("OFFICIAL", "官方动画", "")))
    creature_leg_fixed: BoolProperty(name="腿部固定")
    creature_foot_fixed: BoolProperty(name="脚腕固定")
    creature_wrist: character_wrist.property_for_character(creature=True)
    creature_styles_open: BoolProperty(name="样式与姿态", default=True, options={"SKIP_SAVE"})
    creature_binding_open: BoolProperty(name="物品绑定", options={"SKIP_SAVE"})
    mob_skin_open: BoolProperty(name="生物皮肤与材质包", options={"SKIP_SAVE"})
    mob_skin_owner: StringProperty(options={"SKIP_SAVE"})
    mob_skin_slots: CollectionProperty(type=OXALMCSTUDIO_PG_asset_row, options={"SKIP_SAVE"})
    mob_skin_rows: CollectionProperty(type=OXALMCSTUDIO_PG_asset_row, options={"SKIP_SAVE"})
    mob_skin_slot: IntProperty(min=0, options={"SKIP_SAVE"})
    mob_skin_index: IntProperty(min=0, options={"SKIP_SAVE"})
    mob_skin_recent: BoolProperty(options={"SKIP_SAVE"})
    creature_armor_open: BoolProperty(name="盔甲设置", options={"SKIP_SAVE"})
    creature_open: BoolProperty(name="生物资产库（测试中）", update=_open_creature_catalog, options={"SKIP_SAVE"})
    creature_category: EnumProperty(name="分类", items=_creature_category_items, default=0,
                                    update=_open_creature_catalog, options={"SKIP_SAVE"})
    creature_search: StringProperty(name="搜索生物", update=_open_creature_catalog, options={"SKIP_SAVE"})
    creature_rows: CollectionProperty(type=OXALMCSTUDIO_PG_asset_row, options={"SKIP_SAVE"})
    creature_index: IntProperty(default=0, min=0, options={"SKIP_SAVE"})
    creature: EnumProperty(name="生物", items=_creature_items)
    image_depth: FloatProperty(name="物品厚度", default=0.03, min=0.0001, soft_min=0.001, max=1)
    relief_cell_size: IntProperty(name="凹凸像素格大小", description="每格每边包含的贴图像素数，在准备凹凸时应用", default=1, min=1, max=16)
    future_pack: BoolProperty(name="用于后续导入")
    pbr_format: EnumProperty(
        name="PBR 格式",
        items=(("lab_PBR_1.3", "lab PBR 1.3", "标准 lab PBR 1.3 贴图解析格式"),
               ("old_PBR", "old PBR", "传统 PBR 通道格式")),
        default="lab_PBR_1.3",
    )


class OXALMCSTUDIO_UL_assets(UIList):
    def draw_item(
        self,
        context,
        layout,
        data,
        item,
        icon,
        active_data,
        active_property,
        index=0,
        flt_flag=0,
    ):
        if item is not None:
            if self.list_id == "mob_skins":
                icon_value = assets.cached_icon("mobskin:" + item.identifier)
            elif self.list_id in {"packs", "mob_packs", "mob_slots"}:
                icon_value = 0
            else:
                icon_value = assets.display_icon(item.identifier, self.list_id)
            layout.label(text=item.label, icon_value=icon_value)


def _action(layout, label, action, icon="NONE"):
    button = layout.operator("oxal_mc_studio.asset_action", text=label, icon=icon)
    button.action = action
    return button


def _section(layout, state, prop):
    # The same drawer can run inside wm.call_panel, without a sidebar panel block.
    expanded = getattr(state, prop)
    row = layout.row()
    row.alignment = "LEFT"
    row.prop(state, prop, icon="TRIA_DOWN" if expanded else "TRIA_RIGHT", emboss=False)
    return layout.column() if expanded else None


def draw_compositor(layout, scene, *, section_state=None):
    from ..business.outline.compositor import (
        outline_color_socket,
        outline_enable_socket,
        outline_mode_socket,
        outline_width_socket,
        style_controls,
    )

    layout.label(text="在最终渲染（F12）中查看描边", icon="RENDER_STILL")
    if scene.render.engine == "CYCLES":
        layout.label(text="Cycles 不支持实时视口预览", icon="INFO")
        layout.label(text="不影响 F12 最终渲染")
    style, switch = style_controls(scene)
    color = outline_color_socket(scene)
    enable = outline_enable_socket(scene)
    if enable is not None:
        _draw_outline_socket(layout, enable, "启用描边")
    elif color is not None:
        # Older saved graphs acquire the shared bypass on their first edit.
        previous = style.inputs.get("启用描边") if style else None
        row = layout.row()
        row.enabled = mutation_allowed() and not (previous and previous.is_linked)
        checked = previous is None or previous.default_value
        _action(row, "启用描边", "COMP_TOGGLE_ENABLE", "CHECKBOX_HLT" if checked else "CHECKBOX_DEHLT")
    if style is None or switch is None:
        if color is None:
            _action(layout, "启用风格化描边", "COMP_STYLE", "NODE_COMPOSITING")
            _action(layout, "启用普通描边", "COMP_OUTLINE", "MOD_SOLIDIFY")
        else:
            _action(layout, "使用风格化描边", "COMP_STYLE", "CHECKBOX_DEHLT")
    else:
        toggle = switch.inputs["Switch"]
        if enable is None and not toggle.is_linked:
            _action(layout, "使用风格化描边", "COMP_OUTLINE" if toggle.default_value else "COMP_STYLE",
                    "CHECKBOX_HLT" if toggle.default_value else "CHECKBOX_DEHLT")
        else:
            _draw_outline_socket(layout, toggle, "使用风格化描边")
        if toggle.default_value:
            for label in ("全描边（含内部线条）", "描边扩展（像素）", "描边颜色", "描边强度"):
                _draw_outline_socket(layout, style.inputs[label], label)
            for key, title, fields in (
                ("blockloom_outline_lighting", "定向边光", (
                    "边光采样距离（像素）", "方向角（度）", "折角强度", "暗部保留描边", "棱角提亮")),
                ("blockloom_outline_distance", "距离与主体权重", (
                    "按距离衰减", "近处距离", "远处距离", "近处保留描边（%）", "远处保留描边（%）",
                    "环境保留描边（%）", "主体保留描边（%）")),
            ):
                if section_state is not None:
                    body = _section(layout, section_state, key)
                else:
                    body = layout.column()
                    body.label(text=title)
                if body:
                    for label in fields:
                        _draw_outline_socket(body, style.inputs[label], label)
                    if key == "blockloom_outline_distance":
                        row = body.row(align=True)
                        _action(row, "加入主体", "COMP_SUBJECT_ADD", "ADD")
                        _action(row, "移出主体", "COMP_SUBJECT_REMOVE", "REMOVE")
                        _action(body, "清空主体列表", "COMP_SUBJECT_CLEAR", "X")
            _action(layout, "移除描边", "COMP_REMOVE", "TRASH")
            _draw_outline_exclusion(layout)
            return
    width = outline_width_socket(scene)
    if width is not None:
        row = layout.row()
        row.enabled = not width.is_linked and mutation_allowed()
        row.prop(width, "default_value", text="描边扩展（像素）")
    if color is not None:
        _action(layout, "移除描边", "COMP_REMOVE", "TRASH")
    mode = outline_mode_socket(scene)
    if mode is not None:
        row = layout.row()
        row.enabled = not mode.is_linked and mutation_allowed()
        row.prop(mode, "default_value", text="全描边（含内部线条）")
    if color is not None:
        row = layout.row()
        row.enabled = not color.is_linked and mutation_allowed()
        row.prop(color, "default_value", text="描边颜色")
    _draw_outline_exclusion(layout)


def _draw_outline_socket(layout, socket, label):
    row = layout.row()
    row.enabled = not socket.is_linked and mutation_allowed()
    row.prop(socket, "default_value", text=label)


def _draw_outline_exclusion(layout):
    _action(layout, "排除所选物体", "COMP_EXCLUDE", "RESTRICT_RENDER_ON")
    _action(layout, "恢复所选物体描边", "COMP_RESTORE", "RESTRICT_RENDER_OFF")
    _action(layout, "清空排除列表", "COMP_CLEAR", "X")


def draw_creatures(layout, context, *, show_catalog=True):
    from ..business.asset.creatures import (
        CREATURE_VERSION,
        RIG,
        instances,
        needs_upgrade,
        selected_instance,
    )
    state = getattr(context.window_manager, STATE_PROPERTY)
    layout.label(text="生物功能当前处于测试阶段", icon="INFO")
    if show_catalog:
        layout.prop(state, "creature_category")
        layout.prop(state, "creature_search")
        if state.creature_rows:
            split = layout.split(factor=0.66)
            listing = split.column()
            listing.template_list("OXALMCSTUDIO_UL_assets", "creatures", state, "creature_rows",
                                  state, "creature_index", rows=6)
            actions = split.column(align=True)
            for destination, label, icon in (("ORIGIN", "原点导入", "IMPORT"), ("CURSOR", "游标导入", "PIVOT_CURSOR")):
                _action(actions, label, "CREATURE_IMPORT", icon).destination = destination
            if 0 <= state.creature_index < len(state.creature_rows):
                detail = layout.row()
                detail.active = False
                selected = state.creature_rows[state.creature_index].identifier
                detail.label(text="minecraft:" + selected.rsplit(" · ", 1)[-1], translate=False)
        else:
            layout.label(text="没有匹配的生物", icon="INFO")
    root = selected_instance(context.scene, context.selected_objects)
    if root:
        version = root.get("blockloom_creature_version", "0.1.0")
        layout.label(text="生物模型 v" + str(version))
        if needs_upgrade(root):
            label = "更新所选生物资源" if version == CREATURE_VERSION else "升级所选生物至 v" + CREATURE_VERSION
            _action(layout, label, "CREATURE_UPGRADE", "FILE_REFRESH")
        else:
            skins = _section(layout.box(), state, "mob_skin_open")
            if skins is not None:
                _draw_mob_skins(skins, state, root)
        _draw_creature_eye_emission(layout, root)
    for old in instances(context.scene):
        if not old.get("blockloom_parts_version") and not old.get("blockloom_native_creature"):
            row = layout.column(align=True)
            row.label(text="旧版实例：" + old.name, icon="INFO")
            button = _action(row, "移除这个旧实例", "CREATURE_REMOVE", "TRASH")
            button.creature_instance = old[INSTANCE]
    if root is None or not (root.get("blockloom_parts_version") or root.get("blockloom_native_creature")):
        return
    _action(layout, "移除所选生物实例", "CREATURE_REMOVE", "TRASH")
    if root.get("blockloom_native_creature"):
        pose = _action(layout, "进入原生控件姿态模式", "POSE_CONTROLS", "POSE_HLT")
        pose.creature_instance = root[INSTANCE]
    rig = root[RIG]
    styles = _section(layout.box(), state, "creature_styles_open")
    if styles is not None:
        _draw_creature_styles(styles, context, state, root, rig)
    binding = _section(layout.box(), state, "creature_binding_open")
    if binding is not None:
        binding.prop(state, "creature_wrist")
        binding.label(text="同时选择一个生物和要绑定的物品")
        row = binding.row(align=True)
        _action(row, "绑定", "CREATURE_BIND", "CONSTRAINT")
        _action(row, "解除", "CREATURE_UNBIND", "X")


def _draw_mob_skins(layout, state, root):
    from ..business.asset.creature_skins import CUSTOM, MERGED

    bar = layout.row(align=True)
    _action(bar, "皮肤库", "MOB_SKIN_LIST", "ASSET_MANAGER")
    _action(bar, "最近使用", "MOB_SKIN_LIST", "RECOVER_LAST").destination = "RECENT"
    if state.mob_skin_owner == root[INSTANCE] and state.mob_skin_slots:
        layout.label(text="目标贴图槽")
        layout.template_list("OXALMCSTUDIO_UL_assets", "mob_slots", state, "mob_skin_slots",
                             state, "mob_skin_slot", rows=min(4, len(state.mob_skin_slots)), maxrows=6)
        if state.mob_skin_slot < len(state.mob_skin_slots):
            key = state.mob_skin_slots[state.mob_skin_slot].identifier
            if key != MERGED:
                layout.label(text=key.split(":")[-1].split("/")[-1] + ".png", icon="IMAGE_DATA")
        bar = layout.row(align=True)
        bar.operator("oxal_mc_studio.asset_file", text="手动换图", icon="FILE_FOLDER").action = "MOB_SKIN_FILE"
        bar.operator("oxal_mc_studio.asset_file", text="入库 PNG", icon="ADD").action = "MOB_SKIN_ADD"
        _action(layout, "恢复所选贴图槽", "MOB_SKIN_RESET", "LOOP_BACK")
        if any(slot.identifier == MERGED for slot in state.mob_skin_slots):
            if MERGED in root.get(CUSTOM, {}):
                _action(layout, "退出整图，恢复原分层", "MOB_SKIN_RESET", "LOOP_BACK").creature_part = MERGED
            else:
                _action(layout, "合并当前搭配并入库", "MOB_SKIN_MERGE", "DUPLICATE")
        layout.label(text="最近使用" if state.mob_skin_recent else "本物种皮肤库")
        layout.template_list("OXALMCSTUDIO_UL_assets", "mob_skins", state, "mob_skin_rows",
                             state, "mob_skin_index", rows=4)
        bar = layout.row(align=True)
        bar.enabled = bool(state.mob_skin_rows)
        _action(bar, "应用所选", "MOB_SKIN_APPLY", "CHECKMARK")
        _action(bar, "移出库", "MOB_SKIN_REMOVE", "TRASH")
    else:
        layout.label(text="点击皮肤库载入贴图槽", icon="INFO")
    box = layout.box()
    bar = box.row(align=True)
    bar.operator("oxal_mc_studio.asset_file", text="ZIP 材质包入库", icon="ADD").action = "PACK_ADD"
    _action(bar, "", "PACK_LIST", "FILE_REFRESH")
    if state.packs:
        box.template_list("OXALMCSTUDIO_UL_assets", "mob_packs", state, "packs", state, "pack_index", rows=3)
        if CUSTOM in root:
            box.label(text="应用整包会替换手动贴图", icon="INFO")
        _action(box, "应用到当前生物", "MOB_SKIN_PACK", "FILE_REFRESH")
        box.prop(state, "future_pack")
        _action(box, "应用后续导入设置", "PACK_FUTURE")
    _action(box, "恢复全部原版贴图", "MOB_SKIN_ORIGINAL", "LOOP_BACK")


def _draw_creature_eye_emission(layout, root):
    from ..business.asset.creature_eye_emission import controls
    from ..business.asset.creature_eye_regions import available
    from ..business.human.human_state import EYE_EMISSION_CHANNELS

    node = controls(root)
    if node is None and not available(root):
        return
    glow = layout.box()
    glow.label(text="眼睛自发光（亮度 0 时关闭）", icon="LIGHT")
    if node is None:
        _action(glow, "添加眼睛自发光控件", "CREATURE_EYE_EMISSION", "ADD")
        return
    for color, strength, _default in EYE_EMISSION_CHANNELS:
        if color in node.inputs:
            glow.prop(node.inputs[color], "default_value", text=color)
            glow.prop(node.inputs[strength], "default_value", text=strength)


def _draw_creature_styles(layout, context, state, root, rig):
    from ..business.asset.creature_parts import option_value
    from ..business.asset.limb_styles import STYLE, STYLE_LABELS

    def choices(label):
        row = layout.split(factor=.32, align=True)
        row.label(text=label)
        return row.row(align=True)

    if root.get("blockloom_native_creature"):
        if "blockloom_official" in rig:
            row = choices("腿")
            for enabled, title in ((False, "常规弯曲"), (True, "官方动画")):
                button = row.operator("oxal_mc_studio.asset_action", text=title,
                                      depress=enabled == bool(rig["blockloom_official"]))
                button.action = "CREATURE_STYLE"
                button.creature_part = "leg_mode"
                button.creature_enabled = enabled
        for name in ("声波起始帧", "声波循环预览", "声波余波格数"):
            if name in rig:
                layout.prop(rig, '["' + name + '"]', text=name)
    if root.get("blockloom_parts_version"):
        from ..business.human.human_compat import LegacyHuman
        from ..business.human.human_compat_controls import _foot_value, _leg_value

        target = LegacyHuman(rig, "", tuple(root.all_objects), (root,), True, "")
        arm = option_value(root, rig, "arm_mode")
        leg = option_value(root, rig, "leg_mode")
        for field, label, values, current in (
            ("arm_mode", "胳膊", ("4格", "3格"), None if arm is None else arm == "SLIM"),
            ("leg_mode", "腿", ("常规弯曲", "官方动画"), None if leg is None else leg == "OFFICIAL"),
            ("name", "名字", ("关", "开"), option_value(root, rig, "name")),
            ("leg_fixed", "腿部固定", ("关", "开"), _leg_value(target)),
            ("foot_fixed", "脚腕固定", ("关", "开"), _foot_value(target)),
        ):
            if current is None:
                continue
            row = choices(label)
            for enabled, title in enumerate(values):
                button = row.operator("oxal_mc_studio.asset_action", text=title, depress=bool(enabled) == current)
                button.action = "CREATURE_STYLE"
                button.creature_part = field
                button.creature_enabled = bool(enabled)
    row = choices("四肢弯折")
    row.context_pointer_set("blockloom_style_rig", rig)
    for value, label in enumerate(STYLE_LABELS):
        button = row.operator("oxal_mc_studio.quick_character_action", text=label,
                              depress=rig.get(STYLE, 0) == value)
        button.action = "limb_style"
        button.limb_style = value
    if "blockloom_heat" in rig:
        layout.prop(rig, '["blockloom_heat"]', text="红温", slider=True)
    from ..business.asset.creature_controls import (
        WITCH_HAT_STRETCH,
        robe_controls_need_restore,
    )

    if WITCH_HAT_STRETCH in rig:
        if rig.animation_data and rig.animation_data.drivers.find(f'["{WITCH_HAT_STRETCH}"]') is not None:
            layout.label(text="帽子拉伸：用模型左侧顶部滑块切换")
        else:
            layout.prop(rig, f'["{WITCH_HAT_STRETCH}"]')

    if robe_controls_need_restore(rig):
        repair = _action(layout, "恢复袍摆切换控件", "CREATURE_STYLE", "FILE_REFRESH")
        repair.creature_part = "restore_robe_controls"
    if root.get("blockloom_parts_version") and rig.get("oxal_humanoid_armor_supported"):
        armor = _section(layout.box(), state, "creature_armor_open")
        if armor is not None:
            _draw_creature_armor(armor, context, root, rig)


def _draw_creature_armor(layout, context, root, rig):
    from ..business.asset.creature_armor_fit import (
        CLEARANCE,
        control,
        needs_segment_knee,
    )
    from ..business.asset.creature_parts import (
        needs_boot_reweight,
        needs_raised_leg_binding,
        option_value,
    )
    from ..business.asset.segmented_limbs import needs_knee_seam
    from ..business.human.creature_armor import selected
    from ..business.human.human_state import PARTS
    from . import human

    state = getattr(context.window_manager, human.STATE_PROPERTY)
    layout.prop(state, "armor_target")
    target = state.armor_target
    targets = tuple(part.upper() for part in PARTS) if target == "ALL" else (target,)
    equipped = [option_value(root, rig, "armor_" + part) for part in targets]
    row = layout.row(align=True)
    for adding, title, icon in ((False, "移除所选", "REMOVE"), (True, "添加所选", "ADD")):
        col = row.column()
        col.enabled = not all(equipped) if adding else any(equipped)
        button = _action(col, title, "CREATURE_STYLE", icon)
        button.creature_part = "armor_" + target
        button.creature_enabled = adding

    names = {"HEAD": "头盔", "CHEST": "胸甲", "LEGS": "护腿", "FEET": "靴子"}
    needs_fit = any(
        needs_knee_seam(rig, obj) or (
            obj.type == "MESH" and obj.get("oxal_humanoid_armor_slot") in names
            and (CLEARANCE not in obj.modifiers or needs_raised_leg_binding(obj)
                 or needs_segment_knee(obj) or needs_boot_reweight(rig, obj))
        )
        for obj in root.all_objects
    )
    if needs_fit or any(control(part, "3d") not in rig for part in targets):
        repair = _action(layout, "更新生物盔甲设置", "CREATURE_STYLE", "FILE_REFRESH")
        repair.creature_part = "repair_armor_surfaces"
    for offset in range(0, len(targets), 2):
        row = layout.row(align=True)
        for part in targets[offset:offset + 2]:
            enabled = control(part, "3d")
            if enabled not in rig:
                continue
            col = row.column(align=True)
            col.prop(rig, f'["{enabled}"]', text=names[part] + " 3D")
            if rig[enabled]:
                col.prop(rig, f'["{control(part, "thickness")}"]', text="厚度")

    material = layout.column()
    material.enabled = any(equipped) and selected(context) == root
    human._armor_material_controls(material, state)
    row = material.row(align=True)
    human._button(row, "一键附魔", "armor_enchant", "SHADING_RENDERED")
    human._button(row, "移除附魔", "armor_unenchant", "X")


def _draw_camera_facing(layout, root):
    if CAMERA_FACING in root:
        layout.prop(root, '["' + CAMERA_FACING + '"]', text=CAMERA_FACING)
    elif can_upgrade_camera_facing(root):
        _action(layout, "补加镜头朝向开关", "CAMERA_FACING_UPGRADE")


def _draw_firework_controls(layout, root):
    from ..business.asset.asset_projectile_clock import cache_status

    # Root aliases can be driven. Edit the same native pose channel that
    # viewport handles, keyframes and existing animations already use.
    specs = json.loads(root.get("oxal_mc_studio_state_controls", "[]"))
    rails = {spec["property"]: spec.get("bone", "控制 · " + spec["label"]) for spec in specs}
    for spec in json.loads(root.get("骨骼控件", "[]")):
        for key in (spec["name"], *spec.get("keys", ())):
            rails.setdefault(key, spec["bone"])
    fields = json.loads(root.get("oxal_mc_studio_effect_fields", "[]"))
    master = root.pose.bones.get("总控制") if root.pose else None
    drawn = set()

    def field(section, key):
        if key in drawn:
            return
        bone_name = rails.get(key)
        bone = root.pose.bones.get(bone_name) if root.pose and bone_name else None
        if bone:
            asset_rail.draw(section, bone, key)
        elif master and key in master:
            section.prop(master, '["' + key + '"]', text=key)
        elif key in root:
            section.prop(root, '["' + key + '"]', text=key)
        drawn.add(key)

    is_item = root.get(IDENTIFIER) == "minecraft:firework_rocket"
    _draw_camera_facing(layout, root)
    launch = layout.column(align=True)
    launch.label(text="发射", icon="ORIENTATION_LOCAL")
    if is_item:
        field(launch, "阶段")
        if root.get("blockloom_firework_order"):
            launch.label(text="0 隐藏　1 投掷　2 发射")
            launch.label(text="3 爆炸　4 关闭")
        else:
            launch.label(text="0 隐藏　1 投掷　2 爆炸　3 关闭")
            if root.get("blockloom_firework_launch_schema"):
                launch.label(text="4 发射（旧阶段顺序）")
    else:
        field(launch, "升空高度")
    emitter = root.get("blockloom_firework_emitter")
    if isinstance(emitter, bpy.types.Object) and emitter.particle_systems:
        particle = emitter.particle_systems[0]
        launch.prop(particle.settings, "frame_start", text="起始帧")
        launch.prop(particle.settings, "frame_end", text="结束帧")
        launch.prop(particle.settings, "count", text="发射总数")
        if is_item and root.get("blockloom_firework_launch_schema") == 4:
            launch.label(text="修复生成结构可恢复 Blender 原生粒子", icon="INFO")
        else:
            launch.label(text="原生粒子：跳帧后无火星时，从缓存起始帧顺播", icon="INFO")
        if is_item and root.get("blockloom_firework_launch_schema") in {3, 4}:
            launch.label(text="切到爆炸时停止发射，现有拖尾自然消退")
    for key in ("发射粒子", "发射拖尾颜色", "发射粒子大小", "发射粒子速度", "发射粒子寿命"):
        field(launch, key)
    if root.pose and "发射拖尾方向" in root.pose.bones:
        launch.prop(root.pose.bones["发射拖尾方向"], "location", text="拖尾目标位置")
    explosion = layout.column(align=True)
    explosion.label(text="爆炸", icon="PARTICLES")
    for key in ("烟花形状", "粒子时长", "范围半径", "粒子大小", "烟花颜色",
                "烟花使用渐变", "烟花渐变色", "烟花闪烁", "烟花拖尾", "随机种子"):
        field(explosion, key)
        if key == "烟花形状" and key in root:
            from ..business.asset.asset_fireworks import SHAPES

            shape = min(len(SHAPES) - 1, max(0, round(root[key])))
            explosion.label(text="当前形状 · " + SHAPES[shape])
    for key in fields:
        field(explosion, key)
    if is_item and root.get("oxal_mc_studio_projectile_schema", 0) >= 3:
        status = cache_status(root)
        layout.label(text=status["label"], icon="CHECKMARK" if status["is_baked"] else "INFO")
        row = layout.row(align=True)
        _action(row, "烘焙爆炸缓存", "PROJECTILE_CACHE_BAKE", "REC")
        _action(row, "清除缓存", "PROJECTILE_CACHE_CLEAR", "X")
    if root.pose:
        _action(layout, "进入原生控件姿态模式", "POSE_CONTROLS", "POSE_HLT")


def _draw_particle_sources(layout, root):
    from ..business.asset.asset_particle_color import (
        COLOR_NAME,
        HEART,
        color_socket,
        needs_outline_repair,
        source_collection,
    )

    collection = source_collection(root)
    if collection is not None:
        layout.prop(collection, "hide_viewport", text="显示粒子源", invert_checkbox=True)
    socket = color_socket(root)
    if socket is not None:
        layout.prop(socket, "default_value", text=COLOR_NAME)
    if root.get(IDENTIFIER) == HEART and needs_outline_repair(collection):
        _action(layout, "修复 Cycles 粒子描边", "PARTICLE_OUTLINE_REPAIR", "TOOL_SETTINGS")


def draw(layout, context):
    state = getattr(context.window_manager, STATE_PROPERTY)
    layout.enabled = mutation_allowed()
    if not mutation_allowed():
        layout.label(text="渲染期间暂停资产修改", icon="LOCKED")
    status = assets.endpoint.state(context.scene.session_uid)
    from ..business.human.human_selection import armor_snapshot
    if armor_snapshot(context.scene, context.selected_objects) is not None:
        from ..module import human
        status = human.commands.state(context.scene.session_uid)
    if assets.endpoint.busy(context.scene.session_uid):
        layout.label(text="正在处理资产请求…", icon="TIME")
    elif status.message:
        layout.label(
            text=status.message, icon="CHECKMARK" if status.succeeded else "ERROR"
        )
    active = root_of(context.object)
    particle_active = active is not None and active.get(IDENTIFIER, "").startswith("oxal:")
    firework_item = active is not None and active.get(IDENTIFIER) == "minecraft:firework_rocket" and active.get("oxal_mc_studio_projectile_schema")
    library = _section(layout, state, "library_open")
    if library is not None:
        library.enabled = not assets.endpoint.busy(context.scene.session_uid)
        library.prop(state, "category")
        library.prop(state, "search")
        _action(library, "刷新资产目录 / 搜索", "CATALOG", "FILE_REFRESH")
        library.label(text=f"Java 26.4 Snapshot 5 · {state.total} 项匹配")
        if state.search.strip():
            library.label(text="全局搜索 · 跨全部分类", icon="VIEWZOOM")
        navigation = library.row(align=True)
        previous = navigation.row(align=True)
        previous.enabled = state.page > 0
        _action(previous, "上一页", "CATALOG_PAGE", "TRIA_LEFT").page_step = -1
        navigation.label(text=f"{state.page + 1} / {state.pages}")
        following = navigation.row(align=True)
        following.enabled = state.page + 1 < state.pages
        _action(following, "下一页", "CATALOG_PAGE", "TRIA_RIGHT").page_step = 1
        content = library.split(factor=.65)
        listing,actions = content.column(),content.column(align=True)
        listing.template_list("OXALMCSTUDIO_UL_assets","assets",state,"rows",state,"index",rows=8)
        actions.prop(state,"special",toggle=True)
        from ..business.asset import asset_mining

        mining = actions.column(align=True)
        mining.enabled = 0 <= state.index < len(state.rows) and state.rows[state.index].mining_supported
        mining.prop(state, "mining_cracks", text="添加裂纹", toggle=True)
        from ..business.asset.asset_targets import selected_targets
        current_targets = selected_targets(context)
        for destination,label,icon in (("ORIGIN","原点导入","WORLD"),("CURSOR","游标导入","PIVOT_CURSOR"),("SLOT","物品栏导入","SEQ_SEQUENCER"),("DISPLAY","展示位导入","IMAGE_DATA")):
            if destination in {"SLOT", "DISPLAY"} and destination not in current_targets:
                continue
            button = _action(actions,label,"IMPORT",icon)
            button.destination = destination
        if 0 <= state.index < len(state.rows):
            library.label(text=state.rows[state.index].identifier)
        if "DISPLAY" in current_targets and active is not None:
            library.label(text="展示目标："+active.name,icon="CONSTRAINT_BONE")
            library.prop(state,"display_slot")
            library.prop(state,"display_rotation")
        inventory_state = getattr(context.window_manager,"oxal_mc_studio_inventory_ui",None)
        if "SLOT" in current_targets and inventory_state is not None:
            library.prop(inventory_state,"slot",text="物品栏格子")
        if "SLOT" in current_targets or "DISPLAY" in current_targets:
            row = library.row(align=True)
            if "SLOT" in current_targets:
                row.prop(state,"quantity")
            row.prop(state,"replace_occupied")
        selected_id = state.rows[state.index].identifier if 0<=state.index<len(state.rows) else ""
        variant_id = state.variant_identifier or selected_id
        editing = active is not None and state.variant_instance == active[INSTANCE]
        choices = len(shape_choices(state, context)) > 1
        editor = library
        if state.variants or choices:
            editor = library.box()
            caption = "当前实例变体：" + active.name if editing and active is not None else "导入参数"
            editor.label(text=caption, icon="OPTIONS")
            if editing:
                editor.label(text="修改后自动应用", icon="CHECKMARK")
            if any(variant.key in {"half", "part"} and {item[0] for item in variant_items(variant, context)}
                   in ({"lower", "upper"}, {"head", "foot"}) for variant in state.variants):
                editor.prop(state, "complete_structure")
        if editing and active is not None and active[IDENTIFIER].endswith("_button"):
            editor.label(text="已做关键帧的通电状态仍由动画控制", icon="INFO")
        if selected_id.split(":")[-1] in {"spawner","trial_spawner"} or (active and active.get(IDENTIFIER,"").split(":")[-1] in {"spawner","trial_spawner"}):
            library.prop(state,"spawn_entity")
        if selected_id.split(":")[-1] in {"potion","splash_potion","lingering_potion","tipped_arrow","arrow"} or (active and active.get(IDENTIFIER,"").split(":")[-1] in {"potion","splash_potion","lingering_potion","tipped_arrow","arrow"}):
            library.prop(state,"potion_key")
            if active and active.get(IDENTIFIER,"").split(":")[-1] in {"potion","splash_potion","lingering_potion","tipped_arrow","arrow"}:
                _action(library,"应用药水预设","POTION","COLOR")
        banner_values = {v.key: v.value for v in state.variants if v.key.startswith("banner_")}
        young_pitcher = variant_id == "minecraft:pitcher_crop" and any(
            v.key == "age" and v.value in {"0", "1", "2"} for v in state.variants
        )
        for variant in state.variants:
            if young_pitcher and variant.key == "half":
                continue
            if variant.key.startswith("banner_") and variant.key != "banner_mode":
                if banner_values.get("banner_mode") == "ominous":
                    continue
                if (variant.key.startswith(("banner_pattern_", "banner_dye_"))
                        and int(variant.key.rsplit("_", 1)[1]) > int(banner_values.get("banner_layers") or 0)):
                    continue
            variant_row = editor.row()
            variant_row.enabled = not (
                state.complete_structure
                and variant.key in {"half", "part"}
                and {value[0] for value in variant_items(variant, context)}
                in ({"lower", "upper"}, {"head", "foot"})
            )
            variant_row.prop(
                variant, "value", text=stage_label(variant_id, variant.key) or _STATE_LABELS.get(variant.key, variant.key)
            )
        hint = _STAGE_HINTS.get(variant_id)
        if hint:
            editor.label(text=hint, icon="INFO")
        if choices:
            editor.prop(state, "shape_choice")
        if active is not None and not particle_active:
            library.label(text="当前实例：" + active.name)
            _draw_particle_sources(library, active)
            if active.get(asset_mining.OVERLAY):
                library.label(text="透明叠加层 · 在材质预览或渲染模式查看", icon="INFO")
            _action(library,"移除所选资产实例","REMOVE","TRASH")
            _action(library, "升级所选资产材质 / PBR", "PBR_UPGRADE", "MATERIAL")
            if active.get("oxal_mc_studio_slot_phase_schema") == 1:
                from ..business.asset.asset_slot_states import LABELS, PROPERTY
                index = max(0,min(len(LABELS)-1,round(float(active.get(PROPERTY,0)))))
                library.label(text="当前持物形态：" + LABELS[index])
                library.prop(state,"slot_phase")
                _action(library,"应用持物形态","SLOT_PHASE","FILE_REFRESH")
                library.prop(active,'["'+PROPERTY+'"]',text="阶段（可插帧）")
            control_owner = active if active.type == "ARMATURE" else active.get("oxal_mc_studio_control_rig",active)
            if asset_mining.supports_instance(active):
                if active.get(asset_mining.MARK):
                    pose = control_owner.pose.bones.get(asset_mining.BONE) if control_owner.pose else None
                    if pose is not None:
                        asset_rail.draw(library, pose, asset_mining.VALUE)
                        if asset_mining.BOTH in control_owner:
                            library.prop(control_owner, f'["{asset_mining.BOTH}"]')
                        if asset_mining.SIDE in control_owner:
                            label = "挖掘床头（关闭为床尾）" if active[IDENTIFIER].endswith("_bed") else "挖掘上半格（关闭为下半格）"
                            side = library.row()
                            side.enabled = not control_owner.get(asset_mining.BOTH, False)
                            side.prop(control_owner, f'["{asset_mining.SIDE}"]', text=label)
                        if (asset_mining.RAIL not in control_owner.data.bones
                                or (asset_mining.SIDE in control_owner and asset_mining.BOTH not in control_owner)):
                            _action(library, "更新挖掘控制器", "ADD_MINING", "FILE_REFRESH")
                else:
                    _action(library, "给所选方块添加挖掘裂纹", "ADD_MINING", "TEXTURE")
            from ..business.asset import asset_armor

            if asset_armor.PART in active:
                armor = library.box()
                armor.label(text="白珀盔甲设置", icon="MOD_CLOTH")
                prefix = asset_armor.PREFIX
                for prop, label in (("material", "材质"), ("pattern", "纹饰"),
                                    ("leather_color", "皮革颜色"), ("trim_color", "纹饰颜色"),
                                    ("3d", "3D 盔甲"), ("thickness", "厚度")):
                    if (prop == "leather_color" and active[prefix + "material"] != 0
                            or prop == "trim_color" and active[prefix + "pattern"] == 0
                            or prop == "thickness" and not active[prefix + "3d"]):
                        continue
                    armor.prop(active, '["' + prefix + prop + '"]', text=label)
            if active.get(IDENTIFIER, "").startswith("minecraft:") or active.get(IDENTIFIER) == "blockloom:ominous_banner":
                _action(library, "读取所选资产变体", "READ_VARIANT", "EYEDROPPER")
            if str(active.get(VERSION,"")) in {"1", "2"}:
                label = ("升级旧 Beta 实例" if str(active.get(VERSION)) == "1"
                         else "修复生成结构（保留动画）")
                _action(library, label, "REPAIR", "TOOL_SETTINGS")
            controls = {
                "jaw_open":"龙头下颚",
                "light_enabled": "灯光",
                "effect_strength": "特效强度",
                "smoke_enabled": "烟雾",
                "effect_speed": "特效速度",
                **CONTROL_LABELS,
            }
            if not firework_item:
                _draw_camera_facing(library, active)
            dynamic_specs = json.loads(control_owner.get("oxal_mc_studio_state_controls","[]"))
            dynamic_keys = {value for spec in dynamic_specs for value in (spec["key"],spec["property"])}
            for prop, label in controls.items():
                if prop in dynamic_keys:
                    continue
                if prop in control_owner:
                    specification = ALIASES.get(prop)
                    bone = (control_owner.pose.bones.get(control_bone_name(prop))
                            if specification is not None and control_owner.type == "ARMATURE"
                            else None)
                    if bone is not None:
                        asset_rail.draw(library, bone, label)
                    else:
                        library.prop(control_owner, '["' + prop + '"]', text=label)
            if firework_item:
                _draw_firework_controls(library, active)
            elif control_owner.type == "ARMATURE":
                for spec in dynamic_specs:
                    pose = control_owner.pose.bones.get(spec.get("bone","控制 · "+spec["label"]))
                    if pose is not None:
                        key = spec["property"].removeprefix("状态 · ")
                        asset_rail.draw(library, pose, stage_label(active[IDENTIFIER], key) or spec["label"])
                library.label(text="姿态模式可直接拖动原生骨骼控件",icon="POSE_HLT")
                _action(library,"进入原生控件姿态模式","POSE_CONTROLS","POSE_HLT")
            if "展示物品旋转" in active:
                library.prop(active,'["展示物品旋转"]',text="展示物旋转")
            if active.get(IDENTIFIER) == "minecraft:trident":
                _action(library,"预建本帧引雷","LIGHTNING","LIGHT")
            if active.get("oxal_mc_studio_native_book_schema"):
                library.prop(state, "book_target")
                row = library.row(align=True)
                _action(row, "绑定跟随目标", "BOOK_TARGET", "CONSTRAINT")
                _action(row, "解除跟随", "BOOK_TARGET_CLEAR", "X")
            if active.get("oxal_mc_studio_torch209_carrier") or active.get("oxal_mc_studio_brewing42_carrier") or active.get("oxal_mc_studio_native_playback_clock"):
                from ..business.asset.asset_extensions import particles_module
                particle_tool=particles_module(active)
                if particle_tool is not None:
                    try:
                        pending = particle_tool.pending(context.scene,active)
                    except (ValueError, TypeError, ReferenceError) as error:
                        library.label(text="粒子参数待修正：" + str(error),icon="ERROR")
                    else:
                        if pending:
                            library.label(text="时间轴或粒子参数已改变，请显式重建",icon="INFO")
                if active.get("oxal_mc_studio_native_playback_clock") and not (active.get("oxal_mc_studio_torch209_carrier") or active.get("oxal_mc_studio_brewing42_carrier")) and "粒子播放倍率" in active:
                    library.prop(active,'["粒子播放倍率"]',text="粒子播放倍率")
                elif "粒子种子" in active:
                    library.prop(active,'["粒子种子"]',text="粒子种子")
                _action(library,"重建时间轴粒子","PARTICLES_REBUILD","FILE_REFRESH")
            if active.get("oxal_mc_studio_projectile_schema") and not firework_item:
                if active.get("oxal_mc_studio_projectile_schema", 0) >= 3:
                    from ..business.asset.asset_projectile_clock import cache_status
                    library.label(text="阶段2触发并自动播放，阶段3关闭", icon="INFO")
                    try:
                        playback_cache = cache_status(active)
                    except (ValueError, TypeError, ReferenceError) as error:
                        library.label(text="播放缓存不可用：" + str(error), icon="ERROR")
                    else:
                        library.label(text=playback_cache["label"], icon="CHECKMARK" if playback_cache["is_baked"] else "INFO")
                        if playback_cache["is_baked"]:
                            library.label(text="修改控制器前先清除缓存")
                        else:
                            library.label(text="多次触发请为阶段控制器插帧")
                            library.label(text="再次触发：离开2并前进一帧")
                            library.label(text="同帧重试可清除缓存")
                        row = library.row(align=True)
                        _action(row, "烘焙播放缓存", "PROJECTILE_CACHE_BAKE", "REC")
                        _action(row, "清除缓存", "PROJECTILE_CACHE_CLEAR", "X")
                elif active.get(IDENTIFIER) not in {"minecraft:arrow","minecraft:spectral_arrow","minecraft:tipped_arrow"}:
                    library.label(text="修复此Beta实例后，阶段2可自动播放",icon="INFO")
                if active.get(IDENTIFIER) in {"minecraft:arrow","minecraft:spectral_arrow","minecraft:tipped_arrow"}:
                    from ..business.asset.asset_arrow_bake import ENABLED, status
                    library.label(text=status(active,context.scene),icon="INFO")
                    library.label(text="采样场景起止帧，固定一步一帧")
                    _action(library,"完成轨迹后重建飞行粒子","ARROW_BAKE","FILE_REFRESH")
                    if ENABLED in active:
                        library.prop(active,'["'+ENABLED+'"]',text="使用已烘焙粒子")
            if active.get(IDENTIFIER) == "minecraft:armor_stand" and control_owner.type == "ARMATURE":
                library.prop(state,"stand_pose")
                _action(library,"应用原生姿态","ARMOR_STAND_POSE","ARMATURE_DATA")
            native_sliders = {}
            if active.get("oxal_mc_studio_native_prefab"):
                from ..business.asset.asset_native_rigs import editable_fields
                native_sliders = editable_fields(active)
            shown_sliders = set()
            for field in (() if firework_item else json.loads(active.get("oxal_mc_studio_effect_fields","[]"))):
                if field == "命中帧" and active.get("oxal_mc_studio_projectile_schema"):
                    continue
                if field in active:
                    bone_name = native_sliders.get(field)
                    if bone_name and active.pose is not None and bone_name in active.pose.bones:
                        if bone_name not in shown_sliders:
                            asset_rail.draw(library, active.pose.bones[bone_name], field)
                            shown_sliders.add(bone_name)
                    else:
                        library.prop(active,'['+json.dumps(field,ensure_ascii=False)+']',text=field)
    from ..util.ownership import owns

    enchant_active = active if active is not None and owns(active, active) and owns(active, context.object) else None
    particles = _section(layout, state, "particle_open")
    if particles is not None:
        particles.prop(state, "particle_category")
        particles.prop(state, "particle_search")
        content = particles.split(factor=.65)
        listing, actions = content.column(), content.column(align=True)
        actions.prop(state, "particle_show_items", text="自带粒子物品", toggle=True)
        if state.particle_rows:
            listing.template_list("OXALMCSTUDIO_UL_assets", "particles", state, "particle_rows", state, "particle_index", rows=8)
            for destination, label, icon in (("ORIGIN", "原点导入", "WORLD"), ("CURSOR", "游标导入", "PIVOT_CURSOR")):
                _action(actions, label, "PARTICLE_IMPORT", icon).destination = destination
            selected_particle = state.particle_rows[state.particle_index]
            particle_icon = assets.display_icon(selected_particle.identifier, "particles")
            if particle_icon:
                actions.template_icon(icon_value=particle_icon, scale=3.0)
            chosen = selected_particle.identifier
            particles.label(text=chosen, translate=False)
            method = ("原版物品 · 连同物品导入" if chosen.startswith("minecraft:") else
                      "原生发射器升空 · 几何节点爆炸" if chosen == "oxal:fireworks" else
                      "原生粒子发生器" if chosen.startswith(("oxal:v14_", "oxal:java_")) or chosen == "oxal:spores" else "独立模型特效")
            particles.label(text=method)
        else:
            particles.label(text="没有匹配的粒子")
        if active is not None and (
            (particle_active and active.get("blockloom_firework_schema")) or (firework_item and library is None)
        ):
            particles.label(text=active.name)
            _draw_particle_sources(particles, active)
            _action(particles, "移除所选实例", "REMOVE", "TRASH")
            _draw_firework_controls(particles, active)
        elif active is not None and particle_active:
            particles.label(text=active.name)
            _draw_particle_sources(particles, active)
            _action(particles, "移除所选粒子实例", "REMOVE", "TRASH")
            _draw_camera_facing(particles, active)
            rails = {spec["name"]: spec["bone"] for spec in json.loads(active.get("骨骼控件", "[]"))}
            for field in json.loads(active.get("oxal_mc_studio_effect_fields", "[]")):
                if field in rails and active.pose:
                    asset_rail.draw(particles, active.pose.bones[rails[field]], field)
                elif active.pose and (master := active.pose.bones.get("总控制")) and field in master:
                    particles.prop(master, '["'+field+'"]', text=field)
                elif field in active:
                    particles.prop(active, '["'+field+'"]', text=field)
            if "blockloom_spore_mesh_radius" in active:
                particles.prop(active, '["范围半径"]', text="范围半径（米）")
                particles.prop(active, '["密度倍率"]', text="密度倍率")
                _action(particles, "应用范围与密度", "SPORE_RANGE", "FILE_REFRESH")
            for emitter in active.children_recursive:
                for system in emitter.particle_systems:
                    settings = system.settings
                    box = particles.column(align=True)
                    box.label(text=system.name)
                    box.prop(settings, "frame_start", text="发射起始帧")
                    box.prop(settings, "frame_end", text="发射结束帧")
                    if "blockloom_leaf_normal" in active:
                        row = box.row(align=True)
                        for key, label in (("normal", "普通树叶"), ("pale", "苍白树叶")):
                            _action(row, label, "PARTICLE_LEAF").destination = key
            if rails:
                _action(particles, "进入原生控件姿态模式", "POSE_CONTROLS", "POSE_HLT")
    creatures = _section(layout, state, "creature_open")
    if creatures is not None:
        draw_creatures(creatures, context)
    image = _section(layout, state, "image_open")
    if image is not None:
        image.prop(state, "image_kind", expand=True)
        if state.image_kind == "ITEM":
            image.prop(state, "image_depth")
        image.operator(
            "oxal_mc_studio.asset_file", text="导入 PNG 图片资产", icon="IMAGE_DATA"
        ).action = "IMAGE"
        image.label(text="动态贴图读取同名 .png.mcmeta")
    enchant = _section(layout, state, "enchant_open")
    if enchant is not None:
        row = enchant.row(align=True)
        _action(row, "一键附魔", "ENCHANT", "ADD")
        _action(row, "取消材质附魔" if enchant_active is not None else "取消附魔", "UNENCHANT", "LOOP_BACK")
        if (enchant_active is not None and enchant_active.type == "MESH"
                and enchant_active.get("oxal_mc_studio_geometry_kind") == "ITEM"):
            from ..business.asset.asset_enchantment import outline_needs_rebind

            needs_rebind = outline_needs_rebind(enchant_active)
            _action(enchant, "重新绑定并恢复描边" if needs_rebind else "添加 / 更新描边",
                    "ENCHANT_OUTLINE_REBIND", "FILE_REFRESH")
            if needs_rebind:
                enchant.label(text="旧描边绑定已失效，请点击上方恢复", icon="INFO")
        else:
            _action(enchant, "准备附魔描边", "ENCHANT_OUTLINE_PREPARE", "MOD_SOLIDIFY")
        from ..business.enchantment.enchantment_targets import pixel_geometry_allowed

        armor_item = enchant_active is not None and enchant_active.get("oxal_mc_studio_geometry_kind") == "ARMOR"
        if armor_item:
            _action(enchant, "准备盔甲像素格流光", "ENCHANT_PIXELS_PREPARE", "SHADING_RENDERED")
            enchant.label(text="3D 盔甲和厚度可在白珀盔甲设置中调整")
        geometry_allowed = enchant_active is not None and not armor_item and pixel_geometry_allowed(enchant_active)
        if geometry_allowed:
            enchant.prop(state, "relief_cell_size", slider=True)
            if enchant_active is not None and "glint_relief_cell_size" in enchant_active:
                n = enchant_active["glint_relief_cell_size"]
                enchant.label(text=f"当前凹凸每格 {n} × {n} 像素")
            _action(enchant, "准备像素3D凹凸", "ENCHANT_3D_PREPARE", "MOD_SOLIDIFY")
        rebuild_row = enchant.row()
        rebuild_row.enabled = enchant_active is not None and enchant_active.get(
            IDENTIFIER, ""
        ).startswith("minecraft:")
        _action(rebuild_row, "重建原版物品几何", "REBUILD", "FILE_REFRESH")
        from ..business.enchantment.enchantment_outline import (
            outline_prepared,
            prepared,
        )
        from .enchantment import draw_controls
        if enchant_active is not None:
            from ..business.enchantment.enchantment import PREFIX
            from ..business.enchantment.enchantment_targets import asset_meshes
            from ..business.outline.outline_solidify import prepared_sprite

            meshes = asset_meshes(enchant_active)
            stable_sprite = any(prepared_sprite(obj) for obj in meshes)
            pixel_materials = tuple({slot.material for obj in meshes for slot in obj.material_slots
                                     if slot.material is not None and slot.material.node_tree is not None
                                     and slot.material.node_tree.nodes.get(PREFIX + "Mix") is not None})
            draw_controls(enchant, enchant_active, prepared=any(prepared(obj) for obj in meshes), geometry_allowed=geometry_allowed,
                          outline_prepared=bool(meshes) and all(outline_prepared(obj) for obj in meshes),
                          stable_sprite=stable_sprite, pixel_materials=pixel_materials)
        else:
            from ..business.human.human import resolve_human
            from ..business.human.human_selection import armor_snapshot
            selection = armor_snapshot(context.scene, context.selected_objects)
            if selection is not None:
                human_root = resolve_human(context.scene, selection["instance_id"])
                from .enchantment import draw_armor_controls

                _action(enchant, "准备所选盔甲像素格流光", "ENCHANT_PIXELS_PREPARE", "SHADING_RENDERED")
                draw_armor_controls(enchant, human_root, selection["parts"])
            else:
                from .enchantment import draw_external

                draw_external(enchant, context)
        enchant.label(text="实例参数支持右键插入关键帧", icon="KEY_HLT")
    compositor = _section(layout, state, "compositor_open")
    if compositor is not None:
        draw_compositor(compositor, context.scene, section_state=state)
    packs = _section(layout, state, "packs_open")
    if packs is not None:
        packs.prop(state, "pbr_format")
        packs.template_list(
            "OXALMCSTUDIO_UL_assets", "packs", state, "packs", state, "pack_index", rows=4
        )
        packs.operator(
            "oxal_mc_studio.asset_file", text="ZIP 材质包入库", icon="ADD"
        ).action = "PACK_ADD"
        packs.prop(state, "future_pack")
        _action(packs, "应用后续导入设置", "PACK_FUTURE")
        _action(packs, "应用到选中资产", "PACK_APPLY", "FILE_REFRESH")
        _action(packs, "恢复选中资产原图", "PACK_RESTORE", "LOOP_BACK")
        _action(packs, "刷新资源包列表", "PACK_LIST", "FILE_REFRESH")
        _action(packs,"移除未使用的库包","PACK_REMOVE","TRASH")
        packs.label(
            text="后续导入："
            + ("材质包" if context.scene.get("oxal_mc_studio_future_pack") else "原版贴图")
        )
    layout.separator()
    _action(layout, "整理工程内插件着色器", "SHADER_LAYOUT", "NODETREE")



CLASSES = (
    OXALMCSTUDIO_PG_asset_row,
    OXALMCSTUDIO_PG_asset_variant,
    OXALMCSTUDIO_PG_assets_ui,
    OXALMCSTUDIO_UL_assets,
)
_registered_classes = []


def register():
    _creature_choices()
    _creature_categories()
    if _registered_classes:
        raise RuntimeError("资产 UI 已登记")
    try:
        for cls in CLASSES:
            if cls is OXALMCSTUDIO_PG_assets_ui:
                common.register_state(cls, STATE_PROPERTY)
            else:
                bpy.utils.register_class(cls)
            _registered_classes.append(cls)
    except Exception as error:
        try:
            unregister()
        except Exception as cleanup_error:
            logger.exception("Asset UI registration rollback failed")
            error.add_note(f"Asset UI cleanup failure: {type(cleanup_error).__name__}: {cleanup_error}")
        raise


def unregister():
    errors = []
    for cls in reversed(tuple(_registered_classes)):
        try:
            if cls is OXALMCSTUDIO_PG_assets_ui:
                common.unregister_state(cls, STATE_PROPERTY)
            else:
                bpy.utils.unregister_class(cls)
            _registered_classes.remove(cls)
        except Exception as error:
            logger.exception("Asset UI unregister failed: %s", cls.__name__)
            errors.append(error)
    if errors:
        raise ExceptionGroup("Asset UI unregister failed", errors)
