"""Hide helper lattices and restore/wire left-side appearance & red-eye controls on creatures."""

from typing import cast

import bpy
from mathutils import Vector

from ..human import head_squish
from ..human.human_parts import _edit_rig

_RED_EYE_PROP = "oxal_humanoid_controlled_eyes"
_EYE_SLIDER = "外观 · eyes"
_EYE_TRACK = "外观 · eyes · 轨道"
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


def _track_widget(root, name, span, track):
    hw = span * 0.50
    top = span * 0.50
    bot = -span - span * 0.50
    mid = -span * 0.50
    verts = [
        (hw, 0.0, top), (-hw, 0.0, top), (-hw, 0.0, bot), (hw, 0.0, bot),
        (hw, 0.0, mid), (-hw, 0.0, mid),
    ]
    edges = [(0, 1), (1, 2), (2, 3), (3, 0), (4, 5)]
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


def _ensure_bone_visible_with_widget(root, rig, bone_name, track):
    bone = rig.data.bones.get(bone_name)
    pb = rig.pose.bones.get(bone_name)
    if bone is None or pb is None:
        return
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
        b.hide = False
        if ctrl_col is not None and ctrl_col.name not in b.collections:
            ctrl_col.assign(b)
        if p.custom_shape is None:
            wgt = (
                _track_widget(root, f"生物外观控形 · {bname}", span, track)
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

    _ensure_bone_visible_with_widget(root, rig, _EYE_SLIDER, track)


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


def ensure(root, rig, objects, track):
    """Apply helper visibility fixes and left-side appearance / red-eye controls to a creature."""
    _hide_helper_lattices(objects)

    # 1. Restore all hidden driven left-side appearance controllers (eyes, blind_eye_red, hat).
    for bname in _LEFT_APPEARANCE_BONES:
        if bname in rig.data.bones and _has_driver_referencing(rig, objects, bname):
            _ensure_bone_visible_with_widget(root, rig, bname, track)

    # 2. Ensure every creature with red pupil geometry has a working left-side toggle.
    pupil_meshes = _find_red_pupil_meshes(objects)
    if pupil_meshes:
        _ensure_eye_slider_and_driver(root, rig, track)
        for obj, mat_idx in pupil_meshes:
            _wire_red_pupil_mask(obj, rig, mat_idx)
