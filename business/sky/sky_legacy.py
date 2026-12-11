"""Resolve the original input owner in a scene using an older OXAL world."""

import bpy

from ...util.resources import ASSET_ID
from . import sky_legacy_v1
from .sky_schema import param_native


def active_controls(scene):
    world = scene.world
    if not world or world.get(ASSET_ID) == "oxal.sky":
        return None
    scene_inputs = world.get("oxal_lib_asset_id") == "oxal.sky" and world.get("oxal_lib_asset_version") in sky_legacy_v1.VERSIONS
    if not scene_inputs and not world.get("oxal_wxr_sky_world"):
        return None
    if scene_inputs:
        roots = [c for c in scene.collection.children_recursive
                 if c.get("oxal_lib_sky_root") and c.get("oxal_lib_sky_world") == world]
    else:
        roots = [c for c in scene.collection.children_recursive
                 if c.get("oxal_wxr_sky") and c.get(ASSET_ID) != "oxal.sky"]
    if len(roots) != 1:
        raise ValueError("旧天空的 World 与当前场景缺少唯一的天空合集")
    candidates = [o for o in roots[0].all_objects if o.get("oxal_sky_controller")]
    if len(candidates) != 1:
        raise ValueError("旧天空缺少唯一控制器")
    controller = candidates[0]
    if scene_inputs:
        if tuple(controller.users_scene) != (scene,) or controller.library or controller.override_library:
            raise ValueError("旧天空控制器只读或由多个场景共用")
        animation = controller.animation_data
        if animation is None or controller.get("oxal_lib_asset_version") != world.get("oxal_lib_asset_version"):
            raise ValueError("旧天空的参数驱动或版本不匹配")
        # A copied Scene may still read inputs on the original Scene.
        prefixes = (sky_legacy_v1.VALUES + ".", sky_legacy_v1.SLOTS + "[")
        for fcurve in animation.drivers:
            for variable in fcurve.driver.variables:
                target = variable.targets[0]
                if target.data_path.startswith(prefixes) and target.id != scene:
                    raise ValueError("旧天空参数来自其他场景")
    else:
        animation = world.node_tree.animation_data if world.node_tree else None
        if not animation or not any(
            target.id == controller for curve in animation.drivers for var in curve.driver.variables
            for target in var.targets
        ):
            raise ValueError("当前旧天空 World 未绑定到此场景的控制器")
    owner = sky_legacy_v1.values_for(scene, controller) if scene_inputs else controller
    if owner is None:
        raise ValueError("旧天空的场景输入不可用")
    return roots[0], controller, owner


def input_path(owner, field):
    if isinstance(owner, bpy.types.Object):
        native = param_native(owner, field)
        if native in owner:
            return '["' + bpy.utils.escape_identifier(native) + '"]'
    elif owner.bl_rna.properties.get(field):
        return field
    return None
