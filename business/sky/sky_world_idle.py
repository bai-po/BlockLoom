"""Skip World shading at zero user intensity without gating on the moving sun."""

from . import sky_contracts as contracts
from . import sky_repair, sky_schema

_STAR = "BlockLoom · 星空亮度分支"
_DIRECTION = "BlockLoom · 原色方向"
_HEIGHT = "BlockLoom · 原色高度"
_FILM = "BlockLoom · 色相强度分支"
_SWITCH = "1.0 if value != 0.0 else 0.0"


def _check(condition):
    if not condition:
        raise ValueError("星空亮度或电影感过渡已自定义，保留原 World")


def _rgb_mix(node):
    _check(node.data_type == "RGBA" and node.blend_type == "MIX"
           and node.clamp_factor and not node.clamp_result)


def _linear_inputs(tree, strength):
    """Verify the zero-strength branch of BOTH passes before bypassing OKLCH."""
    first = contracts._shader_node(tree, "OXAL_OKLCH_OXAL方向·晨昏渐变", "GROUP")
    second = contracts._shader_node(tree, "OXAL_OKLCH_混合 (旧版)", "GROUP")
    group = first.node_tree
    _check(group and group == second.node_tree and not group.animation_data)
    entry = contracts._shader_node(group, "Group Input", "GROUP_INPUT")
    output = contracts._shader_node(group, "Group Output", "GROUP_OUTPUT")
    limit = contracts._shader_node(group, "t_max1", "MATH")
    rgb = contracts._shader_node(group, "Mix.006", "MIX")
    end = contracts._shader_node(group, "Mix.007", "MIX")
    _check(output.is_active_output and limit.operation == "MINIMUM" and limit.use_clamp
           and not limit.inputs[1].is_linked and limit.inputs[1].default_value == 1.0)
    _rgb_mix(rgb)
    _rgb_mix(end)
    link = contracts._shader_link
    link(entry.outputs[0], limit.inputs[0])
    link(limit.outputs[0], rgb.inputs[0])
    link(entry.outputs[1], rgb.inputs[6])
    link(entry.outputs[2], rgb.inputs[7])
    link(entry.outputs[3], end.inputs[0])
    link(rgb.outputs[2], end.inputs[6])
    link(end.outputs[2], output.inputs[0])
    # The original two RGB mixes use the same clamped factors and ramp colors.
    direction = contracts._shader_node(tree, "OXAL方向·最终系数", "MATH").outputs[0]
    height = contracts._shader_node(tree, "OXAL_地平线柔化曲线", "MATH").outputs[0]
    zenith = contracts._shader_node(tree, "颜色渐变", "VALTORGB").outputs[0]
    horizon = contracts._shader_node(tree, "颜色渐变.001", "VALTORGB").outputs[0]
    for node, sources in ((first, (direction, zenith, horizon)), (second, (height, first.outputs[0], zenith))):
        for i, source in enumerate((*sources, strength)):
            _check(node.inputs[i].identifier == entry.outputs[i].identifier)
            link(source, node.inputs[i])
        _check(node.outputs[0].identifier == output.inputs[0].identifier)
    return direction, height, zenith, horizon, second.outputs[0]


def _binding(controller, key):
    return _SWITCH, [("value", controller, sky_schema.param_path(controller, key))]


def _plan(world, controller, *, installed):
    tree = world.node_tree
    light = contracts._shader_node(tree, "OXAL_StarLight", "BACKGROUND")
    stars = contracts._shader_node(tree, "BlockLoom · 星河可见分支", "MIX")
    film = contracts._shader_node(tree, "OXAL_电影感强度", "VALUE")
    halo = contracts._shader_node(tree, "OXAL_大气光晕", "GROUP")
    _check(stars.data_type == "VECTOR" and not light.inputs["Strength"].is_linked)
    direction, height, zenith, horizon, sky = _linear_inputs(tree, film.outputs[0])
    star_dest, film_dest = light.inputs["Color"], halo.inputs[0]
    sources = stars.outputs[1], sky
    paths = {
        light.inputs["Strength"].path_from_id("default_value"): ("visibility*brightness", [
            ("visibility", controller, sky_schema.native_path(controller, "星空当前可见度")),
            ("brightness", controller, sky_schema.param_path(controller, "stars_brightness")),
        ]),
        film.outputs[0].path_from_id("default_value"): ("x", [
            ("x", controller, sky_schema.param_path(controller, "oklch_strength")),
        ]),
    }
    names = (_STAR, _DIRECTION, _HEIGHT, _FILM)
    link = contracts._shader_link
    if installed:
        star, horizontal, vertical, color = (contracts._shader_node(tree, k, "MIX") for k in names)
        _check(star.data_type == "VECTOR" and star.factor_mode == "UNIFORM"
               and not star.inputs[4].is_linked and not any(star.inputs[4].default_value))
        link(sources[0], star.inputs[5])
        link(star.outputs[1], star_dest)
        for node in (horizontal, vertical, color):
            _rgb_mix(node)
        link(direction, horizontal.inputs[0])
        link(zenith, horizontal.inputs[6])
        link(horizon, horizontal.inputs[7])
        link(height, vertical.inputs[0])
        link(horizontal.outputs[2], vertical.inputs[6])
        link(zenith, vertical.inputs[7])
        link(vertical.outputs[2], color.inputs[6])
        link(sky, color.inputs[7])
        link(color.outputs[2], film_dest)
        for node, key in ((star, "stars_brightness"), (color, "oklch_strength")):
            _check(not node.inputs[0].is_linked and node.clamp_factor)
            paths[node.inputs[0].path_from_id("default_value")] = _binding(controller, key)
    else:
        _check(all(name not in tree.nodes for name in names))
        link(sources[0], star_dest)
        link(sky, film_dest)
    reserved = [light.path_from_id(), film.path_from_id(), *(f'nodes["{name}"]' for name in names)]
    contracts._check_world_channels(world, reserved, paths)
    for path, binding in paths.items():
        fc = sky_repair.curve(tree, path)
        _check(fc and not fc.lock and not fc.group and fc.array_index == 0 and contracts._identity_mapping(fc)
               and sky_repair.matches(tree, path, *binding)
               and not any(v.targets[0].use_fallback_value for v in fc.driver.variables))
    return star_dest, film_dest, direction, height, zenith, horizon


def validate(world, controller):
    _plan(world, controller, installed=True)


def install(world, controller, undo):
    """Use only the explicit brightness controls. Nightfall must not recompile the graph."""
    from . import sky

    tree = world.node_tree
    star_dest, film_dest, direction, height, zenith, horizon = _plan(world, controller, installed=False)
    drivers = []

    def mix(name, anchor):
        node = tree.nodes.new("ShaderNodeMix")
        undo.callback(tree.nodes.remove, node)
        node.name = node.label = name
        node.hide = True
        node.data_type = "VECTOR" if name == _STAR else "RGBA"
        node.clamp_factor = True
        node.clamp_result = False
        sky_repair._position_control(tree, node, anchor, fresh=False)
        return node

    def select(name, key, dest, low=None):
        original = dest.links[0].from_socket
        node = mix(name, dest.node)
        a = 4 if low is None else 6
        if low is None:
            node.inputs[a].default_value = (0.0, 0.0, 0.0)
        else:
            tree.links.new(low, node.inputs[a])
        tree.links.new(original, node.inputs[a + 1])
        factor = node.inputs[0]
        factor.default_value = float(controller[sky_schema.param_native(controller, key)] != 0)
        path = factor.path_from_id("default_value")
        undo.callback(tree.driver_remove, path)
        drivers.append(sky._driver(tree, path, *_binding(controller, key)))
        undo.callback(tree.links.new, original, dest)
        tree.links.new(node.outputs[1 if low is None else 2], dest)

    def linear(name, factor, left, right):
        node = mix(name, factor.node)
        tree.links.new(factor, node.inputs[0])
        tree.links.new(left, node.inputs[6])
        tree.links.new(right, node.inputs[7])
        return node.outputs[2]

    select(_STAR, "stars_brightness", star_dest)
    horizontal = linear(_DIRECTION, direction, zenith, horizon)
    vertical = linear(_HEIGHT, height, horizontal, zenith)
    select(_FILM, "oklch_strength", film_dest, vertical)
    validate(world, controller)
    world[sky.WORLD_ZERO] = 1
    undo.callback(world.__delitem__, sky.WORLD_ZERO)
    return drivers
