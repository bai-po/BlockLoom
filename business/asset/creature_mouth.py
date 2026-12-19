"""Segmented speech for the existing villager face controls, in head-local skin pixels."""

import json
from typing import cast

import bpy
from mathutils import Matrix, Vector

from ...util.bone_visibility import set_bone_hidden
from ..human import head_squish
from ..human.human_parts import _edit_rig
from .creature_control_layout import _frame, _selector_color, _selectors
from .creature_controls import _make_slider_widget
from .creature_head_squish import _add_active_driver, _to_rig_matrix
from .creature_packs import KEY as TEXTURE_KEY

VERSION = "blockloom_villager_mouth"
REVISION = 3
_SPECIES = {
    "villager", "baby_villager", "zombie_villager", "baby_zombie_villager",
    "witch", "wandering_trader", "evoker", "illusioner", "pillager", "vindicator",
}
_FRAME, _PAD, _MOVER = "嘴巴控制器", "嘴巴控制器-控制", "嘴巴"
_MODE = "嘴巴 · 左原版 右开启"
_RAIL = _MODE + " · 轨道"
_TRAVEL = .2
# Same local travel and five threshold crossings as the human's discrete pad.
_WIDE = "round((1-(v+0.3)/0.301)*5)/5"
_OPEN = "round(((v+0.0001)/0.3001)*5)/5"


def supports(root):
    return root.get("blockloom_creature_key") in _SPECIES


def _mode_input(driver, rig):
    var = driver.variables.new()
    var.name, var.type = "mode", "SINGLE_PROP"
    var.targets[0].id = rig
    var.targets[0].data_path = rig.pose.bones[_MODE].path_from_id("location") + "[0]"
    return f"mode >= {-_TRAVEL / 2}"


def _switch_offset(owner, path, rig, value):
    driver = owner.driver_add(path, 0).driver
    driver.type = "SCRIPTED"
    driver.expression = f"{value!r} if {_mode_input(driver, rig)} else 0"


def _clean_lip(root, rig):
    """Switch the projected base skin and Solid's atlas without editing the source UVs."""
    species = root["blockloom_creature_key"]
    # This row of the trader's skin is the continuous red scarf.
    if species == "wandering_trader":
        return
    head = next(o for o in root.all_objects if o.get("oxal_humanoid_part") == "head/eye_control")
    mesh = head.data
    profile = json.loads(head["oxal_humanoid_head_profile"])
    width, height = profile["atlas"]
    left, _, right, bottom = profile["native_front"]
    center = (left + right) // 2
    half = 1 if species == "witch" else 2
    first = bottom - (1 if species.startswith("baby_") else 2)
    last = bottom if species in {"evoker", "illusioner", "pillager", "vindicator"} else first + 1
    # The lattice subdivides the front into fractions of a texel. Keep the
    # offset constant across each piece, with a sharp border at the next one.
    offsets = mesh.attributes.new("分段嘴 · 面颊偏移", "FLOAT_VECTOR", "FACE")
    uv = mesh.uv_layers[0].uv
    preview = mesh.uv_layers.active.uv
    materials = set()
    shifts = {}
    for poly in mesh.polygons:
        if poly.normal.y > -.99:
            continue
        points = [uv[i].vector for i in poly.loop_indices]
        if not all(center - half - .001 <= p.x * width <= center + half + .001
                   and first - .001 <= (1 - p.y) * height <= last + .001 for p in points):
            continue
        column = int(sum(p.x for p in points) * width / len(points))
        cheek = center - half - 1 if column < center else center + half
        offsets.data[poly.index].vector = ((cheek - column) / width, 0, 0)
        materials.add(mesh.materials[poly.material_index])
        # Solid texture mode uses a separate appearance atlas on villagers.
        # Derive its horizontal stride from this texel, including baby atlases.
        us = [preview[i].vector.x for i in poly.loop_indices]
        delta = (cheek - column) * (max(us) - min(us))
        for vertex in poly.vertices:
            shifts[vertex] = delta
    if len(materials) != 1:
        raise ValueError("无法定位村民原生嘴部的皮肤材质")
    # The imported head is split at texel boundaries. Use one weighted
    # translation per direction so each outfit retains its own atlas tile.
    for direction, side in ((-1, "左"), (1, "右")):
        group = head.vertex_groups.new(name="分段嘴 · " + side + "颊")
        distance = max(direction * delta for delta in shifts.values())
        for vertex, delta in shifts.items():
            if direction * delta > 0:
                group.add([vertex], abs(delta) / distance, "REPLACE")
        warp = cast(bpy.types.UVWarpModifier, head.modifiers.new(group.name, "UV_WARP"))
        warp.vertex_group, warp.uv_layer = group.name, mesh.uv_layers.active.name
        _switch_offset(warp, "offset", rig, direction * distance)
    tree = materials.pop().node_tree
    # All four illager choices share the same projected coordinate. Leave
    # profession, biome, brow, eyelid and overlay samplers on their own UVs.
    targets = [n.inputs[0] for n in tree.nodes if n.type == "TEX_IMAGE" and n.get(TEXTURE_KEY)
               and n.inputs[0].is_linked and n.inputs[0].links[0].from_node.type == "COMBXYZ"]
    sources = {socket.links[0].from_socket for socket in targets}
    if len(sources) != 1:
        raise ValueError("缺少村民原生嘴部的独立贴图投影")
    source = sources.pop()
    shift = tree.nodes.new("ShaderNodeAttribute")
    shift.attribute_name = offsets.name
    add = tree.nodes.new("ShaderNodeVectorMath")
    add.operation = "MULTIPLY_ADD"
    add.label = "分段嘴 · 切换原生嘴像素"
    add.location = source.node.location + Vector((190, 0))
    shift.location = source.node.location + Vector((0, -260))
    tree.links.new(shift.outputs["Vector"], add.inputs[0])
    tree.links.new(source, add.inputs[2])
    _switch_offset(add.inputs[1], "default_value", rig, 1)
    for socket in targets:
        tree.links.new(add.outputs[0], socket)


def _landmarks(root, rig):
    parts = {o.get("oxal_humanoid_part"): o for o in root.all_objects if o.type == "MESH"}

    def points(obj):
        m = _to_rig_matrix(obj, rig)
        return [m @ v.co for v in obj.data.vertices]

    face = points(parts["head/eye_control"])
    left, right = min(p.x for p in face), max(p.x for p in face)
    pixel = (right - left) / 8
    bottom = min(p.z for p in face)
    front = min(p.y for p in face)
    if "head/overlay_occlusion" in parts:
        front = min(front, min(p.y for p in points(parts["head/overlay_occlusion"])))
    # The adult zombie villager has its nose in the first native detail mesh.
    nose = parts.get("base/nose") or parts["base/native_detail_1"]
    bridge = max(p.z for p in points(nose))
    room = min(3 * pixel, bridge - bottom)
    center = Vector(((left + right) / 2, front - .018 * pixel, bottom + .55 * room))
    return center, pixel, room


def _mode_widget(root, rig, track):
    # Share the pad's scale, so adult and baby Actions use the same X range.
    # A flat dash and an open mouth mark the left and right detents.
    points, edges = [], []

    def line(*coords):
        start = len(points)
        points.extend((x, 0, z) for x, z in coords)
        edges.extend((i, i + 1) for i in range(start, len(points) - 1))

    def box(x, w, h):
        line((x - w, -h), (x + w, -h), (x + w, h), (x - w, h))
        edges.append((len(points) - 1, len(points) - 4))

    for name in (_RAIL, _MODE):
        is_rail = name == _RAIL
        pose = rig.pose.bones[name]
        for collection in rig.data.bones[_PAD].collections:
            collection.assign(pose.bone)
        pose.bone.hide_select = is_rail
        pose.lock_location = (is_rail, True, True)
        pose.lock_rotation = pose.lock_scale = (True, True, True)
        pose.use_custom_shape_bone_size = False
        pose.custom_shape_wire_width = 1.5 if is_rail else 2.5
        _selector_color(pose, rail=is_rail)
        if is_rail:
            box(0, .2, .072)
            line((0, -.072), (0, .072))
            line((-.138, 0), (-.062, 0))
            box(.1, .038, .021)
            line((.062, -.009), (.138, -.009))
        else:
            box(0, .078, .053)
            pose.color.custom.normal = (.23, .94, .54)
        pose.custom_shape = _make_slider_widget(root, "侧边控形 · " + name, track, points, edges)
        points.clear()
        edges.clear()
    handle = rig.pose.bones[_MODE]
    handle.bone["oxal_selector_span"] = _TRAVEL
    handle.bone["oxal_selector_axis"] = 0
    handle.bone["oxal_selector_direction"] = -1
    limit = cast(bpy.types.LimitLocationConstraint, handle.constraints.new("LIMIT_LOCATION"))
    limit.owner_space, limit.use_transform_limit = "LOCAL", True
    limit.use_min_x = limit.use_min_y = limit.use_min_z = True
    limit.use_max_x = limit.use_max_y = limit.use_max_z = True
    limit.min_x = -_TRAVEL


def _position_pad(root, rig, center, pixel, room, track):
    selectors = tuple(_selectors(rig))
    rails = []
    for selector in selectors:
        rail = selector.rail
        if rail.custom_shape and isinstance(rail.custom_shape.data, bpy.types.Mesh):
            matrix = _frame(rail)
            rails.extend(matrix @ v.co for v in rail.custom_shape.data.vertices)
    if not rails:
        raise ValueError("分段嘴缺少侧边控制框定位参照")
    radius = 1.88 * pixel
    gap = .56 * pixel
    # Leave the farmer brim between the pad and the mode switch even when
    # the current outfit makes the brim completely transparent.
    parts = {o.get("oxal_humanoid_part"): o for o in root.all_objects if o.type == "MESH"}

    def vertices(part):
        obj = parts[part]
        matrix = _to_rig_matrix(obj, rig)
        return [matrix @ v.co for v in obj.data.vertices]

    face = vertices("head/eye_control")
    left = min(v.x for v in face)
    if "base/hat" in parts:
        left = min(left, min(v.x for v in vertices("base/hat")))
    top = max(v.z for v in face) - .24 * pixel
    switch_top = top - 2 * radius - gap
    if "base/hat_rim" in parts:
        brim = vertices("base/hat_rim")
        # The witch's wide brim sits above the entire head panel.
        lower, upper = min(v.z for v in brim), max(v.z for v in brim)
        if lower < top and upper > switch_top - 1.36 * pixel:
            top = max(top, upper + .32 * pixel + 2 * radius)
            switch_top = min(top - 2 * radius - gap, lower - .32 * pixel)
    at = Vector((left - gap - radius, 0, top - radius))
    shift = Vector((at.x - radius - gap - max(v.x for v in rails), 0, top - max(v.z for v in rails)))
    # Existing appearance handles can inherit different gains from their
    # parents. Convert the shared visual translation to each rest space.
    moves = {p.name: p.bone.matrix_local.to_3x3() @ p.matrix.to_3x3().inverted() @ shift
             for s in selectors for p in (s.handle, s.rail)}
    with _edit_rig(rig) as bones:
        for name, delta in moves.items():
            bones[name].translate(delta)
        bones[_FRAME].parent = bones["头"]
        for name, pos in ((_FRAME, at), (_PAD, at + Vector((-.15, -.002, -.15))),
                          (_MOVER, center - Vector((0, .10 * pixel, 0)))):
            bone = bones[name]
            bone.translate(pos - bone.head)
        local_z = (switch_top - at.z) * .2 / radius - .072
        for name, x in ((_RAIL, 0), (_MODE, _TRAVEL / 2)):
            bone = bones.new(name)
            bone.parent, bone.use_deform = bones[_FRAME], False
            bone.head = at + Vector((x, 0, local_z))
            bone.tail = bone.head + Vector((0, .1, 0))
    _mode_widget(root, rig, track)
    frame, pad, move = (rig.pose.bones[n] for n in (_FRAME, _PAD, _MOVER))
    for bone in (frame, pad, move):
        set_bone_hidden(bone, False)
        bone.bone.hide_select = bone == frame
        bone.use_custom_shape_bone_size = False
        bone.custom_shape_translation = (0, 0, 0)
        bone.lock_rotation = bone.lock_scale = (True, True, True)
        bone.lock_location = (bone == frame, True, bone == frame)

    # The pad inherits its frame's fixed scale. The handle remains in the
    # same local 0.3-unit range on the much smaller baby rig.
    scale = frame.constraints.new("LIMIT_SCALE")
    scale.name, scale.owner_space = "口型框 · 适配头宽", "LOCAL"
    for axis in "xz":
        setattr(scale, "use_min_" + axis, True)
        setattr(scale, "use_max_" + axis, True)
        setattr(scale, "min_" + axis, radius / .2)
        setattr(scale, "max_" + axis, radius / .2)
    frame.custom_shape_scale_xyz = (.2, 1, .2)
    pad.custom_shape_scale_xyz = (.039, .039, .039)
    for bone, color in ((frame, (.53, .55, .64)), (pad, (.23, .94, .54)), (move, (.93, .62, 1.0))):
        bone.color.palette = "CUSTOM"
        bone.color.custom.normal = color
        bone.color.custom.select = (1, .73, .23)
        bone.color.custom.active = (1, .88, .4)
    move.custom_shape_scale_xyz = (2.36 * pixel, 1, .27 * room)
    limit = next(x for x in move.constraints if x.type == "LIMIT_LOCATION")
    limit.min_x, limit.max_x = -.6 * pixel, .6 * pixel
    limit.min_z, limit.max_z = -.23 * room, .14 * room
    # The existing mouth widget was bound to the head lattice before layout.
    widget = move.custom_shape
    if widget.parent and widget.parent.type == "LATTICE":
        widget.matrix_basis = (_to_rig_matrix(widget.parent, rig).inverted() @ move.bone.matrix_local
                               @ Matrix.Diagonal((*move.custom_shape_scale_xyz, 1)))


def _material(name, rgb, track):
    material = bpy.data.materials.new("村民口型 · " + name)
    track(material)
    material.diffuse_color = (*rgb, 1)
    material.use_nodes = True
    if material.node_tree is None:
        raise ValueError("无法创建分段嘴材质")
    shader = next(n for n in material.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    cast(bpy.types.NodeSocketColor, shader.inputs["Base Color"]).default_value = (*rgb, 1)
    cast(bpy.types.NodeSocketFloat, shader.inputs["Roughness"]).default_value = 1.0
    cast(bpy.types.NodeSocketFloat, shader.inputs["Specular IOR Level"]).default_value = 0.0
    return material


def _drive(key, rig, axis, formula):
    driver = key.driver_add("value").driver
    driver.type = "SCRIPTED"
    var = driver.variables.new()
    var.name, var.type = "v", "TRANSFORMS"
    target = var.targets[0]
    target.id, target.bone_target = rig, _PAD
    target.transform_space, target.transform_type = "LOCAL_SPACE", "LOC_" + axis
    driver.expression = formula if axis == "X" else f"({formula}) if {_mode_input(driver, rig)} else 0"


def _surface(root, rig, center, pixel, room, track):
    # One continuous mouth behind the movable nose. A narrow lower row of
    # teeth appears on the first open step and stays thin at larger openings.
    segments = 12
    vertices, faces = [], []
    for row in range(4):
        for col in range(segments + 1):
            u = 2 * col / segments - 1
            vertices.append(center + Vector((u * 1.4 * pixel, 0, 0)))
            if row and col:
                j = len(vertices) - 1
                faces.append((j - segments - 2, j - segments - 1, j, j - 1))
    mesh = bpy.data.meshes.new("村民 · 分段嘴")
    track(mesh)
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    for title, rgb in (("下牙", (.61, .59, .53)), ("齿影", (.28, .26, .23)), ("口腔", (.008, .003, .004))):
        mesh.materials.append(_material(title, rgb, track))
    for poly in mesh.polygons:
        poly.material_index = poly.index // segments
    obj = bpy.data.objects.new("村民 · 分段嘴", mesh)
    track(obj)
    obj["oxal_humanoid_part"] = "head/segmented_mouth"
    root.objects.link(obj)
    obj.parent, obj.parent_type, obj.parent_bone = rig, "BONE", _MOVER
    anchor = rig.data.bones[_MOVER]
    obj.matrix_parent_inverse = (anchor.matrix_local @ Matrix.Translation((0, anchor.length, 0))).inverted()
    obj.shape_key_add(name="Basis", from_mix=False)
    track(mesh.shape_keys)
    wide, opened, tooth = (obj.shape_key_add(name=name, from_mix=False) for name in ("X", "Z", "下牙"))
    height = room * .465
    for i in range(len(vertices)):
        row, col = divmod(i, segments + 1)
        cast(bpy.types.ShapeKeyPoint, wide.data[i]).co.x += (2 * col / segments - 1) * pixel
        cast(bpy.types.ShapeKeyPoint, opened.data[i]).co.z += height * (.5 if row == 3 else -.5)
        cast(bpy.types.ShapeKeyPoint, tooth.data[i]).co.z += height * (0, .125, .166, 0)[row]
    _drive(wide, rig, "X", _WIDE)
    _drive(opened, rig, "Z", _OPEN)
    _drive(tooth, rig, "Z", "min(1,5*(" + _OPEN + "))")
    cage = root[head_squish._FIELD]
    mod = cast(bpy.types.LatticeModifier, obj.modifiers.new(head_squish._MODIFIER, "LATTICE"))
    mod.object = cage
    for channel in ("show_viewport", "show_render"):
        _add_active_driver(obj, rig, mod.name, channel)


def retain_original_face(source, rig):
    """Older assets without a mouth must keep their painted lips after explicit upgrade."""
    if supports(source) and not source.get(VERSION):
        rig.pose.bones[_MODE].location.x = -_TRAVEL


def ensure(root, rig, track):
    if not supports(root) or root.get(VERSION):
        return
    center, pixel, room = _landmarks(root, rig)
    _position_pad(root, rig, center, pixel, room, track)
    _clean_lip(root, rig)
    _surface(root, rig, center, pixel, room, track)
    root[VERSION] = REVISION
