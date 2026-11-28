"""Bind the same block hinge to each creature's own rest proportions."""

from pathlib import Path
from typing import Any, cast

import bpy
from mathutils import Matrix

from ...util.geometry_nodes import set_input
from .limb_styles import (
    _align_sleeve_rows,
    _drive,
    _rig_space,
    _set_elbow_interpolation,
    _setup_arm,
    ensure_style,
)

_LIBRARY = Path(__file__).resolve().parents[2] / "asset/creature/limb_styles.blend"
_GROUPS = ("方块肢体 · 记录静置位置", "方块肢体 · 两段折角")
_PROFILE = "关节半厚"
_ROLES = {side + "_" + limb: (letter, limb) for side, letter in (("left", "L"), ("right", "R"))
          for limb in ("arm", "leg")}
_FRAMES = "blockloom_limb_frame"
_CURVE_ONLY_MODS = ("肘部 · 深弯内折", "膝部 · 外沿短斜角")


def _role(obj):
    role = obj.get("oxal_humanoid_role", "")
    if role:
        return _ROLES.get(role)
    if obj.name.startswith(("盔甲左脚", "盔甲右脚")):
        return None
    # Source meshes without a role carry native armature weights or a
    # dedicated limb cage. Robe and combined body meshes have other bindings.
    for mod in obj.modifiers:
        cage = getattr(mod, "object", None)
        if mod.type == 'LATTICE' and cage:
            role = _cage_role(cage)
            if role:
                return role
    if not any(m.type == 'ARMATURE' for m in obj.modifiers):
        return None
    # Armor templates carry the complete list of rig groups, including
    # unused groups. Only weights that actually deform vertices identify a limb.
    used = {g.group for v in obj.data.vertices for g in v.groups if g.weight > .0001}
    names = {g.name for g in obj.vertex_groups if g.index in used}
    for side in ("L", "R"):
        if names and names <= {side + ".大臂-IK绑定", side + ".小臂-绑定"}:
            return side, "arm"
        if names and names <= {side + ".大腿IK绑定", side + ".小腿弯曲-绑定", side + ".脚腕"}:
            return side, "leg"
    return None


def _joint_frame(rig, side, limb, official):
    names = ((".大臂-IK", ".小臂-IK") if limb == "arm" else
             (".大腿-官方版IK", ".小腿-官方版IK-绑定") if official else (".大腿IK绑定", ".小腿IK"))
    upper, lower = (rig.data.bones[side + name] for name in names)
    up = (upper.head_local - lower.head_local).normalized()
    depth = up.cross(lower.matrix_local.to_3x3().col[0]).normalized()
    frame = Matrix((depth.cross(up), depth, up)).transposed().to_4x4()
    frame.translation = lower.head_local
    return upper, lower, frame


def _frames(root, rig, side, limb, official, track):
    upper, lower, frame = _joint_frame(rig, side, limb, official)
    result = []
    for label, bone in (("静置", None), ("上段", upper), ("下段", lower)):
        tag = lower.name + "/" + label
        obj = next((ob for ob in root.objects if ob.get(_FRAMES) == tag and ob.parent == rig), None)
        if obj is None:
            obj = bpy.data.objects.new(lower.name + " · " + label, None)
            track(obj)
            obj[_FRAMES] = tag
            obj.empty_display_size = .001
            obj.hide_select = obj.hide_render = True
            obj.parent = rig
            if bone:
                obj.parent_type = 'BONE'
                obj.parent_bone = bone.name
                obj.matrix_parent_inverse = Matrix.Translation((0, -bone.length, 0)) @ bone.matrix_local.inverted() @ frame
            else:
                obj.matrix_basis = frame
            root.objects.link(obj)
            if obj.name in cast(Any, bpy.context.view_layer).objects:
                obj.hide_set(True)
        result.append(obj)
    return (*result, upper.length, lower.length)


def _joint_depth(obj, rig, ref):
    """Measure the rest mesh at the hinge, including offset and tapered limbs."""
    matrix = obj.matrix_parent_inverse @ obj.matrix_basis
    parent = obj.parent
    while parent and parent != rig:
        matrix = parent.matrix_parent_inverse @ parent.matrix_basis @ matrix
        parent = parent.parent
    if parent != rig:
        matrix = rig.matrix_world.inverted_safe() @ obj.matrix_world
    to_joint = ref.matrix_basis.inverted() @ matrix
    points = [to_joint @ vertex.co for vertex in obj.data.vertices]
    section = []
    for edge in obj.data.edges:
        a, b = (points[index] for index in edge.vertices)
        if a.z * b.z < 0:
            section.append(a.y + (b.y - a.y) * a.z / (a.z - b.z))
        else:
            section.extend(point.y for point in (a, b) if abs(point.z) < 1e-6)
    if not section:
        section = [point.y for point in points]
    return (max(section, default=0.0) - min(section, default=0.0)) * 0.5


def _cage_role(cage):
    name = cage.name
    if "官方腿" in name or "袍摆" in name:
        return None
    for side in ("L", "R"):
        if name.startswith(side + "臂") or f" · {side}臂" in name:
            return side, "arm"
        if name.startswith(side + "腿晶格") or f" · {side}腿" in name:
            return side, "leg"
    return None


def _ensure_creature_cages(rig, all_objects, track):
    from ..human.leg_curve import REVISION, SCHEMA, refine_knee, setup_knee

    used_cages = {
        mod.object
        for obj in all_objects
        if obj.type == "MESH"
        for mod in obj.modifiers
        if mod.type == "LATTICE" and mod.object is not None
    }
    upgraded: dict[bpy.types.Object, tuple[str, str]] = {}
    for cage in all_objects:
        if cage.type != "LATTICE" or cage not in used_cages:
            continue
        role = _cage_role(cage)
        if role is None:
            continue
        skin = next((m for m in cage.modifiers if m.type == "ARMATURE" and m.object == rig), None)
        if skin is None:
            continue
        side, limb = role
        if limb == "leg":
            if not cage.get(SCHEMA):
                setup_knee(cage, rig, skin, _drive, track, _rig_space(cage, rig), side=side, objects=all_objects)
            elif cage.get(SCHEMA) < REVISION:
                refine_knee(cage, rig, _drive)
            upgraded[cage] = role
            continue
        if cage.modifiers.get("直角 · " + side + ".小臂-IK"):
            _set_elbow_interpolation(cage.data, rig)
            _align_sleeve_rows(cage, rig, side)
            upgraded[cage] = role
            continue
        data = cage.data
        if data.users > 1 and any(o != cage and o.data == data for o in bpy.data.objects if o.type == "LATTICE"):
            cage.data = data.copy()
            track(cage.data)
            if cage.data.shape_keys:
                track(cage.data.shape_keys)
        had_keys = cage.data.shape_keys is not None
        _setup_arm(cage, rig, skin, side, track)
        _align_sleeve_rows(cage, rig, side)
        if not had_keys:
            track(cage.data.shape_keys)
        upgraded[cage] = role
    return upgraded


def _mute_curve_only_mods(obj, rig):
    for mod in obj.modifiers:
        if mod.type != "NODES" or mod.name not in _CURVE_ONLY_MODS:
            continue
        for prop in ("show_viewport", "show_render"):
            if not getattr(mod, prop):
                continue
            anim = obj.animation_data
            if anim and anim.drivers.find(mod.path_from_id(prop)):
                continue
            _drive(mod, prop, rig, "style < 0.5")


def _uses_upgraded_cage(obj, role, upgraded):
    for mod in obj.modifiers:
        if mod.type == "LATTICE" and mod.object in upgraded:
            return True
    return bool(obj.modifiers.get("白珀 · 原生关节晶格") and role in upgraded.values())


def _retire_legacy_fold(obj, *, keep_official):
    for mod in list(obj.modifiers):
        if mod.name == _GROUPS[1]:
            for prop in ("show_viewport", "show_render"):
                mod.driver_remove(prop)
            obj.modifiers.remove(mod)
    if not keep_official and _GROUPS[0] in obj.modifiers and (_GROUPS[1] + " · 官方腿") not in obj.modifiers:
        cap = obj.modifiers[_GROUPS[0]]
        for prop in ("show_viewport", "show_render"):
            cap.driver_remove(prop)
        obj.modifiers.remove(cap)


def ensure_creature(root, rig, objects, track):
    from .segmented_limbs import _limb, bind_segments

    objects = tuple(objects)
    all_objects = tuple(root.all_objects)
    first = "blockloom_limb_style" not in rig
    ensure_style(rig)
    if first:
        rig.update_tag()
        view_layer = cast(Any, bpy.context.view_layer)
        if rig.name in view_layer.objects:
            view_layer.update()

    upgraded = _ensure_creature_cages(rig, all_objects, track)

    pending = []
    for obj in objects:
        if obj.type != "MESH":
            continue
        role = _limb(obj)
        if not role:
            continue
        _mute_curve_only_mods(obj, rig)
        side, limb = role
        if limb == "leg" and ("官方" in obj.name or obj.name.startswith("官方腿")):
            # Part-based official legs are already single rigid 1-bone blocks.
            _retire_legacy_fold(obj, keep_official=False)
            continue
        dual = limb == "leg" and "blockloom_official" in rig and not root.get("blockloom_parts_version")
        if _uses_upgraded_cage(obj, role, upgraded):
            _retire_legacy_fold(obj, keep_official=dual)
            if dual and (_GROUPS[1] + " · 官方腿") not in obj.modifiers:
                pending.append((obj, role, (True,)))
            continue
        if _GROUPS[0] not in obj.modifiers:
            pending.append((obj, role, (False, True) if dual else (False,)))

    if pending:
        templates = next((o for o in all_objects if o.type == 'MESH' and _GROUPS[0] in o.modifiers
                          and any(m.name.startswith(_GROUPS[1]) and m.node_group
                                  and _PROFILE in m.node_group.interface.items_tree for m in o.modifiers)), None)
        if templates:
            capture = templates.modifiers[_GROUPS[0]].node_group
            fold = next(m.node_group for m in templates.modifiers if m.name.startswith(_GROUPS[1]))
        else:
            with cast(Any, bpy.data.libraries).load(str(_LIBRARY), link=False) as (_, dst):
                dst.node_groups = list(_GROUPS)
            capture, fold = cast(list[bpy.types.GeometryNodeTree], dst.node_groups)
            for group in (capture, fold):
                group.use_fake_user = False
                track(group)
        for obj, (side, limb), variants in pending:
            dual = limb == "leg" and "blockloom_official" in rig
            deform = next((i for i, m in enumerate(obj.modifiers) if m.type in {'ARMATURE', 'LATTICE'}
                           or m.name == "白珀 · 原生关节晶格"), 0)
            if _GROUPS[0] not in obj.modifiers:
                before = obj.modifiers.new(_GROUPS[0], 'NODES')
                before.node_group = capture
                obj.modifiers.move(obj.modifiers.find(before.name), deform)
                for prop in ("show_viewport", "show_render"):
                    _drive(before, prop, rig, "style == 1")
                    if variants == (True,):
                        driver = obj.animation_data.drivers.find(before.path_from_id(prop)).driver
                        variable = driver.variables.new()
                        variable.name = "official"
                        variable.targets[0].id = rig
                        variable.targets[0].data_path = '["blockloom_official"]'
                        driver.expression = "style == 1 and official"
            for official in variants:
                end = obj.modifiers.new(_GROUPS[1] + (" · 官方腿" if official else ""), 'NODES')
                end.node_group = fold
                frames = _frames(root, rig, side, limb, official, track)
                ports = cast(Any, fold.interface).items_tree
                for name, value in zip(("静置关节", "上段", "下段", "上段长度", "下段长度"), frames, strict=True):
                    set_input(end, ports[name].identifier, value)
                set_input(end, ports[_PROFILE].identifier, _joint_depth(obj, rig, frames[0]))
                end_index = obj.modifiers.find(end.name)
                detail = next((i for i, m in enumerate(obj.modifiers) if deform < i < end_index
                               and (m.type == 'UV_WARP' or m.name.startswith("原皮根须"))), None)
                if detail is not None:
                    obj.modifiers.move(end_index, detail)
                for prop in ("show_viewport", "show_render"):
                    _drive(end, prop, rig, "style == 1")
                    if dual:
                        driver = obj.animation_data.drivers.find(end.path_from_id(prop)).driver
                        variable = driver.variables.new()
                        variable.name = "official"
                        variable.targets[0].id = rig
                        variable.targets[0].data_path = '["blockloom_official"]'
                        driver.expression = "style == 1 and " + ("official" if official else "not official")
    bind_segments(root, rig, objects, track)
