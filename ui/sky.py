"""Native sky controls backed by persistent scene inputs and deferred commands."""

from typing import TYPE_CHECKING, Any, ClassVar, Final, cast

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, StringProperty
from bpy.types import Context, Menu, Operator, PropertyGroup, Scene, UILayout

from ..business.sky import (
    sky_aurora_flow,
    sky_color,
    sky_inputs,
    sky_legacy,
    sky_motion,
    sky_runtime,
)
from ..business.sky.sky import (
    MODERN_VERSIONS,
    RESOURCE_VERSION,
    V6_SOURCE,
    WORLD_REFERENCE,
    cloud_view_needs_upgrade,
    controller_for,
    root_for,
    world_transition_available,
)
from ..business.sky.sky_modes import actual_structure
from ..business.sky.sky_schema import (
    AURORA_MOTION_ITEMS,
    AURORA_PATTERN_ITEMS,
    CLOUD_FADE_KEYS,
    DEFAULT_CLOUD_RANGE,
    NEUTRAL_COLOR,
    OPTIONAL_PARAMETERS,
    V6_PARAMETERS,
    V7_PARAMETERS,
    param_native,
)
from ..business.sky.sky_state import SLOTS, VALUES, effective_values
from ..business.sky.sky_visibility import REVISION as DISTANCE_REVISION
from ..core.runtime import mutation_allowed
from ..module import sky as sky_module
from ..util.resources import VERSION
from . import common

if TYPE_CHECKING:
    from bpy.stub_internal.rna_enums import OperatorReturnItems

STATE_PROPERTY: Final = "oxal_mc_studio_sky_ui"

FIELDS: Final[dict[str, tuple[str, bool | int | float | str | tuple[float, ...]]]] = {
    "presets_open": ("工程天空参数保存", False),
    "time_open": ("时间", False),
    "transition_open": ("日出 / 日落过渡时间", False),
    "celestial_open": ("太阳与月亮", False),
    "sun_open": ("太阳参数", False),
    "moon_open": ("月亮参数", False),
    "stars_open": ("星空", False),
    "milky_way_open": ("星河", False),
    "atmosphere_open": ("大气与天气", False),
    "aurora_open": ("极光", False),
    "volume_open": ("体积雾", False),
    "fog_open": ("天空雾参数", False),
    "tyndall_open": ("丁达尔雾参数", False),
    "cloud_open": ("云", False),
    "cloud_lighting_open": ("云光照", False),
    "cloud_range_open": ("云范围与阴影", False),
    "cloud_blocky_open": ("方块棉花糖云参数", False),
    "cloud_anime_open": ("动漫云参数", False),
    **{key: (caption, default) for key, (caption, default, _native) in (
        V6_PARAMETERS | V7_PARAMETERS | OPTIONAL_PARAMETERS
    ).items()},
    "preset_keyframes": ("关键帧自动切换", False),
    "preset_slot": ("保存值", 1),
    "time": ("时间", 8.0),
    "auto_time": ("自动时间", False),
    "start_time": ("起始时间", 8.0),
    "frames_per_hour": ("每小时帧数", 100.0),
    "sunrise_start": ("日出开始时间", 5.0),
    "sunrise_end": ("日出完成时间", 8.0),
    "sunset_start": ("日落开始时间", 18.0),
    "night_start": ("夜晚完成过渡时间", 20.0),
    "azimuth": ("天体方位（太阳/月亮）", 0.0),
    "celestial_3d": ("使用3D日月贴图", False),
    "celestial_rotation": ("旋转日月", True),
    "sun_energy": ("日光强度", 6.5),
    "ambient_energy": ("环境强度", 0.8),
    "sun_size": ("太阳画面大小", 1.0),
    "sun_brightness": ("太阳贴图亮度", 6.0),
    "sun_saturation": ("日光饱和度", 1.0),
    "sun_color": ("太阳贴图颜色", NEUTRAL_COLOR),
    "sun_light_color": ("日光颜色", NEUTRAL_COLOR),
    "day_color": ("白天天空颜色", NEUTRAL_COLOR),
    "day_saturation": ("白天天空饱和度", 1.0),
    "sun_fade": ("太阳渐显开始", 5.5),
    "sun_transition": ("太阳过渡时长", 2.0),
    "moon_energy": ("月光强度", 0.8),
    "moon_phase": ("月相", 4),
    "moon_brightness": ("月亮贴图亮度", 6.0),
    "moon_size": ("月亮大小", 1.0),
    "night_ambient": ("月夜环境光", 0.08),
    "moon_saturation": ("月光饱和度", 1.0),
    "moon_color": ("月亮贴图颜色", NEUTRAL_COLOR),
    "moon_light_color": ("月光颜色", NEUTRAL_COLOR),
    "night_color": ("夜晚天空颜色", NEUTRAL_COLOR),
    "night_saturation": ("夜晚天空饱和度", 1.0),
    "moon_temperature": ("月光冷暖", 0.25),
    "moon_softness": ("月光柔和", 0.1),
    "moon_fade": ("月亮渐显开始", 17.5),
    "moon_transition": ("月亮过渡时长", 2.0),
    "stars_enabled": ("星空开关", True),
    "stars_brightness": ("星空亮度", 3.0),
    "stars_density": ("星空密度", 85.0),
    "stars_size": ("星点大小", 0.085),
    "stars_fade": ("星空渐显开始", 18.0),
    "stars_transition": ("星空过渡时长", 2.0),
    "stars_speed": ("星空时间速度", 0.2),
    "stars_direction": ("星空旋转方向", 0.0),
    "fog_enabled": ("启用天空雾", True),
    "fog_distance": ("起始距离", 130.0),
    "fog_transition": ("过渡距离", 150.0),
    "fog_density": ("纹理浓度", 0.35),
    "fog_base": ("基础浓度", 0.0),
    "fog_gradient": ("雾渐变高度", 500.0),
    "fog_bottom": ("底部高度", 0.0),
    "fog_scattering": ("散射方向", 0.25),
    "fog_eevee": ("Eevee倍率", 1.0),
    "tyndall_enabled": ("启用丁达尔雾", True),
    "tyndall_density": ("浓度", 0.0008),
    "tyndall_night": ("夜晚密度倍率", 0.5),
    "tyndall_scattering": ("散射方向", 0.72),
    "tyndall_range": ("范围", 734.46),
    "tyndall_height": ("高度", 150.0),
    "tyndall_bottom": ("底部高度", 0.0),
    "tyndall_eevee": ("Eevee倍率", 1.0),
    "tyndall_cycles": ("Cycles倍率", 1.0),
    "cloud_light": ("启用云光照", True),
    "cloud_advanced": ("启用Eevee高级云光照", False),
    "cloud_shadow": ("启用云阴影", False),
    "cloud_light_auto": ("云光照自动过渡", True),
    "cloud_shadow_auto": ("云光照阴影自动跟随高级模式", True),
    "cloud_light_shadow": ("云光照阴影（手动）", False),
    "cloud_day_energy": ("云光照日间强度", 3.5),
    "cloud_night_energy": ("云光照夜间强度", 1.0),
    "cloud_day_angle": ("云光照日间角度", 60.0),
    "cloud_night_angle": ("云光照夜间角度", -60.0),
    "cloud_sunrise": ("日出过渡倍率", 2.0),
    "cloud_sunset": ("日落过渡倍率", 4.0),
    "cloud_moving": ("自动云移动", False),
    "cloud_height": ("云高度", 50.0),
    "cloud_rotation": ("云旋转角度", 0.0),
    "cloud_distance": ("云距离（N×N）", DEFAULT_CLOUD_RANGE),
    "cloud_shadow_distance": ("云阴影距离（N×N）", DEFAULT_CLOUD_RANGE),
    "cloud_speed": ("基础速度", 50.0),
    "cloud_speed_mode": ("速度模式", "SAME"),
    "cloud_offset": ("手动云位移", 0.0),
}


FIELDS.update(
    {
        "cloud_enabled": ("启用云", True),
        "fog_height": ("高度", 500.0),
        "fog_range": ("覆盖范围", 1024.0),
    }
)
SHORT = {
    "start_time": "起始",
    "frames_per_hour": "帧/时",
    "stars_brightness": "亮度",
    "stars_density": "密度",
    "stars_size": "大小",
    "stars_speed": "速度",
    "stars_direction": "方向",
    "stars_fade": "渐显",
    "stars_transition": "时长",
    "fog_density": "纹理",
    "fog_base": "浓度",
    "fog_bottom": "底部高度",
    "tyndall_bottom": "底部高度",
    "cloud_height": "高度",
    "cloud_rotation": "旋转",
    "cloud_distance": "云 N×N",
    "cloud_shadow_distance": "阴影 N×N",
}
FULL = {
    "stars_enabled",
    "fog_gradient",
    "fog_scattering",
    "fog_eevee",
    "tyndall_night",
    "tyndall_scattering",
    "tyndall_eevee",
    "tyndall_cycles",
    "sunrise_start",
    "sunrise_end",
    "fog_distance",
    "fog_transition",
}


class OXALMCSTUDIO_PG_sky_preset_item(PropertyGroup):
    label: StringProperty(options={"SKIP_SAVE"})
    filename: StringProperty(options={"SKIP_SAVE"})


class OXALMCSTUDIO_PG_sky_ui(PropertyGroup):
    """Only folds, library rows and selection are transient."""


OXALMCSTUDIO_PG_sky_ui.__annotations__ = common.annotations(
    {k: v for k, v in FIELDS.items() if k.endswith("_open")}
)
OXALMCSTUDIO_PG_sky_ui.__annotations__["items"] = CollectionProperty(
    type=OXALMCSTUDIO_PG_sky_preset_item, options={"SKIP_SAVE"}
)


class _SkyUI(common.UI):
    def __init__(self, context, state, folds):
        super().__init__(context, state, FIELDS, SHORT, FULL)
        self.folds = folds
        self.on_demand = False

    def prop(self, layout, name, *args, **kwargs):
        if self.on_demand and name == "preset_keyframes":
            active = getattr(self.context.scene, VALUES).preset_keyframes
            _switch(layout, name, FIELDS[name][0], active, icon="KEYINGSET")
            return
        if self.on_demand and not getattr(self.context.scene, VALUES).preset_keyframes:
            if name == "aurora_motion":
                for _identifier, label, _hint, value in AURORA_MOTION_ITEMS:
                    _switch(layout, f"{name}/{value}", label, self.state.aurora_motion == value)
                return
            if name in sky_runtime.SWITCHES or name == "aurora_flow_enabled":
                label = kwargs.get("text", args[0] if args else FIELDS[name][0])
                _switch(layout, name, label, getattr(self.state, name), icon=kwargs.get("icon", "NONE"))
                return
        previous = self.state
        if name in {"preset_slot", "preset_keyframes", "cloud_distance", "cloud_shadow_distance"}:
            self.state = getattr(self.context.scene, VALUES)
        try:
            index = sky_inputs.group_index(self.state)
            field = sky_inputs.key(name, index)
            if field in self.context.scene and name not in {"cloud_distance","cloud_shadow_distance"}:
                text = kwargs.pop("text",args[0] if args else FIELDS[name][0])
                value = getattr(self.state,name)
                slider = kwargs.pop("slider",isinstance(value,(int,float)) and not isinstance(value,bool))
                if kwargs.get("expand") and text == "":
                    layout.prop(self.context.scene,sky_inputs.path(name,index),slider=slider,**kwargs)
                else:
                    layout.prop(self.context.scene,sky_inputs.path(name,index),text=text,slider=slider,**kwargs)
                return
            return super().prop(layout, name, *args, **kwargs)
        finally:
            self.state = previous

    def section(self, layout, name, icon="NONE"):
        box = layout.box()
        box.prop(self.folds, name, text=FIELDS[name][0], icon=icon, emboss=False)
        return box if getattr(self.folds, name) else None

    def fade_distance(self, layout, key):
        value = getattr(self.state, key)
        label = "淡出距离（米）" if value > 0 else "淡出距离（0 默认）"
        self.prop(layout, key, text=label)
        if value <= 0:
            return
        space = self.context.space_data
        region = getattr(space, "region_3d", None)
        using_camera = getattr(region, "view_perspective", None) == "CAMERA"
        camera = getattr(space, "camera", None) or cast(Scene, self.context.scene).camera
        source = getattr(camera, "data", None) if using_camera else space
        clip = getattr(source, "clip_end", None)
        if clip is not None and value > clip:
            view = "相机" if using_camera else "视图"
            self.note(layout, f"超出{view}裁剪终点 {clip:g} 米", "INFO")


def _action(layout, label, action, icon="NONE"):
    item = layout.operator("oxal_mc_studio.sky_command", text=label, icon=cast(Any, icon))
    item.action = action


def _switch(layout, key, label, active, icon="NONE"):
    item = layout.operator("oxal_mc_studio.sky_command", text=label, icon=cast(Any, icon), depress=bool(active))
    item.action = "runtime/" + key


def _mode(layout, label, mode, active: Any = False):
    layout.operator_context = "INVOKE_DEFAULT"
    item = layout.operator("oxal_mc_studio.sky_cloud_mode", text=label, depress=bool(active))
    item.mode = mode


CLOUD_TYPE_OPTIONS = (
    ("原版云", "ORIGINAL"),
    ("EEVEE 柔光云", "SOFT"),
    ("方块棉花糖云", "BLOCKY"),
    ("动漫云", "ANIME"),
)

_BLOCKY_FOLLOW = {
    "blocky_upper_coverage": "blocky_coverage",
    "blocky_upper_softness": "blocky_softness",
}
_BLOCKY_LAYERS = (
    ("一云层", ("blocky_lower_scale", "blocky_style", "blocky_coverage",
               "blocky_thickness", "blocky_softness", "blocky_lower_opacity")),
    ("二云层", ("blocky_upper_scale", "blocky_upper_style", "blocky_upper_coverage",
               "blocky_upper_thickness", "blocky_upper_softness", "blocky_upper_opacity")),
)


class OXALMCSTUDIO_OT_sky_blocky_follow(Operator):
    bl_idname = "oxal_mc_studio.sky_blocky_follow"
    bl_label = "切换二云层跟随"
    bl_description = "在跟随一云层与独立调节之间切换"
    bl_options: ClassVar[Any] = {"INTERNAL", "UNDO"}

    field: EnumProperty(items=[(name, FIELDS[name][0], "") for name in _BLOCKY_FOLLOW])
    keyframe: BoolProperty(default=False, options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context: Context):
        scene = cast(Scene | None, context.scene)
        return bool(scene and not (scene.library or scene.override_library)
                    and mutation_allowed() and not sky_module.busy(scene.session_uid))

    def execute(self, context: Context) -> "set[OperatorReturnItems]":
        scene = cast(Scene, context.scene)
        state = effective_values(scene)
        index = sky_inputs.group_index(state)
        field = sky_inputs.key(self.field, index)
        path = sky_inputs.path(self.field, index)
        if field not in scene:
            return {"CANCELLED"}
        animation = scene.animation_data
        if animation and any(curve.data_path == path for curve in animation.drivers):
            self.report({"WARNING"}, "该参数由驱动器控制")
            return {"CANCELLED"}
        before = scene[field]
        if not self.keyframe:
            scene[field] = float(getattr(state, _BLOCKY_FOLLOW[self.field])) if before < 0 else -1.0
        try:
            if (self.keyframe or scene.tool_settings.use_keyframe_insert_auto) and not scene.keyframe_insert(
                path,
            ):
                raise RuntimeError("当前无法插入关键帧")
        except RuntimeError as error:
            scene[field] = before
            self.report({"WARNING"}, str(error))
            return {"CANCELLED"}
        scene.update_tag()
        return {"FINISHED"}


def _blocky_layer_controls(options, ui, values):
    stacked = not ui.wide(13)
    index = sky_inputs.group_index(values)
    if sky_inputs.key("blocky_extent", index) in ui.context.scene:
        ui.prop(options, "blocky_extent", slider=False)
    for title, fields in _BLOCKY_LAYERS:
        layer = options.box()
        layer.label(text=title)
        for name in fields:
            label = "不透明度" if name == "blocky_upper_opacity" else FIELDS[name][0]
            parameter = layer.column(align=True)
            if stacked:
                parameter.label(text=label)
            caption = "" if stacked else label
            if name not in _BLOCKY_FOLLOW:
                ui.prop(parameter, name, text=caption)
                continue
            field = sky_inputs.key(name, index)
            row = parameter.row(align=True)
            row.enabled = field in ui.context.scene
            if getattr(values, name) < 0:
                follow_caption = "跟随一层" if stacked else f"{label} · 跟随一层"
                row.operator(OXALMCSTUDIO_OT_sky_blocky_follow.bl_idname, text=follow_caption,
                             icon="LINKED", depress=True).field = name
                key = row.operator(OXALMCSTUDIO_OT_sky_blocky_follow.bl_idname, text="", icon="KEY_HLT")
                key.field = name
                key.keyframe = True
            else:
                ui.prop(row, name, text=caption)
                row.operator(OXALMCSTUDIO_OT_sky_blocky_follow.bl_idname, text="", icon="UNLINKED").field = name


class OXALMCSTUDIO_MT_sky_cloud_type(Menu):
    bl_idname = "OXALMCSTUDIO_MT_sky_cloud_type"
    bl_label = "云类型"

    def draw(self, context: Context):
        layout = cast(UILayout, self.layout)
        layout.operator_context = "INVOKE_DEFAULT"
        scene = cast(Scene, context.scene)
        root = root_for(scene)
        if root is None or root.get(VERSION) != RESOURCE_VERSION:
            return
        cloud_type = actual_structure(controller_for(root)).get("cloud_type", 0)
        for index, (label, intent) in enumerate(CLOUD_TYPE_OPTIONS):
            item = layout.operator("oxal_mc_studio.sky_cloud_mode", text=label,
                                   icon="RADIOBUT_ON" if index == cloud_type else "RADIOBUT_OFF")
            item.mode = intent


def _aurora_pattern(ui, layout, effective):
    scene = ui.context.scene
    index = sky_inputs.group_index(effective)
    path = sky_inputs.path("aurora_pattern", index)
    # Show only the four editable modes. Legacy curves remain live until the user changes mode.
    cells = layout.column(align=True)
    row = cells.row(align=True)
    for identifier, label, _hint, code in AURORA_PATTERN_ITEMS[:4]:
        if code == 2 and ui.units() < 12:
            row = cells.row(align=True)
        if ui.on_demand and not getattr(scene, VALUES).preset_keyframes:
            _switch(row, f"aurora_pattern/{code}", label, effective.aurora_pattern == code)
        else:
            row.prop_enum(scene, path, identifier, text=label)
    pattern = effective.aurora_pattern
    if pattern == 4:
        ui.note(layout, "沿用旧版联动关键帧，选择移动方式可分开控制。", "INFO")
        ui.prop(layout, "aurora_flow_enabled", text="旧版本体流动与光束")
    else:
        ui.prop(layout, "aurora_beams", text="启用光束效果", toggle=True)
    if pattern in (1, 3, 4):
        ui.prop(layout, "aurora_speed", text="循环幅度")
    if pattern in (2, 3):
        ui.prop(layout, "aurora_fold_strength")


def _aurora_controls(ui, atmosphere, effective, *, has_motion, has_flow, has_style, has_distances, hour):
    aurora = ui.section(atmosphere, "aurora_open", "MOD_WAVE")
    if aurora is None:
        return
    mode = effective.aurora_motion if has_motion else 0
    switches = aurora.row(align=True)
    ui.prop(switches, "aurora_enabled")
    if mode:
        ui.prop(switches, "aurora_follow_day")
    if not effective.aurora_enabled:
        return
    ui.fields(aurora, "aurora_strength", "aurora_brightness", "aurora_blocky", "aurora_voxel_density")
    if has_style:
        ui.prop(aurora, "aurora_seed")
        _aurora_pattern(ui, aurora, effective)
    else:
        ui.fields(aurora, "aurora_seed", "aurora_speed")
    if has_motion and (not has_style or effective.aurora_pattern != 0):
        ui.prop(aurora.row(align=True), "aurora_motion", text="", expand=True, slider=False)
        if mode == 1:
            ui.prop(aurora, "aurora_period")
        if mode:
            ui.prop(aurora, "aurora_phase", text="起始相位（°）" if mode == 1 else "极光相位（°）")
    if mode and effective.aurora_follow_day and abs(hour % 24 - 12) <= effective.aurora_fade - 12:
        ui.note(aurora, "当前极光已隐去，取消随昼夜显隐可预览。", "INFO")
    if has_flow and not has_style:
        ui.prop(aurora, "aurora_flow_enabled")
    if not mode or effective.aurora_follow_day:
        ui.fields(aurora, "aurora_fade", "aurora_transition")
    if has_distances:
        ui.fade_distance(aurora, "aurora_fade_distance")
    ui.paired(aurora, ("aurora_color_bottom", "底色"), ("aurora_color_top", "顶色"))


def _legacy_controls(box, ui, scene, controller, owner):
    standalone_v6 = bool(controller.get(V6_SOURCE))
    native_version = RESOURCE_VERSION if "10·24_云类型" in controller else "6"
    heading = f"天空 v{native_version} · 原工程参数" if standalone_v6 else "旧版天空 · 原工程参数"
    box.label(text=heading, icon="WORLD")
    if not standalone_v6 or native_version == "6":
        _action(box, f"一键升级到最新天空 (v{RESOURCE_VERSION})", "upgrade_sky", "FILE_REFRESH")
    if owner == controller and (controller.library or controller.override_library or
                                tuple(controller.users_scene) != (scene,)):
        ui.note(box, "此天空控制器为共享或关联数据，参数只读。", "INFO")
        box.enabled = False
    sections = (
        ("time_open", "TIME", ("auto_time", "time", "start_time", "frames_per_hour")),
        ("sun_open", "LIGHT_SUN", ("azimuth", "orbit_tilt", "sun_energy", "ambient_energy", "sun_size",
                                   "sun_brightness", "sun_saturation", "day_saturation")),
        ("moon_open", "LIGHT_AREA", ("moon_phase", "moon_energy", "night_ambient", "moon_size",
                                     "moon_brightness", "moon_temperature", "moon_saturation", "night_saturation")),
    )

    def fields(controls, names):
        if controls is None:
            return
        for field in names:
            path = sky_legacy.input_path(owner, field)
            if path is not None:
                controls.prop(owner, path, text=FIELDS[field][0])

    for section, icon, names in sections:
        fields(ui.section(box, section, icon), names)
    atmosphere = ui.section(box, "atmosphere_open", "LIGHT_SUN")
    if atmosphere is not None:
        if standalone_v6:
            fields(atmosphere, ("oklch_strength", "overcast", "rain", "halo_enabled",
                                "sun_halo_strength", "moon_halo_strength"))
        fields(ui.section(atmosphere, "stars_open", "WORLD"),
               ("stars_enabled", "stars_brightness", "stars_density", "stars_size"))
        if standalone_v6:
            aurora = ui.section(atmosphere, "aurora_open", "MOD_WAVE")
            if aurora is not None:
                switches = aurora.row(align=True)
                fields(switches, ("aurora_enabled",))
                if controller.get(param_native(controller, "aurora_motion"), 0):
                    fields(switches, ("aurora_follow_day",))
            fields(aurora,
                   ("aurora_strength", "aurora_brightness", "aurora_blocky", "aurora_voxel_density",
                    "aurora_seed", "aurora_motion", "aurora_period", "aurora_phase"))
            if param_native(controller, "aurora_pattern") in controller:
                fields(aurora, ("aurora_pattern", "aurora_speed", "aurora_fold_strength", "aurora_beams"))
            else:
                fields(aurora, ("aurora_speed", "aurora_flow_enabled"))
            fields(aurora, ("aurora_fade", "aurora_transition", "aurora_fade_distance"))
    if standalone_v6 and sky_legacy.input_path(owner, "original_fade_distance") is not None:
        fields(ui.section(box, "cloud_open", "PARTICLES"), CLOUD_FADE_KEYS.values())
    fields(ui.section(box, "volume_open", "VOLUME_DATA"),
           ("fog_enabled", "fog_base", "fog_density", "fog_distance", "fog_transition"))


def draw(layout: UILayout, context: Context):
    folds = getattr(context.window_manager, STATE_PROPERTY)
    scene = cast(Scene, context.scene)
    box = layout.box()
    box.enabled = mutation_allowed() and not sky_module.busy(scene.session_uid)
    try:
        legacy = sky_legacy.active_controls(scene)
    except ValueError as exc:
        _SkyUI(context, None, folds).note(layout, str(exc), "ERROR")
        return
    if legacy is not None:
        _, controller, owner = legacy
        _legacy_controls(box, _SkyUI(context, owner, folds), scene, controller, owner)
        return
    state = getattr(scene, VALUES)
    effective = effective_values(scene)
    ui = _SkyUI(context, effective, folds)
    needs_activation = False
    root = None
    controller = None
    structure = None
    try:
        root = root_for(scene)
        if root is not None:
            controller = controller_for(root)
            if root.get(VERSION) in MODERN_VERSIONS:
                structure = actual_structure(controller)
        needs_activation = sky_module.needs_activation(scene)
    except ValueError as exc:
        box.enabled = False
        ui.note(layout, str(exc), "ERROR")
    load_row = box.row()
    load_row.enabled = not sky_module.busy()
    load_row.operator("oxal_mc_studio.load_sky", text="加载 / 激活 OXAL 天空", icon="IMPORT")
    if needs_activation:
        ui.note(box, "当前 World 或参数绑定未激活，请点击加载/激活", "ERROR")
    needs_upgrade = (
        root is not None
        and controller is not None
        and (
            root.get(VERSION) != RESOURCE_VERSION
            or param_native(controller, "blocky_lower_opacity") not in controller
            or cloud_view_needs_upgrade(root)
            or not controller.get(sky_color.MARKER)
            or not controller.get(sky_color.CELESTIAL_MARKER)
        )
    )
    has_distances = root is not None and DISTANCE_REVISION in root and controller is not None
    can_manage = not needs_activation and not needs_upgrade and sky_runtime.available(root, controller)
    ui.on_demand = can_manage and sky_runtime.managed(root)
    if needs_upgrade:
        if (controller is not None and param_native(controller, "aurora_flow_enabled") in controller
                and sky_aurora_flow.needs_upgrade(root)):
            ui.note(box, "升级后可分别控制循环移动、本体移动和光束效果。", "INFO")
        else:
            ui.note(box, f"检测到旧版天空或未启用完整色盘，可一键升级至最新 v{RESOURCE_VERSION}。", "INFO")
        _action(box, f"一键升级到最新天空 (v{RESOURCE_VERSION})", "upgrade_sky", "FILE_REFRESH")
    elif can_manage and world_transition_available(root):
        _action(box, "优化 World 播放", "upgrade_sky", "FILE_REFRESH")
    elif can_manage and root is not None and controller is not None:
        playback = sky_motion.offer(root, controller)
        if playback == "restore_motion":
            _action(box, "恢复控制器原动作", playback, "LOOP_BACK")
        elif playback:
            if controller.animation_data and controller.animation_data.action:
                ui.note(box, "分离天空控制器的变换，保留原动作，可恢复。", "INFO")
            _action(box, "优化天空播放", playback, "MODIFIER")
    if root is not None and root.get(VERSION) not in MODERN_VERSIONS:
        ui.note(box, "旧版天空可继续调整基本参数。修复后可使用新版云模式。", "INFO")
        _mode(box, "修复已有 Beta 天空", "REPAIR")
    elif root is not None:
        _mode(box, "检查 / 修复已加载天空", "REPAIR")
    shading = getattr(getattr(context, "space_data", None), "shading", None)
    if shading is not None and shading.type == "MATERIAL" and not shading.use_scene_world:
        ui.note(box, "材质预览尚未使用场景 World，无法显示此天空。", "INFO")
        box.prop(shading, "use_scene_world", text="材质预览使用场景 World")
    elif shading is not None and shading.type == "RENDERED" and not shading.use_scene_world_render:
        ui.note(box, "渲染预览尚未使用场景 World，无法显示此天空。", "INFO")
        box.prop(shading, "use_scene_world_render", text="渲染预览使用场景 World")
    if effective != state:
        ui.note(box, f"正在编辑有效保存值 {state.preset_slot}；云模式及范围为全局结构。", "BOOKMARKS")
    if sky_module.busy():
        ui.note(box, "正在加载天空…", "TIME")
    else:
        for endpoint in (sky_module.endpoint, sky_module.commands):
            status = endpoint.state(scene.session_uid)
            if status.message:
                ui.note(
                    box, status.message, "CHECKMARK" if status.succeeded else "ERROR"
                )
    actions = box.row(align=True) if ui.wide() else box.column(align=True)
    _action(actions, "辉光", "glow", "NODE_COMPOSITING")
    _action(actions, "恢复默认", "reset", "LOOP_BACK")
    _action(box, "删除天空", "remove", "TRASH")
    if can_manage:
        modes = box.row(align=True) if ui.wide() else box.column(align=True)
        _switch(modes, "policy/1", "按需加载", ui.on_demand)
        _switch(modes, "policy/0", "完整加载", not ui.on_demand)
        if not ui.on_demand:
            hint = "关闭特效仍保留资源\n极光等开关可插帧"
        elif state.preset_keyframes:
            hint = "已开启预设自动切换\n暂时保留完整资源"
        else:
            hint = "关闭特效时释放资源\n极光等开关不能插帧"
        info = box.row(align=True)
        info.label(text="", icon="INFO")
        ui.note(info.column(align=True), hint)

    library = box.box()
    library.label(text="天空预设库 · .oxalsky", icon="WORLD")
    library.operator(
        "oxal_mc_studio.sky_library", text="刷新预设库", icon="FILE_REFRESH"
    ).action = "refresh"
    row = library.row()
    ui.listing(row.column(), folds, "sky_presets", rows=4)
    buttons = row.column(align=True)
    for text, icon in (
        ("导入", "IMPORT"),
        ("导出", "EXPORT"),
        ("应用", "CHECKMARK"),
        ("删除", "TRASH"),
    ):
        if text in {"导入", "导出"}:
            operation = buttons.operator(
                "oxal_mc_studio.sky_preset_file", text=text, icon=cast(Any, icon)
            )
            operation.action = "import_preset" if text == "导入" else "export_preset"
        else:
            operation = buttons.operator(
                "oxal_mc_studio.sky_library", text=text, icon=cast(Any, icon)
            )
            operation.action = "apply_preset" if text == "应用" else "delete_preset"

    presets = ui.section(box, "presets_open", "BOOKMARKS")
    if presets is not None:
        ui.prop(presets, "preset_keyframes", icon="KEYINGSET")
        ui.prop(presets, "preset_slot")
        slots = getattr(scene, SLOTS)
        filled = len(slots) >= state.preset_slot and slots[state.preset_slot - 1].filled
        ui.note(
            presets,
            f"保存值 {state.preset_slot}：{'已保存' if filled else '空'}",
            "BOOKMARKS",
        )
        _action(presets, "保存当前有效参数", "save_slot", "ADD")
        _action(presets, "读取当前保存值", "apply_slot", "IMPORT")
        _action(presets, "清除当前保存值", "clear_slot", "TRASH")
        _action(presets, "插入切换关键帧", "key_slot", "KEY_HLT")
        ui.note(
            presets,
            "自动切换使用恒定插值；云结构不参与逐帧切换，手动读取预设时应用。",
        )

    time = ui.section(box, "time_open", "TIME")
    clock = effective
    hour = (
        (
            clock.start_time
            + (scene.frame_current - scene.frame_start) / max(clock.frames_per_hour, 1)
        )
        % 24
        if clock.auto_time
        else clock.time
    )
    is_day = 6 <= hour % 24 < 18
    if time is not None:
        ui.note(
            time,
            f"{'白天' if is_day else '夜晚'}设置（{hour % 24:.2f} 时）",
            "LIGHT_SUN" if is_day else "LIGHT_AREA",
        )
        ui.prop(time, "auto_time", icon="PLAY", toggle=True)
        if effective.auto_time:
            ui.fields(time, "start_time", "frames_per_hour")
        else:
            ui.prop(time, "time")
        transition = ui.section(time, "transition_open", "TIME")
        if transition is not None:
            ui.fields(
                transition,
                "sunrise_start",
                "sunrise_end",
                "sunset_start",
                "night_start",
            )

    celestial = ui.section(box, "celestial_open", "WORLD")
    has_atmosphere = root is None or root.get(VERSION) in {"6", RESOURCE_VERSION}
    has_cloud_styles = root is not None and root.get(VERSION) == RESOURCE_VERSION
    if celestial is not None:
        ui.prop(celestial, "azimuth")
        if has_atmosphere:
            ui.prop(celestial, "orbit_tilt")
        ui.prop(celestial, "celestial_3d", icon="IMAGE_DATA")
        ui.prop(celestial, "celestial_rotation", icon="GESTURE_ROTATE")
        settings = ui.section(
            celestial,
            "sun_open" if is_day else "moon_open",
            "LIGHT_SUN" if is_day else "LIGHT_AREA",
        )
        if settings is not None:
            if is_day:
                rows = (
                    (("sun_energy", "日光强度"), ("ambient_energy", "环境强度")),
                    (("sun_size", "贴图大小"), ("sun_brightness", "贴图亮度")),
                    (("sun_fade", "渐显开始"), ("sun_transition", "过渡时长")),
                )
            else:
                ui.prop(settings, "moon_phase")
                rows = (
                    (("moon_energy", "月光强度"), ("night_ambient", "环境强度")),
                    (("moon_size", "贴图大小"), ("moon_brightness", "贴图亮度")),
                    (("moon_fade", "渐显开始"), ("moon_transition", "过渡时长")),
                    (("moon_temperature", "月光冷暖"), ("moon_softness", "月光柔和")),
                )
            for pair in rows:
                ui.paired(settings, *pair)
            ui.prop(settings, "sun_saturation" if is_day else "moon_saturation")
            if has_atmosphere:
                ui.prop(settings, "halo_enabled")
                if effective.halo_enabled:
                    ui.prop(settings, "sun_halo_strength" if is_day else "moon_halo_strength")
            celestial_tone = settings.column(align=True)
            if (root is None or controller is None
                    or controller.get(sky_color.CELESTIAL_MARKER) == sky_color.CELESTIAL_VERSION):
                ui.prop(celestial_tone, "sun_color" if is_day else "moon_color")
                ui.prop(celestial_tone, "sun_light_color" if is_day else "moon_light_color")
            elif sky_color.celestial_is_coupled(controller):
                ui.prop(celestial_tone, "sun_color" if is_day else "moon_color", text="贴图与灯光（联动）")
                _action(celestial_tone, "分离贴图与灯光颜色", "enable_celestial_colors", "COLOR")
            else:
                _action(celestial_tone, "启用日月配色", "enable_celestial_colors", "COLOR")
            tone = settings.column(align=True)
            tone.label(text="白天天空" if is_day else "夜晚天空")
            color = "day_color" if is_day else "night_color"
            saturation = "day_saturation" if is_day else "night_saturation"
            if root is None or controller is None or controller.get(sky_color.MARKER):
                ui.prop(tone, color, text="颜色")
            else:
                try:
                    sky_color.insertion_point(scene, root.get(WORLD_REFERENCE), controller)
                except ValueError as exc:
                    ui.note(tone, str(exc), "INFO")
                    ui.note(tone, "时间、饱和度及原有光照参数可继续调整。")
                else:
                    _action(tone, "启用天空配色", "enable_sky_colors", "COLOR")
            ui.prop(tone, saturation, text="饱和度")
    atmosphere = ui.section(box, "atmosphere_open", "LIGHT_SUN") if has_atmosphere or not is_day else None
    if atmosphere is not None:
        if has_atmosphere:
            ui.fields(atmosphere, "oklch_strength", "overcast", "rain")
        if not is_day:
            stars = ui.section(atmosphere, "stars_open", "WORLD")
            if stars is not None:
                ui.fields(
                    stars,
                    "stars_enabled",
                    "stars_brightness",
                    "stars_density",
                    "stars_size",
                    "stars_speed",
                    *(("stars_direction",) if has_atmosphere else ()),
                    "stars_fade",
                    "stars_transition",
                )
                if has_cloud_styles:
                    shape = stars.row(align=True)
                    shape.label(text="星星形状")
                    index = sky_inputs.group_index(effective)
                    owner = VALUES if index is None else f"{SLOTS}[{index}].values"
                    for label, square in (("圆形", False), ("方形", True)):
                        button = shape.operator("wm.context_set_boolean", text=label,
                                                depress=effective.stars_square == square)
                        button.data_path = f"scene.{owner}.stars_square"
                        button.value = square
                    milky_way = ui.section(stars, "milky_way_open", "WORLD")
                    if milky_way is not None:
                        ui.prop(milky_way, "milky_way_enabled", text="启用")
                        ui.fields(milky_way, "milky_way_strength", "milky_way_density")
        has_motion = controller is not None and param_native(controller, "aurora_motion") in controller
        if has_atmosphere and (has_motion or not is_day):
            has_flow = controller is not None and param_native(controller, "aurora_flow_enabled") in controller
            has_style = controller is not None and param_native(controller, "aurora_pattern") in controller
            _aurora_controls(ui, atmosphere, effective, has_motion=has_motion, has_style=has_style,
                             has_flow=has_flow, has_distances=has_distances, hour=hour)

    eevee = scene.render.engine.startswith("BLENDER_EEVEE")
    volume = ui.section(box, "volume_open", "VOLUME_DATA")
    if volume is not None:
        fog_box = volume.box()
        ui.prop(fog_box, "fog_enabled")
        if effective.fog_enabled:
            fog = ui.section(fog_box, "fog_open", "MOD_FLUIDSIM")
            if fog is not None:
                ui.paired(fog, ("fog_height", "高度"), ("fog_range", "覆盖范围"))
                ui.fields(
                    fog,
                    "fog_distance",
                    "fog_transition",
                    "fog_density",
                    "fog_base",
                    "fog_gradient",
                    "fog_bottom",
                    "fog_scattering",
                )
                if eevee:
                    ui.fields(fog, "fog_eevee")
        tyndall_box = volume.box()
        ui.prop(tyndall_box, "tyndall_enabled")
        if effective.tyndall_enabled:
            tyndall = ui.section(tyndall_box, "tyndall_open", "VOLUME_DATA")
            if tyndall is not None:
                ui.paired(
                    tyndall, ("tyndall_height", "高度"), ("tyndall_range", "覆盖范围")
                )
                ui.fields(
                    tyndall,
                    "tyndall_density",
                    "tyndall_night",
                    "tyndall_scattering",
                    "tyndall_bottom",
                )
                if eevee:
                    ui.fields(tyndall, "tyndall_eevee")
                elif scene.render.engine == "CYCLES":
                    ui.fields(tyndall, "tyndall_cycles")

    cloud = ui.section(box, "cloud_open", "PARTICLES")
    if cloud is not None:
        modes = cloud.column(align=True)
        modes.enabled = root is not None and root.get(VERSION) in MODERN_VERSIONS
        applied = structure or {}
        _mode(modes, "启用云", "MASTER", applied.get("cloud_enabled"))
        cloud_type = applied.get("cloud_type", 0)
        if has_cloud_styles:
            row = modes.row(align=True)
            row.label(text="云类型")
            row.menu(OXALMCSTUDIO_MT_sky_cloud_type.bl_idname, text=CLOUD_TYPE_OPTIONS[cloud_type][0])
        ui.prop(cloud, "cloud_moving")
        ui.fields(cloud, "cloud_height", "cloud_rotation")
        if effective.cloud_moving:
            ui.prop(cloud, "cloud_speed")
        ui.prop(cloud.row(align=True), "cloud_speed_mode", text="", expand=True)
        ui.prop(cloud, "cloud_offset", text="手动云位移 X" if has_cloud_styles else "手动云位移")
        if has_cloud_styles:
            ui.prop(cloud, "cloud_offset_y")
        fade = CLOUD_FADE_KEYS[cloud_type]
        if has_distances:
            ui.fade_distance(cloud, fade)
            if cloud_type in (0, 1) and getattr(effective, fade) > 400 * (applied.get("cloud_distance", DEFAULT_CLOUD_RANGE) - 1):
                ui.note(cloud, "远景受云实体范围限制，可增大云 N×N 并应用。", "INFO")
        if cloud_type == 2:
            options = ui.section(cloud, "cloud_blocky_open", "CUBE")
            if options is not None:
                if controller is not None and param_native(controller, "blocky_lower_opacity") in controller:
                    _blocky_layer_controls(options, ui, effective)
                else:
                    ui.fields(options, "blocky_style", "blocky_coverage", "blocky_thickness",
                              "blocky_softness", "blocky_upper_opacity")
                    ui.note(options, "一键升级可更新原装云材质并启用独立图层。", "INFO")
        elif cloud_type == 3:
            options = ui.section(cloud, "cloud_anime_open", "MOD_FLUIDSIM")
            if options is not None:
                for name in ("anime_scale", "anime_distance", "anime_coverage", "anime_thickness", "anime_softness"):
                    if name == "anime_distance" and has_distances and getattr(effective, fade) > 0:
                        continue
                    ui.prop(options, name)
        else:
            lighting = ui.section(cloud, "cloud_lighting_open", "LIGHT_SUN")
            if lighting is not None:
                lighting.enabled = root is not None and root.get(VERSION) in MODERN_VERSIONS
                _mode(lighting, "启用云光照", "LIGHT", applied.get("cloud_light"))
                if eevee:
                    _mode(lighting, "启用 Eevee 高级云光照", "ADVANCED", applied.get("cloud_advanced"))
                _mode(lighting, "启用云阴影", "SHADOW", applied.get("cloud_shadow"))
                if (shading is not None and shading.type == "MATERIAL" and not shading.use_scene_lights
                        and applied.get("cloud_enabled") and (applied.get("cloud_light") or applied.get("cloud_advanced"))):
                    ui.note(lighting, "当前材质预览已关闭场景灯光。开启后可预览云光照。", "INFO")
                    lighting.prop(shading, "use_scene_lights", text="材质预览使用场景灯光")
                if effective.auto_time:
                    ui.note(lighting, "云光照自动过渡：随天空自动时间启用", "CHECKMARK")
                else:
                    ui.prop(lighting, "cloud_light_auto")
                _mode(lighting, "云光照阴影自动跟随高级模式", "LIGHT_SHADOW_AUTO", applied.get("cloud_shadow_auto"))
                manual = lighting.row()
                manual.enabled = not applied.get("cloud_shadow_auto", True)
                _mode(manual, "云光照阴影（手动）", "LIGHT_SHADOW", applied.get("cloud_light_shadow"))
                if effective.cloud_light_auto or effective.auto_time:
                    for title, energy, angle, transition in (
                        ("日间 / 日出", "cloud_day_energy", "cloud_day_angle", "cloud_sunrise"),
                        (
                            "夜间 / 日落",
                            "cloud_night_energy",
                            "cloud_night_angle",
                            "cloud_sunset",
                        ),
                    ):
                        ui.note(lighting, title)
                        ui.paired(lighting, (energy, "强度"), (angle, "角度"))
                        ui.fields(lighting, transition)
                else:
                    ui.note(lighting, "手动云光照")
                    ui.paired(lighting, ("cloud_day_energy", "强度"), ("cloud_day_angle", "角度"))
            window = ui.section(cloud, "cloud_range_open", "FULLSCREEN_ENTER")
            if window is not None:
                if eevee:
                    ui.note(window, "云距离和阴影距离越大，渲染开销越高。", "INFO")
                    quality = window.box()
                    quality.enabled = root is not None and root.get(VERSION) in {"6", RESOURCE_VERSION}
                    quality.label(text="阴影投影精度 · 明确应用")
                    for key, label in (("ORIGINAL", "恢复各灯原值"), ("LARGE", "适合大范围 · 0.01"),
                                       ("WIDE", "更大范围 · 0.02")):
                        quality.operator("oxal_mc_studio.sky_shadow_quality", text=label).quality = key
                    ui.note(quality, "数值更大时阴影更粗、占缓存更少；影响本天空灯投射的所有物体阴影。原值默认保留。", "INFO")
                ui.fields(window, "cloud_distance", "cloud_shadow_distance")
                _action(window, "应用云范围", "cloud_apply", "CHECKMARK")
                pending = structure is not None and any(getattr(state, key) != structure[key] for key in ("cloud_distance", "cloud_shadow_distance"))
                ui.note(window, "云范围待应用" if pending else "云范围已应用", "TIME" if pending else "CHECKMARK")
                ui.note(window, "模式点击立即应用；范围需明确应用。关闭及范围外对象实际移除，不支持结构关键帧。", "INFO")


def register():
    registered = []
    try:
        for cls in _SKY_UI_CLASSES:
            bpy.utils.register_class(cls)
            registered.append(cls)
        common.register_state(OXALMCSTUDIO_PG_sky_ui, STATE_PROPERTY)
    except Exception:
        for cls in reversed(registered):
            bpy.utils.unregister_class(cls)
        raise


def unregister():
    common.unregister_state(OXALMCSTUDIO_PG_sky_ui, STATE_PROPERTY)
    for cls in reversed(_SKY_UI_CLASSES):
        bpy.utils.unregister_class(cls)


_SKY_UI_CLASSES = (
    OXALMCSTUDIO_PG_sky_preset_item,
    OXALMCSTUDIO_MT_sky_cloud_type,
    OXALMCSTUDIO_OT_sky_blocky_follow,
)
