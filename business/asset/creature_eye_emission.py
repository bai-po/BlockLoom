"""Per-instance shader controls for the authored creature eye surfaces."""

from typing import Any

import bpy

from ...util.animation_edit import require_property_edit
from ...util.ownership import require_no_external_users, require_owned
from ..human.human_state import EYE_EMISSION_CHANNELS
from .asset_geometry import Creation
from .creature_eye_regions import MASK, eye_regions

NODE = "眼睛自发光"
_GRAPH = "blockloom_creature_eye_emission"
_RADIANCE = "自发光"


def controls(root: Any) -> Any:
    graph = root.get(_GRAPH)
    return graph.nodes.get(NODE) if isinstance(graph, bpy.types.ShaderNodeTree) else None


def _scalar(tree, operation, first, second, *, label=""):
    node = tree.nodes.new("ShaderNodeMath")
    node.operation, node.label = operation, label
    for port, value in zip(node.inputs, (first, second), strict=False):
        if isinstance(value, (int, float)):
            port.default_value = value
        else:
            tree.links.new(value, port)
    return node


def _vector(tree, operation, first, second, *, label):
    node = tree.nodes.new("ShaderNodeVectorMath")
    node.operation, node.label = operation, label
    for port, value in ((node.inputs[0], first), (node.inputs["Scale" if operation == "SCALE" else 1], second)):
        if isinstance(value, (int, float, tuple)):
            port.default_value = value
        else:
            tree.links.new(value, port)
    return node.outputs["Vector"]


def _shader(tx, name):
    return tx.track(bpy.data.node_groups.new(name, "ShaderNodeTree"))


def _add_driver(port, key):
    driver = port.driver_add("default_value").driver
    driver.type = "AVERAGE"
    var = driver.variables.new()
    var.type = "SINGLE_PROP"
    target = var.targets[0]
    target.id_type, target.id = "KEY", key.id_data
    target.data_path = key.path_from_id("value")


def _graph(tx, roles):
    """Share one editable node across every eye material of this instance."""
    shared = _shader(tx, "生物 · " + NODE)
    kernel = _shader(tx, "生物 · 眼球与眼白遮罩")
    socket = kernel.interface.new_socket
    channels = {role.channel for role in roles}
    for index in sorted(channels):
        color, strength, default = EYE_EMISSION_CHANNELS[index]
        socket(name=color, in_out="INPUT", socket_type="NodeSocketColor").default_value = default
        amount = socket(name=strength, in_out="INPUT", socket_type="NodeSocketFloat")
        amount.default_value, amount.min_value = 0.0, 0.0
        amount.description = "亮度为 0 时关闭此区域的自发光"
    blink_ports = {}
    for index, role in enumerate(roles):
        blink = role.blink
        if blink and blink not in blink_ports:
            name = f"闭眼遮罩 {index + 1}"
            socket(name=name, in_out="INPUT", socket_type="NodeSocketFloat").hide_value = True
            blink_ports[blink] = name
    socket(name=_RADIANCE, in_out="OUTPUT", socket_type="NodeSocketVector")
    source, output = kernel.nodes.new("NodeGroupInput"), kernel.nodes.new("NodeGroupOutput")
    mask = kernel.nodes.new("ShaderNodeAttribute")
    mask.label, mask.attribute_name = "原生眼区", MASK
    separate = kernel.nodes.new("ShaderNodeSeparateXYZ")
    kernel.links.new(mask.outputs["Vector"], separate.inputs[0])
    u, v, code = separate.outputs
    totals = {}
    for role in roles:
        match = _scalar(kernel, "COMPARE", code, role.face_code, label="眼部面")
        match.inputs[2].default_value = 0.1
        factor = match.outputs[0]
        if role.window:
            left, top, right, bottom = role.window
            bounds = []
            for axis, start, end in ((u, left, right), (v, top, bottom)):
                minimum = _scalar(kernel, "GREATER_THAN", axis, start).outputs[0]
                maximum = _scalar(kernel, "LESS_THAN", axis, end).outputs[0]
                bounds.append(_scalar(kernel, "MULTIPLY", minimum, maximum, label="眼孔范围").outputs[0])
            inside = _scalar(kernel, "MULTIPLY", *bounds).outputs[0]
            if role.invert_window:
                inside = _scalar(kernel, "SUBTRACT", 1, inside).outputs[0]
            factor = _scalar(kernel, "MULTIPLY", factor, inside).outputs[0]
        if role.blink:
            opened = _scalar(kernel, "LESS_THAN", source.outputs[blink_ports[role.blink]], 0.999).outputs[0]
            factor = _scalar(kernel, "MULTIPLY", factor, opened, label="闭眼时熄灭").outputs[0]
        if role.channel in totals:
            factor = _scalar(kernel, "MAXIMUM", factor, totals[role.channel]).outputs[0]
        totals[role.channel] = factor
    contributions = []
    for index, mask_output in totals.items():
        color, strength, _ = EYE_EMISSION_CHANNELS[index]
        amount = _scalar(kernel, "MULTIPLY", source.outputs[strength], mask_output, label=strength).outputs[0]
        contributions.append(_vector(kernel, "SCALE", source.outputs[color], amount, label=color))
    radiance = contributions[0]
    if len(contributions) == 2:
        radiance = _vector(kernel, "ADD", *contributions, label="眼球与眼白")
    kernel.links.new(radiance, output.inputs[_RADIANCE])

    shared.interface.new_socket(name=_RADIANCE, in_out="OUTPUT", socket_type="NodeSocketVector")
    output = shared.nodes.new("NodeGroupOutput")
    node = shared.nodes.new("ShaderNodeGroup")
    node.name = node.label = NODE
    node.node_tree, node.width = kernel, 245
    for key, name in blink_ports.items():
        node.inputs[name].hide = True
        _add_driver(node.inputs[name], key)
    shared.links.new(node.outputs[_RADIANCE], output.inputs[_RADIANCE])
    return shared


def _emission_inputs(material):
    """Follow the original surface branches so their alpha and switches still apply."""
    tree = material.node_tree
    if not tree:
        raise ValueError("眼部材质缺少原生着色器：" + material.name)
    visited, ports = set(), []

    def visit(node):
        if node in visited:
            return
        visited.add(node)
        if node.type in {"BSDF_PRINCIPLED", "EMISSION"}:
            names = ("Emission Color", "Emission Strength") if node.type == "BSDF_PRINCIPLED" else ("Color", "Strength")
            ports.append(tuple(node.inputs[name] for name in names))
        elif node.type in {"ADD_SHADER", "MIX_SHADER", "REROUTE"}:
            for port in node.inputs:
                if port.type == "SHADER" or node.type == "REROUTE":
                    for edge in port.links:
                        visit(edge.from_node)
        elif node.type != "BSDF_TRANSPARENT":
            raise ValueError("眼部材质表面已自定义：" + material.name)

    for node in tree.nodes:
        if node.type == "OUTPUT_MATERIAL" and node.is_active_output:
            for edge in node.inputs["Surface"].links:
                visit(edge.from_node)
    for color, strength in ports:
        for port in (color, strength):
            require_property_edit(tree, port.path_from_id("default_value"))
    return ports


def _bind_material(tx, material, graph, ports):
    if not ports:
        return
    tree = material.node_tree

    def add_node(kind):
        node = tree.nodes.new(kind)
        tx.on_rollback(lambda: tree.nodes.remove(node))
        return node

    control = add_node("ShaderNodeGroup")
    control.name = control.label = NODE
    control.node_tree, control.width = graph, 245
    anchor = ports[0][0].node.location_absolute
    x, y = anchor.x - 280, anchor.y - 340
    control.location = x, y
    glow = control.outputs[_RADIANCE]
    for color, strength in ports:
        original_color, original_strength = tuple(color.default_value), strength.default_value
        color_wire = color.links[0].from_socket if color.is_linked else None
        strength_wire = strength.links[0].from_socket if strength.is_linked else None

        def restore(c=color, s=strength, c_wire=color_wire, s_wire=strength_wire, amount=original_strength):
            for port, wire in ((c, c_wire), (s, s_wire)):
                for edge in tuple(port.links):
                    tree.links.remove(edge)
                if wire is not None:
                    tree.links.new(wire, port)
            s.default_value = amount

        tx.on_rollback(restore)
        result = glow
        if strength_wire is not None or original_strength:
            native = add_node("ShaderNodeVectorMath")
            native.operation, native.label = "SCALE", "原生自发光"
            native.location = x, y - 190
            if color_wire is None:
                native.inputs[0].default_value = original_color[:3]
            else:
                tree.links.new(color_wire, native.inputs[0])
            if strength_wire is None:
                native.inputs["Scale"].default_value = original_strength
            else:
                tree.links.new(strength_wire, native.inputs["Scale"])
            combined = add_node("ShaderNodeVectorMath")
            combined.operation, combined.label = "ADD", "叠加自发光"
            combined.location = x + 220, y
            tree.links.new(native.outputs["Vector"], combined.inputs[0])
            tree.links.new(glow, combined.inputs[1])
            result = combined.outputs["Vector"]
        tree.links.new(result, color)
        for edge in tuple(strength.links):
            tree.links.remove(edge)
        strength.default_value = 1.0


def install(tx, root, *, existing_scene=None, proven=None):
    """Add static face masks, preserving the native shader and deformation paths."""
    if controls(root):
        return True
    masks, roles, materials = eye_regions(root)
    if not roles:
        return False
    writable = {*(obj.data for obj in masks), *materials}
    if existing_scene is not None:
        require_owned(root, (*masks, *writable))
        require_no_external_users(existing_scene, root, writable)
    elif proven is not None and not writable.issubset(proven):
        raise ValueError("生物眼部数据不属于本次导入")
    surfaces = {material: _emission_inputs(material) for material in materials}
    if any(MASK in obj.data.attributes for obj in masks):
        raise ValueError("眼部网格已有同名遮罩，请检查原网格")
    graph = _graph(tx, roles)
    for obj, values in masks.items():
        mesh = obj.data
        attribute = mesh.attributes.new(MASK, "FLOAT_VECTOR", "CORNER")
        tx.on_rollback(lambda m=mesh, a=attribute: m.attributes.remove(a))
        attribute.data.foreach_set("vector", values)
    for material, ports in surfaces.items():
        _bind_material(tx, material, graph, ports)
    root[_GRAPH] = graph
    tx.on_rollback(lambda: root.__delitem__(_GRAPH))
    return True


def prepare(scene, root):
    if controls(root):
        return "已具备眼睛自发光控件"
    with Creation() as tx:
        if not install(tx, root, existing_scene=scene):
            raise ValueError("此生物没有可识别的原生眼睛")
        tx.commit(root)
    return "已添加眼睛自发光控件，亮度 0 时关闭"
