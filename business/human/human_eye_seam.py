"""Keep the eyelid against its native rotating brow and the iris in front of the sclera."""

from typing import Any, cast

import bpy
from mathutils import Vector

from .human_face_controls import _shape

MODIFIER = "眼白与瞳孔间距"


def _lid_correction(mesh, matrix, side, frown):
    basis = mesh.shape_keys.reference_key.data
    points = [matrix @ vertex.co for vertex in basis]
    inverse = matrix.to_3x3().inverted()
    rest = mesh.attributes["BP_BrowRestOffset"].data
    to_rig = matrix.to_3x3()
    sign = 1 if side == "L" else -1
    attrs = mesh.attributes
    variant = attrs["V3_HeadVariant"].data
    brow = attrs["BP_BrowSurface"].data
    upper = attrs["Human247_LidCover_Upper"].data
    side_name = "左" if side == "L" else "右"
    suffix = side_name + ("眉+13°" if frown else "眉-13°")
    coordinates = {}
    for slot in range(7):
        faces = [p for p in mesh.polygons if variant[p.index].value == slot]
        strip = {i for p in faces if brow[p.index].value for i in p.vertices if sign * points[i].x > 0}
        lid = {i for p in faces if upper[p.index].value for i in p.vertices if sign * points[i].x > 0}
        lower = min(points[i].z for i in strip)
        edge = sorted((i for i in strip if points[i].z < lower + .002), key=lambda i: points[i].x)
        start, end = edge[0], edge[-1]
        x0, x1 = (points[i].x + (to_rig @ rest[i].vector).x for i in (start, end))
        native, = (k for k in mesh.shape_keys.key_blocks if k.name.startswith(f"T{slot}::") and k.name.endswith(suffix))
        d0, d1 = (to_rig @ (native.data[i].co - basis[i].co) for i in (start, end))
        bottom = min(points[i].z for i in lid)
        for i in lid:
            if points[i].z < bottom + .002:
                t = min(1.0, max(0.0, (points[i].x - x0) / (x1 - x0)))
                coordinates[i] = basis[i].co + inverse @ d0.lerp(d1, t)
    return coordinates


def _sheet_depth(group, source, iris_faces, backing, move):
    # Every point on the native eye backing gets the same offset. A change
    # in which fragments a lid covers must not crease the white surface.
    link = group.links.new

    def node(kind, x, y):
        n = group.nodes.new(kind)
        n.location = (x, y)
        return n

    def calc(operation, a, b, x, y):
        n = node("ShaderNodeMath", x, y)
        n.operation = operation
        link(a, n.inputs[0])
        if isinstance(b, (int, float)):
            n.inputs[1].default_value = b
        else:
            link(b, n.inputs[1])
        return n.outputs[0]

    pos = node("GeometryNodeInputPosition", 620, -180)
    depth = node("ShaderNodeSeparateXYZ", 820, -170)
    link(pos.outputs[0], depth.inputs[0])
    x = depth.outputs["X"]
    # Averaging the face mask at each point is positive exactly when the
    # point belongs to an iris face. Keep the original mesh and its attributes.
    face_mask = node("GeometryNodeFieldOnDomain", 620, 120)
    face_mask.data_type, face_mask.domain = "FLOAT", "FACE"
    link(iris_faces, face_mask.inputs["Value"])
    touches_iris = calc("GREATER_THAN", face_mask.outputs["Value"], 0, 820, 360)
    stat = node("GeometryNodeAttributeStatistic", 1070, 360)
    stat.data_type, stat.domain = "FLOAT", "POINT"
    link(source, stat.inputs["Geometry"])
    link(touches_iris, stat.inputs["Selection"])
    link(x, stat.inputs["Attribute"])
    presence = node("GeometryNodeAttributeStatistic", 1070, 60)
    presence.data_type, presence.domain = "FLOAT", "FACE"
    link(source, presence.inputs["Geometry"])
    link(iris_faces, presence.inputs["Attribute"])
    target = node("GeometryNodeSwitch", 1470, 250)
    target.input_type = "FLOAT"
    link(presence.outputs["Max"], target.inputs["Switch"])
    link(x, target.inputs["False"])
    link(calc("MINIMUM", stat.outputs["Min"], x, 1290, 340), target.inputs["True"])
    delta = calc("SUBTRACT", target.outputs[0], x, 1680, 250)
    offset = node("ShaderNodeCombineXYZ", 2040, 210)
    link(calc("SUBTRACT", delta, .003, 1850, 230), offset.inputs["X"])
    link(source, move.inputs["Geometry"])
    link(backing, move.inputs["Selection"])
    link(offset.outputs[0], move.inputs["Offset"])
    group["bp_sclera_uniform_depth"] = True


def _backing(transaction, head):
    group = transaction.track(bpy.data.node_groups.new("白珀 · 眼白与瞳孔间距", "GeometryNodeTree"))
    for direction in ("INPUT", "OUTPUT"):
        group.interface.new_socket(name="几何", in_out=direction, socket_type="NodeSocketGeometry")
    nodes, link = group.nodes, group.links.new

    def role(name, x, y):
        n = nodes.new("GeometryNodeInputNamedAttribute")
        n.location, n.data_type = (x, y), "INT"
        n.inputs["Name"].default_value = name
        return n.outputs["Attribute"]

    def compare(field, value, x, y):
        n = nodes.new("ShaderNodeMath")
        n.location, n.operation = (x, y), "COMPARE"
        link(field, n.inputs[0])
        n.inputs[1].default_value = value
        return n.outputs[0]

    inputs, output = nodes.new("NodeGroupInput"), nodes.new("NodeGroupOutput")
    inputs.location, output.location = (0, 340), (2450, 330)
    abs_role = nodes.new("ShaderNodeMath")
    abs_role.location, abs_role.operation = (220, 120), "ABSOLUTE"
    link(role("BP_EyeSpriteFace", 0, 50), abs_role.inputs[0])
    iris_faces = compare(abs_role.outputs[0], 1, 410, 120)
    backing = compare(role("BP_SkinFaceHalf", 810, 630), 2, 1050, 610)
    move = nodes.new("GeometryNodeSetPosition")
    move.location = (2220, 350)
    _sheet_depth(group, inputs.outputs[0], iris_faces, backing, move)
    link(move.outputs[0], output.inputs[0])
    mod = head.modifiers.new(MODIFIER, "NODES")
    transaction.on_rollback(lambda: head.modifiers.remove(mod))
    mod.node_group = group
    armature = next(m for m in head.modifiers if m.type == "ARMATURE")
    head.modifiers.move(len(head.modifiers) - 1, head.modifiers.find(armature.name))


def refresh(transaction, rig, objects):
    head, = (o for o in objects if o.type == "MESH" and "V3_HeadVariant" in o.data.attributes)
    mod = head.modifiers[MODIFIER]
    old = mod.node_group
    if old.get("bp_sclera_uniform_depth"):
        return
    if transaction.owner is not None:
        from ...util.ownership import require_no_external_users, require_owned
        require_owned(transaction.owner, (head, head.data, head.data.shape_keys, old))
        require_no_external_users(cast(Any, bpy.context.scene), transaction.owner, (head.data, head.data.shape_keys))
    # Only replace the A61 nearest-fragment depth rule. Check both the mask
    # and the stored offset before changing the links on a private copy.
    def before(pin):
        return pin.links[0].from_node
    try:
        move, = (n for n in old.nodes if n.bl_idname == "GeometryNodeSetPosition")
        select = before(move.inputs["Selection"])
        backing = before(select.inputs[1])
        valid = before(select.inputs[0])
        near = before(valid.inputs[0])
        proximity = before(near.inputs[0])
        iris = before(proximity.inputs["Target"])
        offset = before(move.inputs["Offset"])
        clamp = before(offset.inputs["X"])
        delta = before(clamp.inputs[0])
        limit = before(delta.inputs[0])
        original = (select.operation == valid.operation == "MULTIPLY"
                    and backing.operation == "COMPARE" and backing.inputs[1].default_value == 2
                    and before(backing.inputs[0]).inputs["Name"].default_value == "BP_SkinFaceHalf"
                    and near.operation == "LESS_THAN" and abs(near.inputs[1].default_value - .025) < 1e-7
                    and proximity.bl_idname == "GeometryNodeProximity" and proximity.target_element == "FACES"
                    and before(valid.inputs[1]) == proximity and iris.bl_idname == "GeometryNodeSeparateGeometry"
                    and iris.domain == "FACE" and iris.inputs["Selection"].is_linked
                    and iris.inputs["Geometry"].is_linked
                    and iris.inputs["Geometry"].links[0].from_socket == move.inputs["Geometry"].links[0].from_socket
                    and clamp.operation == "MINIMUM" and clamp.inputs[1].default_value == 0
                    and delta.operation == limit.operation == "SUBTRACT"
                    and abs(limit.inputs[1].default_value - .001) < 1e-7
                    and before(before(limit.inputs[0]).inputs[0]) == proximity
                    and not old.animation_data)
    except (AttributeError, IndexError, KeyError, ValueError) as error:
        raise ValueError("原生眼白与瞳孔间距节点已修改") from error
    if not original:
        raise ValueError("原生眼白与瞳孔间距节点已修改")
    group = transaction.track(old.copy())
    transaction.on_rollback(lambda: setattr(mod, "node_group", old))
    def copy_of(n):
        return group.nodes[n.name]
    old_source = move.inputs["Geometry"].links[0].from_socket
    iris_faces = iris.inputs["Selection"].links[0].from_socket
    _sheet_depth(group, copy_of(old_source.node).outputs[old_source.name],
                 copy_of(iris_faces.node).outputs[iris_faces.name], copy_of(backing).outputs[0], copy_of(move))
    # Preserve branches used by any independently added debug output.
    for n in (select, valid, near, offset, clamp, delta, limit, before(limit.inputs[0]),
              proximity, before(delta.inputs[1]), before(before(delta.inputs[1]).inputs[0]), iris):
        dup = copy_of(n)
        if not any(sock.is_linked for sock in dup.outputs):
            group.nodes.remove(dup)
    mod.node_group = group
    _lid_margin(transaction, rig, head)


def _lid_margin(transaction, rig, head):
    # Only the lip of the upper lid meets the detached brow. A minute depth
    # margin and vertical overlap keep the seam covered at oblique angles.
    mesh = head.data
    matrix = rig.matrix_world.inverted() @ head.matrix_world
    delta = matrix.to_3x3().inverted() @ Vector((0, -.00046, .00050))
    basis = mesh.shape_keys.reference_key.data
    points = [matrix @ vertex.co for vertex in basis]
    slots = mesh.attributes["V3_HeadVariant"].data
    upper = mesh.attributes["Human247_LidCover_Upper"].data
    lids = [[p for p in mesh.polygons if slots[p.index].value == slot and upper[p.index].value]
            for slot in range(7)]
    for side, sign in (("L", 1), ("R", -1)):
        coords = {}
        for faces in lids:
            verts = {i for p in faces for i in p.vertices if sign * points[i].x > 0}
            bottom = min(points[i].z for i in verts)
            coords.update((i, basis[i].co + delta) for i in verts if points[i].z < bottom + .002)
        # Restore the authored fully closed shape as in the half-blink keys.
        _shape(transaction, head, side + " · 上眼皮眉缘间距", coords, rig, side + ".眼皮",
               "LOC_Z", "min(1,max(0,9.99+v*100))")


def install(transaction, rig, objects):
    head, = (o for o in objects if o.type == "MESH" and "V3_HeadVariant" in o.data.attributes)
    if transaction.owner is not None:
        from ...util.ownership import require_no_external_users, require_owned
        require_owned(transaction.owner, (head, head.data, head.data.shape_keys))
        require_no_external_users(cast(Any, bpy.context.scene), transaction.owner, (head.data, head.data.shape_keys))
    matrix = rig.matrix_world.inverted() @ head.matrix_world
    for side in ("L", "R"):
        control = side + ".眼皮"
        for frown, label in ((True, "皱眉"), (False, "委屈")):
            coordinates = _lid_correction(head.data, matrix, side, frown)
            driver = _shape(transaction, head, side + " · 半闭眉眼接缝 · " + label,
                            coordinates, rig, control, "ROT_Y", "0")
            closure = driver.variables.new()
            closure.name, closure.type = "lid", "TRANSFORMS"
            target = closure.targets[0]
            target.id, target.bone_target = rig, control
            target.transform_space, target.transform_type = "LOCAL_SPACE", "LOC_Z"
            gain = 10 if (side == "L") == frown else -10
            # Once the lids meet, their authored closed coordinates cover the
            # pupil. Retain the seam while the iris is visible and release
            # it over the last tenth of the native blink.
            driver.expression = f"min(1,max(0,v*{gain}))*max(0,min(-lid*10,9*(0.999+lid*10)))"
    _backing(transaction, head)
    _lid_margin(transaction, rig, head)
