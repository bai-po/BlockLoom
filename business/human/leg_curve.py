"""Transfer the Ice Cube villager's two rigid leg sections onto a Bai-Po rig."""

import json
import math
from functools import lru_cache
from pathlib import Path

import bpy
from mathutils import Matrix

_PROFILE = Path(__file__).resolve().parents[2] / "asset/human/villager_knee_fold.json"
SCHEMA = "blockloom_ice_cube_knee"
REVISION = 7


@lru_cache(maxsize=1)
def _fold_rows():
    return json.loads(_PROFILE.read_text(encoding="utf8"))["rows"]


def refine_knee(cage, rig, drive):
    """Refine the inside crease, square tip and transition into the native ankle."""
    keys = cage.data.shape_keys
    side = cage.get("blockloom_limb_side") or cage.name[0]
    shin = rig.data.bones[side + ".小腿IK"]
    shin_group = cage.vertex_groups[shin.name]
    ankle_group = cage.vertex_groups[side + ".小腿弯曲-绑定"]
    tangent = "tan(min(3,max(0,bend))*0.5)"
    excess = f"max(0,min(2,{tangent})-1)"
    tip = f"(min(2,{tangent})-0.70*{excess})"
    # Above the authored tangent limit, the original overflow curves interpolate
    # the last quad. The shorter tip meets its shin in the same bone-local plane.
    def driven_key(name, expression):
        key = keys.key_blocks.get(name)
        if key is None:
            key = cage.shape_key_add(name=name, from_mix=False)
        animation = keys.animation_data
        curve = animation.drivers.find(key.path_from_id("value")) if animation else None
        if curve:
            curve.driver.expression = expression
        else:
            drive(key, "value", rig, expression, shin)
        return key

    outer_depth = driven_key("外折 · 极限深度",
                             f"max(0,1-{tip}/max(0.00001,{tangent})) if bend>pi/2 and style>=0.5 else 0")
    outer_length = driven_key("外折 · 极限高度", f"0.70*{excess} if style>=0.5 else 0")
    square = keys.key_blocks["外折 · 方角"]
    separate = driven_key("膝窝 · 左右错面", "min(1,max(0,(bend-0.7)/0.8))")
    fold_gap = driven_key("膝窝 · 后壁错面", "min(1,max(0,(bend-0.7)/0.8))")
    # The facing sidewalls pass each other at mid-flexion. Once folded past
    # each other they need only their original clearance.
    clearance = driven_key("膝窝 · 中段侧移",
                           "min(1,max(0,(bend-0.7)/0.8))*min(1,max(0,(2.27-bend)/0.24))")
    # At deep flexion the inner miter protrudes behind the original calf.
    # Bring its two contact faces in along their common bisector. Expressing
    # that same displacement in each bone's frame keeps the fold closed.
    relief = "0.10*(1-cos(pi*min(1,max(0,(bend-1.65)/0.55))))"
    calf_depth = driven_key("屈膝 · 后缘深度", f"{relief}*cos(bend*0.5)")
    calf_length = driven_key("屈膝 · 后缘长度", f"{relief}*sin(bend*0.5)")
    for i, point in enumerate(keys.reference_key.data):
        co = point.co
        row = co.z / 4
        outer_depth.data[i].co = co
        outer_length.data[i].co = co
        separate.data[i].co = co
        fold_gap.data[i].co = co
        clearance.data[i].co = co
        calf_depth.data[i].co = co
        calf_length.data[i].co = co
        if co.y < 0:
            # All three components of the upper face must end at the same
            # ring. Different falloffs put a second corner below the shorts.
            influence = max(0, 1 - abs(row) / (2.65 if row > 0 else 2.5))
            if row > 0:
                square.data[i].co.z = co.z + co.y * 16 * influence
            outer_depth.data[i].co.y -= co.y * influence
            outer_length.data[i].co.z -= (1 if row >= 0 else -1) * co.y * 16 * influence
            # Hand off the boot front gradually to its native six-segment B-Bone.
            # The narrow blend on the back holds the folded knee panels together.
            if -4 < row < -1.25:
                t = min(1, (-row - 1.25) / 2.4)
                weight = 0.3 * t + 0.7 * t * t * (3 - 2 * t)
                shin_group.add([i], 1 - weight, 'REPLACE')
                ankle_group.add([i], weight, 'REPLACE')
        elif -3.5 < row < 4:
            # Separate only the overlapping sidewalls across the leg's width.
            order = min((row + 3.5) / 6.5, 1) * min(4 - row, 1)
            separate.data[i].co.x -= co.x * 0.004 * order
            clearance.data[i].co.x -= co.x * 0.027 * order
        if co.y > 0 and 0 < row < 6:
            # Ease the upper inner-knee sidewall past the overlapping side face.
            separate.data[i].co.x += co.x * 0.004 * min(row, 1, 6 - row)
        if co.y > 0:
            # The returning strips on the back of the outer skin can coincide
            # across their full width. Separate them along their local normal,
            # tapering to zero at the hinge and before the native ankle.
            taper = min(1, max(0, (4.75 - abs(row)) / 1.5))
            fold_gap.data[i].co.y -= co.y * min(abs(row) / 4.5, 1) * taper * 0.035
            back = co.y * min(1, max(0, (5.7 - abs(row)) / 1.5))
            calf_depth.data[i].co.y -= back
            calf_length.data[i].co.z -= (1 if row >= 0 else -1) * back * 16
    cage[SCHEMA] = REVISION


def _mesh_to_rig(mesh, rig, cage, old_frame):
    if mesh.parent == cage and mesh.parent_type == "OBJECT":
        return old_frame @ mesh.matrix_parent_inverse @ mesh.matrix_basis
    matrix = mesh.matrix_parent_inverse @ mesh.matrix_basis
    parent = mesh.parent
    while parent and parent != rig:
        matrix = parent.matrix_parent_inverse @ parent.matrix_basis @ matrix
        parent = parent.parent
    if parent == rig:
        return matrix
    return rig.matrix_world.inverted() @ mesh.matrix_world


def _target_leg_mesh(cage, objects):
    direct = [
        child for child in cage.children
        if child.type == "MESH"
        and any(m.type == "LATTICE" and m.object == cage for m in child.modifiers)
    ]
    if direct:
        return direct[0]
    if objects is None:
        raise StopIteration
    candidates = [
        obj for obj in objects
        if obj.type == "MESH"
        and any(m.type == "LATTICE" and m.object == cage for m in obj.modifiers)
    ]
    preferred = [
        obj for obj in candidates
        if obj.get("oxal_humanoid_role") in ("left_leg", "right_leg")
        or not obj.name.startswith(("袍摆净空", "盔甲"))
    ]
    return (preferred or candidates)[0]


def setup_knee(cage, rig, skin, drive, record, old_frame, *, side=None, objects=None):
    side = side or cage.name[0]
    if side != cage.name[0]:
        cage["blockloom_limb_side"] = side
    thigh, shin, ankle_segment = (rig.data.bones[side + suffix]
                                 for suffix in (".大腿IK绑定", ".小腿IK", ".小腿弯曲-绑定"))
    # Measure the unposed inner skin. A cage may be rebuilt on a posed instance,
    # and its evaluated bounding box at that point already contains a bent leg.
    mesh = _target_leg_mesh(cage, objects)
    rest = _mesh_to_rig(mesh, rig, cage, old_frame)
    points = [rest @ v.co for v in mesh.data.vertices]
    depths = [point.y for point in points]
    xs = [point.x for point in points]
    radius = (max(depths) - min(depths)) / 2
    step = radius / 2
    subdivisions = 4
    spacing = step / subdivisions
    width = max(radius * 4, (max(xs) - min(xs)) * 1.4)
    frame = Matrix.Diagonal((width, radius * 2, spacing, 1))
    seam = min(points, key=lambda p: abs(p.z - shin.head_local.z)).z
    if mesh.parent == cage:
        frame.translation = shin.head_local.copy()
        frame.translation.z = seam
    else:
        frame.translation = ((min(xs) + max(xs)) / 2, (min(depths) + max(depths)) / 2, seam)
    # The 13 authored rows occupy -6..6. Extra guard planes extend rigid
    # transformations to thick second layers, long creature legs and shoe ends.
    max_z_span = max(abs(max(p.z for p in points) - seam), abs(min(p.z for p in points) - seam))
    half_rows = max(7, math.ceil(max_z_span / step) + 1)
    lattice = bpy.data.lattices.new(side + "膝 · Ice Cube")
    record(lattice)
    lattice.points_u, lattice.points_v, lattice.points_w = 2, 4, (2 * half_rows + 1) * subdivisions + 1
    lattice.interpolation_type_u = lattice.interpolation_type_v = lattice.interpolation_type_w = 'KEY_LINEAR'
    child_inverse = frame.inverted() @ old_frame
    for child in cage.children:
        child.matrix_parent_inverse = child_inverse @ child.matrix_parent_inverse
    cage.data = lattice
    cage.matrix_parent_inverse = Matrix.Identity(4)
    cage.matrix_basis = frame
    # Retire only A41's generated modifiers and switch drivers. The original
    # armature points to the instance's rig even after leg parts are exchanged.
    for modifier in list(cage.modifiers):
        if modifier.type == 'HOOK' and modifier.name.startswith("直角膝 · "):
            modifier.driver_remove("strength")
            cage.modifiers.remove(modifier)
    for prop in ("show_viewport", "show_render"):
        if skin.driver_remove(prop):
            setattr(skin, prop, True)
    skin.use_deform_preserve_volume = False
    groups = [cage.vertex_groups.get(b.name) or cage.vertex_groups.new(name=b.name)
              for b in (thigh, shin, ankle_segment)]
    cage.shape_key_add(name="基型", from_mix=False)
    record(lattice.shape_keys)

    def new_key(name, expression, maximum=1):
        key = cage.shape_key_add(name=name, from_mix=False)
        key.slider_max = maximum
        drive(key, "value", rig, expression, shin)
        return key

    # The original rig uses two tangent F-curve functions with these limits.
    angle = "min(3.0,max(0,bend))"
    tangent = f"tan({angle}*0.5)"
    inner = new_key("内折 · 主折线", f"min(2,{tangent})", 2)
    deep = new_key("内折 · 深屈膝", f"max(0,min(1,{tangent}-1))")
    outer = new_key("外折 · 方角", f"min(2,{tangent}) if style>=0.5 else 0", 2)
    # Describe the round outside in the coordinate frame of its rigid section.
    # The back points share the original villager's keys in both modes.
    round_rows = {}
    for ring in range(subdivisions):
        fraction = (1 - ring / subdivisions) / 2
        phase = f"({fraction}*{angle})"
        # Circular fillet tangent to both outer faces one pixel from the hinge.
        radius_ratio = f"(1+0.5/max(0.00001,{tangent}))"
        when = " if style<0.5 and bend>0.0001 else 0"
        lateral = new_key(f"圆膝 {ring} · 深度", f"{radius_ratio}*(1-cos({phase}))" + when, 2)
        vertical = new_key(f"圆膝 {ring} · 高度", f"{radius_ratio}*sin({phase})-{fraction}" + when, 2)
        round_rows[ring] = (lateral, vertical)
    align = new_key("折线 · 对齐网格横排", "min(1,max(0,bend)*2)")
    # At extreme flexion the original keys reach their authored limits. Its
    # unsplit face still interpolates between the upper and lower rigid rings.
    when = " if bend>2.21429744 else 0"
    limit_y = new_key("内折 · 极限深度", f"1-cos({angle})-2*sin({angle})" + when, 3)
    limit_z = new_key("内折 · 极限高度", f"sin({angle})-2*(1+cos({angle}))" + when, 2)

    profile = _fold_rows()
    for i, p in enumerate(lattice.points):
        row = p.co.z / subdivisions
        # Use a single rigid assignment per ring through the joint.
        # The original six-segment B-Bone ends at 脚腕. Its end handle controls
        # the shoe as well as the ankle crease, including when the ankle is free.
        foot_weight = max(0, min(1, (-2.5 - row) / 1.5))
        if foot_weight:
            groups[2].add([i], foot_weight, 'REPLACE')
        if foot_weight < 1:
            groups[0 if row >= 0 else 1].add([i], 1 - foot_weight, 'REPLACE')
        if abs(row) > 6:
            continue
        lo, hi = math.floor(row), math.ceil(row)
        a, b = profile[lo + 6], profile[hi + 6]
        if -1 < row < 0:
            b = [-value for value in b]
        mix = row - lo
        front1, _, back1, back2 = (v * (1-mix) + w * mix for v, w in zip(a, b))
        depth_scale = abs(p.co.y) * 2
        # Profile offsets are in half-depths; lattice Z coordinates are pixels.
        scale_z = depth_scale * radius / spacing
        # Move all rows that coincide on the inside crease by the same amount.
        # Moving only the center inverts the narrow faces beside it at 90°.
        align.data[i].co.z += (shin.head_local.z - seam) * min(1, max(0, 4 - abs(row))) / spacing
        if -1 < row < 0 and p.co.y > 0:
            limit_y.data[i].co.y -= p.co.y * mix
            limit_z.data[i].co.z -= p.co.y * radius * 2 / spacing * mix
        if p.co.y > 0:
            inner.data[i].co.z += back1 * scale_z
            deep.data[i].co.z += back2 * scale_z
        else:
            outer.data[i].co.z += front1 * scale_z
            ring = round(abs(p.co.z))
            if ring in round_rows:
                lateral, vertical = round_rows[ring]
                lateral.data[i].co.y += depth_scale / 2
                vertical.data[i].co.z += (1 if row < 0 else -1) * scale_z
    refine_knee(cage, rig, drive)
    if "blockloom_villager_knee_fold" in cage:
        del cage["blockloom_villager_knee_fold"]

