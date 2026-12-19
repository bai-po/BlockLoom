"""Read early OXAL Lib skies through the Scene RNA paths recorded in their native drivers."""

import bpy
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    FloatProperty,
    IntProperty,
    PointerProperty,
)
from bpy.types import PropertyGroup, Scene

from .sky_schema import COLOR_KEYS, LEGACY_CLOUD_RANGES, PARAMETERS, SPEED_ITEMS

VERSIONS = {"1", "2", "3"}
VALUES = "oxal_lib_sky_values"
SLOTS = "oxal_lib_sky_slots"

# V1 allowed a much wider range than current projects, including negative offsets.
_RANGES = {
    **dict.fromkeys(
        (
            "time",
            "start_time",
            "sunrise_start",
            "sunrise_end",
            "sunset_start",
            "night_start",
            "sun_fade",
            "moon_fade",
        ),
        (0.0, 24.0),
    ),
    "frames_per_hour": (1.0, 1_000_000.0),
    "stars_fade": (12.0, 24.0),
    **dict.fromkeys(
        ("sun_transition", "moon_transition", "stars_transition"), (0.001, 24.0)
    ),
    **dict.fromkeys(("sun_size", "moon_size"), (0.001, 100.0)),
    "moon_phase": (0, 7),
    **dict.fromkeys(("cloud_distance", "cloud_shadow_distance"), (1, 8)),
    **dict.fromkeys(("fog_scattering", "tyndall_scattering"), (-0.99, 0.99)),
    "moon_temperature": (0.0, 1.0),
    "fog_range": (1.0, 100_000.0),
    **dict.fromkeys(
        (
            "fog_height",
            "tyndall_range",
            "tyndall_height",
            "fog_gradient",
            "fog_transition",
        ),
        (0.001, 100_000.0),
    ),
}
_SIGNED = {
    "azimuth",
    "cloud_rotation",
    "cloud_offset",
    "cloud_speed",
    "cloud_height",
    "fog_bottom",
    "tyndall_bottom",
    "cloud_day_angle",
    "cloud_night_angle",
}


def _tag(group, _context):
    group.id_data.update_tag()


class BlockLoomV1SkyValues(PropertyGroup):
    pass


def _properties():
    properties = {
        "preset_slot": IntProperty(
            name="保存值", default=1, min=1, max=10, update=_tag
        ),
        "preset_keyframes": BoolProperty(
            name="关键帧自动切换", default=False, update=_tag
        ),
    }
    for key, (label, default, _native) in PARAMETERS.items():
        # Old slot groups may have omitted values equal to their original RNA default.
        if key in LEGACY_CLOUD_RANGES:
            default = LEGACY_CLOUD_RANGES[key]
        if key in COLOR_KEYS:
            continue
        if isinstance(default, bool):
            prop = BoolProperty(name=label, default=default, update=_tag)
        elif isinstance(default, str):
            prop = EnumProperty(
                name=label, items=SPEED_ITEMS, default=default, update=_tag
            )
        else:
            lo, hi = _RANGES.get(key, (-1_000_000 if key in _SIGNED else 0, 1_000_000))
            if isinstance(default, int):
                prop = IntProperty(
                    name=label, default=default, min=int(lo), max=int(hi), update=_tag
                )
            else:
                prop = FloatProperty(
                    name=label,
                    default=default,
                    min=lo,
                    max=hi,
                    precision=4,
                    update=_tag,
                )
        properties[key] = prop
    return properties


BlockLoomV1SkyValues.__annotations__ = _properties()


class BlockLoomV1SkySlot(PropertyGroup):
    filled: BoolProperty(name="已保存", default=False, update=_tag)
    values: PointerProperty(type=BlockLoomV1SkyValues)


_classes = []
_props = {}


def _revalidate_open_file():
    # Drivers evaluated while the original RNA was absent stay invalid even after
    # the types return. Recompile only invalid, simple legacy Scene input bindings.
    for scene in bpy.data.scenes:
        if scene.library:
            continue
        for root in scene.collection.children_recursive:
            if (
                not root.get("oxal_lib_sky_root")
                or root.get("oxal_lib_sky_world") != scene.world
            ):
                continue
            for controller in root.all_objects:
                if (
                    not controller.get("oxal_sky_controller")
                    or controller.library
                    or controller.override_library
                    or controller.get("oxal_lib_asset_id") != "oxal.sky"
                    or controller.get("oxal_lib_asset_version") not in VERSIONS
                ):
                    continue
                animation = controller.animation_data
                for fc in animation.drivers if animation else ():
                    driver = fc.driver
                    if (
                        not driver
                        or driver.is_valid
                        or not driver.is_simple_expression
                        or fc.mute
                    ):
                        continue
                    if any(
                        target.id == scene
                        and target.data_path.startswith((VALUES + ".", SLOTS + "["))
                        for var in driver.variables
                        for target in var.targets
                    ):
                        driver.expression = driver.expression


def register():
    if hasattr(Scene, VALUES) or hasattr(Scene, SLOTS):
        # An enabled original add-on owns its registered data types.
        return
    try:
        for cls in (BlockLoomV1SkyValues, BlockLoomV1SkySlot):
            bpy.utils.register_class(cls)
            _classes.append(cls)
        for name, prop in (
            (VALUES, PointerProperty(type=BlockLoomV1SkyValues)),
            (SLOTS, CollectionProperty(type=BlockLoomV1SkySlot)),
        ):
            setattr(Scene, name, prop)
            _props[name] = Scene.bl_rna.properties[name]
        # Blender restricts scene access while enabling an add-on in Preferences.
        # Files opened later already resolve their drivers against the registered RNA.
        bpy.app.timers.register(_revalidate_open_file, first_interval=0.0)
    except Exception:
        unregister()
        raise


def unregister():
    if bpy.app.timers.is_registered(_revalidate_open_file):
        bpy.app.timers.unregister(_revalidate_open_file)
    for name, prop in reversed(tuple(_props.items())):
        if Scene.bl_rna.properties.get(name) == prop:
            delattr(Scene, name)
    _props.clear()
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
    _classes.clear()


def values_for(scene, controller):
    """Expose the same base or saved slot that the controller is evaluating."""
    if (
        controller.get("oxal_lib_asset_id") != "oxal.sky"
        or controller.get("oxal_lib_asset_version") not in VERSIONS
        or not controller.get("oxal_sky_controller")
    ):
        return None
    values = getattr(scene, VALUES, None)
    slots = getattr(scene, SLOTS, None)
    if values is None or slots is None:
        return None
    if values.preset_keyframes and 1 <= values.preset_slot <= len(slots):
        slot = slots[values.preset_slot - 1]
        if slot.filled:
            return slot.values
    return values
