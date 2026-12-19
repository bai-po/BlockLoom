"""Sky parameter contract. Native data paths are an asset interface, not code hooks."""

import json
from typing import Any

# key: (caption, default, native controller input)
SKY_COLORS = {"day_color", "night_color"}
LIGHT_COLOR_SOURCES = {"sun_light_color": "sun_color", "moon_light_color": "moon_color"}
CELESTIAL_COLORS = set(LIGHT_COLOR_SOURCES) | set(LIGHT_COLOR_SOURCES.values())
AURORA_COLORS = {"aurora_color_bottom", "aurora_color_top"}
AURORA_COLOR_BOTTOM = (0.06, 0.92, 0.72)
AURORA_COLOR_TOP = (0.48, 0.16, 0.88)
COLOR_KEYS = SKY_COLORS | CELESTIAL_COLORS | AURORA_COLORS
NEUTRAL_COLOR = (1.0, 1.0, 1.0)
DEFAULT_CLOUD_RANGE = 2
LEGACY_CLOUD_RANGES: dict[str, int] = dict.fromkeys(("cloud_distance", "cloud_shadow_distance", "blocky_extent"), 4)

# These inputs require the v6 asset. Older skies can still store them in slots
# and portable presets without requiring drivers that their controller lacks.
V6_PARAMETERS: dict[str, tuple[str, Any, str]] = {
    "orbit_tilt": ("轨道斜角", 0.0, "轨道斜角"),
    "oklch_strength": ("电影感色相过渡", 1.0, "电影感色相过渡"),
    "halo_enabled": ("大气光晕开关", True, "大气光晕开关"),
    "sun_halo_strength": ("太阳大气光晕强度", 1.0, "太阳大气光晕强度"),
    "moon_halo_strength": ("月亮大气光晕强度", 1.0, "月亮大气光晕强度"),
    "overcast": ("阴天系数", 0.0, "阴天系数"),
    "rain": ("雨天系数", 0.0, "雨天系数"),
    "aurora_enabled": ("极光开关", True, "极光开关"),
    "aurora_strength": ("极光强度", 1.0, "极光强度"),
    "aurora_brightness": ("极光亮度", 1.0, "极光亮度"),
    "aurora_blocky": ("极光方块感", 0.72, "极光方块感"),
    "aurora_voxel_density": ("极光方块面数", 1.0, "极光方块面数"),
    "aurora_seed": ("极光随机种子", 0, "极光随机种子"),
    "aurora_fade": ("极光渐显开始", 19.0, "极光渐显开始"),
    "aurora_transition": ("极光过渡时长", 1.5, "极光过渡时长"),
    "aurora_speed": ("极光漂移幅度", 0.55, "极光时间速度"),
    "stars_direction": ("星空旋转方向", 0.0, "星空旋转方向"),
    "aurora_color_bottom": ("极光底色", AURORA_COLOR_BOTTOM, "极光底色"),
    "aurora_color_top": ("极光顶色", AURORA_COLOR_TOP, "极光顶色"),
}

V7_PARAMETERS: dict[str, tuple[str, Any, str]] = {
    "stars_square": ("方形星星", False, "方形星星"),
    "milky_way_enabled": ("星河开关", True, "星河开关"),
    "milky_way_strength": ("星河强度", 1.0, "星河强度"),
    "milky_way_density": ("星河密度", 0.55, "星河密度"),
    "cloud_type": ("云类型", 0, "云类型"),
    "cloud_offset_y": ("手动云位移 Y", 0.0, "云手动Y位移"),
    "blocky_style": ("方块风格", 1.0, "方块棉花糖风格"),
    "blocky_coverage": ("覆盖率", 0.50, "棉花糖云覆盖率"),
    "blocky_thickness": ("厚度", 26.0, "棉花糖云厚度"),
    "blocky_softness": ("柔度", 0.35, "棉花糖云柔度"),
    "blocky_upper_opacity": ("二云层不透明度", 0.84, "二云层不透明度"),
    "anime_scale": ("尺度", 0.52, "自然积云云团尺度"),
    "anime_distance": ("可见距离", 3850.0, "自然积云可见距离"),
    "anime_coverage": ("覆盖率", 0.50, "自然积云覆盖率"),
    "anime_thickness": ("厚度", 90.0, "自然积云厚度"),
    "anime_softness": ("柔度", 0.46, "自然积云柔度"),
}

CLOUD_FADE_KEYS = {
    0: "original_fade_distance",
    1: "soft_fade_distance",
    2: "blocky_fade_distance",
    3: "anime_fade_distance",
}
AURORA_MOTION_ITEMS = (
    ("SKY", "跟随天空", "按天空时间循环", 0),
    ("PLAY", "独立播放", "按时间线帧号循环，天空时间可以保持不变", 1),
    ("MANUAL", "手动", "直接调整极光相位或为它插入关键帧", 2),
)
AURORA_MOTION_PARAMETERS: dict[str, tuple[str, Any, str]] = {
    "aurora_motion": ("极光运动", 0, "极光运动"),
    "aurora_period": ("每圈帧数", 2400, "极光每圈帧数"),
    "aurora_phase": ("极光相位（°）", 0.0, "极光相位"),
    "aurora_follow_day": ("随昼夜显隐", True, "极光随昼夜显隐"),
}

AURORA_FLOW_PARAMETERS: dict[str, tuple[str, Any, str]] = {
    "aurora_flow_enabled": ("本体流动", False, "极光本体流动"),
}

AURORA_PATTERN_ITEMS = (
    ("STILL", "静止", "固定光带和光束，保留昼夜显隐", 0),
    ("ORBIT", "循环移动", "整片极光按原轨迹绕圈", 1),
    ("CURTAIN", "本体移动", "光带在原地分段起伏，保留已设的循环幅度", 2),
    ("BOTH", "叠加", "同时绕圈和起伏", 3),
    ("LEGACY", "旧版联动", "沿用旧工程的本体流动关键帧", 4),
)
AURORA_STYLE_PARAMETERS: dict[str, tuple[str, Any, str]] = {
    "aurora_pattern": ("移动方式", 1, "极光移动方式"),
    "aurora_fold_strength": ("起伏幅度", 1.0, "极光起伏幅度"),
    "aurora_beams": ("光束效果", False, "极光光束效果"),
}

FADE_PARAMETERS: dict[str, tuple[str, float, str]] = {
    "original_fade_distance": ("原版云淡出距离", 0.0, "原版云淡出距离"),
    "soft_fade_distance": ("柔光云淡出距离", 0.0, "柔光云淡出距离"),
    "blocky_fade_distance": ("方块云淡出距离", 0.0, "方块云淡出距离"),
    "anime_fade_distance": ("动漫云淡出距离", 0.0, "动漫云淡出距离"),
    "aurora_fade_distance": ("极光淡出距离", 0.0, "极光淡出距离"),
}

BLOCKY_LAYER_PARAMETERS: dict[str, tuple[str, Any, str]] = {
    "blocky_lower_opacity": ("不透明度", 1.0, "一云层不透明度"),
    "blocky_upper_style": ("方块风格", 1.0, "二云层方块风格"),
    "blocky_upper_coverage": ("覆盖率", -1.0, "二云层覆盖率"),
    "blocky_upper_thickness": ("厚度", 18.0, "二云层厚度"),
    "blocky_upper_softness": ("柔度", -1.0, "二云层柔度"),
    "blocky_lower_scale": ("云团大小", 1.0, "一云层云团大小"),
    "blocky_upper_scale": ("云团大小", 1.0, "二云层云团大小"),
    "blocky_extent": ("覆盖范围（N×N）", DEFAULT_CLOUD_RANGE, "方块云覆盖范围"),
}

# Compatible additions to v7. Older controllers only acquire these on explicit upgrade.
OPTIONAL_PARAMETERS = (
    BLOCKY_LAYER_PARAMETERS | FADE_PARAMETERS | AURORA_MOTION_PARAMETERS
    | AURORA_FLOW_PARAMETERS | AURORA_STYLE_PARAMETERS
)

V6_DESCRIPTIONS = {
    **{
        key: f"{label}（米）。0 沿用原效果，正数设定完全淡出的位置。"
        + ("受云 N×N 实体范围限制。" if key in ("original_fade_distance", "soft_fade_distance")
           else "远距离会自动扩展承载面。")
        + "请把视图或相机裁剪终点调到更远处"
        for key, (label, _, _) in FADE_PARAMETERS.items()
    },
    "blocky_extent": "两层方块云的实体范围，每边 N × 800 米。独立于云团大小和相机裁剪。",
    "orbit_tilt": "太阳与月亮的轨道侧倾角（度），同步天空贴图、光晕和灯光",
    "oklch_strength": "混合原版 RGB 渐变与 OKLCH 晨昏色相过渡",
    "halo_enabled": "显示太阳与月亮的大气光晕，开启任一种体积雾时光晕自动减弱",
    "sun_halo_strength": "太阳周围的暖色散射光晕强度",
    "moon_halo_strength": "月亮周围的冷色散射光晕强度",
    "overcast": "由晴空向柔和、低对比的阴天过渡",
    "rain": "降低直射光并加强低空湿雾，调节雨天氛围",
    "aurora_enabled": "显示远景极光光幕",
    "aurora_motion": "跟随天空时间、按时间线独立播放，或用相位关键帧控制极光",
    "aurora_period": "独立播放一圈的帧数，越小越快。第 1 帧位于起始相位",
    "aurora_phase": "一圈为 360°。拖动可前后各转 10 圈，输入可达 ±360000°。独立播放时设置起点，手动时支持关键帧、反转和停顿",
    "aurora_follow_day": "按天空昼夜渐显渐隐。关闭后白天也能显示极光，不改变天空时间",
    "aurora_strength": "极光光幕的发光强度",
    "aurora_brightness": "极光光幕的亮度倍率",
    "aurora_blocky": "由连续光幕过渡到带柔边的方块光柱",
    "aurora_voxel_density": "极光方块光柱的细密程度，数值越大方块面数越多、光柱越细密",
    "aurora_seed": "极光随机种子，切换不同极光形态与朝向",
    "aurora_fade": "极光傍晚开始渐显的时刻（小时），凌晨对称渐隐",
    "aurora_transition": "极光渐显与渐隐的持续时间（小时）",
    "aurora_speed": "整片极光绕圈的幅度。切换到本体移动时保留此值",
    "aurora_pattern": "选择静止、循环移动、本体移动或两种运动叠加",
    "aurora_fold_strength": "光带各段起伏的幅度，1 沿用原本体流动的幅度",
    "aurora_beams": "在极光上显示细长光束。光束跟随所选移动方式，独立于光带起伏",
    "aurora_flow_enabled": "沿用极光运动的时间和相位，让光带逐段起伏，光丝随光带移动。漂移幅度设为 0 时只保留起伏",
    "stars_direction": "星空旋转方向偏移角（度），0° 与月亮运行方向一致，180° 反向",
    "aurora_color_bottom": "极光底部云雾与下缘的主发光颜色",
    "aurora_color_top": "极光上方竖直光柱渐隐处的颜色",
}

PARAMETERS: dict[str, tuple[str, Any, str]] = {
    "time": ("时间", 8.0, "时间"),
    "auto_time": ("自动时间", False, "自动时间"),
    "start_time": ("起始时间", 8.0, "起始时间"),
    "frames_per_hour": ("每小时帧数", 100.0, "每小时帧数"),
    "sunrise_start": ("日出开始时间", 5.0, "日出开始时间"),
    "sunrise_end": ("日出完成时间", 8.0, "日出完成时间"),
    "sunset_start": ("日落开始时间", 18.0, "日落开始时间"),
    "night_start": ("夜晚完成过渡时间", 20.0, "夜晚完成过渡时间"),
    "azimuth": ("天体方位（太阳/月亮）", 0.0, "天体方位"),
    "celestial_3d": ("使用3D日月贴图", False, "使用3D日月贴图"),
    "celestial_rotation": ("旋转日月", True, "日月45度旋转"),
    "sun_energy": ("日光强度", 6.5, "太阳强度"),
    "ambient_energy": ("环境强度", 0.8, "环境强度"),
    "sun_size": ("太阳画面大小", 1.0, "太阳画面大小"),
    "sun_brightness": ("太阳贴图亮度", 6.0, "太阳画面亮度"),
    "sun_saturation": ("日光饱和度", 1.0, "太阳光照饱和度"),
    "sun_color": ("太阳贴图颜色", NEUTRAL_COLOR, "太阳颜色"),
    "sun_light_color": ("日光颜色", NEUTRAL_COLOR, "日光颜色"),
    "day_color": ("白天天空颜色", NEUTRAL_COLOR, "白天天空颜色"),
    "day_saturation": ("白天天空饱和度", 1.0, "白天天空饱和度"),
    "sun_fade": ("太阳渐显开始", 5.5, "太阳渐显开始"),
    "sun_transition": ("太阳过渡时长", 2.0, "太阳过渡时长"),
    "moon_energy": ("月光强度", 0.8, "月光强度"),
    "moon_phase": ("月相", 4, "月相"),
    "moon_brightness": ("月亮贴图亮度", 6.0, "月亮亮度"),
    "moon_size": ("月亮大小", 1.0, "月亮大小"),
    "night_ambient": ("月夜环境光", 0.08, "月夜环境光"),
    "moon_saturation": ("月光饱和度", 1.0, "月光蓝色饱和度"),
    "moon_color": ("月亮贴图颜色", NEUTRAL_COLOR, "月亮颜色"),
    "moon_light_color": ("月光颜色", NEUTRAL_COLOR, "月光颜色"),
    "night_color": ("夜晚天空颜色", NEUTRAL_COLOR, "夜晚天空颜色"),
    "night_saturation": ("夜晚天空饱和度", 1.0, "夜晚天空饱和度"),
    "moon_temperature": ("月光冷暖", 0.25, "月光冷暖"),
    "moon_softness": ("月光柔和", 0.1, "月光柔和"),
    "moon_fade": ("月亮渐显开始", 17.5, "月亮渐显开始"),
    "moon_transition": ("月亮过渡时长", 2.0, "月亮过渡时长"),
    "stars_enabled": ("星空开关", True, "星空开关"),
    "stars_brightness": ("星空亮度", 3.0, "星空亮度"),
    "stars_density": ("星空密度", 85.0, "星空密度"),
    "stars_size": ("星点大小", 0.085, "星点大小"),
    "stars_fade": ("星空渐显开始", 18.0, "星空渐显开始"),
    "stars_transition": ("星空过渡时长", 2.0, "星空过渡时长"),
    "stars_speed": ("星空时间速度", 0.2, "星空时间速度"),
    "fog_enabled": ("启用天空雾", True, "天空雾启用"),
    "fog_distance": ("起始距离", 130.0, "雾起始距离"),
    "fog_transition": ("过渡距离", 150.0, "雾过渡距离"),
    "fog_density": ("纹理浓度", 0.35, "雾浓度"),
    "fog_base": ("基础浓度", 0.0, "天空雾基础浓度"),
    "fog_gradient": ("雾渐变高度", 500.0, "雾高度"),
    "fog_bottom": ("底部高度", 0.0, "天空雾底部高度"),
    "fog_scattering": ("散射方向", 0.25, "雾散射方向"),
    "fog_eevee": ("Eevee倍率", 1.0, "天空雾Eevee倍率"),
    "fog_height": ("高度", 500.0, "oxal_mc_studio_fog_height"),
    "fog_range": ("覆盖范围", 1024.0, "oxal_mc_studio_fog_range"),
    "tyndall_enabled": ("启用丁达尔雾", True, "丁达尔雾启用"),
    "tyndall_density": ("浓度", 0.0008, "丁达尔雾浓度"),
    "tyndall_night": ("夜晚密度倍率", 0.5, "丁达尔夜晚密度倍率"),
    "tyndall_scattering": ("散射方向", 0.72, "丁达尔散射方向"),
    "tyndall_range": ("范围", 734.46, "丁达尔雾范围"),
    "tyndall_height": ("高度", 150.0, "丁达尔雾高度"),
    "tyndall_bottom": ("底部高度", 0.0, "丁达尔雾底部高度"),
    "tyndall_eevee": ("Eevee倍率", 1.0, "丁达尔Eevee倍率"),
    "tyndall_cycles": ("Cycles倍率", 1.0, "丁达尔Cycles倍率"),
    "cloud_enabled": ("启用云", True, "oxal_mc_studio_cloud_enabled"),
    "cloud_light": ("启用云光照", True, "云光照启用"),
    "cloud_advanced": ("启用Eevee高级云光照", False, "Eevee高级云光照"),
    "cloud_shadow": ("启用云阴影", False, "云阴影"),
    "cloud_light_auto": ("云光照自动过渡", True, "云光照自动过渡"),
    "cloud_shadow_auto": ("云光照阴影自动跟随高级模式", True, "云光照阴影自动控制"),
    "cloud_light_shadow": ("云光照阴影（手动）", False, "oxal_mc_studio_cloud_shadow_manual"),
    "cloud_day_energy": ("云光照日间强度", 3.5, "云光照日间强度"),
    "cloud_night_energy": ("云光照夜间强度", 1.0, "云光照夜间强度"),
    "cloud_day_angle": ("云光照日间角度", 60.0, "云光照日间角度"),
    "cloud_night_angle": ("云光照夜间角度", -60.0, "云光照夜间角度"),
    "cloud_sunrise": ("日出过渡倍率", 2.0, "云光照日出过渡倍率"),
    "cloud_sunset": ("日落过渡倍率", 4.0, "云光照日落过渡倍率"),
    "cloud_moving": ("自动云移动", False, "云移动启用"),
    "cloud_height": ("云高度", 50.0, "云高度"),
    "cloud_rotation": ("云旋转角度", 0.0, "云旋转角度"),
    "cloud_distance": ("云距离（N×N）", DEFAULT_CLOUD_RANGE, "云距离"),
    "cloud_shadow_distance": ("云阴影距离（N×N）", DEFAULT_CLOUD_RANGE, "云阴影距离"),
    "cloud_speed": ("基础速度", 50.0, "云移动速度"),
    "cloud_speed_mode": ("速度模式", "SAME", "云移动速度模式"),
    "cloud_offset": ("手动云位移", 0.0, "云手动X位移"),
    **V6_PARAMETERS,
    **V7_PARAMETERS,
    **OPTIONAL_PARAMETERS,
}

# Global geometry/mode settings never participate in automatic slot animation.
CLOUD_STRUCTURE_KEYS = (
    "cloud_type", "cloud_enabled", "cloud_light", "cloud_advanced", "cloud_shadow",
    "cloud_shadow_auto", "cloud_light_shadow", "cloud_distance", "cloud_shadow_distance",
)

# Native local.31 controller UI limits, including its distinct soft ranges.
RANGES = {
    **dict.fromkeys(FADE_PARAMETERS, (0.0, 16000.0)),
    "aurora_motion": (0, 2),
    "aurora_pattern": (0, 4),
    "aurora_fold_strength": (0.0, 1.0),
    "aurora_period": (1, 1000000),
    "aurora_phase": (-360000.0, 360000.0),
    'time': (0.0, 24.0),
    'start_time': (0.0, 24.0),
    'frames_per_hour': (1.0, 5000.0),
    'sunrise_start': (0.1, 10.0),
    'sunrise_end': (0.2, 12.0),
    'sunset_start': (12.0, 23.0),
    'night_start': (12.1, 23.99),
    'azimuth': (-180.0, 180.0),
    'orbit_tilt': (-45.0, 45.0),
    'oklch_strength': (0.0, 1.0),
    'sun_halo_strength': (0.0, 4.0),
    'moon_halo_strength': (0.0, 4.0),
    'overcast': (0.0, 1.0),
    'rain': (0.0, 1.0),
    'aurora_strength': (0.0, 4.0),
    'aurora_brightness': (0.0, 10.0),
    'aurora_blocky': (0.0, 1.0),
    'aurora_voxel_density': (0.25, 6.0),
    'aurora_seed': (0, 999),
    'aurora_fade': (12.0, 23.99),
    'aurora_transition': (0.05, 6.0),
    'aurora_speed': (0.0, 4.0),
    'stars_direction': (-180.0, 180.0),
    'milky_way_strength': (0.0, 3.0),
    'milky_way_density': (0.0, 2.0),
    'cloud_type': (0, 3),
    'cloud_offset_y': (-1000000.0, 1000000.0),
    'blocky_style': (0.0, 1.0),
    'blocky_coverage': (0.0, 1.0),
    'blocky_thickness': (16.0, 28.0),
    'blocky_softness': (0.0, 1.0),
    'blocky_upper_opacity': (0.0, 1.0),
    'anime_scale': (0.25, 2.0),
    'anime_distance': (1000.0, 4500.0),
    'anime_coverage': (0.0, 1.0),
    'anime_thickness': (40.0, 200.0),
    'anime_softness': (0.0, 1.0),
    'blocky_lower_opacity': (0.0, 1.0),
    'blocky_upper_style': (0.0, 1.0),
    'blocky_upper_coverage': (-1.0, 1.0),
    'blocky_upper_thickness': (4.0, 90.0),
    'blocky_upper_softness': (-1.0, 1.0),
    'blocky_lower_scale': (0.35, 3.0),
    'blocky_extent': (2, 8),
    'blocky_upper_scale': (0.35, 3.0),
    'sun_energy': (0.0, 10.0),
    'ambient_energy': (0.0, 3.0),
    'sun_size': (0.25, 4.0),
    'sun_brightness': (0.0, 10.0),
    'sun_saturation': (0.0, 5.0),
    'day_saturation': (0.0, 3.0),
    'sun_fade': (0.0, 11.0),
    'sun_transition': (0.05, 6.0),
    'moon_energy': (0.0, 10.0),
    'moon_phase': (0, 7),
    'moon_brightness': (0.0, 10.0),
    'moon_size': (0.25, 4.0),
    'night_ambient': (0.0, 0.5),
    'moon_saturation': (0.0, 5.0),
    'night_saturation': (0.0, 3.0),
    'moon_temperature': (0.0, 1.0),
    'moon_softness': (0.1, 15.0),
    'moon_fade': (12.0, 23.0),
    'moon_transition': (0.05, 6.0),
    'stars_brightness': (0.0, 10.0),
    'stars_density': (20.0, 180.0),
    'stars_size': (0.025, 0.16),
    'stars_fade': (16.0, 20.0),
    'stars_transition': (0.25, 4.0),
    'stars_speed': (0.0, 4.0),
    'fog_distance': (0.0, 1000.0),
    'fog_transition': (1.0, 1500.0),
    'fog_density': (0.0, 10.0),
    'fog_base': (0.0, 2.0),
    'fog_gradient': (0.0, 1000.0),
    'fog_bottom': (-1000.0, 1000.0),
    'fog_scattering': (-0.8, 0.8),
    'fog_eevee': (0.0, 4.0),
    'fog_height': (0.01, 1000000.0),
    'fog_range': (0.01, 1000000.0),
    'tyndall_density': (0.0, 0.05),
    'tyndall_night': (0.0, 1.0),
    'tyndall_scattering': (-1.0, 1.0),
    'tyndall_range': (10.0, 5000.0),
    'tyndall_height': (20.0, 1000.0),
    'tyndall_bottom': (-1000.0, 1000.0),
    'tyndall_eevee': (0.0, 4.0),
    'tyndall_cycles': (0.0, 2.0),
    'cloud_day_energy': (0.0, 20.0),
    'cloud_night_energy': (0.0, 20.0),
    'cloud_day_angle': (-180.0, 180.0),
    'cloud_night_angle': (-180.0, 180.0),
    'cloud_sunrise': (0.1, 8.0),
    'cloud_sunset': (0.1, 8.0),
    'cloud_height': (-1000.0, 5000.0),
    'cloud_rotation': (-180.0, 180.0),
    'cloud_distance': (2, 8),
    'cloud_shadow_distance': (2, 8),
    'cloud_speed': (0.0, 10000.0),
    'cloud_offset': (0.0, 1000000.0),
}

SOFT_RANGES = {
    **dict.fromkeys(FADE_PARAMETERS, (0.0, 8000.0)),
    "aurora_period": (24, 4800),
    "aurora_phase": (-3600.0, 3600.0),
    'blocky_upper_coverage': (0.0, 1.0),
    'blocky_upper_softness': (0.0, 1.0),
    'orbit_tilt': (-45.0, 45.0),
    'sun_halo_strength': (0.0, 2.0),
    'moon_halo_strength': (0.0, 2.0),
    'aurora_strength': (0.0, 2.0),
    'aurora_brightness': (0.0, 3.0),
    'aurora_voxel_density': (0.5, 3.0),
    'aurora_seed': (0, 999),
    'aurora_fade': (17.0, 22.0),
    'aurora_transition': (0.25, 3.0),
    'aurora_speed': (0.0, 2.0),
    'sun_saturation': (0.0, 3.0),
    'day_saturation': (0.0, 2.0),
    'sun_fade': (3.0, 7.0),
    'sun_transition': (0.5, 3.0),
    'moon_saturation': (0.0, 3.0),
    'night_saturation': (0.0, 2.0),
    'moon_transition': (0.5, 3.0),
    'stars_speed': (0.0, 2.0),
    'fog_base': (0.0, 0.5),
    'fog_bottom': (-300.0, 300.0),
    'fog_eevee': (0.0, 2.0),
    'fog_height': (1.0, 1000.0),
    'fog_range': (10.0, 5000.0),
    'tyndall_density': (0.0, 0.01),
    'tyndall_scattering': (0.0, 0.9),
    'tyndall_range': (100.0, 1000.0),
    'tyndall_height': (80.0, 500.0),
    'tyndall_bottom': (-300.0, 300.0),
    'tyndall_eevee': (0.0, 2.0),
    'cloud_height': (-100.0, 1000.0),
    'cloud_rotation': (-90.0, 90.0),
    'cloud_speed': (0.0, 500.0),
    'cloud_offset': (0.0, 10000.0),
}
SIGNED = {
    "azimuth",
    "orbit_tilt",
    "stars_direction",
    "cloud_rotation",
    "cloud_offset",
    "cloud_speed",
    "cloud_height",
    "fog_bottom",
    "tyndall_bottom",
    "cloud_day_angle",
    "cloud_night_angle",
}
SPEED_ITEMS = (
    ("SAME", "高低云同速", "", 0),
    ("HIGH", "高云更快", "", 1),
    ("LOW", "低云更快", "", 2),
)


def snapshot(values) -> dict[str, Any]:
    return {key: tuple(getattr(values, key)) if key in COLOR_KEYS else getattr(values, key) for key in PARAMETERS}


def legacy_aurora_style(flow, *, animated=False):
    """Translate the old coupled flow switch without changing orbital speed or the clock."""
    return {
        "aurora_pattern": 4 if animated else (3 if flow else 1),
        "aurora_beams": bool(flow),
        "aurora_fold_strength": 1.0,
    }


def validated(values: dict[str, Any]) -> dict[str, Any]:
    """Validate a complete portable snapshot before changing any property."""
    import math

    if "aurora_pattern" not in values and "aurora_flow_enabled" in values:
        values = {**legacy_aurora_style(values["aurora_flow_enabled"]), **values}
    values = {**{key: field[1] for key, field in OPTIONAL_PARAMETERS.items()}, **values}
    if set(values) != set(PARAMETERS):
        raise ValueError("天空参数字段与当前格式不一致")
    result = {}
    for key, (_, default, _) in PARAMETERS.items():
        value = values[key]
        if key in COLOR_KEYS:
            if not isinstance(value, (list, tuple)) or len(value) != 3 or not all(
                type(channel) in (int, float) and math.isfinite(channel) and 0.0 <= channel <= 1.0
                for channel in value
            ):
                raise ValueError(f"{key} 需要三个 0 到 1 之间的 RGB 分量")
            value = tuple(float(channel) for channel in value)
        elif isinstance(default, bool):
            if not isinstance(value, bool):
                raise TypeError(f"{key} 必须为布尔值")
        elif isinstance(default, str):
            if value not in {item[0] for item in SPEED_ITEMS}:
                raise ValueError("不支持的云移动速度模式")
        else:
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
            ):
                raise ValueError(f"{key} 必须为有限数值")
            if isinstance(default, int) and int(value) != value:
                raise ValueError(f"{key} 必须为整数")
            low, high = RANGES[key]
            if not low <= value <= high:
                raise ValueError(f"{key} 超出允许范围")
        result[key] = value
    if not (
        result["sunrise_start"]
        < result["sunrise_end"]
        <= result["sunset_start"]
        < result["night_start"]
    ):
        raise ValueError("昼夜过渡时间必须依次为日出开始、日出完成、日落开始、夜晚完成")
    return result


GROUPED_MARKER = "oxal_mc_studio_sky_grouped_v6"

# Cleanly grouped native controller property names for v6 oxal_sky.blend so
# Blender's alphabetical Item -> Properties list is organized by category.
# Older v1-v5 controllers continue using their original legacy property keys.
V6_NATIVE_NAMES: dict[str, str] = {
    # 01 · 时间与过渡
    "时间": "01·01_时间",
    "自动时间": "01·02_自动时间",
    "起始时间": "01·03_起始时间",
    "每小时帧数": "01·04_每小时帧数",
    "日出开始时间": "01·05_日出开始时间",
    "日出完成时间": "01·06_日出完成时间",
    "日落开始时间": "01·07_日落开始时间",
    "夜晚完成过渡时间": "01·08_夜晚完成过渡时间",
    # 02 · 天体与轨道
    "天体方位": "02·01_天体方位",
    "轨道斜角": "02·02_轨道斜角",
    "使用3D日月贴图": "02·03_使用3D日月贴图",
    "日月45度旋转": "02·04_日月45度旋转",
    "日月方位联动": "02·05_日月方位联动",
    "太阳方位": "02·06_太阳方位",
    "月亮方位": "02·07_月亮方位",
    "月亮开关": "02·08_月亮开关",
    # 03 · 太阳与白天
    "太阳强度": "03·01_太阳强度",
    "环境强度": "03·02_环境强度",
    "太阳画面大小": "03·03_太阳画面大小",
    "太阳画面亮度": "03·04_太阳画面亮度",
    "太阳光照饱和度": "03·05_太阳光照饱和度",
    "白天天空饱和度": "03·06_白天天空饱和度",
    "太阳渐显开始": "03·07_太阳渐显开始",
    "太阳过渡时长": "03·08_太阳过渡时长",
    "太阳颜色": "03·09_太阳颜色",
    "日光颜色": "03·10_日光颜色",
    "白天天空颜色": "03·11_白天天空颜色",
    # 04 · 月亮与夜晚
    "月光强度": "04·01_月光强度",
    "月相": "04·02_月相",
    "月夜环境光": "04·03_月夜环境光",
    "月亮大小": "04·04_月亮大小",
    "月亮亮度": "04·05_月亮亮度",
    "月光冷暖": "04·06_月光冷暖",
    "月光柔和": "04·07_月光柔和",
    "月光蓝色饱和度": "04·08_月光蓝色饱和度",
    "夜晚天空饱和度": "04·09_夜晚天空饱和度",
    "月亮渐显开始": "04·10_月亮渐显开始",
    "月亮过渡时长": "04·11_月亮过渡时长",
    "月亮颜色": "04·12_月亮颜色",
    "月光颜色": "04·13_月光颜色",
    "夜晚天空颜色": "04·14_夜晚天空颜色",
    # 05 · 星空
    "星空开关": "05·01_星空开关",
    "星空亮度": "05·02_星空亮度",
    "星空密度": "05·03_星空密度",
    "星点大小": "05·04_星点大小",
    "星空时间速度": "05·05_星空时间速度",
    "星空渐显开始": "05·06_星空渐显开始",
    "星空过渡时长": "05·07_星空过渡时长",
    "星空旋转方向": "05·08_星空旋转方向",
    # 06 · 极光
    "极光开关": "06·01_极光开关",
    "极光强度": "06·02_极光强度",
    "极光方块感": "06·03_极光方块感",
    "极光时间速度": "06·04_极光时间速度",
    "极光渐显开始": "06·05_极光渐显开始",
    "极光过渡时长": "06·06_极光过渡时长",
    "极光底色": "06·07_极光底色",
    "极光顶色": "06·08_极光顶色",
    "极光亮度": "06·09_极光亮度",
    "极光方块面数": "06·10_极光方块面数",
    "极光随机种子": "06·11_极光随机种子",
    "极光淡出距离": "06·12_极光淡出距离",
    "极光运动": "06·13_极光运动",
    "极光每圈帧数": "06·14_极光每圈帧数",
    "极光相位": "06·15_极光相位",
    "极光随昼夜显隐": "06·16_极光随昼夜显隐",
    "极光本体流动": "06·17_极光本体流动",
    "极光流动速度": "06·18_极光流动速度",
    "极光摆动幅度": "06·19_极光摆动幅度",
    "极光褶皱尺度": "06·20_极光褶皱尺度",
    "极光明暗起伏": "06·21_极光明暗起伏",
    "极光流动方向": "06·22_极光流动方向",
    "极光流动相位": "06·23_极光流动相位",
    "极光移动方式": "06·24_极光移动方式",
    "极光起伏幅度": "06·25_极光起伏幅度",
    "极光光束效果": "06·26_极光光束效果",
    # 07 · 大气与天气
    "电影感色相过渡": "07·01_电影感色相过渡",
    "大气光晕开关": "07·02_大气光晕开关",
    "太阳大气光晕强度": "07·03_太阳大气光晕强度",
    "月亮大气光晕强度": "07·04_月亮大气光晕强度",
    "阴天系数": "07·05_阴天系数",
    "雨天系数": "07·06_雨天系数",
    # 08 · 天空雾
    "天空雾启用": "08·01_天空雾启用",
    "雾起始距离": "08·02_雾起始距离",
    "雾过渡距离": "08·03_雾过渡距离",
    "雾浓度": "08·04_雾浓度",
    "天空雾基础浓度": "08·05_天空雾基础浓度",
    "雾高度": "08·06_雾高度",
    "天空雾底部高度": "08·07_天空雾底部高度",
    "雾散射方向": "08·08_雾散射方向",
    "天空雾Eevee倍率": "08·09_天空雾Eevee倍率",
    "oxal_mc_studio_fog_range": "08·10_天空雾覆盖范围",
    "oxal_mc_studio_fog_height": "08·11_天空雾盒高度",
    # 09 · 丁达尔雾
    "丁达尔雾启用": "09·01_丁达尔雾启用",
    "丁达尔雾浓度": "09·02_丁达尔雾浓度",
    "丁达尔夜晚密度倍率": "09·03_丁达尔夜晚密度倍率",
    "丁达尔散射方向": "09·04_丁达尔散射方向",
    "丁达尔雾范围": "09·05_丁达尔雾范围",
    "丁达尔雾高度": "09·06_丁达尔雾高度",
    "丁达尔雾底部高度": "09·07_丁达尔雾底部高度",
    "丁达尔Eevee倍率": "09·08_丁达尔Eevee倍率",
    "丁达尔Cycles倍率": "09·09_丁达尔Cycles倍率",
    # 10 · 云层
    "oxal_mc_studio_cloud_enabled": "10·01_启用云",
    "云光照启用": "10·02_云光照启用",
    "Eevee高级云光照": "10·03_Eevee高级云光照",
    "云阴影": "10·04_云阴影",
    "云光照自动过渡": "10·05_云光照自动过渡",
    "云光照阴影自动控制": "10·06_云光照阴影自动控制",
    "oxal_mc_studio_cloud_shadow_manual": "10·07_云光照阴影手动",
    "云光照日间强度": "10·08_云光照日间强度",
    "云光照日间角度": "10·09_云光照日间角度",
    "云光照日出过渡倍率": "10·10_云光照日出过渡倍率",
    "云光照夜间强度": "10·11_云光照夜间强度",
    "云光照夜间角度": "10·12_云光照夜间角度",
    "云光照日落过渡倍率": "10·13_云光照日落过渡倍率",
    "云移动启用": "10·14_云移动启用",
    "云高度": "10·15_云高度",
    "云旋转角度": "10·16_云旋转角度",
    "云距离": "10·17_云距离",
    "云阴影距离": "10·18_云阴影距离",
    "云移动速度": "10·19_云移动速度",
    "云移动速度模式": "10·20_云移动速度模式",
    "云手动X位移": "10·21_云手动X位移",
    "云反转": "10·22_云反转",
    "方形星星": "05·09_方形星星",
    "星河开关": "05·10_星河开关",
    "星河强度": "05·11_星河强度",
    "星河密度": "05·12_星河密度",
    "云手动Y位移": "10·23_云手动Y位移",
    "云类型": "10·24_云类型",
    "原版云淡出距离": "10·25_原版云淡出距离",
    "柔光云淡出距离": "10·26_柔光云淡出距离",
    "方块棉花糖风格": "11·01_方块棉花糖风格",
    "棉花糖云覆盖率": "11·02_棉花糖云覆盖率",
    "棉花糖云厚度": "11·03_棉花糖云厚度",
    "棉花糖云柔度": "11·04_棉花糖云柔度",
    "二云层不透明度": "11·05_二云层不透明度",
    "自然积云云团尺度": "11·08_自然积云云团尺度",
    "自然积云可见距离": "11·09_自然积云可见距离",
    "自然积云覆盖率": "11·10_自然积云覆盖率",
    "自然积云厚度": "11·11_自然积云厚度",
    "自然积云柔度": "11·12_自然积云柔度",
    "一云层不透明度": "11·13_一云层不透明度",
    "二云层方块风格": "11·14_二云层方块风格",
    "二云层覆盖率": "11·15_二云层覆盖率",
    "二云层厚度": "11·16_二云层厚度",
    "二云层柔度": "11·17_二云层柔度",
    "一云层云团大小": "11·18_一云层云团大小",
    "二云层云团大小": "11·19_二云层云团大小",
    "方块云覆盖范围": "11·20_方块云覆盖范围",
    "方块云淡出距离": "11·21_方块云淡出距离",
    "动漫云淡出距离": "11·22_动漫云淡出距离",
    # 99 · 内部只读计算状态（沉底不干扰调参）
    "计算时间": "99·01_计算时间",
    "太阳当前可见度": "99·02_太阳当前可见度",
    "月亮当前可见度": "99·03_月亮当前可见度",
    "星空当前可见度": "99·04_星空当前可见度",
    "太阳高度正弦": "99·05_太阳高度正弦",
    "月亮高度正弦": "99·06_月亮高度正弦",
    "日月方向切换": "99·07_日月方向切换",
    "丁达尔日间系数": "99·08_丁达尔日间系数",
    "云光照日间系数": "99·09_云光照日间系数",
    "云光照阴影": "99·10_云光照阴影",
    "云接力原始位移": "99·11_云接力原始位移",
    "云接力激活": "99·12_云接力激活",
    "云低云接力周期": "99·13_云低云接力周期",
    "云低云接力相位": "99·14_云低云接力相位",
    "云高云接力周期": "99·15_云高云接力周期",
    "云高云接力相位": "99·16_云高云接力相位",
    "云接力实体宽度": "99·17_云接力实体宽度",
    "云接力触发比例": "99·18_云接力触发比例",
    "云接力预接力距离": "99·19_云接力预接力距离",
    "天空雾默认底部基准": "99·20_天空雾默认底部基准",
    "丁达尔雾默认底部基准": "99·21_丁达尔雾默认底部基准",
    "极光运动时间": "99·22_极光运动时间",
    "极光显隐时间": "99·23_极光显隐时间",
    "OXAL天空版本": "99·99_OXAL天空版本",
}

V6_LEGACY_NAMES: dict[str, str] = {v: k for k, v in V6_NATIVE_NAMES.items()}


def is_grouped_controller(controller: Any) -> bool:
    return controller is not None and bool(controller.get(GROUPED_MARKER))


def native_name(controller: Any, legacy: str) -> str:
    if is_grouped_controller(controller):
        return V6_NATIVE_NAMES.get(legacy, legacy)
    return legacy


def native_path(controller: Any, legacy: str) -> str:
    return f"[{json.dumps(native_name(controller, legacy), ensure_ascii=False)}]"


def param_native(controller: Any, key: str) -> str:
    return native_name(controller, PARAMETERS[key][2])


def param_path(controller: Any, key: str) -> str:
    return native_path(controller, PARAMETERS[key][2])


def remap_controller_path(data_path: str, *, to_legacy: bool) -> str:
    """Translate a controller ID-property driver path between grouped v6 and legacy names."""
    if not data_path.startswith('["'):
        return data_path
    end = data_path.find('"]')
    if end == -1:
        return data_path
    try:
        key = json.loads(data_path[1 : end + 1])
    except json.JSONDecodeError:
        return data_path
    table = V6_LEGACY_NAMES if to_legacy else V6_NATIVE_NAMES
    mapped = table.get(key)
    if mapped is None:
        return data_path
    return f"[{json.dumps(mapped, ensure_ascii=False)}]" + data_path[end + 2 :]
