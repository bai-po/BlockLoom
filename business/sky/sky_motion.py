"""Explicit, reversible isolation of transforms keyed on a driven sky controller.

Blender puts every driver of an animated ID downstream of its Action. Keep the
native transform curves on a private parent and leave Scene inputs on the
original controller. No action is migrated by file load or by panel drawing.
"""

from contextlib import ExitStack
from hashlib import sha256

import bpy
from mathutils import Matrix

from ...core.runtime import ensure_mutation_allowed
from ...util.animation import action_fcurves
from ...util.ownership import (
    DATA_UID,
    REGISTRY,
    require_no_external_users,
    require_owned,
    seal_owned,
)
from ...util.resources import ASSET_ID, INSTANCE, VERSION, resolve_view_layer
from . import sky_color, sky_idle, sky_playback, sky_refresh, sky_schema

_PARENT = "oxal_sky_motion_parent"
_MOTION = "oxal_sky_motion_uid"
_SOURCE = "oxal_sky_motion_source"
_SLOT = "oxal_sky_motion_slot"
_GUARD = "oxal_sky_motion_signature"
_LOCKED = "oxal_sky_motion_locked"
_FAKE = "oxal_sky_motion_fake"


def offer(root, ctrl):
    """Cheap hints only. Execute revalidates ownership and the exact bound Action."""
    from . import sky, sky_material_stream

    if _PARENT in root:
        return "restore_motion"
    world = root.get(sky.WORLD_REFERENCE)
    if (world and world.get(sky_refresh.REVISION) == 1 and
            (not sky_material_stream.installed(root) or (ctrl.animation_data and ctrl.animation_data.action))):
        return "optimize_playback"
    return None


def protect(scene, ctrl, stack=None):
    """Prevent blanket keying without changing user preferences or locking RNA."""
    for layer in scene.view_layers:
        if layer.objects.get(ctrl.name) != ctrl:
            continue
        if layer.objects.active == ctrl:
            if stack is not None:
                stack.callback(setattr, layer.objects, "active", ctrl)
            layer.objects.active = None
        if ctrl.select_get(view_layer=layer):
            if stack is not None:
                stack.callback(ctrl.select_set, True, view_layer=layer)
            ctrl.select_set(False, view_layer=layer)
    if stack is not None:
        stack.callback(setattr, ctrl, "hide_select", ctrl.hide_select)
    ctrl.hide_select = True


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _local(*items):
    _require(all(i and not i.library and not i.override_library and i.is_editable for i in items),
             "天空或动作非本地可编辑数据，保留原绑定")


def _rotation(obj):
    return {"QUATERNION": "rotation_quaternion", "AXIS_ANGLE": "rotation_axis_angle"}.get(
        obj.rotation_mode, "rotation_euler")


def _channels(obj):
    return ("location", _rotation(obj), "scale")


def _pose(obj):
    return tuple(tuple(getattr(obj, key)) for key in _channels(obj))


def _assign(obj, pose):
    for key, value in zip(_channels(obj), pose, strict=True):
        setattr(obj, key, value)


def _check_object(obj):
    _require(obj.type == "EMPTY" and not obj.constraints and not obj.instance_collection
             and obj.matrix_parent_inverse == Matrix.Identity(4)
             and tuple(obj.delta_location) == (0, 0, 0) and tuple(obj.delta_scale) == (1, 1, 1)
             and tuple(obj.delta_rotation_euler) == (0, 0, 0)
             and tuple(obj.delta_rotation_quaternion) == (1, 0, 0, 0),
             "控制器存在额外变换、约束或实例，未修改")
    ad = obj.animation_data
    _require(ad and not ad.nla_tracks and not ad.use_tweak_mode, "控制器存在 NLA 或缺少动画数据，未修改")
    _require(all(f.data_path.startswith('["') for f in ad.drivers), "控制器有自定义变换驱动，未修改")
    if ad.action:
        _require(ad.action_blend_type == "REPLACE" and ad.action_influence == 1
                 and ad.action_extrapolation == "HOLD", "控制器有自定义动画混合设置，未修改")


def _curves(action, slot):
    _local(action)
    _require(len(action.slots) == 1 and slot == action.slots[0] and slot.target_id_type == "OBJECT"
             and len(action.layers) == 1 and len(action.layers[0].strips) == 1,
             "控制器动作有多个槽或混合层，保留原动作")
    curves = action_fcurves(action, slot=slot)
    _require(curves and not getattr(action, "animation_data", None), "控制器动作为空或另有动画，未修改")
    for fc in curves:
        _require(not fc.mute and not (fc.group and fc.group.mute) and not fc.modifiers
                 and not fc.sampled_points and fc.keyframe_points,
                 "控制器曲线有修改器、采样或禁用状态，保留原动作")
    return curves


def _validate_source(ctrl, curves):
    from . import sky, sky_material_stream

    generated = {
        *sky_schema.V6_LEGACY_NAMES, *sky_refresh.CHANNELS,
        sky_material_stream.CURTAIN, sky_material_stream.WARP, *sky_material_stream.FOG.values(),
        "oxal_sky_controller", sky.V6_SOURCE, sky_schema.GROUPED_MARKER, sky_idle.DIRECT_INPUTS,
        "oxal_mc_studio_selected_slot", "oxal_mc_studio_scene_uid",
        "oxal_mc_studio_cloud_day", "oxal_mc_studio_cloud_night",
        sky_color.MARKER, sky_color.CELESTIAL_MARKER,
    }
    known = {f'["{key}"]' for key in generated if key in ctrl}
    driven = {(f.data_path, f.array_index) for f in ctrl.animation_data.drivers if not f.mute}
    transforms = set()
    for fc in curves:
        path, index = fc.data_path, fc.array_index
        if path in _channels(ctrl):
            _require(0 <= index < len(getattr(ctrl, path)), "变换曲线索引无效")
            transforms.add((path, index))
            continue
        _require(path in known, "控制器含自定义动画，已保留：" + path)
        value = ctrl.path_resolve(path)
        parts = tuple(value) if hasattr(value, "__len__") else (value,)
        _require(0 <= index < len(parts), "天空曲线索引无效")
        y = fc.keyframe_points[0].co.y
        _require(all(p.interpolation in {"CONSTANT", "BEZIER", "LINEAR"}
                     and p.co.y == p.handle_left.y == p.handle_right.y == y for p in fc.keyframe_points),
                 "控制器属性已有变化曲线，已保留：" + path)
        _require((path, index) in driven or abs(parts[index] - y) <= 1e-6,
                 "控制器属性与记录值不符，已保留：" + path)
    _require(transforms, "控制器动作没有可分离的变换，已保留原动作")
    return transforms


def _fingerprint(curves):
    """Exclude transient selection and evaluated values from the Undo snapshot."""
    data = tuple((f.data_path, f.array_index, f.extrapolation, tuple(
        (tuple(p.co), tuple(p.handle_left), tuple(p.handle_right), p.interpolation,
         p.handle_left_type, p.handle_right_type, p.easing, p.amplitude, p.back, p.period)
        for p in f.keyframe_points)) for f in curves)
    return sha256(repr(data).encode()).hexdigest()


def _bind(ctrl, parent, pose, action, slot):
    ctrl.parent = parent
    _assign(ctrl, pose)
    ctrl.animation_data.action = action
    if action:
        ctrl.animation_data.action_slot = slot
    ctrl.update_tag()


def _split(scene, root, ctrl, stack):
    ad = ctrl.animation_data
    source, slot = ad.action, ad.action_slot
    curves = _curves(source, slot)
    _require(ctrl.parent is None and source.users == 1 + int(source.use_fake_user)
             and not source.asset_data and DATA_UID not in source,
             "控制器已有父对象或动作被共享，保留原动作")
    transforms = _validate_source(ctrl, curves)

    motion = source.copy()
    stack.callback(bpy.data.actions.remove, motion)
    motion.name = "OXAL · 天空变换"
    motion.use_fake_user = False
    bag = motion.layers[0].strips[0].channelbags[0]
    for fc in tuple(bag.fcurves):
        if (fc.data_path, fc.array_index) not in transforms:
            bag.fcurves.remove(fc)

    helper = bpy.data.objects.new("OXAL · 天空变换", None)
    stack.callback(bpy.data.objects.remove, helper, do_unlink=True)
    helper.empty_display_size = 0.001
    helper.hide_select = helper.hide_render = True
    helper.rotation_mode = ctrl.rotation_mode
    _assign(helper, _pose(ctrl))
    parent_ad = helper.animation_data_create()
    parent_ad.action = motion
    parent_ad.action_slot = motion.slots[0]
    helper[_SOURCE] = source
    helper[_SLOT] = slot.identifier
    helper[_FAKE] = source.use_fake_user
    helper[_LOCKED] = ctrl.hide_select
    helper[_GUARD] = _fingerprint(curves)
    # Keep the source even if the user later removes the whole sky.
    stack.callback(setattr, source, "use_fake_user", source.use_fake_user)
    source.use_fake_user = True
    for item in (helper, motion):
        for key in (ASSET_ID, VERSION, INSTANCE):
            item[key] = root[key]
    root.objects.link(helper)
    stack.callback(root.__setitem__, REGISTRY, dict(root[REGISTRY].items()))
    seal_owned(root, (helper, motion), scene=scene)
    helper[_MOTION] = motion[DATA_UID]
    root[_PARENT] = helper
    stack.callback(root.__delitem__, _PARENT)
    stack.callback(_bind, ctrl, None, _pose(ctrl), source, slot)
    ad.action = None
    ctrl.parent = helper
    ctrl.matrix_basis = Matrix.Identity(4)
    ctrl.update_tag()


def _restore(scene, root, ctrl):
    helper = root.get(_PARENT)
    _require(isinstance(helper, bpy.types.Object) and ctrl.parent == helper and not ctrl.animation_data.action,
             "控制器绑定已变化，未覆盖现有动作")
    _local(helper)
    _check_object(helper)
    ad = helper.animation_data
    if ad is None or ad.action is None:
        raise ValueError("天空变换动作已移除，未恢复")
    motion, source = ad.action, helper.get(_SOURCE)
    _require(motion and isinstance(source, bpy.types.Action) and len(source.slots) == 1
             and source.slots[0].identifier == helper.get(_SLOT), "原动作或槽已改变，未恢复")
    require_owned(root, (helper, motion))
    require_no_external_users(scene, root, (helper, motion))
    users = bpy.data.user_map(subset=(helper, motion))
    _require(helper.get(_MOTION) == motion[DATA_UID] and users[helper] <= {root, ctrl, scene}
             and users[motion] <= {root, helper} and motion.users == 2
             and tuple(helper.users_collection) == (root,) and tuple(helper.children) == (ctrl,)
             and helper.rotation_mode == ctrl.rotation_mode and not helper.parent
             and not ad.drivers and ctrl.matrix_basis == Matrix.Identity(4)
             and not helper.use_fake_user and not motion.use_fake_user and not motion.asset_data,
             "天空变换对象或控制器已编辑，未恢复")
    curves = _curves(source, source.slots[0])
    _require(helper.get(_GUARD) == _fingerprint(curves), "原动作已修改，未自动覆盖")
    transforms = _validate_source(ctrl, curves)
    reference = [f for f in curves if (f.data_path, f.array_index) in transforms]
    _require(_fingerprint(_curves(motion, ad.action_slot)) == _fingerprint(reference),
             "分离后的变换曲线已编辑，未恢复")
    with ExitStack() as stack:
        stack.callback(_bind, ctrl, helper, _pose(ctrl), None, None)
        _bind(ctrl, None, _pose(helper), source, source.slots[0])
        stack.callback(setattr, ctrl, "hide_select", ctrl.hide_select)
        ctrl.hide_select = bool(helper[_LOCKED])
        stack.callback(setattr, source, "use_fake_user", source.use_fake_user)
        source.use_fake_user = bool(helper[_FAKE])
        resolve_view_layer(scene).update()
        stack.callback(root.__setitem__, _PARENT, helper)
        del root[_PARENT]
        stack.callback(root.__setitem__, REGISTRY, dict(root[REGISTRY].items()))
        for item in (helper, motion):
            del root[REGISTRY][item[DATA_UID]]
        bpy.data.batch_remove(ids=[helper, motion])
        stack.pop_all()
    return "已恢复控制器原动作，保留材质优化"


def request(scene, action):
    from . import sky, sky_material_stream

    root = sky.root_for(scene)
    if root is None or root.get(VERSION) != sky.RESOURCE_VERSION:
        raise ValueError("请先加载或升级天空")
    ctrl = sky.controller_for(root)
    require_owned(root, (root, ctrl))
    _require(action == offer(root, ctrl), "天空或控制器动作已改变，请重新操作")
    ad = ctrl.animation_data
    owner = root.get(_PARENT) if action == "restore_motion" else ctrl
    _require(isinstance(owner, bpy.types.Object) and ad is not None, "控制器或变换绑定无效")
    binding = owner.animation_data
    stamp = None
    if binding and binding.action:
        data = binding.action
        stamp = [data.name, binding.action_slot.identifier if binding.action_slot else "",
                 _fingerprint(_curves(data, binding.action_slot))]
    return {"instance": root[INSTANCE], "controller": ctrl[DATA_UID], "action": action,
            "binding": stamp, "materials": sky_material_stream.installed(root)}


def execute(scene, options):
    from . import sky, sky_material_stream

    ensure_mutation_allowed()
    root = sky.root_for(scene)
    if root is None:
        raise ValueError("请先加载天空")
    _require(options.get("snapshot") == request(scene, options["action"]), "操作目标已改变，请重新确认天空")
    ctrl = sky.controller_for(root)
    world = root.get(sky.WORLD_REFERENCE)
    _require(world and world == scene.world and sky_schema.is_grouped_controller(ctrl),
             "请先激活当前天空")
    _local(scene, root, ctrl, world)
    require_owned(root, (root, ctrl, world))
    require_no_external_users(scene, root, (ctrl,))
    sky_playback.validate(world, ctrl)
    _check_object(ctrl)
    if options["action"] == "restore_motion":
        return _restore(scene, root, ctrl)
    with ExitStack() as changes:
        motion = ctrl.animation_data.action
        if motion:
            _split(scene, root, ctrl, changes)
        if not sky_material_stream.installed(root):
            sky_material_stream.install(root, ctrl, changes)
        protect(scene, ctrl, changes)
        resolve_view_layer(scene).update()
        changes.pop_all()
    return "已分离控制器变换并优化极光和雾" if motion else "已优化天空播放并保护控制器"
