"""Evaluate the native armor relief independently on each rigid limb segment."""

from itertools import pairwise
from typing import Any, cast

import bpy
from mathutils import Vector

from ...util.geometry_nodes import get_input, set_input
from ...util.ownership import require_owned
from ..asset.limb_styles import _drive
from ..asset.segmented_limbs import SEG_MARK
from .human_state import SOURCE_NAME

MARK = "blockloom_segmented_armor_relief"
RIGID_BOOT = "分段方块 · 靴壳刚性绑定"
BOOT_SKIN_WEIGHTS = "分段方块 · 靴子随小腿"
BOOT_CUFF = "blockloom_official_boot_cuff"
BOOT_HINGE = "blockloom_official_boot_hinge"
BOOT_LINER = "blockloom_official_boot_liner"
_ANKLE_FRAME = "blockloom_official_boot_ankle_frame"
SHELL_GAP = "盔甲 · 腿甲接缝留量"
_GAP_MARK = "blockloom_human_armor_shell_gap"
_SHELLS = {"盔甲左腿": (1, False), "盔甲右腿": (-1, False),
           "盔甲左脚": (1, True), "盔甲右脚": (-1, True)}


def _shell_role(obj):
    from .human import source_name
    from .human_armor import BOOT_BINDING, SKIN_BOOT_BINDING

    if obj.get(BOOT_BINDING) == SKIN_BOOT_BINDING:
        return None
    return _SHELLS.get(source_name(obj).split(".", 1)[0].removesuffix("-官方腿"))


def needs_shell_gap(obj):
    return bool((role := _shell_role(obj)) and not (role[1] and uses_outward_relief(obj))
                and SHELL_GAP not in obj.modifiers)


def bind_shell_gap(obj, track, *, on_rollback=None):
    from .armor_rim import CAPTURE

    role = _shell_role(obj)
    if role is None or (role[1] and uses_outward_relief(obj)):
        return
    side, boot = role
    stack = obj.modifiers
    position = next((i for i, mod in enumerate(stack)
                     if mod.name in {CAPTURE, RIGID_BOOT} or mod.type in {"ARMATURE", "LATTICE"}), len(stack))
    if modifier := stack.get(SHELL_GAP):
        if modifier.type != "NODES" or modifier.node_group is None or modifier.node_group.get(_GAP_MARK) != 1:
            raise ValueError("腿甲接缝修改器来源不明，未改写：" + obj.name)
        index = stack.find(modifier.name)
        position -= int(index < position)
        if index != position:
            stack.move(index, position)
            if on_rollback is not None:
                on_rollback(lambda: stack.move(stack.find(modifier.name), index))
        return
    tree = bpy.data.node_groups.new(SHELL_GAP, "GeometryNodeTree")
    track(tree)
    tree["bp_armor_envelope214"] = 1
    tree[_GAP_MARK] = 1
    interface = cast(Any, tree.interface)
    interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    source = tree.nodes.new("NodeGroupInput")
    output = tree.nodes.new("NodeGroupOutput")
    transform = tree.nodes.new("GeometryNodeTransform")
    rest_to_local = (obj.matrix_parent_inverse @ obj.matrix_basis).to_3x3().inverted_safe()
    # Separate the matching front/back and horizontal pixel faces as well as
    # the inner leg seam. This offset stays in the shell's rest space.
    gap = Vector((0.0015, 0.0036 if boot else 0.0016, 0.0007 if boot else 0.0012))
    cast(bpy.types.NodeSocketVector, transform.inputs["Translation"]).default_value = (
        rest_to_local @ (side * gap)
    )
    if boot:
        cast(bpy.types.NodeSocketVector, transform.inputs["Scale"]).default_value = (1.012, 1.012, 1.012)
    tree.links.new(source.outputs["Geometry"], transform.inputs["Geometry"])
    tree.links.new(transform.outputs["Geometry"], output.inputs["Geometry"])
    modifier = stack.new(SHELL_GAP, "NODES")
    modifier.node_group = tree
    stack.move(stack.find(modifier.name), position)
    if on_rollback is not None:
        on_rollback(lambda: stack.remove(modifier))


def _assign_weights(tree, geometry, names, target, fields=None):
    for name in names:
        assign = tree.nodes.new("GeometryNodeStoreNamedAttribute")
        assign.data_type = "FLOAT"
        assign.domain = "POINT"
        assign.inputs["Name"].default_value = name
        if fields is not None and name in fields:
            tree.links.new(fields[name], assign.inputs["Value"])
        else:
            assign.inputs["Value"].default_value = float(name == target)
        tree.links.new(geometry, assign.inputs["Geometry"])
        geometry = assign.outputs["Geometry"]
    return geometry


def _boot_pixel_row(obj, rig, foot):
    pivot = rig.data.bones[foot].head_local
    up = -rig.data.bones[foot].matrix_local.to_3x3().col[1].normalized()
    rest = obj.matrix_parent_inverse @ obj.matrix_basis
    # Measure the shoe's pixel row in the authored rest mesh. Expressing the
    # partition in rig coordinates also handles the mirrored left boot.
    levels = sorted({round(((rest @ v.co) - pivot).dot(up), 5) for v in obj.data.vertices})
    row = min((b - a for a, b in pairwise(levels) if b - a > 1e-4), default=0.0)
    if not row:
        raise ValueError("官方靴壳缺少有效像素行，未更改：" + obj.name)
    return row


def _official_cuff(tree, obj, rig, foot, shin):
    """Reconstruct the retired blended template for saved-instance validation."""
    pivot = rig.data.bones[foot].head_local
    up = -rig.data.bones[foot].matrix_local.to_3x3().col[1].normalized()
    rest = obj.matrix_parent_inverse @ obj.matrix_basis
    row = _boot_pixel_row(obj, rig, foot)
    position = tree.nodes.new("GeometryNodeInputPosition")
    height = tree.nodes.new("ShaderNodeVectorMath")
    height.operation = "DOT_PRODUCT"
    height.inputs[1].default_value = rest.to_3x3().transposed() @ up
    tree.links.new(position.outputs["Position"], height.inputs[0])
    cuff = tree.nodes.new("ShaderNodeMapRange")
    cuff.clamp = True
    cuff.interpolation_type = "SMOOTHSTEP"
    origin = (pivot - rest.translation).dot(up)
    cuff.inputs["From Min"].default_value = origin - 0.5 * row
    cuff.inputs["From Max"].default_value = origin + 3.0 * row
    tree.links.new(height.outputs["Value"], cuff.inputs["Value"])
    sole = tree.nodes.new("ShaderNodeMath")
    sole.operation = "SUBTRACT"
    sole.inputs[0].default_value = 1.0
    tree.links.new(cuff.outputs["Result"], sole.inputs[1])
    return {foot: sole.outputs[0], shin: cuff.outputs["Result"]}


def _saved_ankle_frame(root, rig, foot, shin):
    frames = [obj for obj in root.objects if obj.get(_ANKLE_FRAME) == foot]
    if len(frames) != 1 or frames[0].parent != rig or frames[0].parent_bone != shin:
        raise ValueError("官方靴子踝关节参考来源不明，未移除")
    require_owned(root, frames)
    return frames[0]


def _matrix_transform(tree, geometry, matrix):
    node = tree.nodes.new("GeometryNodeTransform")
    if hasattr(node, "mode"):
        node.mode = "MATRIX"
    else:
        node.inputs["Mode"].default_value = "Matrix"
    tree.links.new(geometry, node.inputs["Geometry"])
    tree.links.new(matrix, node.inputs["Transform"])
    return node.outputs["Geometry"]


def _official_boot_shell(tree, geometry, obj, rig, foot, frame):
    """Reconstruct the retired split shell for exact saved-instance validation."""
    links = tree.links
    frame_info = tree.nodes.new("GeometryNodeObjectInfo")
    frame_info.inputs["Object"].default_value = frame
    local_axis = tree.nodes.new("FunctionNodeCombineTransform")
    links.new(frame_info.outputs["Location"], local_axis.inputs["Translation"])
    links.new(frame_info.outputs["Rotation"], local_axis.inputs["Rotation"])
    self_object = tree.nodes.new("GeometryNodeSelfObject")
    object_info = tree.nodes.new("GeometryNodeObjectInfo")
    links.new(self_object.outputs["Self Object"], object_info.inputs["Object"])
    world_to_object = tree.nodes.new("FunctionNodeInvertMatrix")
    links.new(object_info.outputs["Transform"], world_to_object.inputs["Matrix"])
    ankle_to_object = tree.nodes.new("FunctionNodeMatrixMultiply")
    links.new(world_to_object.outputs["Matrix"], ankle_to_object.inputs[0])
    links.new(local_axis.outputs["Transform"], ankle_to_object.inputs[1])
    object_to_ankle = tree.nodes.new("FunctionNodeInvertMatrix")
    links.new(ankle_to_object.outputs["Matrix"], object_to_ankle.inputs["Matrix"])
    original = _matrix_transform(tree, geometry, object_to_ankle.outputs["Matrix"])

    position = tree.nodes.new("GeometryNodeInputPosition")
    axes = tree.nodes.new("ShaderNodeSeparateXYZ")
    links.new(position.outputs["Position"], axes.inputs[0])
    scale = tree.nodes.new("ShaderNodeSeparateXYZ")
    links.new(frame_info.outputs["Scale"], scale.inputs[0])
    row = _boot_pixel_row(obj, rig, foot)
    seam_row = -1.5

    def split(at, *, upper):
        height = tree.nodes.new("ShaderNodeMath")
        height.operation = "MULTIPLY"
        height.inputs[1].default_value = row * at
        links.new(scale.outputs["Y"], height.inputs[0])
        inside = tree.nodes.new("FunctionNodeCompare")
        inside.data_type = "FLOAT"
        inside.operation = "LESS_THAN" if upper else "GREATER_THAN"
        links.new(axes.outputs["Y"], inside.inputs[0])
        links.new(height.outputs[0], inside.inputs[1])
        weight = tree.nodes.new("GeometryNodeSwitch")
        weight.input_type = "FLOAT"
        weight.inputs["True"].default_value = 1.0
        links.new(inside.outputs["Result"], weight.inputs["Switch"])
        coverage = tree.nodes.new("GeometryNodeFieldOnDomain")
        coverage.data_type, coverage.domain = "FLOAT", "POINT"
        links.new(weight.outputs["Output"], coverage.inputs["Value"])
        has_coverage = tree.nodes.new("FunctionNodeCompare")
        has_coverage.data_type, has_coverage.operation = "FLOAT", "GREATER_THAN"
        links.new(coverage.outputs["Value"], has_coverage.inputs[0])
        faces = tree.nodes.new("GeometryNodeSeparateGeometry")
        faces.domain = "FACE"
        links.new(original, faces.inputs["Geometry"])
        links.new(has_coverage.outputs["Result"], faces.inputs["Selection"])

        # Trim crossing polygons to the joint plane before applying motion.
        clipped_height = tree.nodes.new("ShaderNodeMath")
        clipped_height.operation = "MINIMUM" if upper else "MAXIMUM"
        links.new(axes.outputs["Y"], clipped_height.inputs[0])
        links.new(height.outputs[0], clipped_height.inputs[1])
        position = tree.nodes.new("ShaderNodeCombineXYZ")
        links.new(axes.outputs["X"], position.inputs["X"])
        links.new(clipped_height.outputs[0], position.inputs["Y"])
        links.new(axes.outputs["Z"], position.inputs["Z"])
        trimmed = tree.nodes.new("GeometryNodeSetPosition")
        links.new(faces.outputs["Selection"], trimmed.inputs["Geometry"])
        links.new(position.outputs["Vector"], trimmed.inputs["Position"])
        return trimmed.outputs["Geometry"]

    rotation = tree.nodes.new("FunctionNodeEulerToRotation")
    for index, axis in enumerate("XYZ"):
        curve = rotation.inputs["Euler"].driver_add("default_value", index)
        variable = curve.driver.variables.new()
        variable.type = "TRANSFORMS"
        variable.name = "angle"
        target = variable.targets[0]
        target.id, target.bone_target = rig, foot
        target.transform_type, target.transform_space = "ROT_" + axis, "LOCAL_SPACE"
        target.rotation_mode = "XYZ"
        curve.driver.expression = "angle"
    shell = tree.nodes.new("GeometryNodeTransform")
    links.new(split(seam_row, upper=False), shell.inputs["Geometry"])
    links.new(rotation.outputs["Rotation"], shell.inputs["Rotation"])

    # The recessed cuff is attached to the shin. It covers the opening as the
    # outer shell turns; no vertex blends between the two transformations.
    cuff = tree.nodes.new("GeometryNodeTransform")
    links.new(split(3.5, upper=True), cuff.inputs["Geometry"])
    cuff.inputs["Scale"].default_value = (0.97, 1.0, 0.97)
    lining = tree.nodes.new("GeometryNodeJoinGeometry")
    links.new(cuff.outputs["Geometry"], lining.inputs["Geometry"])
    links.new(split(seam_row, upper=True), lining.inputs["Geometry"])
    mark = tree.nodes.new("GeometryNodeStoreNamedAttribute")
    mark.data_type, mark.domain = "BOOLEAN", "POINT"
    mark.inputs["Name"].default_value = BOOT_LINER
    mark.inputs["Value"].default_value = True
    links.new(lining.outputs["Geometry"], mark.inputs["Geometry"])
    join = tree.nodes.new("GeometryNodeJoinGeometry")
    links.new(mark.outputs["Geometry"], join.inputs["Geometry"])
    links.new(shell.outputs["Geometry"], join.inputs["Geometry"])
    return _matrix_transform(tree, join.outputs["Geometry"], ankle_to_object.outputs["Matrix"])


def needs_ankle_binding(obj):
    from .human import source_name
    from .human_armor import BOOT_BINDING, RIGID_BOOT_BINDING, SKIN_BOOT_BINDING

    return (source_name(obj).split(".", 1)[0] in {"盔甲左脚-官方腿", "盔甲右脚-官方腿"}
            and obj.get(BOOT_BINDING) not in {RIGID_BOOT_BINDING, SKIN_BOOT_BINDING}
            and not uses_outward_relief(obj)
            and RIGID_BOOT not in obj.modifiers)


def uses_outward_relief(obj):
    from ..asset.creature_armor_fit import _OUTWARD_RELIEF

    modifier = obj.modifiers.get("GeometryNodes")
    return bool(modifier and modifier.type == "NODES" and modifier.node_group
                and modifier.node_group.get(_OUTWARD_RELIEF))


def prepare_leg_shell(obj, rig, track):
    from ..asset.creature_armor_fit import (
        CLEARANCE,
        _bounds,
        _clearance_tree,
        _place_before,
        _relief_axes,
        _rest_points,
        _restore_relief_output,
        _seat_sole,
        _set_rest_clearance,
        _wrapped_rest_points,
        native_relief,
    )
    from .human import source_name

    role = _shell_role(obj)
    if role is None or not (relief := native_relief(obj)):
        return
    direction, boot = role
    modifier, _ = relief
    _restore_relief_output(modifier, track, None, rectangular=_relief_axes(obj, sole=boot))
    if not boot or CLEARANCE in obj.modifiers:
        return
    to_rig = obj.matrix_parent_inverse @ obj.matrix_basis
    low, high = _bounds([to_rig @ point for point in _wrapped_rest_points(obj)])
    side = "L" if direction > 0 else "R"
    shin = rig.data.bones[side + ".小腿IK"]
    skin_points = [point for item in rig.children_recursive if item.type == "MESH"
                   and source_name(item).split(".", 1)[0] in {side + "腿", side + "腿-官方"}
                   for point in _rest_points(item, rig)]
    sole = min((point.z for point in skin_points), default=shin.tail_local.z)
    leg_height = 2 * shin.length
    scale_z, center_z = _seat_sole(low.z, (low.z + high.z) / 2, shin.head_local.z,
                                  sole, leg_height)
    # Keep the sole fixed and carry the cuff to the top of the rigid shin.
    sole_plane = sole - 0.001 * leg_height
    cuff_scale = 1.045
    scale_z *= cuff_scale
    center_z = sole_plane + (center_z - sole_plane) * cuff_scale
    tree, _, _ = _clearance_tree(track)
    tree["bp_armor_envelope214"] = 1
    clearance = obj.modifiers.new(CLEARANCE, "NODES")
    clearance.node_group = tree
    _set_rest_clearance(clearance, to_rig, Vector((1.0, 1.0, scale_z)),
                        Vector((0.0, 0.0, center_z - (low.z + high.z) / 2)), None)
    _place_before(obj, clearance, modifier)


def bind_leg_lattices(root, rig, obj):
    from .human import source_name
    from .native_ankle import _ANKLE_MODIFIER, _GROUPS, add_ankle_stack

    if not uses_outward_relief(obj) or _GROUPS[-1] in obj.modifiers or (role := _shell_role(obj)) is None:
        return
    side = "L" if role[0] > 0 else "R"
    knee = next((m for m in obj.modifiers if m.type == "LATTICE"), None)
    if knee is None:
        return
    body = next((item for item in root.all_objects if item.type == "MESH"
                 and source_name(item).split(".", 1)[0] == side + "腿" and _GROUPS[-1] in item.modifiers), None)
    if body is not None:
        ankle = body.modifiers[_ANKLE_MODIFIER]
        add_ankle_stack(obj, knee, rig.data.bones[side + ".小腿IK"],
                        [body.modifiers[name].node_group for name in _GROUPS], ankle.object)


def bind_boot_skin_weights(obj, rig, track, *, on_rollback=None):
    """Use the ordinary skin's lower rigid weight when its segmented style is active."""
    from .human import source_name

    side = {"盔甲左脚": "L", "盔甲右脚": "R"}.get(source_name(obj).split(".", 1)[0])
    if side is None or BOOT_SKIN_WEIGHTS in obj.modifiers:
        return
    lower, curved = side + ".小腿IK", side + ".小腿弯曲-绑定"
    if any(name not in obj.vertex_groups or name not in rig.data.bones for name in (lower, curved)):
        raise ValueError("靴子缺少原生小腿权重组：" + obj.name)
    stack = obj.modifiers
    armature = next(modifier for modifier in stack if modifier.type == 'ARMATURE')
    tree = bpy.data.node_groups.new(BOOT_SKIN_WEIGHTS, "GeometryNodeTree")
    track(tree)
    interface = cast(Any, tree.interface)
    interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    source = tree.nodes.new("NodeGroupInput")
    output = tree.nodes.new("NodeGroupOutput")
    result = _assign_weights(tree, source.outputs["Geometry"], (curved, lower), lower)
    tree.links.new(result, output.inputs["Geometry"])
    modifier = stack.new(BOOT_SKIN_WEIGHTS, "NODES")
    modifier.node_group = tree
    stack.move(stack.find(modifier.name), stack.find(armature.name))
    if on_rollback is not None:
        def restore():
            for field in ("show_viewport", "show_render"):
                obj.driver_remove(modifier.path_from_id(field))
            stack.remove(modifier)
        on_rollback(restore)
    for field in ("show_viewport", "show_render"):
        _drive(obj, modifier.path_from_id(field), rig, "style == 2")


def bind_boot_to_ankle(obj, rig, track, *, root=None, reference_rigs=(), revision="LEGACY", on_rollback=None):
    """Build the legacy segmented boot binding for older model profiles."""
    from .human import source_name
    from .human_armor import BOOT_BINDING, BOOT_MODIFIER, leg_plate_bone

    if RIGID_BOOT in obj.modifiers:
        return
    shin = None
    if obj.get(BOOT_BINDING):
        bone = leg_plate_bone(obj)
        armature = obj.modifiers.get(BOOT_MODIFIER)
    else:
        side = {"盔甲左脚-官方腿": "L", "盔甲右脚-官方腿": "R"}.get(source_name(obj).split(".", 1)[0])
        if side is None:
            return
        bone = side + (".脚腕" if revision == "LEGACY" else ".脚控制器")
        if revision != "LEGACY":
            shin = side + ".小腿-官方版IK-绑定"
        armature = next((modifier for modifier in obj.modifiers if modifier.type == "ARMATURE"), None)
    if not bone or not armature or armature.type != "ARMATURE" or armature.object not in {rig, *reference_rigs}:
        raise ValueError("靴子缺少原版脚腕绑定，未更改：" + obj.name)
    used = {weight.group for vertex in obj.data.vertices for weight in vertex.groups if weight.weight > 0}
    names = tuple(group.name for group in obj.vertex_groups if group.index in used or group.name in {bone, shin})
    if bone not in names or (shin is not None and shin not in names):
        raise ValueError("靴子缺少脚腕权重组，未更改：" + obj.name)
    tree = bpy.data.node_groups.new(RIGID_BOOT, "GeometryNodeTree")
    track(tree)
    interface = cast(Any, tree.interface)
    interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    source = tree.nodes.new("NodeGroupInput")
    output = tree.nodes.new("NodeGroupOutput")
    hinge = shin is not None and revision == "HINGE"
    if hinge:
        tree[BOOT_HINGE] = 1
        frame = _saved_ankle_frame(root, rig, bone, shin)
        result = _official_boot_shell(tree, source.outputs["Geometry"], obj, rig, bone, frame)
    else:
        fields = None
        if shin is not None:
            tree[BOOT_CUFF] = 1
            fields = _official_cuff(tree, obj, rig, bone, shin)
        result = _assign_weights(tree, source.outputs["Geometry"], names, bone, fields)
    tree.links.new(result, output.inputs["Geometry"])
    modifier = obj.modifiers.new(RIGID_BOOT, "NODES")
    modifier.node_group = tree
    obj.modifiers.move(obj.modifiers.find(modifier.name), obj.modifiers.find(armature.name) + int(hinge))
    if on_rollback is not None:
        def restore():
            for attr in ("show_viewport", "show_render"):
                obj.driver_remove(modifier.path_from_id(attr))
            obj.modifiers.remove(modifier)
        on_rollback(restore)
    for attr in ("show_viewport", "show_render"):
        _drive(obj, modifier.path_from_id(attr), rig, "style == 2")


def relief_modifier(obj):
    modifier = obj.modifiers.get("GeometryNodes")
    if not (obj.get(SEG_MARK) and modifier and modifier.type == "NODES" and modifier.node_group):
        return None
    return modifier


def needs_relief_adapter(obj):
    modifier = relief_modifier(obj)
    return modifier is not None and not modifier.node_group.get(MARK)


def bind_relief(obj, track, *, on_rollback=None):
    from ..asset.creature_armor_fit import (
        _expand_relief_shell,
        _named_field,
        _relief_axes,
        _split_knee,
    )
    from ..asset.segmented_limbs import _JOINT_CAP

    modifier = relief_modifier(obj)
    if modifier is None or modifier.node_group.get(MARK):
        return
    names = tuple(group.name for group in obj.vertex_groups)
    if len(names) == 1 and uses_outward_relief(obj):
        # The complete boot already uses one rigid lower-leg weight.
        return
    if len(names) != 2:
        raise ValueError("分段盔甲缺少两个独立骨骼权重：" + obj.name)

    source = modifier.node_group
    tree = source.copy()
    track(tree)
    tree.name = "人模盔甲 · 分段像素加厚"
    tree[SOURCE_NAME] = "人模盔甲 · 分段像素加厚 · " + names[0]
    tree[MARK] = 1
    tree.animation_data_clear()
    tree.nodes.clear()
    sockets = tuple(cast(Any, tree.interface).items_tree)
    inputs = [socket for socket in sockets if getattr(socket, "in_out", "") == "INPUT"]
    geometry = next(socket for socket in inputs if socket.socket_type == "NodeSocketGeometry")
    values = {socket.identifier: get_input(modifier, socket.identifier)
              for socket in inputs if socket != geometry}
    source_node = tree.nodes.new("NodeGroupInput")
    output = tree.nodes.new("NodeGroupOutput")
    split = tree.nodes.new("GeometryNodeSeparateGeometry")
    split.domain = "POINT"
    weight = tree.nodes.new("GeometryNodeInputNamedAttribute")
    weight.data_type = "FLOAT"
    weight.inputs["Name"].default_value = names[0]
    compare = tree.nodes.new("FunctionNodeCompare")
    compare.data_type = "FLOAT"
    compare.operation = "GREATER_THAN"
    compare.inputs[1].default_value = 0.5
    tree.links.new(weight.outputs["Attribute"], compare.inputs[0])
    tree.links.new(compare.outputs["Result"], split.inputs["Selection"])
    join = tree.nodes.new("GeometryNodeJoinGeometry")
    tree.links.new(join.outputs["Geometry"], output.inputs[0])
    surface = source_node.outputs[geometry.name]
    if _JOINT_CAP in obj.data.attributes:
        faces = _split_knee(tree, surface, "FACE", _named_field(tree.nodes, _JOINT_CAP, "BOOLEAN"))
        axes, _ = _relief_axes(obj)
        collar = _expand_relief_shell(tree, faces["Selection"], source_node.outputs["厚度"], axes)
        tree.links.new(collar, join.inputs["Geometry"])
        surface = faces["Inverted"]
    tree.links.new(surface, split.inputs["Geometry"])

    for segment, target_bone in zip(("Selection", "Inverted"), names, strict=True):
        relief = tree.nodes.new("GeometryNodeGroup")
        relief.node_tree = source
        for index, socket in enumerate(inputs):
            incoming = split.outputs[segment] if socket == geometry else source_node.outputs[index]
            tree.links.new(incoming, relief.inputs[index])
        result = _assign_weights(tree, relief.outputs[0], names, target_bone)
        tree.links.new(result, join.inputs["Geometry"])

    def assign_tree(node_group):
        modifier.node_group = node_group
        for identifier, value in values.items():
            set_input(modifier, identifier, value)

    if on_rollback is not None:
        on_rollback(lambda: assign_tree(source))
    assign_tree(tree)


def refresh_existing(root, rig, parts):
    """Upgrade A5 instances when the corresponding armor 3D option is edited."""
    from ..asset.asset_geometry import Creation
    from .armor_rim import bind_rigid_rim
    from .human_armor import (
        model_uses_leg_plates,
        part_of,
        repair_skin_boots,
        restore_features,
        suspend_features,
    )

    if "feet" in parts:
        repair_skin_boots(root, rig)
    native_plates = model_uses_leg_plates(root)
    targets = tuple(obj for obj in root.all_objects if part_of(obj) in parts and (
        needs_relief_adapter(obj)
        or (native_plates and obj.parent_type != "BONE" and needs_shell_gap(obj))
    ))
    if not targets:
        return
    require_owned(root, (*targets, *(modifier.node_group for obj in targets if (modifier := relief_modifier(obj)))))
    with Creation() as transaction:
        transaction.owner = root
        suspend_features(transaction, root, targets)
        for obj in targets:
            bind_relief(obj, transaction.track, on_rollback=transaction.on_rollback)
            bind_rigid_rim(obj, rig, on_rollback=transaction.on_rollback)
            restore_features(transaction, root, obj)
        transaction.commit(root)
