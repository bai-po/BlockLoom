"""Keep creature armor surfaces separated and drive their native pixel depth."""

from contextlib import ExitStack
from typing import Any, cast

import bpy
from bpy.types import GeometryNodeTree, NodesModifier, NodeTreeInterfaceSocket
from mathutils import Matrix, Vector

from ...util.animation_edit import require_property_edit
from ...util.geometry_nodes import get_input, input_path, set_input
from ...util.ownership import require_owned

PREFIX = "blockloom_creature_armor_"
CLEARANCE = "生物盔甲 · 甲壳留量"
ARMORED_ROBE = "袍摆 · 护腿净空"
_ROBE_REST_MESH = "blockloom_armored_robe_rest_mesh"
_STATIC_ROBES = {"pillager", "vindicator", "zombie_villager"}
NATIVE_BOOT_DEFORM = "靴子 · 原生骨架"
ARMORED_SKIN_FIT = "腿甲 · 幼年皮肤内沿"
SHIN_WEIGHTS = "护腿 · 3D 膝部权重"
SHIN_DEFORM = "护腿 · 3D 腿段绑定"
_SCALE = {"HEAD": 1.012, "CHEST": 1.020, "LEGS": 1.012, "FEET": 1.020}
_BOOT_WIDTH = 0.94
_RELIEF = "blockloom_creature_armor_relief"
_OUTWARD_RELIEF = "blockloom_armor_outward_relief"
_FLAT_SOLE = "blockloom_creature_flat_sole"
_WAIST_RELIEF = "blockloom_creature_waist_relief"
_SEGMENT_RELIEF = "blockloom_creature_segment_relief"
_BOOT_RELIEF = "blockloom_creature_boot_relief"
_KNEE_RELIEF = "blockloom_creature_knee_relief"
_KNEE_CAP = "blockloom_creature_knee_cap"
_KNEE_RADIAL = "blockloom_creature_knee_radial"
_CLOSED_KNEE = "blockloom_closed_segment_knee"
_NATIVE_JOINT_FACE = "blockloom_native_joint_face"


def control(slot, field):
    return PREFIX + slot.lower() + "_" + field


def initialize(rig, on_rollback=None):
    from ..human.human_state import PARAMETERS
    from .creature_parts import ARMOR

    for slot in sorted(ARMOR):
        for field in ("3d", "thickness"):
            name = control(slot, field)
            if name in rig:
                continue
            label, default, low, high = PARAMETERS[slot.lower() + "_" + field]
            rig[name] = default
            if on_rollback is not None:
                on_rollback(lambda name=name: rig.pop(name, None))
            ui = rig.id_properties_ui(name)
            if field == "3d":
                ui.update(description=label, default=default)
            else:
                ui.update(description=label, default=default, min=low, max=high)


def native_relief(obj):
    for modifier in obj.modifiers:
        if not isinstance(modifier, NodesModifier) or modifier.node_group is None:
            continue
        interface = modifier.node_group.interface
        if interface is None:
            continue
        ports = {socket.name: socket.identifier for socket in interface.items_tree
                 if isinstance(socket, NodeTreeInterfaceSocket) and socket.in_out == "INPUT"}
        if "厚度" in ports and "Image" in ports:
            return modifier, ports["厚度"]
    return None


def needs_segment_knee(obj):
    from .segmented_limbs import NATIVE_KIND, SEG_MARK, SEG_OFFICIAL

    if (obj.get("oxal_humanoid_armor_slot") != "LEGS" or not obj.get(SEG_MARK)
            or obj.get(SEG_OFFICIAL) or obj.data.get(NATIVE_KIND) == "leggings" or len(obj.vertex_groups) != 2):
        return False
    relief = native_relief(obj)
    tree = relief[0].node_group if relief is not None else None
    return tree is not None and (not tree.get(_KNEE_RELIEF) or tree.get(_CLOSED_KNEE))


def _exchange_tree(modifier, tree, on_rollback):
    source = modifier.node_group
    inputs = {socket.identifier: get_input(modifier, socket.identifier)
              for socket in source.interface.items_tree
              if getattr(socket, "in_out", None) == "INPUT" and socket.socket_type != "NodeSocketGeometry"}

    def assign(group):
        modifier.node_group = group
        for identifier, value in inputs.items():
            set_input(modifier, identifier, value)

    if on_rollback is not None:
        on_rollback(lambda: assign(source))
    assign(tree)


def _relief_axes(obj, *, sole=False, lock_width=False):
    transform = obj.matrix_parent_inverse @ obj.matrix_basis
    height = max(range(3), key=lambda i: abs(transform[2][i]))
    width = max(range(3), key=lambda i: abs(transform[0][i])) if lock_width else None
    return ("XYZ"[height], "XYZ"[width] if width is not None else None), sole


def _expand_relief_shell(tree, geometry, depth, fixed_axes):
    """Expand the textured shell in cross-section with one surface per face."""
    nodes, links = tree.nodes, tree.links
    bounds = nodes.new("GeometryNodeBoundBox")
    links.new(geometry, bounds.inputs["Geometry"])
    span = nodes.new("ShaderNodeVectorMath")
    span.operation = "SUBTRACT"
    links.new(bounds.outputs["Max"], span.inputs[0])
    links.new(bounds.outputs["Min"], span.inputs[1])
    safe_span = nodes.new("ShaderNodeVectorMath")
    safe_span.operation = "MAXIMUM"
    safe_span.inputs[1].default_value = (1e-6,) * 3
    links.new(span.outputs["Vector"], safe_span.inputs[0])
    position = nodes.new("GeometryNodeInputPosition")
    radial = nodes.new("ShaderNodeVectorMath")
    radial.operation = "SUBTRACT"
    links.new(position.outputs["Position"], radial.inputs[0])
    links.new(_mesh_center(tree, geometry), radial.inputs[1])
    normalized = nodes.new("ShaderNodeVectorMath")
    normalized.operation = "DIVIDE"
    links.new(radial.outputs["Vector"], normalized.inputs[0])
    links.new(safe_span.outputs["Vector"], normalized.inputs[1])
    horizontal = nodes.new("ShaderNodeVectorMath")
    horizontal.operation = "MULTIPLY"
    horizontal.inputs[1].default_value = tuple(0.0 if axis in fixed_axes else 2.0 for axis in "XYZ")
    links.new(normalized.outputs["Vector"], horizontal.inputs[0])
    offset = nodes.new("ShaderNodeVectorMath")
    offset.operation = "SCALE"
    links.new(horizontal.outputs["Vector"], offset.inputs[0])
    links.new(depth, offset.inputs["Scale"])
    move = nodes.new("GeometryNodeSetPosition")
    links.new(geometry, move.inputs["Geometry"])
    links.new(offset.outputs["Vector"], move.inputs["Offset"])
    tree[_WAIST_RELIEF] = True
    return move.outputs["Geometry"]


def _outward_relief_tree(source, track, rectangular):
    if source.get(_OUTWARD_RELIEF):
        return source
    if source.get(_RELIEF):
        tree = source.copy()
        track(tree)
        output = next(node for node in tree.nodes if node.type == "GROUP_OUTPUT" and node.is_active_output)
        switch = output.inputs[0].links[0].from_node
        if switch.type == "SWITCH" and switch.inputs["False"].links:
            flat = switch.inputs["False"].links[0].from_socket
            flip = next(node for node in tree.nodes if node.type == "FLIP_FACES"
                        and node.inputs["Mesh"].links[0].from_socket == flat)
            geometry = flip.outputs["Mesh"]
            tree.links.new(geometry, switch.inputs["False"])
            if rectangular:
                entry = next(node for node in tree.nodes if node.type == "GROUP_INPUT")
                raised = _expand_relief_shell(tree, geometry, entry.outputs["厚度"], rectangular[0])
                tree.links.new(raised, switch.inputs["True"])
                if rectangular[1]:
                    tree[_FLAT_SOLE] = 3
        else:
            children = {}
            for node in cast(Any, tree.nodes):
                if node.type == "GROUP" and (child := node.node_tree) and child.get(_RELIEF):
                    if child not in children:
                        children[child] = _outward_relief_tree(child, track, rectangular)
                    node.node_tree = children[child]
        tree[_OUTWARD_RELIEF] = True
        return tree
    output = next(n for n in source.nodes if n.type == "GROUP_OUTPUT" and n.is_active_output)
    if not output.inputs[0].links or output.inputs[0].links[0].from_node.type not in {"DELETE_GEOMETRY", "JOIN_GEOMETRY"}:
        return source
    tree = source.copy()
    track(tree)
    group_in = next(n for n in tree.nodes if n.type == "GROUP_INPUT")
    group_out = next(n for n in tree.nodes if n.type == "GROUP_OUTPUT" and n.is_active_output)
    extrusion = next(n for n in tree.nodes if n.type == "EXTRUDE_MESH"
                     and n.inputs["Offset Scale"].links
                     and n.inputs["Offset Scale"].links[0].from_socket == group_in.outputs["厚度"])
    flat = extrusion.inputs["Mesh"].links[0].from_socket
    raised = next(link.to_node.outputs["Geometry"] for link in extrusion.outputs["Mesh"].links
                  if link.to_node.type == "MERGE_BY_DISTANCE")
    # Some mirrored shells contain inward-facing pixel quads. Extruding those
    # as authored pushes their visible face through the skin.
    center = _mesh_center(tree, group_in.outputs[0])
    radial = tree.nodes.new("ShaderNodeVectorMath")
    radial.operation = "SUBTRACT"
    position = tree.nodes.new("GeometryNodeInputPosition")
    normal = tree.nodes.new("GeometryNodeInputNormal")
    direction = tree.nodes.new("ShaderNodeVectorMath")
    direction.operation = "DOT_PRODUCT"
    inward = tree.nodes.new("ShaderNodeMath")
    inward.operation = "LESS_THAN"
    inward.inputs[1].default_value = 0.0
    flip = tree.nodes.new("GeometryNodeFlipFaces")
    tree.links.new(position.outputs["Position"], radial.inputs[0])
    tree.links.new(center, radial.inputs[1])
    tree.links.new(normal.outputs["Normal"], direction.inputs[0])
    tree.links.new(radial.outputs["Vector"], direction.inputs[1])
    tree.links.new(direction.outputs["Value"], inward.inputs[0])
    tree.links.new(inward.outputs[0], flip.inputs["Selection"])
    tree.links.new(flat, flip.inputs["Mesh"])
    geometry = flip.outputs["Mesh"]
    if rectangular:
        raised = _expand_relief_shell(tree, geometry, group_in.outputs["厚度"], rectangular[0])
        if rectangular[1]:
            tree[_FLAT_SOLE] = 3
    else:
        tree.links.new(geometry, extrusion.inputs["Mesh"])
    select = tree.nodes.new("ShaderNodeMath")
    select.operation = "GREATER_THAN"
    select.inputs[1].default_value = 0.0
    switch = tree.nodes.new("GeometryNodeSwitch")
    switch.input_type = "GEOMETRY"
    tree.links.new(group_in.outputs["厚度"], select.inputs[0])
    tree.links.new(select.outputs[0], switch.inputs["Switch"])
    tree.links.new(geometry, switch.inputs["False"])
    tree.links.new(raised, switch.inputs["True"])
    tree.links.new(switch.outputs["Output"], group_out.inputs[0])
    tree[_RELIEF] = True
    tree[_OUTWARD_RELIEF] = True
    return tree


def _restore_relief_output(modifier, track, on_rollback, *, rectangular=None):
    source = modifier.node_group
    tree = _outward_relief_tree(source, track, rectangular)
    if tree != source:
        _exchange_tree(modifier, tree, on_rollback)


def _segment_relief(obj, modifier, names, track, on_rollback, *, native_joint=False, boot_bone=None):
    """Evaluate the native extrusion independently on each rigid plate."""
    dimensions = _relief_axes(obj, sole=True) if boot_bone else None
    _restore_relief_output(modifier, track, on_rollback, rectangular=dimensions)
    source = cast(GeometryNodeTree, modifier.node_group)
    tree = source.copy()
    track(tree)
    nodes = cast(Any, tree.nodes)
    nodes.clear()
    tree[_SEGMENT_RELIEF] = True
    group_in = nodes.new("NodeGroupInput")
    group_out = nodes.new("NodeGroupOutput")
    split = nodes.new("GeometryNodeSeparateGeometry")
    split.domain = "POINT"
    weight = nodes.new("GeometryNodeInputNamedAttribute")
    weight.data_type = "FLOAT"
    weight.inputs["Name"].default_value = names[0]
    test = nodes.new("ShaderNodeMath")
    test.operation = "GREATER_THAN"
    test.inputs[1].default_value = 0.5
    join = nodes.new("GeometryNodeJoinGeometry")
    tree.links.new(weight.outputs["Attribute"], test.inputs[0])
    tree.links.new(test.outputs[0], split.inputs["Selection"])
    geometry = group_in.outputs[0]
    if native_joint:
        # The authored insert spans two bones and carries its own solid UV.
        # Only the armor plates go through the skin texture's cutout/extrusion.
        tree[_NATIVE_JOINT_FACE] = True
        insert = _split_knee(tree, geometry, "FACE", _named_field(nodes, _NATIVE_JOINT_FACE, "BOOLEAN"))
        tree.links.new(insert["Selection"], join.inputs["Geometry"])
        geometry = insert["Inverted"]
    tree.links.new(geometry, split.inputs["Geometry"])
    segments = ("Selection", "Inverted")
    if boot_bone:
        # A boot ends at the knee. Source shells also contain an upper part
        # for their texture layout, which can leave thin rims after cutting.
        segments = (segments[names.index(boot_bone)],)
        tree[_BOOT_RELIEF] = True
    for segment in segments:
        native = nodes.new("GeometryNodeGroup")
        native.node_tree = source
        tree.links.new(split.outputs[segment], native.inputs[0])
        for index in range(1, len(native.inputs)):
            tree.links.new(group_in.outputs[index], native.inputs[index])
        tree.links.new(native.outputs[0], join.inputs["Geometry"])
    tree.links.new(join.outputs["Geometry"], group_out.inputs[0])
    _exchange_tree(modifier, tree, on_rollback)


def _named_field(nodes, name, data_type):
    node = nodes.new("GeometryNodeInputNamedAttribute")
    node.data_type = data_type
    node.inputs["Name"].default_value = name
    return node.outputs["Attribute"]


def _split_knee(group, geometry, domain, selection):
    split = group.nodes.new("GeometryNodeSeparateGeometry")
    split.domain = domain
    group.links.new(geometry, split.inputs["Geometry"])
    group.links.new(selection, split.inputs["Selection"])
    return split.outputs


def _mark_knee_caps(obj, to_joint, on_rollback):
    mesh = obj.data
    points = [to_joint @ vertex.co for vertex in mesh.vertices]
    caps = [face for face in mesh.polygons if all(abs(points[i].z) < 1e-5 for i in face.vertices)]
    if not caps:
        return False
    groups = {}
    for face in caps:
        for index in face.vertices:
            vertex = mesh.vertices[index]
            if len(vertex.groups) != 1 or vertex.groups[0].weight < 0.999:
                return False
            groups.setdefault(vertex.groups[0].group, set()).add(index)
    if len(groups) != 2:
        return False
    mesh.attributes.new(_KNEE_CAP, "BOOLEAN", "FACE")
    if on_rollback is not None:
        on_rollback(lambda: mesh.attributes.remove(mesh.attributes[_KNEE_CAP]))
    mesh.attributes.new(_KNEE_RADIAL, "FLOAT_VECTOR", "POINT")
    if on_rollback is not None:
        on_rollback(lambda: mesh.attributes.remove(mesh.attributes[_KNEE_RADIAL]))
    cap = mesh.attributes[_KNEE_CAP]
    rim = mesh.attributes[_KNEE_RADIAL]
    for face in caps:
        cap.data[face.index].value = True
    to_mesh = to_joint.inverted().to_3x3()
    across, forward = (to_mesh.col[i].normalized() for i in range(2))
    for indices in groups.values():
        low = [min(points[i][axis] for i in indices) for axis in range(2)]
        high = [max(points[i][axis] for i in indices) for axis in range(2)]
        for index in indices:
            x, y = [
                (2 * points[index][axis] - low[axis] - high[axis]) / max(high[axis] - low[axis], 1e-6)
                for axis in range(2)
            ]
            rim.data[index].vector = across * x + forward * y
    return True


def _knee_plate(tree, geometry, depth, axis, plane, radial, across=None, *, fixed_axes=()):
    nodes, links = tree.nodes, tree.links
    inset = nodes.new("ShaderNodeMath")
    inset.operation = "SUBTRACT"
    inset.inputs[1].default_value = 0.0003
    inset.use_clamp = True
    links.new(depth, inset.inputs[0])
    spread = nodes.new("ShaderNodeVectorMath")
    spread.operation = "SCALE"
    if fixed_axes:
        mask = nodes.new("ShaderNodeVectorMath")
        mask.operation = "MULTIPLY"
        mask.inputs[1].default_value = tuple(0.0 if axis in fixed_axes else 1.0 for axis in "XYZ")
        links.new(radial, mask.inputs[0])
        radial = mask.outputs["Vector"]
    links.new(radial, spread.inputs[0])
    links.new(inset.outputs[0], spread.inputs["Scale"])
    offset = nodes.new("ShaderNodeVectorMath")
    offset.operation = "ADD"
    projection = nodes.new("ShaderNodeVectorMath")
    projection.operation = "DOT_PRODUCT"
    projection.inputs[1].default_value = axis
    links.new(_mesh_center(tree, geometry), projection.inputs[0])
    displacement = nodes.new("ShaderNodeMath")
    displacement.operation = "SUBTRACT"
    displacement.inputs[0].default_value = plane
    links.new(projection.outputs["Value"], displacement.inputs[1])
    normal = nodes.new("ShaderNodeVectorMath")
    normal.operation = "SCALE"
    normal.inputs[0].default_value = axis
    links.new(displacement.outputs[0], normal.inputs["Scale"])
    normal_offset = normal.outputs["Vector"]
    if across is not None:
        step = nodes.new("ShaderNodeVectorMath")
        step.operation = "ADD"
        step.inputs[1].default_value = across
        links.new(normal_offset, step.inputs[0])
        normal_offset = step.outputs["Vector"]
    links.new(normal_offset, offset.inputs[1])
    links.new(spread.outputs["Vector"], offset.inputs[0])
    position = nodes.new("GeometryNodeSetPosition")
    links.new(geometry, position.inputs["Geometry"])
    links.new(offset.outputs["Vector"], position.inputs["Offset"])
    return position.outputs["Geometry"]


def _trim_knee_edge(tree, geometry, axis, plane, across=None):
    nodes, links = tree.nodes, tree.links
    position = nodes.new("GeometryNodeInputPosition").outputs["Position"]
    axial = nodes.new("ShaderNodeVectorMath")
    axial.operation = "DOT_PRODUCT"
    axial.inputs[1].default_value = axis
    links.new(position, axial.inputs[0])
    shortfall = nodes.new("ShaderNodeMath")
    shortfall.operation = "SUBTRACT"
    shortfall.inputs[0].default_value = plane
    links.new(axial.outputs["Value"], shortfall.inputs[1])
    trim = nodes.new("ShaderNodeMath")
    trim.operation = "MAXIMUM"
    trim.inputs[1].default_value = 0.0
    links.new(shortfall.outputs[0], trim.inputs[0])
    along = nodes.new("ShaderNodeVectorMath")
    along.operation = "SCALE"
    along.inputs[0].default_value = axis
    links.new(trim.outputs[0], along.inputs["Scale"])
    offset = along.outputs["Vector"]
    if across is not None:
        # Offset only the armor's side planes, which otherwise stay coplanar
        # while both blocks rotate around the width axis of the hinge.
        step = nodes.new("ShaderNodeVectorMath")
        step.operation = "ADD"
        step.inputs[1].default_value = across
        links.new(offset, step.inputs[0])
        offset = step.outputs["Vector"]
    move = nodes.new("GeometryNodeSetPosition")
    links.new(geometry, move.inputs["Geometry"])
    links.new(offset, move.inputs["Offset"])
    return move.outputs["Geometry"]


def _bind_segment_knee(modifier, names, axis, pivot, across, gap, overlap, track, on_rollback, *, fixed_axes=()):
    source = cast(GeometryNodeTree, modifier.node_group)
    if source.get(_KNEE_RELIEF):
        source = next(node.node_tree for node in cast(Any, source.nodes)
                      if node.type == "GROUP" and node.node_tree.get(_SEGMENT_RELIEF))
    tree = source.copy()
    track(tree)
    nodes = cast(Any, tree.nodes)
    links = tree.links
    nodes.clear()
    tree[_KNEE_RELIEF] = True
    entry = nodes.new("NodeGroupInput")
    output = nodes.new("NodeGroupOutput")
    depth = entry.outputs["厚度"]

    cap = _named_field(nodes, _KNEE_CAP, "BOOLEAN")
    radial = _named_field(nodes, _KNEE_RADIAL, "FLOAT_VECTOR")
    caps = _split_knee(tree, entry.outputs[0], "FACE", cap)
    weight = _named_field(nodes, names[0], "FLOAT")
    upper = _split_knee(tree, caps["Selection"], "POINT", weight)

    native = nodes.new("GeometryNodeGroup")
    native.node_tree = source
    for index in range(1, len(native.inputs)):
        links.new(entry.outputs[index], native.inputs[index])

    join = nodes.new("GeometryNodeJoinGeometry")
    links.new(caps["Inverted"], native.inputs[0])
    plates = nodes.new("GeometryNodeJoinGeometry")
    plane = pivot.dot(axis)
    links.new(_knee_plate(tree, upper["Selection"], depth, axis, plane - gap, radial,
                          fixed_axes=fixed_axes), plates.inputs[0])
    links.new(_knee_plate(tree, upper["Inverted"], depth, axis, plane + gap, radial, across,
                          fixed_axes=fixed_axes), plates.inputs[0])
    links.new(plates.outputs[0], join.inputs[0])
    shell = _split_knee(tree, native.outputs[0], "POINT", weight)
    links.new(_trim_knee_edge(tree, shell["Selection"], axis, plane - overlap), join.inputs[0])
    links.new(_trim_knee_edge(tree, shell["Inverted"], -axis, -plane - overlap, across), join.inputs[0])
    links.new(join.outputs[0], output.inputs[0])
    _exchange_tree(modifier, tree, on_rollback)


def bind_segment_relief(obj, track, on_rollback=None, *, rig, side=None, creature_key=""):
    from .creature_limb_styles import _joint_frame
    from .creature_parts import leg_armor_role
    from .segmented_limbs import NATIVE_KIND

    if not (relief := native_relief(obj)):
        return
    modifier, _ = relief
    if clearance := obj.modifiers.get(CLEARANCE):
        _place_before(obj, clearance, modifier, on_rollback)
    names = tuple(group.name for group in obj.vertex_groups)
    if len(names) != 2:
        return
    source = cast(GeometryNodeTree, modifier.node_group)
    if obj.get("oxal_humanoid_armor_slot") == "FEET":
        boot_side = leg_armor_role(obj)
        if boot_side and not source.get(_BOOT_RELIEF):
            _segment_relief(obj, modifier, names, track, on_rollback,
                            boot_bone=boot_side + ".小腿IK")
        return
    if obj.data.get(NATIVE_KIND) == "leggings":
        if not source.get(_NATIVE_JOINT_FACE):
            _segment_relief(obj, modifier, names, track, on_rollback, native_joint=True)
        return
    if source.get(_KNEE_RELIEF) and not source.get(_CLOSED_KNEE):
        return
    if not source.get(_SEGMENT_RELIEF) and not source.get(_KNEE_RELIEF):
        _segment_relief(obj, modifier, names, track, on_rollback)
    if side is None:
        return

    _, lower, frame = _joint_frame(rig, side, "leg", False)
    # Segmented armor parents directly to the rig. Use its rest transform
    # here so the repair action also works on a currently posed instance.
    to_joint = frame.inverted() @ obj.matrix_parent_inverse @ obj.matrix_basis
    if _KNEE_CAP not in obj.data.attributes and not _mark_knee_caps(obj, to_joint, on_rollback):
        return
    to_mesh = to_joint.inverted()
    axis = to_mesh.to_3x3().col[2]
    gap = 0.003 * lower.length * axis.length
    axes = to_mesh.to_3x3()
    across = axes.col[0].normalized() * gap * 0.25
    # Adult shells keep the authored clearance. Their divided side faces
    # need a small lap at the knee. Fitted juvenile shells meet at the plane.
    juvenile = str(creature_key).startswith("baby_")
    overlap = 0.0 if juvenile else gap * 0.35
    if not juvenile:
        across += axes.col[1].normalized() * gap * 0.25
    fixed_axes = _relief_axes(obj, lock_width=True)[0] if juvenile else ()
    _bind_segment_knee(modifier, names, axis.normalized(), to_mesh.translation, across, gap, overlap, track, on_rollback,
                       fixed_axes=fixed_axes)


def _mesh_center(group, geometry):
    nodes = group.nodes
    bounds = nodes.new("GeometryNodeBoundBox")
    total = nodes.new("ShaderNodeVectorMath")
    total.operation = "ADD"
    half = nodes.new("ShaderNodeVectorMath")
    half.operation = "SCALE"
    half.inputs["Scale"].default_value = 0.5
    group.links.new(geometry, bounds.inputs["Geometry"])
    group.links.new(bounds.outputs["Min"], total.inputs[0])
    group.links.new(bounds.outputs["Max"], total.inputs[1])
    group.links.new(total.outputs["Vector"], half.inputs[0])
    return half.outputs["Vector"]


def _clearance_tree(track):
    group = cast(GeometryNodeTree, bpy.data.node_groups.new(CLEARANCE, "GeometryNodeTree"))
    track(group)
    interface = cast(Any, group.interface)
    interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    bias = interface.new_socket(name="Bias", in_out="INPUT", socket_type="NodeSocketVector")
    scale = interface.new_socket(name="Scale", in_out="INPUT", socket_type="NodeSocketVector")
    nodes = cast(Any, group.nodes)
    source = nodes.new("NodeGroupInput")
    transform = nodes.new("GeometryNodeTransform")
    target = nodes.new("NodeGroupOutput")
    factor = nodes.new("ShaderNodeVectorMath")
    factor.operation = "SUBTRACT"
    factor.inputs[0].default_value = (1.0, 1.0, 1.0)
    recenter = nodes.new("ShaderNodeVectorMath")
    recenter.operation = "MULTIPLY"
    translate = nodes.new("ShaderNodeVectorMath")
    translate.operation = "ADD"
    group.links.new(source.outputs["Scale"], factor.inputs[1])
    group.links.new(_mesh_center(group, source.outputs["Geometry"]), recenter.inputs[0])
    group.links.new(factor.outputs["Vector"], recenter.inputs[1])
    group.links.new(recenter.outputs["Vector"], translate.inputs[0])
    group.links.new(source.outputs["Bias"], translate.inputs[1])
    group.links.new(translate.outputs["Vector"], transform.inputs["Translation"])
    group.links.new(source.outputs["Geometry"], transform.inputs["Geometry"])
    group.links.new(source.outputs["Scale"], transform.inputs["Scale"])
    group.links.new(transform.outputs["Geometry"], target.inputs["Geometry"])
    return group, bias.identifier, scale.identifier


def _placement(obj, slot, creature_key):
    size = _SCALE[slot]
    bias = Vector((0.0, 0.0, 0.0))
    # Separate the fronts of adjacent armor pieces as well as skin and armor.
    # Use the source mesh's own local proportions for adults and babies.
    if obj.name.startswith(("盔甲左手", "腿甲左手")):
        size += 0.006
    elif obj.name.startswith(("盔甲右", "腿甲右")):
        size += 0.012 if slot == "CHEST" else 0.006
        # Keep the inner planes separate even when both original pieces share
        # their center plane, as on the narrower skeleton-family legs.
        mesh = obj.data
        low = Vector(tuple(min(v.co[i] for v in mesh.vertices) for i in range(3)))
        high = Vector(tuple(max(v.co[i] for v in mesh.vertices) for i in range(3)))
        # The adult parched boot's inner surface sits slightly further in.
        ratio = (0.0041, 0.0026, 0.0047) if slot == "FEET" and creature_key == "parched" else (0.003, 0.0017, 0.0039)
        bias = (high - low) * Vector(ratio)
    # Seat the boot walls closer to the lower leg while retaining the
    # authored height and the orthogonal planes of its cuff.
    return bias, (size * _BOOT_WIDTH, size * _BOOT_WIDTH, size) if slot == "FEET" else (size,) * 3


def _bounds(points):
    return tuple(Vector(tuple(bound(p[i] for p in points) for i in range(3)))
                 for bound in (min, max))


def _rest_points(obj, rig):
    transform = obj.matrix_parent_inverse @ obj.matrix_basis
    parent = obj.parent
    while parent and parent != rig and parent.type != "ARMATURE":
        transform = parent.matrix_parent_inverse @ parent.matrix_basis @ transform
        parent = parent.parent
    if parent != rig or not obj.data.vertices:
        return ()
    return [transform @ v.co for v in obj.data.vertices]


def fit_segment_clearance(root, rig, obj, on_rollback=None):
    from .creature_limb_styles import _joint_frame
    from .creature_parts import leg_armor_role

    slot = obj.get("oxal_humanoid_armor_slot")
    clearance = obj.modifiers.get(CLEARANCE)
    key = str(root.get("blockloom_creature_key", ""))
    if (slot not in {"LEGS", "FEET"} or not isinstance(clearance, NodesModifier)
            or not clearance.node_group or not clearance.node_group.interface
            or obj.parent != rig or obj.parent_type != "OBJECT"):
        return
    side = leg_armor_role(obj)
    if side is None:
        return
    role = "base/left_leg" if side == "L" else "base/right_leg"
    references = [p for item in root.all_objects
                  if item.type == "MESH" and item.get("oxal_humanoid_part") == role
                  for p in _rest_points(item, rig)]
    if not references:
        return
    low, high = _bounds(references)
    to_rig = obj.matrix_parent_inverse @ obj.matrix_basis
    shell = _wrapped_rest_points(obj)
    shell_low, shell_high = _bounds([to_rig @ p for p in shell])
    span = shell_high - shell_low
    if min(span.x, span.y, span.z) <= 1e-6:
        return
    center = (shell_low + shell_high) * 0.5
    target = (low + high) * 0.5
    boot = slot == "FEET"
    juvenile = key.startswith("baby_")
    leg_height = high.z - low.z
    scale = Vector((1.02, 1.02, 1.0) if boot else (1.036, 1.061, 1.0))
    if juvenile:
        width = high.x - low.x
        depth = high.y - low.y
        minimum = 0.46 * leg_height if key in {"baby_parched", "baby_skeleton", "baby_wither_skeleton"} else 0.0
        scale.x = max(width * (1.21 if boot else 1.13), minimum) / span.x
        scale.y = (max(depth * 1.12, minimum) + (0.045 if boot else 0.0) * leg_height) / span.y
    else:
        target.x, target.y = center.x, center.y
    target.z = center.z
    if boot:
        _, _, frame = _joint_frame(rig, side, "leg", False)
        knee = frame.translation.z
        scale.z, target.z = _seat_sole(shell_low.z, center.z, knee, low.z, leg_height)
    if not juvenile:
        # Offset the two inner front planes by different subpixel amounts.
        target.y += (0.001 if side == "L" else -0.001) * leg_height
        _set_rest_clearance(clearance, to_rig, scale, target - center, on_rollback)
        return
    waist = next((item for item in root.all_objects
                  if item.type == "MESH" and item.get("oxal_humanoid_armor_slot") == "LEGS"
                  and leg_armor_role(item) is None), None)
    direction = 1 if side == "L" else -1
    half = max(abs(high.x if side == "L" else low.x), 0.52 * leg_height)
    if waist is not None and (waist_points := _rest_points(waist, rig)):
        waist_low, waist_high = _bounds(waist_points)
        half = (waist_high.x if side == "L" else -waist_low.x) * _SCALE["LEGS"]
    # The juvenile 3D shell grows in depth only. Both 2D and 3D use the
    # same width, so the flat armor covers the skin up to the waist edge.
    inset = (0.0003 if boot else 0.0015) * leg_height
    inner = inset
    outer = half - inset
    if outer > inner:
        width = min(span.x * scale.x, outer - inner)
        scale.x = width / span.x
        distance = max(inner + width / 2, min(outer - width / 2, direction * target.x))
        target.x = direction * distance
    _set_rest_clearance(clearance, to_rig, scale, target - center, on_rollback)


def _seat_sole(source, center, knee, sole, leg_height):
    # Keep the authored cuff height and reserve a subpixel skin clearance.
    sole -= 0.001 * leg_height
    if knee <= max(source, sole):
        return 1.0, center + sole - source
    scale = (knee - sole) / (knee - source)
    return scale, knee + (center - knee) * scale


def _wrapped_rest_points(obj):
    # The authored rest envelope precedes the clearance modifier.
    wrap = obj.modifiers.get("盔甲基础包裹")
    node = wrap.node_group.nodes.get("Rest envelope") if isinstance(wrap, NodesModifier) and wrap.node_group else None
    if node is not None and node.type == "TRANSFORM_GEOMETRY":
        source = Matrix.LocRotScale(Vector(node.inputs["Translation"].default_value),
                                    None, Vector(node.inputs["Scale"].default_value))
    else:
        source = Matrix.Identity(4)
    return [source @ v.co for v in obj.data.vertices]


def _set_rest_clearance(clearance, to_rig, scale, bias, on_rollback):
    inverse = to_rig.to_3x3().inverted()
    # Width, depth and height are expressed along the authored mesh axes.
    local_axes = inverse @ Matrix.Diagonal(scale) @ to_rig.to_3x3()
    local_scale = Vector(tuple(local_axes[i][i] for i in range(3)))
    local_bias = inverse @ bias
    for name, value in (("Bias", local_bias), ("Scale", local_scale)):
        socket = cast(NodeTreeInterfaceSocket, clearance.node_group.interface.items_tree[name])
        identifier = socket.identifier
        if on_rollback:
            old = get_input(clearance, identifier)
            on_rollback(lambda key=identifier, old=old: set_input(clearance, key, old))
        set_input(clearance, identifier, tuple(round(component, 5) for component in value))


def _fit_waist_clearance(obj, rig, clearance, on_rollback):
    from .creature_limb_styles import _joint_frame

    # The waist keeps its torso binding. Raise the lower lip clear of the
    # hip hinge so the articulated thigh cannot cut a triangular notch in it.
    upper, _, _ = _joint_frame(rig, "L", "leg", False)
    to_rig = obj.matrix_parent_inverse @ obj.matrix_basis
    low, high = _bounds([to_rig @ p for p in _wrapped_rest_points(obj)])
    height = high.z - low.z
    hem = max(low.z, upper.head_local.z + 0.12 * upper.length)
    if height <= 1e-6 or hem >= high.z:
        return
    _set_rest_clearance(clearance, to_rig, Vector((1.012, 1.012, (high.z - hem) / height)),
                        Vector((0.0, 0.0, (hem - low.z) * 0.5)), on_rollback)


def _fit_juvenile_robe_follow(obj, rig, on_rollback):
    follow = obj.modifiers["袍摆 · 分腿跟随"]
    animation = obj.animation_data
    curve = animation.drivers.find(follow.path_from_id("strength")) if animation else None
    if curve is None or curve.driver.type != "SCRIPTED":
        return
    driver = curve.driver
    original = driver.expression
    previous = " * (0.64 if armored and style == 2 else 1.0)"
    multiplier = " * ((0.22 if style == 2 else 0.0) if armored else 1.0)"
    if original.endswith(previous) and {v.name for v in driver.variables} == {"s", "offleg", "armored", "style"}:
        if on_rollback:
            on_rollback(lambda: setattr(driver, "expression", original))
        driver.expression = original.removesuffix(previous) + multiplier
        obj.update_tag()
        return
    # Keep the authored fold control and official-leg gate. A manually
    # replaced driver is outside the generated robe contract.
    if ({v.name for v in driver.variables} != {"s", "offleg"}
            or not original.startswith("s<") or not original.endswith(" and not offleg")):
        return
    if on_rollback:
        on_rollback(lambda: setattr(driver, "expression", original))
    for name, path in (("armored", '["oxal_humanoid_armor_LEGS"]'),
                       ("style", '["blockloom_limb_style"]')):
        variable = driver.variables.new()
        variable.name, variable.type = name, "SINGLE_PROP"
        variable.targets[0].id, variable.targets[0].data_path = rig, path
        if on_rollback:
            on_rollback(lambda variable=variable: driver.variables.remove(variable))
    driver.expression = f"({original}){multiplier}"
    obj.update_tag()


def sync_armored_robe(root, rig, objects, track, on_rollback=None):
    """Set the robe's rest hem when leggings are equipped or removed."""
    from .creature_limb_styles import _joint_frame

    if root.get("blockloom_creature_key") not in _STATIC_ROBES:
        return
    armored = bool(rig.get("oxal_humanoid_armor_LEGS"))
    upper, _, _ = _joint_frame(rig, "L", "leg", False)
    for obj in objects:
        if (obj.type != "MESH" or obj.parent != rig or "袍摆 · 分腿跟随" not in obj.modifiers
                or not obj.data.vertices):
            continue
        rest = obj.get(_ROBE_REST_MESH)
        if bool(rest) == armored:
            continue
        previous = obj.data
        if on_rollback:
            require_owned(root, (obj, previous, rest) if rest else (obj, previous))

            def restore(obj=obj, mesh=previous, rest=rest):
                obj.data = mesh
                if rest is None:
                    obj.pop(_ROBE_REST_MESH, None)
                else:
                    obj[_ROBE_REST_MESH] = rest

            on_rollback(restore)
        if rest is not None:
            obj.data = rest
            del obj[_ROBE_REST_MESH]
            continue
        inv = (obj.matrix_parent_inverse @ obj.matrix_basis).inverted()
        bottom = min(vertex.co.z for vertex in previous.vertices)
        top = (inv @ (upper.head_local + Vector((0, 0, 0.35 * upper.length)))).z
        raise_hem = 0.33 if root.get("blockloom_creature_key") == "pillager" else 0.20
        hem = (inv @ (upper.head_local + Vector((0, 0, raise_hem * upper.length)))).z
        if not bottom < hem < top:
            continue
        mesh = previous.copy()
        track(mesh)
        point_sets = [key.data for key in mesh.shape_keys.key_blocks] if mesh.shape_keys else [mesh.vertices]
        for points in point_sets:
            for point in points:
                if point.co.z < top:
                    point.co.z += (hem - bottom) * (top - point.co.z) / (top - bottom)
        mesh.update()
        obj[_ROBE_REST_MESH] = previous
        obj.data = mesh


def _drive_armor_coverage(obj, path, rig, leggings_only=False):
    from .asset_geometry import driver

    curve = driver(obj, path, "v" if leggings_only else "v and boots", root=rig, prop="oxal_humanoid_armor_LEGS")
    if not leggings_only:
        boots = curve.driver.variables.new()
        boots.name, boots.type = "boots", "SINGLE_PROP"
        boots.targets[0].id, boots.targets[0].data_path = rig, '["oxal_humanoid_armor_FEET"]'


def fit_armored_skin(root, rig, objects, track, on_rollback=None):
    if not rig.get("oxal_humanoid_armor_supported"):
        return
    creature_key = str(root.get("blockloom_creature_key", ""))
    leggings_only = creature_key in {"stray", "baby_stray"}
    for obj in objects:
        part = obj.get("oxal_humanoid_part")
        if creature_key.startswith("baby_") and part in {"base/left_leg", "base/right_leg"}:
            _fit_juvenile_medial_skin(root, rig, obj, 1 if "left" in part else -1, track, on_rollback)
        if part not in {"layer0/left_leg", "layer0/right_leg"}:
            continue
        if on_rollback:
            require_owned(root, (obj,))
        for channel in ("hide_viewport", "hide_render"):
            if obj.animation_data and obj.animation_data.drivers.find(channel):
                continue
            require_property_edit(obj, channel)
            previous = getattr(obj, channel)
            if previous:
                continue
            if on_rollback:
                def restore(obj=obj, channel=channel, previous=previous):
                    obj.driver_remove(channel)
                    setattr(obj, channel, previous)

                on_rollback(restore)
            _drive_armor_coverage(obj, channel, rig, leggings_only)


def _fit_juvenile_medial_skin(root, rig, obj, side, track, on_rollback):
    if obj.parent != rig or obj.parent_type != "OBJECT" or ARMORED_SKIN_FIT in obj.modifiers:
        return
    points = _rest_points(obj, rig)
    if not points:
        return
    low, high = _bounds(points)
    inner, outer = (low.x, high.x) if side > 0 else (-high.x, -low.x)
    inset = (high.z - low.z) * 0.012
    if not inner < inset < outer:
        return
    if on_rollback is not None:
        require_owned(root, (obj,))
    frame = obj.matrix_parent_inverse @ obj.matrix_basis
    scale = (outer - inset) / (outer - inner)
    fitted = Matrix.Diagonal(Vector((scale, 1.0, 1.0, 1.0)))
    fitted.translation.x = side * outer * (1.0 - scale)
    local = frame.inverted() @ fitted @ frame

    tree = cast(GeometryNodeTree, bpy.data.node_groups.new(ARMORED_SKIN_FIT, "GeometryNodeTree"))
    track(tree)
    interface = cast(Any, tree.interface)
    interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    entry = tree.nodes.new("NodeGroupInput")
    output = tree.nodes.new("NodeGroupOutput")
    transform = tree.nodes.new("GeometryNodeTransform")
    cast(bpy.types.NodeSocketVector, transform.inputs["Translation"]).default_value = local.translation
    cast(bpy.types.NodeSocketVector, transform.inputs["Scale"]).default_value = local.to_scale()
    tree.links.new(entry.outputs[0], transform.inputs["Geometry"])
    tree.links.new(transform.outputs["Geometry"], output.inputs[0])
    modifier = obj.modifiers.new(ARMORED_SKIN_FIT, "NODES")
    modifier.node_group = tree
    obj.modifiers.move(obj.modifiers.find(modifier.name), 0)
    paths = tuple(modifier.path_from_id(channel) for channel in ("show_viewport", "show_render"))
    if on_rollback is not None:
        def restore():
            for path in paths:
                obj.driver_remove(path)
            obj.modifiers.remove(modifier)
        on_rollback(restore)
    for path in paths:
        _drive_armor_coverage(obj, path, rig)


def ensure_armored_robe(root, rig, objects, track, on_rollback=None):
    from .creature_limb_styles import _joint_frame

    key = root.get("blockloom_creature_key")
    fit_armored_skin(root, rig, objects, track, on_rollback)
    if key in _STATIC_ROBES:
        sync_armored_robe(root, rig, objects, track, on_rollback)
        return
    if key in {"stray", "baby_stray"}:
        return
    juvenile = key in {"baby_villager", "baby_zombie_villager"}
    if not juvenile and key not in {"evoker", "illusioner"}:
        return
    upper, _, _ = _joint_frame(rig, "L", "leg", False)
    for obj in objects:
        if obj.type != "MESH" or obj.parent != rig or "袍摆 · 分腿跟随" not in obj.modifiers:
            continue
        if modifier := obj.modifiers.get(ARMORED_ROBE):
            if juvenile and modifier.type == "NODES" and obj.animation_data:
                for channel in ("show_viewport", "show_render"):
                    curve = obj.animation_data.drivers.find(modifier.path_from_id(channel))
                    if curve and curve.driver.expression == "armored and style == 2 and not official":
                        if on_rollback:
                            require_owned(root, (obj,))
                            on_rollback(lambda driver=curve.driver: setattr(
                                driver, "expression", "armored and style == 2 and not official"))
                        curve.driver.expression = "armored"
                if key == "baby_zombie_villager":
                    if on_rollback:
                        require_owned(root, (obj,))
                    _fit_juvenile_robe_follow(obj, rig, on_rollback)
                obj.update_tag()
            continue
        inv = (obj.matrix_parent_inverse @ obj.matrix_basis).inverted()
        bottom = min(v.co.z for v in obj.data.vertices)
        top = (inv @ (upper.head_local + Vector((0, 0, 0.35 * upper.length)))).z
        hem_offset = -0.09 if key == "baby_zombie_villager" else 0.20
        hem = (inv @ (upper.head_local + Vector((0, 0, hem_offset * upper.length)))).z
        if not bottom < hem < top:
            continue
        if on_rollback:
            require_owned(root, (obj,))
        tree = _weight_tree(ARMORED_ROBE, track)
        nodes = cast(Any, tree.nodes)
        links = tree.links
        source = nodes.new("NodeGroupInput")
        result = nodes.new("NodeGroupOutput")
        position = nodes.new("GeometryNodeInputPosition")
        axes = nodes.new("ShaderNodeSeparateXYZ")
        links.new(position.outputs["Position"], axes.inputs[0])
        raise_hem = nodes.new("ShaderNodeMapRange")
        raise_hem.clamp = True
        raise_hem.inputs["From Min"].default_value = bottom
        raise_hem.inputs["From Max"].default_value = top
        raise_hem.inputs["To Min"].default_value = hem - bottom
        raise_hem.inputs["To Max"].default_value = 0.0
        links.new(axes.outputs["Z"], raise_hem.inputs["Value"])
        offset = nodes.new("ShaderNodeCombineXYZ")
        links.new(raise_hem.outputs["Result"], offset.inputs["Z"])
        move = nodes.new("GeometryNodeSetPosition")
        links.new(source.outputs[0], move.inputs["Geometry"])
        links.new(offset.outputs["Vector"], move.inputs["Offset"])
        links.new(move.outputs["Geometry"], result.inputs[0])
        modifier = obj.modifiers.new(ARMORED_ROBE, "NODES")
        if on_rollback:
            on_rollback(lambda obj=obj, modifier=modifier: obj.modifiers.remove(modifier))
        modifier.node_group = tree
        obj.modifiers.move(obj.modifiers.find(modifier.name), 0)
        for channel in ("show_viewport", "show_render"):
            driver = modifier.driver_add(channel).driver
            armored = driver.variables.new()
            armored.name, armored.type = "armored", "SINGLE_PROP"
            armored.targets[0].id = rig
            armored.targets[0].data_path = '["oxal_humanoid_armor_LEGS"]'
            driver.expression = "armored"
        if key == "baby_zombie_villager":
            _fit_juvenile_robe_follow(obj, rig, on_rollback)


def _place_before(obj, clearance, target, on_rollback=None):
    stack = obj.modifiers
    current = stack.find(clearance.name)
    destination = stack.find(target.name)
    destination -= current < destination
    if destination != current:
        stack.move(current, destination)
        if on_rollback is not None:
            on_rollback(lambda: stack.move(stack.find(clearance.name), current))


def _weight_tree(name, track):
    tree = cast(GeometryNodeTree, bpy.data.node_groups.new(name, "GeometryNodeTree"))
    track(tree)
    interface = cast(Any, tree.interface)
    interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    return tree


def fit(root, rig, objects, track, on_rollback=None):
    from .creature_parts import component_member_key, leg_armor_role
    from .segmented_limbs import SEG_MARK

    tree = None
    for obj in objects:
        slot = obj.get("oxal_humanoid_armor_slot")
        if slot not in _SCALE or obj.type != "MESH":
            continue
        relief = native_relief(obj)
        if relief is None:
            continue
        modifier, socket = relief
        waist = component_member_key(obj) == "盔甲裤子"
        juvenile = str(root.get("blockloom_creature_key", "")).startswith("baby_")
        dimensions = (_relief_axes(obj, sole=slot == "FEET", lock_width=juvenile and not waist)
                      if slot in {"LEGS", "FEET"} else None)
        _restore_relief_output(modifier, track, on_rollback, rectangular=dimensions)
        if obj.get(SEG_MARK):
            side = leg_armor_role(obj) if slot == "LEGS" else None
            if side:
                require_owned(root, (obj.data,))
            bind_segment_relief(obj, track, on_rollback, rig=rig, side=side,
                                creature_key=root.get("blockloom_creature_key"))
        clearance = obj.modifiers.get(CLEARANCE)
        if clearance is None:
            if tree is None:
                tree = _clearance_tree(track)
            group, bias, scale = tree
            move, size = _placement(obj, slot, root.get("blockloom_creature_key"))
            clearance = obj.modifiers.new(CLEARANCE, "NODES")
            if on_rollback is not None:
                on_rollback(lambda obj=obj, mod=clearance: obj.modifiers.remove(mod))
            clearance.node_group = group
            set_input(clearance, bias, move)
            set_input(clearance, scale, size)
        _place_before(obj, clearance, modifier, on_rollback)
        if waist:
            _fit_waist_clearance(obj, rig, clearance, on_rollback)
        if slot in {"LEGS", "FEET"}:
            fit_segment_clearance(root, rig, obj, on_rollback)
        if any(control(slot, field) not in rig for field in ("3d", "thickness")):
            continue
        path = input_path(modifier, socket)
        if obj.animation_data and (curve := obj.animation_data.drivers.find(path)):
            targets = {v.name: (v.targets[0].id, v.targets[0].data_path) for v in curve.driver.variables}
            if curve.driver.expression == "depth if enabled else 0.0" and targets == {
                "depth": (rig, f'["{control(slot, "thickness")}"]'),
                "enabled": (rig, f'["{control(slot, "3d")}"]'),
            }:
                continue
        require_property_edit(obj, path)
        if on_rollback is not None:
            previous = get_input(modifier, socket)
            on_rollback(lambda m=modifier, key=socket, value=previous: set_input(m, key, value))
        driver = obj.driver_add(path).driver
        if on_rollback is not None:
            on_rollback(lambda obj=obj, path=path: obj.driver_remove(path))
        driver.type = "SCRIPTED"
        for name, field in (("enabled", "3d"), ("depth", "thickness")):
            variable = driver.variables.new()
            variable.name, variable.type = name, "SINGLE_PROP"
            variable.targets[0].id = rig
            variable.targets[0].data_path = f'["{control(slot, field)}"]'
        # The same native node also supplies the flat alpha cutout at zero depth.
        driver.expression = "depth if enabled else 0.0"


def repair(root, rig):
    from .asset_geometry import Creation
    from .creature_parts import (
        LEG_ARMOR_MEMBERS,
        _components,
        fit_leg_armor,
        needs_boot_reweight,
        repair_native_boots,
        require_armor_support,
    )
    from .segmented_limbs import (
        apply_creature_style,
        ensure_creature_sockets,
        repair_knee_seams,
        segmented_creature_proxies,
    )

    require_armor_support(root, rig)
    repair_native_boots(bpy.context.scene, root, rig)
    members = tuple(obj for obj in root.all_objects if obj.get("oxal_humanoid_armor_slot") in _SCALE)
    if any(needs_boot_reweight(rig, obj) for obj in members):
        apply_creature_style(bpy.context.scene, root, rig, 2)
    groups = tuple(group for slot, group in _components(root).items() if slot in LEG_ARMOR_MEMBERS)
    require_owned(root, (rig, *members, *groups))
    if segmented_creature_proxies(root):
        ensure_creature_sockets(bpy.context.scene, root, rig)
    with Creation() as transaction, ExitStack() as bindings:
        initialize(rig, transaction.on_rollback)
        ensure_armored_robe(root, rig, root.all_objects, transaction.track, transaction.on_rollback)
        fit(root, rig, members, transaction.track, transaction.on_rollback)
        repair_knee_seams(root, rig, transaction)
        for group in groups:
            fit_leg_armor(rig, group, bindings, transaction.track)
        transaction.commit(root)
        bindings.pop_all()
    rig.update_tag()
