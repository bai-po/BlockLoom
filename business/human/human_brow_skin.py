"""Use the native lid and static-background skin samples in Workbench Texture."""

import bpy

from .human_brow_skin_cut import split_lid_seam

_MODIFIER = "眉后皮肤 · 视口 UV"
_SEAM_VERSION = "bp_lid_uv_exact_seam"


def refresh(transaction, head):
    modifier = head.modifiers.get(_MODIFIER)
    if not modifier or modifier.type != "NODES" or modifier.node_group is None:
        raise ValueError("缺少原有的眉后皮肤 UV 修改器：" + head.name)
    old = modifier.node_group
    if old.get(_SEAM_VERSION):
        return
    if transaction.owner is not None:
        from ...util.ownership import require_owned
        require_owned(transaction.owner, (head, old))
    active_uv = head.data.uv_layers.active.name
    stores = [n for n in old.nodes if n.type == "STORE_NAMED_ATTRIBUTE"
              and n.inputs["Name"].default_value == active_uv and n.domain == "CORNER"]
    if len(stores) != 1 or not stores[0].inputs["Geometry"].is_linked:
        raise ValueError("眉后皮肤 UV 已自定义，无法定位原有采样：" + head.name)
    source = stores[0].inputs["Geometry"].links[0].from_node
    if source.type != "GROUP_INPUT":
        raise ValueError("眉后皮肤 UV 几何输入已自定义：" + head.name)
    tree = transaction.track(old.copy())
    sampling_input = tree.nodes[stores[0].name].inputs["Geometry"]
    geometry = sampling_input.links[0].from_socket
    tree.links.new(split_lid_seam(tree, geometry, active_uv), sampling_input)
    tree[_SEAM_VERSION] = 1
    transaction.on_rollback(lambda: setattr(modifier, "node_group", old))
    modifier.node_group = tree


def install(transaction, head):
    # Material Preview already samples these calibrated 64/128 lid and skin
    # coordinates. Workbench only reads the evaluated mesh's active UV map.
    tree = transaction.track(bpy.data.node_groups.new("白珀 · 眉后皮肤 UV", "GeometryNodeTree"))
    for direction in ("INPUT", "OUTPUT"):
        tree.interface.new_socket(name="几何", in_out=direction, socket_type="NodeSocketGeometry")
    nodes, link = tree.nodes, tree.links.new

    def attr(name, kind):
        node = nodes.new("GeometryNodeInputNamedAttribute")
        node.data_type = kind
        node.inputs["Name"].default_value = name
        return node.outputs["Attribute"]

    def value(operation, a, b):
        node = nodes.new("ShaderNodeMath")
        node.operation = operation
        link(a, node.inputs[0])
        if isinstance(b, (float, int)):
            node.inputs[1].default_value = b
        else:
            link(b, node.inputs[1])
        return node.outputs[0]

    def components(vector):
        node = nodes.new("ShaderNodeSeparateXYZ")
        link(vector, node.inputs[0])
        return node.outputs

    def choose(test, otherwise, matched):
        node = nodes.new("GeometryNodeSwitch")
        node.input_type = "VECTOR"
        link(test, node.inputs["Switch"])
        link(otherwise, node.inputs["False"])
        link(matched, node.inputs["True"])
        return node.outputs[0]

    active_uv = head.data.uv_layers.active.name
    upper = attr("Human247_LidCover_Upper", "FLOAT")
    static = attr("Human247_StaticBrow_Region", "FLOAT")
    variant = attr("V3_HeadVariant", "INT")
    selection = value("MULTIPLY", value("MAXIMUM", upper, static), value("LESS_THAN", variant, 7))

    limits = components(attr("Human247_LidCover_Limits", "FLOAT_VECTOR"))
    bounds = components(attr("Human247_LidCover_Bounds", "FLOAT_VECTOR"))
    y = attr("Human247_LidCover_PositionY", "FLOAT")
    remap = nodes.new("ShaderNodeMapRange")
    for field, pin in ((y, "Value"), (bounds[0], "From Min"), (bounds[1], "From Max"),
                       (limits[0], "To Min"), (limits[1], "To Max")):
        link(field, remap.inputs[pin])
    uv = attr(active_uv, "FLOAT_VECTOR")
    forehead = nodes.new("ShaderNodeCombineXYZ")
    link(components(uv)[0], forehead.inputs[0])
    # At a diagonal boundary a forehead quad can extend a fraction of a
    # texel into the original painted brow. Stay inside the next skin row.
    brow_row = value("MULTIPLY", limits[0], 64)
    floor = nodes.new("ShaderNodeMath")
    floor.operation = "FLOOR"
    link(brow_row, floor.inputs[0])
    first_skin = value("DIVIDE", value("ADD", floor.outputs[0], 1.03125), 64)
    link(value("MAXIMUM", remap.outputs[0], first_skin), forehead.inputs[1])
    upper_uv = choose(value("GREATER_THAN", limits[0], 0), uv, forehead.outputs[0])

    # Choose a UV island per polygon. Interpolating between the forehead
    # and cheek islands at a boundary would paint through the brow row again.
    below = nodes.new("GeometryNodeFieldOnDomain")
    below.domain, below.data_type = "FACE", "BOOLEAN"
    link(value("LESS_THAN", y, attr("Human247_LidCover_BrowTopY", "FLOAT")), below.inputs["Value"])
    upper_uv = choose(below.outputs["Value"], upper_uv, attr("Human247_LidCover_CurrentUV", "FLOAT_VECTOR"))
    background = choose(static, upper_uv, attr("Human247_StaticBrow_CurrentUV", "FLOAT_VECTOR"))
    store = nodes.new("GeometryNodeStoreNamedAttribute")
    store.domain, store.data_type = "CORNER", "FLOAT2"
    store.inputs["Name"].default_value = active_uv
    link(selection, store.inputs["Selection"])
    link(background, store.inputs["Value"])
    source = nodes.new("NodeGroupInput").outputs[0]
    link(split_lid_seam(tree, source, active_uv), store.inputs["Geometry"])
    link(store.outputs[0], nodes.new("NodeGroupOutput").inputs[0])
    tree[_SEAM_VERSION] = 1

    modifier = head.modifiers.new(_MODIFIER, "NODES")
    transaction.on_rollback(lambda: head.modifiers.remove(modifier))
    modifier.node_group = tree
    armature = next(m for m in head.modifiers if m.type == "ARMATURE")
    head.modifiers.move(len(head.modifiers) - 1, head.modifiers.find(armature.name) + 1)
