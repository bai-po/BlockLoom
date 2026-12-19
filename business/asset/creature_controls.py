"""Hide helper lattices and restore/wire left-side appearance & red-eye controls on creatures."""

import re
from typing import cast

import bpy
from mathutils import Matrix, Vector

from ...util.animation_edit import require_property_edit
from ...util.bone_visibility import assign_hidden_collection, set_bone_hidden
from ..human import head_squish
from ..human.human_parts import _edit_rig

_RED_EYE_PROP = "oxal_humanoid_controlled_eyes"
_EYE_SLIDER = "外观 · eyes"
_EYE_TRACK = "外观 · eyes · 轨道"
_ARM_SLIDER = "外观 · hand"
_ARM_TRACK = "外观 · hand · 轨道"
_ARM_PROP = "oxal_humanoid_player_arms"
_ARM_DEFAULT_TRAVEL = -0.1718734737120579
_ROBE_SLIDER = "袍摆跟腿 · 内开外关"
_ROBE_TRACK = "袍摆跟腿 · 滑轨"
_ROBE_COLLECTION = "袍摆 · 独立控制"
_SELECTOR_WIDTH = 3.0
WITCH_HAT_BONE = "女巫帽"
PIGLIN_NOSES = frozenset(
    prefix + species
    for prefix in ("", "baby_")
    for species in ("piglin", "piglin_brute", "zombified_piglin")
)
WITCH_HAT_STRETCH = "帽子跟随头部拉伸"
_HAT_STRETCH_SLIDER = "外观 · 帽子拉伸"
_RED_EYE_GROUP = "红瞳 · 原生开关"
_RED_EYE_MASK = "红瞳 · 原生开关"
_LEFT_APPEARANCE_BONES = ("外观 · eyes", "外观 · blind_eye_red", "外观 · hat")
_PURPLE_NORMAL = (0.62, 0.25, 0.90)
_PURPLE_SELECT = (0.78, 0.45, 1.00)
_PURPLE_ACTIVE = (0.90, 0.65, 1.00)


def _hide_helper_lattices(objects):
    """Hide all deform/robe/limb helper LATTICE objects in viewport and render."""
    for obj in objects:
        if obj.type == "LATTICE":
            obj.hide_viewport = True
            obj.hide_render = True


def _make_slider_widget(root, name, track, verts, edges):
    mesh = bpy.data.meshes.new(name)
    track(mesh)
    mesh.from_pydata(verts, edges, [])
    mesh.update()
    return head_squish._hidden_object(root, name, mesh, track)


def _handle_widget(root, name, span, track):
    hw = span * 0.36
    hh = span * 0.31
    y = span * 0.012
    verts = [(hw, y, -hh), (-hw, y, -hh), (-hw, y, hh), (hw, y, hh)]
    edges = [(0, 1), (1, 2), (2, 3), (3, 0)]
    return _make_slider_widget(root, name, track, verts, edges)


def _track_widget(root, name, span, track, *, stops=2):
    hw = span * 0.50
    top = span * 0.50
    bot = -span * (stops - 0.50)
    verts = [(hw, 0.0, top), (-hw, 0.0, top), (-hw, 0.0, bot), (hw, 0.0, bot)]
    edges = [(0, 1), (1, 2), (2, 3), (3, 0)]
    for index in range(stops - 1):
        mid = -span * (index + 0.50)
        edges.append((len(verts), len(verts) + 1))
        verts.extend(((hw, 0.0, mid), (-hw, 0.0, mid)))
    return _make_slider_widget(root, name, track, verts, edges)


def _copy_face_color(rig, pb):
    ref = rig.pose.bones.get("面部控制器位置") or rig.pose.bones.get("L.眼皮")
    if ref and ref.color.palette == "CUSTOM":
        pb.color.palette = "CUSTOM"
        pb.color.custom.normal = ref.color.custom.normal
        pb.color.custom.select = ref.color.custom.select
        pb.color.custom.active = ref.color.custom.active
    else:
        pb.color.palette = "CUSTOM"
        pb.color.custom.normal = _PURPLE_NORMAL
        pb.color.custom.select = _PURPLE_SELECT
        pb.color.custom.active = _PURPLE_ACTIVE


def _visible_control_collection(rig):
    cols = rig.data.collections_all
    ctrl = cols.get("控制器")
    if ctrl is not None:
        return ctrl
    head_b = rig.data.bones.get("头")
    if head_b and head_b.collections:
        return head_b.collections[0]
    return cols[0] if len(cols) > 0 else None


def _has_driver_referencing(rig, objects, bone_name):
    token = f'pose.bones["{bone_name}"]'
    def scan(ad):
        if not ad:
            return False
        for fc in ad.drivers:
            for v in fc.driver.variables:
                for t in v.targets:
                    if t.bone_target == bone_name or token in t.data_path:
                        return True
        return False

    if scan(rig.animation_data):
        return True
    for obj in objects:
        if scan(obj.animation_data):
            return True
        if obj.type == "MESH":
            if obj.data.shape_keys and scan(obj.data.shape_keys.animation_data):
                return True
            for slot in obj.material_slots:
                if slot.material and slot.material.node_tree and scan(slot.material.node_tree.animation_data):
                    return True
    return False


def _align_vertical_slider(rig, bone_name, pos=None):
    """Ensure slider and track share the exact head position with local +Z pointing world +Z."""
    track_name = bone_name + " · 轨道"
    b = rig.data.bones.get(bone_name)
    if b is None:
        return
    bt = rig.data.bones.get(track_name)
    z_up = (b.matrix_local.to_3x3() @ Vector((0.0, 0.0, 1.0))).z
    bt_z_up = (bt.matrix_local.to_3x3() @ Vector((0.0, 0.0, 1.0))).z if bt is not None else 1.0
    needs_orient = z_up < 0.99 or (bt is not None and (bt_z_up < 0.99 or (bt.head_local - b.head_local).length > 1e-4))
    needs_pos = pos is not None and (b.head_local - pos).length > 1e-3
    if not needs_orient and not needs_pos:
        return
    target_pos = pos.copy() if pos is not None else b.head_local.copy()
    with _edit_rig(rig) as bones:
        for name in (bone_name, track_name):
            eb = bones.get(name)
            if eb is None:
                continue
            eb.head = target_pos.copy()
            eb.tail = target_pos + Vector((0.0, 0.10, 0.0))
            eb.roll = 0.0
            if "头" in bones:
                eb.parent = bones["头"]
                eb.use_connect = False


def _ensure_bone_visible_with_widget(root, rig, bone_name, track, *, align=True, stops=2):
    bone = rig.data.bones.get(bone_name)
    pb = rig.pose.bones.get(bone_name)
    if bone is None or pb is None:
        return
    if align:
        _align_vertical_slider(rig, bone_name)
    bone = rig.data.bones[bone_name]
    pb = rig.pose.bones[bone_name]
    lim = next((c for c in pb.constraints if c.type == "LIMIT_LOCATION"), None)
    span = abs(float(bone.get("oxal_selector_span", 0.0)))
    if span < 1e-4 and lim is not None:
        span = max(abs(lim.min_z), abs(lim.max_z))
    if span < 1e-4:
        head_b = rig.data.bones.get("头")
        span = max(head_b.length * 0.5, 0.14) if head_b else 0.14

    ctrl_col = _visible_control_collection(rig)
    track_name = bone_name + " · 轨道"
    for bname, is_track in ((bone_name, False), (track_name, True)):
        b = rig.data.bones.get(bname)
        p = rig.pose.bones.get(bname)
        if b is None or p is None:
            continue
        if rig.data.animation_data:
            hide_dp = b.path_from_id("hide")
            if rig.data.animation_data.drivers.find(hide_dp) is not None:
                rig.data.driver_remove(hide_dp)
        if rig.animation_data and hasattr(p, "hide"):
            pose_hide_dp = p.path_from_id("hide")
            if rig.animation_data.drivers.find(pose_hide_dp) is not None:
                rig.driver_remove(pose_hide_dp)
        set_bone_hidden(p, False)
        p.custom_shape_wire_width = _SELECTOR_WIDTH
        if ctrl_col is not None and ctrl_col.name not in b.collections:
            ctrl_col.assign(b)
        if p.custom_shape is None:
            wgt = (
                _track_widget(root, f"生物外观控形 · {bname}", span, track, stops=stops)
                if is_track
                else _handle_widget(root, f"生物外观控形 · {bname}", span, track)
            )
            p.custom_shape = wgt
            p.use_custom_shape_bone_size = False
            p.custom_shape_scale_xyz = (1.0, 1.0, 1.0)
            p.custom_shape_translation = (0.0, 0.0, 0.0)
            p.custom_shape_rotation_euler = (0.0, 0.0, 0.0)
            _copy_face_color(rig, p)


def _find_red_pupil_meshes(objects):
    matches = []
    for obj in objects:
        if obj.type != "MESH" or not obj.data.polygons:
            continue
        for idx, slot in enumerate(obj.material_slots):
            if slot.material and "瞳孔" in slot.material.name:
                matches.append((obj, idx))
                break
    return matches


def _ensure_eye_slider_and_driver(root, rig, track):
    head_bone = rig.data.bones.get("头")
    if head_bone is None:
        return
    follower = rig.data.bones.get(head_squish._FOLLOW)
    head_h = follower.length if follower else max(head_bone.length * 2.0, 0.5)
    span = round(head_h * 0.25, 6)

    if _EYE_SLIDER not in rig.data.bones:
        hx, hy, hz = head_bone.head_local
        # Place neatly on the head's left side (negative X in rig local space, matching zombie_villager).
        pos = Vector((hx - head_h * 1.45, hy - head_h * 0.78, hz + head_h * 0.92))
        bone_len = span * 0.65
        ctrl_col = _visible_control_collection(rig)
        with _edit_rig(rig) as bones:
            for bname in (_EYE_TRACK, _EYE_SLIDER):
                if bname in bones:
                    continue
                b = bones.new(bname)
                b.head = pos.copy()
                b.tail = pos + Vector((0.0, bone_len, 0.0))
                b.parent = bones["头"]
                b.use_connect = False
                b.use_deform = False
                if ctrl_col is not None:
                    for col in tuple(b.collections):
                        col.unassign(b)
                    rig.data.collections[ctrl_col.name].assign(b)
        b_eye = rig.data.bones[_EYE_SLIDER]
        b_eye["oxal_humanoid_dynamic_control"] = True
        b_eye["oxal_selector_span"] = span
        b_eye["oxal_selector_axis"] = 2
        b_eye["oxal_selector_direction"] = -1

        pb_track = rig.pose.bones[_EYE_TRACK]
        pb_track.lock_location = (True, True, True)
        pb_track.lock_rotation = (True, True, True)
        pb_track.lock_rotation_w = True
        pb_track.lock_scale = (True, True, True)

        pb_eye = rig.pose.bones[_EYE_SLIDER]
        pb_eye.lock_location = (True, True, False)
        pb_eye.lock_rotation = (True, True, True)
        pb_eye.lock_rotation_w = True
        pb_eye.lock_scale = (True, True, True)
        lim = cast(bpy.types.LimitLocationConstraint, pb_eye.constraints.new("LIMIT_LOCATION"))
        lim.owner_space = "LOCAL"
        lim.use_transform_limit = True
        lim.use_min_x = lim.use_max_x = True
        lim.use_min_y = lim.use_max_y = True
        lim.use_min_z = lim.use_max_z = True
        lim.min_z, lim.max_z = -span, 0.0
        # Default ON (bottom of track, matching zombie_villager & skeleton).
        pb_eye.location = (0.0, 0.0, -span)
    else:
        b_eye = rig.data.bones[_EYE_SLIDER]
        pb_eye = rig.pose.bones[_EYE_SLIDER]
        span = abs(float(b_eye.get("oxal_selector_span", 0.0)))
        if span < 1e-4:
            lim = next((c for c in pb_eye.constraints if c.type == "LIMIT_LOCATION"), None)
            span = max(abs(lim.min_z), abs(lim.max_z)) if lim else round(head_h * 0.25, 6)
            b_eye["oxal_selector_span"] = span
            b_eye["oxal_selector_direction"] = -1

    # Ensure rig["oxal_humanoid_controlled_eyes"] property & driver exist.
    if _RED_EYE_PROP not in rig:
        rig[_RED_EYE_PROP] = True
    dp = f'["{_RED_EYE_PROP}"]'
    if not rig.animation_data or rig.animation_data.drivers.find(dp) is None:
        # Make sure bone sits at -span (default ON) when wiring a previously unwired zombie bone.
        pb_eye = rig.pose.bones[_EYE_SLIDER]
        if abs(pb_eye.location.z) < 1e-5:
            pb_eye.location.z = -span
        fc = rig.driver_add(dp)
        drv = fc.driver
        drv.type = "SCRIPTED"
        v_val = drv.variables.new()
        v_val.name, v_val.type = "value", "TRANSFORMS"
        t0 = v_val.targets[0]
        t0.id, t0.bone_target = rig, _EYE_SLIDER
        t0.transform_type, t0.transform_space = "LOC_Z", "LOCAL_SPACE"
        v_span = drv.variables.new()
        v_span.name, v_span.type = "span", "SINGLE_PROP"
        t1 = v_span.targets[0]
        t1.id = rig
        t1.data_path = f'data.bones["{_EYE_SLIDER}"]["oxal_selector_span"]'
        v_dir = drv.variables.new()
        v_dir.name, v_dir.type = "direction", "SINGLE_PROP"
        t2 = v_dir.targets[0]
        t2.id = rig
        t2.data_path = f'data.bones["{_EYE_SLIDER}"]["oxal_selector_direction"]'
        drv.expression = "value*direction >= span*.5"

    _ensure_bone_visible_with_widget(root, rig, _EYE_SLIDER, track, align=False)


def _wire_red_pupil_mask(obj, rig, pupil_mat_idx):
    """Hide red-eye pupil quads cleanly in Solid, Texture, EEVEE, and Cycles when toggled OFF."""
    me = obj.data
    pupil_verts = {vi for p in me.polygons if p.material_index == pupil_mat_idx for vi in p.vertices}
    if not pupil_verts:
        return
    other_verts = {vi for p in me.polygons if p.material_index != pupil_mat_idx for vi in p.vertices}
    if pupil_verts & other_verts:
        return

    vg = obj.vertex_groups.get(_RED_EYE_GROUP) or obj.vertex_groups.new(name=_RED_EYE_GROUP)
    vg.add(sorted(pupil_verts), 1.0, "REPLACE")

    mask = cast(bpy.types.MaskModifier | None, obj.modifiers.get(_RED_EYE_MASK))
    if mask is None:
        mask = cast(bpy.types.MaskModifier, obj.modifiers.new(_RED_EYE_MASK, "MASK"))
    mask.vertex_group = vg.name
    mask.invert_vertex_group = True

    for prop in ("show_viewport", "show_render"):
        dp = f'modifiers["{mask.name}"].{prop}'
        if obj.animation_data and obj.animation_data.drivers.find(dp) is not None:
            continue
        fc = obj.driver_add(dp)
        drv = fc.driver
        drv.type = "SCRIPTED"
        var = drv.variables.new()
        var.name, var.type = "on", "SINGLE_PROP"
        t = var.targets[0]
        t.id = rig
        t.data_path = f'["{_RED_EYE_PROP}"]'
        drv.expression = "not on"


def _ensure_single_prop_driver(owner, data_path, target, target_path, var_name, expr, *, replace=False):
    if owner.animation_data and owner.animation_data.drivers.find(data_path) is not None:
        if not replace:
            return
        owner.driver_remove(data_path)
    fc = owner.driver_add(data_path)
    drv = fc.driver
    drv.type = "SCRIPTED"
    var = drv.variables.new()
    var.name, var.type = var_name, "SINGLE_PROP"
    t = var.targets[0]
    t.id = target
    t.data_path = target_path
    drv.expression = expr


def wire_arm_part_drivers(root, rig):
    """Drive folded vs independent arm and chest-sleeve mesh visibility from the native arm switch."""
    from .creature_parts import COMPONENT

    prop_path = f'["{_ARM_PROP}"]'
    for child in root.children:
        token = child.get(COMPONENT)
        if token in {"FOLDED", "CHEST_FOLDED"}:
            expr = "independent >= 0.5"
        elif token in {"WIDE", "SLIM", "CHEST_PLAYER"}:
            expr = "independent < 0.5"
        else:
            continue
        for obj in child.objects:
            if obj.type != "MESH":
                continue
            for prop in ("hide_viewport", "hide_render"):
                _ensure_single_prop_driver(obj, prop, rig, prop_path, "independent", expr)


def hat_meshes(objects):
    return [obj for obj in objects if obj.type == "MESH"
            and re.fullmatch(r"生物 · base/hat(?:_rim|[234])?(?:\.\d+)?", obj.name)]


def _wire_hat_visibility(rig, objects):
    prop = '["oxal_humanoid_hat_visible"]'
    hats = hat_meshes(objects)
    if not hats:
        return False
    for obj in hats:
        for channel in ("hide_viewport", "hide_render"):
            curve = obj.animation_data.drivers.find(channel) if obj.animation_data else None
            if curve is None:
                _ensure_single_prop_driver(obj, channel, rig, prop, "hat", "not hat")
                continue
            drv = curve.driver
            if drv is None or drv.variables.get("hat"):
                continue
            variable = drv.variables.new()
            variable.name, variable.type = "hat", "SINGLE_PROP"
            variable.targets[0].id = rig
            variable.targets[0].data_path = prop
            drv.expression = f"({drv.expression}) or not hat"
    return True


def _ensure_witch_hat(root, rig, objects, track):
    hats = hat_meshes(objects)
    if not hats or any(obj.vertex_groups.keys() != ["头"] for obj in hats):
        raise ValueError("女巫帽缺少已知的头骨蒙皮")
    from .creature_head_squish import _to_rig_matrix

    head = rig.data.bones["头"].head_local.copy()
    points = []
    for obj in hats:
        matrix = _to_rig_matrix(obj, rig)
        points.extend(matrix @ v.co for v in obj.data.vertices)
    head.z = min(point.z for point in points)
    height = max(point.z for point in points) - head.z
    width = max(point.x for point in points) - min(point.x for point in points)
    with _edit_rig(rig) as bones:
        bone = bones.new(WITCH_HAT_BONE)
        bone.head, bone.tail = head, head + Vector((0, 0, height*.5))
        bone.parent = bones["头"]
        bone.use_deform = True
    pose = rig.pose.bones[WITCH_HAT_BONE]
    controls = _visible_control_collection(rig)
    if controls is not None:
        controls.assign(pose.bone)
    # Horizontal ring just above the brim, around the hat's pivot.
    from math import cos, sin, tau

    points = [(cos(i*tau/24)*width*.26, height*.12, sin(i*tau/24)*width*.26) for i in range(24)]
    pose.custom_shape = _make_slider_widget(root, "女巫帽 · 控形", track, points,
                                          [(i, (i+1)%24) for i in range(24)])
    pose.use_custom_shape_bone_size = False
    pose.custom_shape_wire_width = _SELECTOR_WIDTH
    _copy_face_color(rig, pose)
    rig[WITCH_HAT_STRETCH] = True
    rig.id_properties_ui(WITCH_HAT_STRETCH).update(description="关闭后，帽子仍跟随头骨和帽子骨，但不受头部挤压拉伸")
    for obj in hats:
        modifier = obj.modifiers.get(head_squish._MODIFIER)
        if modifier is None or obj.animation_data is None:
            raise ValueError("女巫帽缺少原生拉伸绑定")
        obj.vertex_groups["头"].name = WITCH_HAT_BONE
        for channel in ("show_viewport", "show_render"):
            path = modifier.path_from_id(channel)
            curve = obj.animation_data.drivers.find(path)
            if curve is None or curve.driver is None:
                raise ValueError("女巫帽缺少原生拉伸驱动")
            drv = curve.driver
            variable = drv.variables.new()
            variable.name, variable.type = "hat_stretch", "SINGLE_PROP"
            variable.targets[0].id = rig
            variable.targets[0].data_path = f'["{WITCH_HAT_STRETCH}"]'
            drv.expression = f"hat_stretch and ({drv.expression})"

    hand = rig.pose.bones.get(_ARM_SLIDER)
    if hand is not None:
        limit = next((c for c in hand.constraints if c.type == "LIMIT_LOCATION"), None)
        if limit is not None:
            pos = hand.bone.head_local.copy()
            pos.z += abs(limit.min_z) * 2.25
            _align_vertical_slider(rig, "外观 · hat", pos=pos)
            pos.z += abs(limit.min_z) * 2.25
            _add_vertical_toggle(root, rig, _HAT_STRETCH_SLIDER, WITCH_HAT_STRETCH, pos, abs(limit.min_z), track)


def _add_vertical_toggle(root, rig, name, prop, pos, span, track, *, stops=2):
    rail = name + " · 轨道"
    with _edit_rig(rig) as bones:
        for key in (name, rail):
            bone = bones.new(key)
            bone.head, bone.tail = pos, pos + Vector((0, .1, 0))
            bone.parent = bones["头"]
            bone.use_deform = False
    pose = rig.pose.bones[name]
    limit = cast(bpy.types.LimitLocationConstraint, pose.constraints.new("LIMIT_LOCATION"))
    limit.owner_space = "LOCAL"
    limit.use_transform_limit = True
    limit.use_min_x = limit.use_min_y = limit.use_min_z = True
    limit.use_max_x = limit.use_max_y = limit.use_max_z = True
    limit.min_z = -span * (stops - 1)
    pose.location.z = -span * int(rig[prop])
    pose.bone["oxal_selector_span"] = span
    pose.bone["oxal_selector_axis"] = 2
    pose.bone["oxal_selector_direction"] = -1
    for key in (name, rail):
        widget = rig.pose.bones[key]
        widget.lock_rotation = widget.lock_scale = (True, True, True)
        widget.lock_location = (True, True, key == rail)
        widget.bone.hide_select = key == rail
    _ensure_bone_visible_with_widget(root, rig, name, track, align=False, stops=stops)
    expression = f"v <= {-span/2!r}" if stops == 2 else f"max(0,min({stops - 1},floor(-v/{span!r}+.5)))"
    _ensure_single_prop_driver(rig, f'["{prop}"]', rig, pose.path_from_id("location") + "[2]",
                               "v", expression)


def _eye_patch(eye, floor, socket, rig):
    """Close the eye opening on the skin plane using the original skin UV grid."""
    from .creature_head_squish import _to_rig_matrix

    eye_matrix = _to_rig_matrix(eye, rig)
    eye_uv = eye.data.uv_layers.active.uv
    for polygon in eye.data.polygons:
        if (eye_matrix.to_3x3() @ polygon.normal).y >= 0:
            continue
        a, b, c = polygon.loop_indices[:3]
        origin, second, third = (eye_matrix @ eye.data.vertices[eye.data.loops[i].vertex_index].co
                                 for i in (a, b, c))
        u, v = second - origin, third - origin
        coords = Matrix(((u.x, v.x), (u.z, v.z)))
        if abs(coords.determinant()) > 1e-8:
            uv_origin = eye_uv[a].vector.copy()
            uv_u, uv_v = eye_uv[b].vector - uv_origin, eye_uv[c].vector - uv_origin
            if abs(uv_u.x * uv_v.y - uv_u.y * uv_v.x) > 1e-8:
                inverse = coords.inverted()
                break
    else:
        raise ValueError(f"原皮肤眼睛缺少有效 UV：{eye.name}")
    socket_matrix = _to_rig_matrix(socket, rig)
    front = min((socket_matrix @ v.co).y for v in socket.data.vertices)
    floor_matrix = _to_rig_matrix(floor, rig)
    vertices = [floor_matrix @ v.co for v in floor.data.vertices]
    for point in vertices:
        point.y = front
    uvs = []
    for point in vertices:
        s, t = inverse @ Vector((point.x - origin.x, point.z - origin.z))
        uvs.append(uv_origin + s * uv_u + t * uv_v)
    return vertices, uvs


def _ensure_split_eye_switch(root, rig, objects, track):
    """Switch between the split rig and the intact pixel skin over each opening."""
    if _EYE_SLIDER in rig.data.bones:
        return
    eyes = [o for o in objects if o.type == "MESH" and re.fullmatch(
        r"面部 · (?:(?:L|R)\.眼睛|第三眼)(?:\.\d+)?", o.name)]
    head = rig.data.bones.get("头")
    cage = root.get(head_squish._FIELD)
    if not eyes or head is None or cage is None:
        return
    head_name = head.name
    head_frame = head.matrix_local @ Matrix.Translation((0, head.length, 0))
    cast(bpy.types.ViewLayer, bpy.context.view_layer).update()
    from .creature_head_squish import (
        _add_active_driver,
        _head_descendants,
        _is_head_mesh,
        _to_rig_matrix,
    )

    def name_key(obj):
        return re.sub(r"\.\d+$", "", obj.name)

    by_name = {name_key(obj): obj for obj in objects}
    patches = []
    for eye in eyes:
        key = name_key(eye).removeprefix("面部 · ")
        floor, socket = by_name["眼底 · " + key], by_name["眼窝 · " + key]
        vertices, uvs = _eye_patch(eye, floor, socket, rig)
        patches.append((eye, floor, vertices, uvs))

    points = [point for _, _, vertices, _ in patches for point in vertices]
    rows = [max(vertices[i].z for i in face.vertices) - min(vertices[i].z for i in face.vertices)
            for _, floor, vertices, _ in patches for face in floor.data.polygons]
    pixel = min(height for height in rows if height > 1e-5)
    left, front = min(p.x for p in points), min(p.y for p in points)
    low, high = min(p.z for p in points), max(p.z for p in points)
    span = max(pixel * 1.1, (high - low) * .47, (max(p.x for p in points) - left) * .17)
    descendants = _head_descendants(rig)
    for obj in objects:
        if not _is_head_mesh(obj, rig, descendants) or "头套" in obj.name:
            continue
        matrix = _to_rig_matrix(obj, rig)
        for vertex in obj.data.vertices:
            point = matrix @ vertex.co
            if low - pixel * .5 <= point.z <= high + pixel * .5:
                left = min(left, point.x)
    rest = Vector((left - span * .8, front - span * .12, (high + low + span) * .5))
    rig[_RED_EYE_PROP] = True
    _add_vertical_toggle(root, rig, _EYE_SLIDER, _RED_EYE_PROP, rest, span, track)

    for eye, floor, vertices, uvs in patches:
        mesh = bpy.data.meshes.new("原皮肤眼区 · " + eye.name)
        track(mesh)
        mesh.from_pydata(vertices, [], [tuple(face.vertices) for face in floor.data.polygons])
        mesh.update()
        uv = mesh.uv_layers.new(name=floor.data.uv_layers.active.name)
        for loop in mesh.loops:
            uv.uv[loop.index].vector = uvs[loop.vertex_index]
        mesh.materials.append(eye.data.materials[0])
        obj = bpy.data.objects.new("原皮肤眼区 · " + eye.name.removeprefix("面部 · "), mesh)
        track(obj)
        root.objects.link(obj)
        obj.parent, obj.parent_type, obj.parent_bone = rig, "BONE", head_name
        obj.matrix_parent_inverse = head_frame.inverted()
        modifier = cast(bpy.types.LatticeModifier, obj.modifiers.new(head_squish._MODIFIER, "LATTICE"))
        modifier.object = cage
        for channel in ("show_render", "show_viewport"):
            _add_active_driver(obj, rig, modifier.name, channel)
        for channel in ("hide_render", "hide_viewport"):
            _ensure_single_prop_driver(obj, channel, rig, f'["{_RED_EYE_PROP}"]', "native", "native")
            _ensure_single_prop_driver(eye, channel, rig, f'["{_RED_EYE_PROP}"]', "native", "not native")
    for obj in objects:
        if obj.type == "MESH" and obj.name.startswith(("眼睑 · ", "下眼睑 · ")):
            for channel in ("hide_render", "hide_viewport"):
                _ensure_single_prop_driver(obj, channel, rig, f'["{_RED_EYE_PROP}"]', "native", "not native")


def _independent_robe(root, rig, source, track):
    """Fit the villager's three rows of manual controls to this garment."""
    torso = "下半身"
    if torso not in rig.data.bones:
        raise ValueError("袍摆缺少原生下半身骨骼")
    transform = rig.matrix_world.inverted() @ source.matrix_world
    coordinates = [transform @ p.co_deform for p in source.data.points]
    lo = Vector(tuple(min(v[i] for v in coordinates) for i in range(3)))
    hi = Vector(tuple(max(v[i] for v in coordinates) for i in range(3)))
    if min(hi[i] - lo[i] for i in range(3)) < .0001:
        raise ValueError("袍摆晶格范围无效")
    center = (lo + hi) / 2
    dimensions = hi - lo
    levels = (("下", .16), ("上", .63), ("顶", .85))
    specs = []
    for side, direction in (("右", -1), ("左", 1)):
        for panel, x, y in (("前", .25, 0.), ("侧", .5, .5), ("后", .25, 1.)):
            for level, z in levels:
                position = Vector((center.x + direction * x * dimensions.x,
                                   lo.y + y * dimensions.y, lo.z + z * dimensions.z))
                specs.append((f"袍摆·{side}{panel}{level}", position))
    with _edit_rig(rig) as bones:
        for name, position in specs:
            b = bones.new(name)
            b.head, b.tail = position, position + Vector((0, 0, -.22 * dimensions.z))
            b.parent = bones[torso]
    cage = source.copy()
    track(cage)
    cage.data = source.data.copy()
    track(cage.data)
    cage.animation_data_clear()
    cage.name = "袍摆 · 独立晶格"
    cage.hide_viewport = cage.hide_render = cage.hide_select = True
    root.objects.link(cage)
    cage.vertex_groups.clear()
    waist = cage.vertex_groups.new(name=torso)
    destinations = [cage.vertex_groups.new(name=name) for name, _ in specs]
    for i, position in enumerate(coordinates):
        x, y, z = (min(1., max(0., (position[j] - lo[j]) / dimensions[j])) for j in range(3))
        # Feather into the waist above the top row. Each axis interpolates
        # neighboring controls, without double weighting a cage point.
        influence = min(1., max(0., (1-z)/(1-levels[-1][1])))
        if influence < 1:
            waist.add([i], 1-influence, "REPLACE")
        t = 2*y
        panels = (max(0., 1-t), 1-abs(t-1), max(0., t-1))
        if z < levels[1][1]:
            middle = min(1., max(0., (z-levels[0][1])/(levels[1][1]-levels[0][1])))
            rows = (1-middle, middle, 0.)
        else:
            top = min(1., (z-levels[1][1])/(levels[2][1]-levels[1][1]))
            rows = (0., 1-top, top)
        factors = (influence * side * panel * row for side in (1-x, x) for panel in panels for row in rows)
        for group, weight in zip(destinations, factors, strict=True):
            if weight > .000001:
                group.add([i], weight, "REPLACE")
    return cage


def _place_robe_in_vertical_column(root, rig, span, track):
    """Stack under the hand rail while retaining the robe's local-X channel."""
    hand = rig.pose.bones.get(_ARM_SLIDER)
    if hand is None or hand.bone.get("oxal_selector_axis") == 0:
        return
    hand_limit = next((c for c in hand.constraints if c.type == "LIMIT_LOCATION"), None)
    if hand_limit is None or hand_limit.min_z >= 0:
        return
    hand_span = -hand_limit.min_z
    origin = hand.bone.head_local.copy()
    origin.z -= hand_span * 2.25
    with _edit_rig(rig) as bones:
        for name in (_ROBE_SLIDER, _ROBE_TRACK):
            bone = bones[name]
            bone.head, bone.tail = origin, origin + Vector((0, .1, 0))
            bone.align_roll(Vector((1, 0, 0)))  # +X travel points down in the viewport.
            bone.parent = bones[_ARM_SLIDER].parent
            bone.use_connect = False

    half_width = hand_span * .50
    margin = hand_span * .50
    points = [(-margin, 0, -half_width), (-margin, 0, half_width),
              (span+margin, 0, half_width), (span+margin, 0, -half_width),
              (span/2, 0, -half_width), (span/2, 0, half_width)]
    knob = [(-margin*.62, -.002, -half_width*.72), (-margin*.62, -.002, half_width*.72),
            (margin*.62, -.002, half_width*.72), (margin*.62, -.002, -half_width*.72)]
    for name, vertices, edges in ((_ROBE_TRACK, points, [(0,1),(1,2),(2,3),(3,0),(4,5)]),
                                  (_ROBE_SLIDER, knob, [(0,1),(1,2),(2,3),(3,0)])):
        pose = rig.pose.bones[name]
        pose.custom_shape = _make_slider_widget(root, f"生物袍摆控形 · {name}", track, vertices, edges)
        pose.use_custom_shape_bone_size = False
        pose.custom_shape_scale_xyz = (1, 1, 1)
        pose.custom_shape_rotation_euler = pose.custom_shape_translation = (0, 0, 0)
        pose.custom_shape_wire_width = _SELECTOR_WIDTH


def _ensure_robe(root, rig, objects, track):
    slider = rig.pose.bones.get(_ROBE_SLIDER)
    rail = rig.pose.bones.get(_ROBE_TRACK)
    if slider is None or rail is None:
        return
    limit = next((c for c in slider.constraints if c.type == "LIMIT_LOCATION"), None)
    if limit is None or limit.min_x != 0 or limit.max_x < .0001:
        return
    surfaces = [(obj, m) for obj in objects if obj.type == "MESH" for m in obj.modifiers
                if m.type == "LATTICE" and m.name == "袍摆 · 分腿跟随" and m.object is not None]
    if not surfaces:
        return
    span = limit.max_x
    slider_path = slider.path_from_id("location") + "[0]"
    controls = [p for p in rig.pose.bones if p.name.startswith("袍摆·")]
    if not controls:
        _place_robe_in_vertical_column(root, rig, span, track)
        # This is the variant with an authored switch and two follow cages
        # but no independent deform chain.
        for obj, follow in surfaces:
            cage = _independent_robe(root, rig, follow.object, track)
            manual = cast(bpy.types.LatticeModifier, obj.modifiers.new("袍摆 · 独立手调", "LATTICE"))
            manual.object = cage
            manual.vertex_group = follow.vertex_group
            _ensure_single_prop_driver(obj, manual.path_from_id("strength"), rig,
                                       slider_path, "s", f"s >= {span/2!r}")
        slider = rig.pose.bones[_ROBE_SLIDER]
        rail = rig.pose.bones[_ROBE_TRACK]
        controls = [p for p in rig.pose.bones if p.name.startswith("袍摆·")]
    collection = rig.data.collections_all.get(_ROBE_COLLECTION) or rig.data.collections.new(_ROBE_COLLECTION)
    collection.is_visible = True
    main_controls = _visible_control_collection(rig)

    def expose(pose):
        collection.assign(pose.bone)
        # These rigs solo the main control collections by default. A visible
        # flag on the separate robe collection does not override a solo.
        if main_controls is not None:
            main_controls.assign(pose.bone)

    # Keep the authored villager widgets where they already match the row.
    for pose, fixed in ((slider, False), (rail, True)):
        expose(pose)
        set_bone_hidden(pose, False)
        pose.bone.hide_select = fixed
        _copy_face_color(rig, pose)
    widget = None
    for pose in controls:
        expose(pose)
        if pose.custom_shape is None:
            if widget is None:
                # Wire outline of the authored “白珀控形 · 袍摆” widget.
                points = [(-.45, .27, .05), (-.32, .19, .12), (0, .16, .15), (.32, .19, .12),
                          (.45, .27, .05), (.35, .31, .09), (0, .25, .12), (-.35, .31, .09)]
                widget = _make_slider_widget(root, "生物袍摆控形 · 独立", track, points,
                                              [(i, (i+1) % len(points)) for i in range(len(points))])
            pose.custom_shape = widget
            pose.use_custom_shape_bone_size = False
            pose.custom_shape_scale_xyz = (.319, .230, .230) if pose.name.endswith("顶") else (.389, .281, .281)
        _copy_face_color(rig, pose)
        set_bone_hidden(pose, slider.location.x < span/2)
        if hasattr(pose, "hide"):
            owner, path = rig, pose.path_from_id("hide")
            pose.bone.hide = False
        else:
            owner, path = rig.data, pose.bone.path_from_id("hide")
        _ensure_single_prop_driver(owner, path, rig, slider_path,
                                   "s", f"s < {span/2!r}")


def robe_controls_need_restore(rig):
    slider = rig.data.bones.get(_ROBE_SLIDER)
    main = _visible_control_collection(rig)
    return (slider is not None and main is not None and main.name not in slider.collections
            and any(b.name.startswith("袍摆·") for b in rig.data.bones))


def ensure_official_robe_clearance(rig, objects):
    """Apply the villager's authored leg clearance to the deformed robe."""
    for obj in objects:
        clearance = obj.modifiers.get("袍摆 · 抬膝净空")
        follow = obj.modifiers.get("袍摆 · 分腿跟随（官方腿）")
        if not isinstance(clearance, bpy.types.NodesModifier) or not isinstance(follow, bpy.types.LatticeModifier):
            continue
        if clearance.node_group is None or clearance.show_viewport or clearance.show_render:
            continue
        channels = tuple(clearance.path_from_id(ch) for ch in ("show_viewport", "show_render"))
        try:
            for path in channels:
                require_property_edit(obj, path)
        except ValueError:
            # Respect custom visibility animation on previously imported robes.
            continue
        # The clearance uses posed leg proxies. A subsequent lattice would move
        # the cleared surface back through those legs.
        source, destination = (obj.modifiers.find(mod.name) for mod in (clearance, follow))
        if source < destination:
            obj.modifiers.move(source, destination)
        for path in channels:
            _ensure_single_prop_driver(obj, path, rig, '["blockloom_official"]', "official", "official")


def restore_robe_controls(rig):
    if not robe_controls_need_restore(rig):
        return
    data = rig.data
    if data.library or data.override_library or any(obj != rig and obj.data == data for obj in bpy.data.objects):
        raise ValueError("生物骨架只读或被共用，未修改袍摆控制集合")
    main = _visible_control_collection(rig)
    if main is None:
        raise ValueError("生物缺少可见控制集合")
    for bone in data.bones:
        if bone.name in {_ROBE_SLIDER, _ROBE_TRACK} or bone.name.startswith("袍摆·"):
            main.assign(bone)
    rig.update_tag()


def _ensure_arm_switch(root, rig, track):
    """Expose and wire the native left-side arm-switch slider on all foldable creatures."""
    from .creature_parts import ARM_SWITCH

    if not rig.get("oxal_humanoid_can_fold"):
        return
    bone = rig.data.bones.get(_ARM_SLIDER)
    pb = rig.pose.bones.get(_ARM_SLIDER)
    if bone is None or pb is None:
        return

    already_authored = bool(rig.get(ARM_SWITCH))
    skirt_b = rig.data.bones.get("袍摆跟腿 · 内开外关")
    skirt_pb = rig.pose.bones.get("袍摆跟腿 · 内开外关")
    skirt_track_pb = rig.pose.bones.get("袍摆跟腿 · 滑轨")
    skirt_visible = (
        skirt_b is not None
        and skirt_pb is not None
        and not (skirt_pb.hide if hasattr(skirt_pb, "hide") else skirt_b.hide)
        and any(c.is_visible for c in skirt_b.collections)
    )
    skirt_lim = (
        next((c for c in skirt_pb.constraints if c.type == "LIMIT_LOCATION"), None)
        if skirt_pb is not None
        else None
    )
    use_horizontal = (
        skirt_visible
        and skirt_b is not None
        and skirt_pb is not None
        and skirt_track_pb is not None
        and skirt_lim is not None
        and abs(skirt_lim.max_x - skirt_lim.min_x) > 1e-4
    )

    if use_horizontal:
        assert skirt_b is not None and skirt_pb is not None and skirt_track_pb is not None and skirt_lim is not None
        axis = 0
        travel = float(skirt_lim.max_x if abs(skirt_lim.max_x) >= abs(skirt_lim.min_x) else skirt_lim.min_x)
        was_independent = bool(rig.get(_ARM_PROP))
        skirt_vec = (skirt_b.tail_local - skirt_b.head_local).copy()
        skirt_parent_name = skirt_b.parent.name if skirt_b.parent is not None else "头"
        target_pos = skirt_b.head_local - Vector((0, 0, max(.25, abs(travel)*1.2)))
        with _edit_rig(rig) as bones:
            skirt_roll = bones["袍摆跟腿 · 内开外关"].roll if "袍摆跟腿 · 内开外关" in bones else 0.0
            parent_eb = bones.get(skirt_parent_name) or bones.get("头")
            for name in (_ARM_SLIDER, _ARM_TRACK):
                eb = bones.get(name)
                if eb is None:
                    continue
                eb.head = target_pos.copy()
                eb.tail = target_pos + skirt_vec
                eb.roll = skirt_roll
                if parent_eb is not None:
                    eb.parent = parent_eb
                    eb.use_connect = False
        bone = rig.data.bones[_ARM_SLIDER]
        pb = rig.pose.bones[_ARM_SLIDER]
        bone["blockloom_arm_switch_travel"] = travel
        bone["oxal_selector_axis"] = 0
        bone["oxal_selector_direction"] = 1 if travel >= 0 else -1
        if _ARM_TRACK in rig.data.bones:
            rig.data.bones[_ARM_TRACK]["oxal_selector_axis"] = 0
        if skirt_pb.custom_shape is not None:
            pb.custom_shape = skirt_pb.custom_shape
            pb.custom_shape_scale_xyz = skirt_pb.custom_shape_scale_xyz
            pb.custom_shape_translation = skirt_pb.custom_shape_translation
            pb.custom_shape_rotation_euler = skirt_pb.custom_shape_rotation_euler
            pb.use_custom_shape_bone_size = skirt_pb.use_custom_shape_bone_size
        pb_track = rig.pose.bones.get(_ARM_TRACK)
        if pb_track is not None and skirt_track_pb.custom_shape is not None:
            pb_track.custom_shape = skirt_track_pb.custom_shape
            pb_track.custom_shape_scale_xyz = skirt_track_pb.custom_shape_scale_xyz
            pb_track.custom_shape_translation = skirt_track_pb.custom_shape_translation
            pb_track.custom_shape_rotation_euler = skirt_track_pb.custom_shape_rotation_euler
            pb_track.use_custom_shape_bone_size = skirt_track_pb.use_custom_shape_bone_size
        lim = next((c for c in pb.constraints if c.type == "LIMIT_LOCATION"), None)
        if lim is None:
            lim = cast(bpy.types.LimitLocationConstraint, pb.constraints.new("LIMIT_LOCATION"))
        lim.owner_space = "LOCAL"
        lim.use_transform_limit = True
        lim.use_min_x = lim.use_max_x = True
        lim.use_min_y = lim.use_max_y = True
        lim.use_min_z = lim.use_max_z = True
        lim.min_x = min(0.0, travel)
        lim.max_x = max(0.0, travel)
        lim.min_y = lim.max_y = 0.0
        lim.min_z = lim.max_z = 0.0
        pb.location = (travel if was_independent else 0.0, 0.0, 0.0)
        pb.lock_location = (False, True, True)
    else:
        axis = 2
        travel = float(bone.get("blockloom_arm_switch_travel", 0.0))
        if abs(travel) < 1e-5:
            span = abs(float(bone.get("oxal_selector_span", 0.0)))
            if span < 1e-5:
                lim = next((c for c in pb.constraints if c.type == "LIMIT_LOCATION"), None)
                span = max(abs(lim.min_z), abs(lim.max_z)) if lim else abs(_ARM_DEFAULT_TRAVEL)
            direction = float(bone.get("oxal_selector_direction", -1.0)) or -1.0
            travel = span * (1.0 if direction > 0 else -1.0)
            bone["blockloom_arm_switch_travel"] = travel

        if not already_authored:
            target_pos = bone.head_local.copy()
            span = abs(travel)
            for other_name in _LEFT_APPEARANCE_BONES:
                other = rig.data.bones.get(other_name)
                other_pb = rig.pose.bones.get(other_name)
                if other is None or other_pb is None:
                    continue
                other_hidden = other_pb.hide if hasattr(other_pb, "hide") else other.hide
                if not other_hidden and (other.head_local - target_pos).length < max(span * 2.35, 0.40):
                    target_pos.z = other.head_local.z - max(span * 2.45, 0.42)
            _align_vertical_slider(rig, _ARM_SLIDER, pos=target_pos)
            bone = rig.data.bones[_ARM_SLIDER]
            pb = rig.pose.bones[_ARM_SLIDER]
            lim = next((c for c in pb.constraints if c.type == "LIMIT_LOCATION"), None)
            if lim is None:
                lim = cast(bpy.types.LimitLocationConstraint, pb.constraints.new("LIMIT_LOCATION"))
            lim.owner_space = "LOCAL"
            lim.use_transform_limit = True
            lim.use_min_x = lim.use_max_x = True
            lim.use_min_y = lim.use_max_y = True
            lim.use_min_z = lim.use_max_z = True
            lim.min_x = lim.max_x = 0.0
            lim.min_y = lim.max_y = 0.0
            lim.min_z = min(0.0, travel)
            lim.max_z = max(0.0, travel)
        pb.lock_location = (True, True, False)

    rig[ARM_SWITCH] = _ARM_SLIDER
    pb.lock_rotation = (True, True, True)
    pb.lock_rotation_w = True
    pb.lock_scale = (True, True, True)
    pb_track = rig.pose.bones.get(_ARM_TRACK)
    if pb_track is not None:
        pb_track.lock_location = (True, True, True)
        pb_track.lock_rotation = (True, True, True)
        pb_track.lock_rotation_w = True
        pb_track.lock_scale = (True, True, True)

    _ensure_bone_visible_with_widget(root, rig, _ARM_SLIDER, track, align=not use_horizontal)

    if _ARM_PROP not in rig:
        rig[_ARM_PROP] = False
    prop_dp = f'["{_ARM_PROP}"]'
    if use_horizontal or not rig.animation_data or rig.animation_data.drivers.find(prop_dp) is None:
        loc = Vector(pb.location)
        if not use_horizontal and bool(rig[_ARM_PROP]) and abs(loc.z) < 1e-5:
            pb.location = (loc.x, loc.y, travel)
        _ensure_single_prop_driver(
            rig,
            prop_dp,
            rig,
            f'pose.bones["{_ARM_SLIDER}"].location[{axis}]',
            "slider",
            f"slider / ({travel:.16g}) >= 0.5",
            replace=use_horizontal,
        )

    folded_pb = rig.pose.bones.get("交叠手")
    if folded_pb is not None:
        _ensure_single_prop_driver(
            rig.data,
            folded_pb.bone.path_from_id("hide"),
            rig,
            prop_dp,
            "player",
            "player >= .5",
        )
        if hasattr(folded_pb, "hide"):
            _ensure_single_prop_driver(
                rig,
                folded_pb.path_from_id("hide"),
                rig,
                prop_dp,
                "player",
                "player >= .5",
            )

    wire_arm_part_drivers(root, rig)


def _selector_bounds(controls, *, include_travel=True, rail_shift=None):
    """Front-view footprint of both widgets across the whole slider travel."""
    points = []
    for pose in controls:
        shape = pose.custom_shape
        if not isinstance(shape.data, bpy.types.Mesh):
            continue
        bone = pose.bone
        factor = bone.length if pose.use_custom_shape_bone_size else 1.0
        frame = pose.matrix @ Matrix.Translation(-pose.location)
        if rail_shift is not None and pose == controls[-1]:
            frame.translation += rail_shift
        transform = (frame @ Matrix.Translation(pose.custom_shape_translation)
                     @ pose.custom_shape_rotation_euler.to_matrix().to_4x4()
                     @ Matrix.Diagonal(tuple(v * factor for v in pose.custom_shape_scale_xyz) + (1.0,)))
        limit = next((c for c in pose.constraints if c.type == "LIMIT_LOCATION" and c.owner_space == "LOCAL"), None)
        offsets = [Vector((0, 0, 0))]
        if include_travel and limit is not None:
            for axis, channel in enumerate("xyz"):
                if pose.lock_location[axis]:
                    continue
                for edge in ("min", "max"):
                    if getattr(limit, f"use_{edge}_{channel}"):
                        offset = Vector((0, 0, 0))
                        offset[axis] = getattr(limit, f"{edge}_{channel}")
                        offsets.append(frame.to_3x3() @ offset)
        points.extend(transform @ v.co + offset for v in shape.data.vertices for offset in offsets)
    return (Vector(tuple(min(p[i] for p in points) for i in range(3))),
            Vector(tuple(max(p[i] for p in points) for i in range(3))))


def _layout_eye_switch(rig, objects):
    """Keep the authored appearance group and give the eye switch its own space."""
    from .creature_head_squish import _head_descendants, _is_head_mesh

    eye = rig.pose.bones.get(_EYE_SLIDER)
    rail = rig.pose.bones.get(_EYE_TRACK)
    if not eye or not rail or not eye.custom_shape or not rail.custom_shape:
        return
    if not all(isinstance(p.custom_shape.data, bpy.types.Mesh) and p.custom_shape.data.vertices for p in (eye, rail)):
        return

    cast(bpy.types.ViewLayer, bpy.context.view_layer).update()
    graph = bpy.context.evaluated_depsgraph_get()
    inverse = rig.matrix_world.inverted_safe()
    descendants = _head_descendants(rig)
    meshes = [o for o in objects if _is_head_mesh(o, rig, descendants) and not o.hide_render]
    face = [o for o in meshes if o.get("oxal_humanoid_part") in {"head/eye_control", "base/head", "layer0/head"}]
    points = []
    for obj in face or meshes:
        evaluated = obj.evaluated_get(graph)
        matrix = inverse @ evaluated.matrix_world
        points.extend(matrix @ v.co for v in evaluated.data.vertices)
    if not points:
        return
    left, right = min(p.x for p in points), max(p.x for p in points)
    bottom, top = min(p.z for p in points), max(p.z for p in points)
    width = right - left
    if width <= 1e-5:
        return
    gap = width * .09

    authored = ("外观 · type · 轨道", "外观 · profession · 轨道")
    tracks = [rig.pose.bones.get(name) for name in authored]
    tracks = [p for p in tracks if p and p.custom_shape and isinstance(p.custom_shape.data, bpy.types.Mesh)
              and p.custom_shape.data.vertices and not p.bone.hide]
    generated = eye.custom_shape.name.startswith("生物外观控形") and rail.custom_shape.name.startswith("生物外观控形")
    rail_shift = None
    if generated:
        span = float(eye.bone.get("oxal_selector_span", 0))
        travel = span * eye.matrix.to_3x3().col[2].length
        if 1e-5 < travel < width * .13 and eye.parent and eye.parent == rail.parent:
            # Scale the display and travel together. The original local
            # numbers, limits, drivers and animation keys remain in use.
            name = "排版尺寸 · 眼睛开关"
            with _edit_rig(rig) as bones:
                slider = bones[_EYE_SLIDER]
                parent = bones.new(name)
                parent.matrix = slider.matrix
                parent.length = slider.length
                parent.parent = slider.parent
                parent.use_deform = False
                slider.parent = parent
                bones[_EYE_TRACK].parent = parent
            parent_pose = rig.pose.bones[name]
            parent_pose.scale.z = width * .13 / travel
            assign_hidden_collection(rig, parent_pose.bone)
            cast(bpy.types.ViewLayer, bpy.context.view_layer).update()
        # The generated rails start at zero travel. Some older rigs have
        # a rail bone offset that belongs to their original custom shape.
        rail_shift = (eye.matrix @ Matrix.Translation(-eye.location)).translation - rail.head
        for control, minimum in ((eye, .125), (rail, .18)):
            low, high = _selector_bounds((control,), include_travel=False)
            display_width = high.x - low.x
            if 1e-5 < display_width < width * minimum:
                control.custom_shape_scale_xyz.x *= width * minimum / display_width
        low, high = _selector_bounds((eye,), include_travel=False)
        if 1e-5 < high.z - low.z < width * .11:
            eye.custom_shape_scale_xyz.z *= width * .11 / (high.z - low.z)

    low, high = _selector_bounds((eye, rail), rail_shift=rail_shift)
    center = (low.z + high.z) / 2
    robe = rig.pose.bones.get(_ROBE_TRACK)
    robe_bounds = (_selector_bounds((robe,)) if tracks and robe and robe.custom_shape
                   and isinstance(robe.custom_shape.data, bpy.types.Mesh) and robe.custom_shape.data.vertices else None)
    if robe_bounds:
        robe_low, robe_high = robe_bounds
        # The eye control belongs in the gap below the upper horizontal
        # rail, on the same centerline as the two horizontal controls.
        delta = Vector(((robe_low.x + robe_high.x - low.x - high.x) / 2,
                        0, robe_low.z - gap * .65 - high.z))
    elif tracks:
        group_left = min(_selector_bounds((track,))[0].x for track in tracks)
        reference_height = bottom + (top - bottom) * .57
        delta = Vector((group_left - gap - high.x, 0, reference_height - center))
    else:
        # Retain a correctly placed native switch. Correct outliers such as
        # the baby skeleton whose posed head shifts the entire switch left.
        distance = left - high.x
        x = left - gap - high.x if distance < gap / 2 or distance > width * .32 else 0
        z = bottom + (top - bottom) * .57 - center if not bottom <= center <= top else 0
        delta = Vector((x, 0, z))

    offsets = {}
    for control in (eye, rail):
        shift = delta + rail_shift if control == rail and rail_shift is not None else delta
        pose_to_rest = control.bone.matrix_local.to_3x3() @ control.matrix.to_3x3().inverted_safe()
        offsets[control.name] = pose_to_rest @ shift

    # Keep the two horizontal controls stacked and of the same width on
    # villagers. Their compact baby transforms can make the authored rows overlap.
    hand = rig.pose.bones.get(_ARM_SLIDER)
    hand_rail = rig.pose.bones.get(_ARM_TRACK)
    if robe_bounds and hand and hand_rail and not hand.lock_location[0]:
        _, hand_high = _selector_bounds((hand, hand_rail))
        down = min(0.0, low.z + delta.z - hand_high.z - gap * .65)
        for control in (hand, hand_rail):
            pose_to_rest = control.bone.matrix_local.to_3x3() @ control.matrix.to_3x3().inverted_safe()
            offsets[control.name] = pose_to_rest @ Vector((0, 0, down))

    if tracks:
        group_controls = [eye, rail]
        for key in ("外观 · type", "外观 · profession", _ROBE_SLIDER, _ROBE_TRACK, _ARM_SLIDER, _ARM_TRACK):
            control = rig.pose.bones.get(key)
            if control and control.custom_shape and isinstance(control.custom_shape.data, bpy.types.Mesh):
                group_controls.append(control)
        shoulder_edges = []
        for obj in objects:
            if (obj.type != "MESH" or obj.hide_render
                    or obj.get("oxal_humanoid_part") not in {"base/left_arm", "base/right_arm", "base/folded_arms"}):
                continue
            evaluated = obj.evaluated_get(graph)
            matrix = inverse @ evaluated.matrix_world
            shoulder_edges.extend((matrix @ Vector(p)).x for p in evaluated.bound_box)
        if shoulder_edges and hand and hand_rail and not hand.lock_location[0]:
            _, hand_high = _selector_bounds((hand, hand_rail))
            left_shift = min(0.0, min(shoulder_edges) - gap - hand_high.x)
            for control in [*group_controls, *tracks]:
                pose_to_rest = control.bone.matrix_local.to_3x3() @ control.matrix.to_3x3().inverted_safe()
                offsets[control.name] = offsets.get(control.name, Vector()) + pose_to_rest @ Vector((left_shift, 0, 0))

    with _edit_rig(rig) as bones:
        for name, shift in offsets.items():
            bone = bones[name]
            bone.head += shift
            bone.tail += shift

def ensure(root, rig, objects, track, *, species=None):
    """Apply helper visibility fixes and left-side appearance / red-eye / arm-switch controls."""
    from .creature_armor_fit import ensure_armored_robe

    _hide_helper_lattices(objects)

    # The snout and adult tusks are already weighted to this head-local bone.
    # Only unlock the freshly appended controller, retaining its rest pose and rotation.
    if root.get("blockloom_creature_key") in PIGLIN_NOSES:
        rig.pose.bones["鼻子"].lock_location = (False, False, False)
        # Blender 5 hides unassigned bones while collections are soloed.
        controls = _visible_control_collection(rig)
        if controls is not None:
            for name in ("鼻子", "L.耳朵", "R.耳朵"):
                bone = rig.data.bones.get(name)
                if bone is not None and not bone.collections:
                    controls.assign(bone)

    # 1. Restore all hidden driven left-side appearance controllers (eyes, blind_eye_red, hat).
    for bname in _LEFT_APPEARANCE_BONES:
        if bname in rig.data.bones and (bname == _EYE_SLIDER or _has_driver_referencing(rig, objects, bname)):
            if bname == "外观 · hat" and not _wire_hat_visibility(rig, objects):
                continue
            _ensure_bone_visible_with_widget(root, rig, bname, track, align=bname != _EYE_SLIDER)

    # 2. Expose and wire native arm-switch controller for all foldable creatures.
    _ensure_arm_switch(root, rig, track)
    if species == "witch":
        _ensure_witch_hat(root, rig, objects, track)

    # Install after hand alignment so the robe-only controls do not determine
    # the hand-slider layout on illusioners and other illagers.
    _ensure_robe(root, rig, objects, track)
    ensure_armored_robe(root, rig, objects, track)
    if root.get("blockloom_creature_key") == "villager":
        ensure_official_robe_clearance(rig, objects)

    from .creature_native_eyes import install as install_legacy_eyes
    if not install_legacy_eyes(root, rig, objects, track):
        pupil_meshes = _find_red_pupil_meshes(objects)
        if pupil_meshes:
            _ensure_eye_slider_and_driver(root, rig, track)
            for obj, mat_idx in pupil_meshes:
                _wire_red_pupil_mask(obj, rig, mat_idx)
        else:
            _ensure_split_eye_switch(root, rig, objects, track)
    if species == "copper_golem":
        from .creature_copper_oxidation import install
        install(root, rig, track)
    _layout_eye_switch(rig, objects)
    from .creature_body_widgets import align as align_body_widgets
    from .creature_control_layout import arrange

    arrange(root, rig, objects, track, species)
    align_body_widgets(rig, objects)
