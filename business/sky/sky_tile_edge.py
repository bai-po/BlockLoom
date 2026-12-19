"""Keep a positive distance fade inside the continuous part of a tiled cloud."""

from contextlib import ExitStack

from .sky_schema import param_native, param_path
from .sky_tile_fade import _clear_if_empty, _require, _source

_PREFIX = "OXAL Tile Edge "


def _targets(tree, key):
    """The distance pass already validated both complete surface branches."""
    from . import sky_repair

    if key == "original_fade_distance":
        routes = (
            ("混合着色器", "转接点.004", "REROUTE"),
            ("混合着色器.003", "颜色渐变.001", "VALTORGB"),
        )
    elif key == "soft_fade_distance":
        routes = (("Cloud_AlphaMix", "Alpha_Final", "MATH"),)
    else:
        raise ValueError(f"未知的瓦片云淡出参数：{key}")
    pairs = []
    prefixes = [f'nodes["{_PREFIX}']
    for name, source, kind in routes:
        node = tree.nodes.get(name)
        _require(node and node.type == "MIX_SHADER" and not node.mute, name)
        upstream = _source(node, 0, source, kind)
        prefixes.append(node.path_from_id() + ".")
        pairs.append((upstream.outputs[0], node.inputs[0]))
    _require(not any(n.name.startswith(_PREFIX) for n in tree.nodes), _PREFIX)
    sky_repair._no_animation(tree, set(), prefixes=tuple(prefixes))
    if tree.animation_data:
        for curve in tree.animation_data.drivers:
            _require(not curve.data_path.startswith(tuple(prefixes)), curve.data_path)
    return pairs


def _build(tree, controller, key, stack):
    from . import sky

    x = min(node.location.x for node in tree.nodes)
    y = min(node.location.y for node in tree.nodes) - 450

    def add(kind, label, col, row):
        node = tree.nodes.new("ShaderNode" + kind)
        stack.callback(tree.nodes.remove, node)
        node.name = node.label = _PREFIX + label
        node.location = x + col * 210, y - row * 330
        node.select = False
        return node

    def drive(socket, expression, variable, parameter, index=None):
        path = socket.path_from_id("default_value")
        stack.callback(tree.driver_remove, path, -1 if index is None else index)
        sky._driver(tree, path, expression, [(variable, controller, param_path(controller, parameter))], index)

    link = tree.links.new

    def math(op, label, col, row, *inputs):
        node = add("Math", label, col, row)
        node.operation = op
        for value, socket in zip(inputs, node.inputs, strict=False):
            if isinstance(value, float):
                socket.default_value = value
            else:
                link(value, socket)
        return node

    # The two template origins are (-56.6, 0, height + 106) and
    # (100, 0, height + 300). Project world XY onto the relay axis. Never
    # drive the material from a moving tile, the clock or the relay phase.
    info = add("ObjectInfo", "Origin", 0, 0)
    origin = add("SeparateXYZ", "Layer", 1, 0)
    link(info.outputs["Location"], origin.inputs[0])
    high = math("GREATER_THAN", "Upper", 2, 0, origin.outputs["Z"])
    drive(high.inputs[1], "h+203", "h", "cloud_height")
    shift = math("MULTIPLY_ADD", "Origin X", 3, 0, high.outputs[0])
    drive(shift.inputs[1], "-156.6*cos(a*pi/180)", "a", "cloud_rotation")
    drive(shift.inputs[2], "56.6*cos(a*pi/180)", "a", "cloud_rotation")
    world = add("NewGeometry", "Position", 2, 1)
    dot = add("VectorMath", "Axis", 3, 1)
    dot.operation = "DOT_PRODUCT"
    link(world.outputs["Position"], dot.inputs[0])
    drive(dot.inputs[1], "cos(a*pi/180)", "a", "cloud_rotation", 0)
    drive(dot.inputs[1], "sin(a*pi/180)", "a", "cloud_rotation", 1)
    along = math("ADD", "Along", 4, 0, dot.outputs["Value"], shift.outputs[0])
    absolute = math("ABSOLUTE", "Absolute X", 5, 0, along.outputs[0])
    # Tile centres wrap in [-400*N, 400*N). The guaranteed overlap of all
    # positions is 400 m narrower on each side. A moving crop would pulse.
    relay = math("ADD", "Relay margin", 6, 0, absolute.outputs[0], 400.0)

    # The original mesh coordinates retain the grid Y, including rotation
    # and manual translation. Odd N starts one half-tile below the origin.
    tex = add("TexCoord", "Grid", 0, 2)
    grid = add("SeparateXYZ", "Grid XY", 1, 2)
    link(tex.outputs["Object"], grid.inputs[0])
    across = math("MULTIPLY_ADD", "Across", 4, 1, grid.outputs["Y"], 3200.0)
    drive(across.inputs[2], "400*(n%2)", "n", "cloud_distance")
    side = math("ABSOLUTE", "Absolute Y", 5, 1, across.outputs[0])
    extent = math("MAXIMUM", "Square", 7, 0, relay.outputs[0], side.outputs[0])

    # The standalone source also has an outer, fixed 4x4 mesh boundary.
    # Its original tiles have a positive base height. Generated N*N tiles
    # lack this attribute, so their internal seams never use the local X.
    marker = add("Attribute", "Source tile", 4, 3)
    marker.attribute_type = "OBJECT"
    marker.attribute_name = "云基础高度"
    gx = math("ABSOLUTE", "Source X", 2, 2, grid.outputs["X"])
    gy = math("ABSOLUTE", "Source Y", 2, 3, grid.outputs["Y"])
    local = math("MAXIMUM", "Source square", 3, 2, gx.outputs[0], gy.outputs[0])
    bound = math("MULTIPLY_ADD", "Source limit", 4, 2, local.outputs[0], 3200.0)
    drive(bound.inputs[2], "400*n-1600", "n", "cloud_distance")
    source = add("Mix", "Source margin", 5, 2)
    source.data_type = "FLOAT"
    source.clamp_factor = True
    link(marker.outputs["Fac"], source.inputs[0])
    source.inputs[2].default_value = 0.0
    link(bound.outputs[0], source.inputs[3])
    edge = math("MAXIMUM", "Window", 8, 0, extent.outputs[0], source.outputs[0])
    fade = add("MapRange", "Falloff", 9, 0)
    fade.data_type = "FLOAT"
    fade.interpolation_type = "SMOOTHSTEP"
    fade.clamp = True
    link(edge.outputs[0], fade.inputs["Value"])
    drive(fade.inputs["From Min"], "400*n-2-min(200,100*(n-1))", "n", "cloud_distance")
    drive(fade.inputs["From Max"], "400*n-2", "n", "cloud_distance")
    fade.inputs["To Min"].default_value = 1.0
    drive(fade.inputs["To Max"], "0 if d>0 else 1", "d", key)
    return fade.outputs["Result"]


def apply(material, controller, key: str, stack: ExitStack) -> None:
    """Multiply the validated opacity branches, leaving shadow and near fades intact."""
    tree = material.node_tree
    _require(tree and not material.library and not material.override_library, material.name)
    for name in (key, "cloud_height", "cloud_distance", "cloud_rotation", "cloud_offset_y"):
        _require(param_native(controller, name) in controller, name)
    pairs = _targets(tree, key)
    with ExitStack() as undo:
        if tree.animation_data is None:
            undo.callback(_clear_if_empty, tree)
        undo.callback(setattr, tree.nodes, "active", tree.nodes.active)
        factor = _build(tree, controller, key, undo)
        for i, (source, socket) in enumerate(pairs):
            mask = tree.nodes.new("ShaderNodeMath")
            undo.callback(tree.nodes.remove, mask)
            mask.name = mask.label = _PREFIX + socket.node.name
            mask.select = False
            mask.location = factor.node.location.x + 220, factor.node.location.y - 300 * i
            mask.operation = "MULTIPLY"
            tree.links.new(source, mask.inputs[0])
            tree.links.new(factor, mask.inputs[1])
            undo.callback(tree.links.new, source, socket)
            tree.links.new(mask.outputs[0], socket)
        stack.callback(undo.pop_all().close)
