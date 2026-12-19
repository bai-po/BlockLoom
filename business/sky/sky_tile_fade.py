"""Scale the authored distance fades on an already verified tile material."""

from contextlib import ExitStack
from math import isclose

from .sky_schema import param_native, param_path


def _require(condition, name):
    if not condition:
        raise ValueError(f"云材质的距离渐变已自定义，保留原设置：{name}")


def _output(tree, target):
    outputs = [n for n in tree.nodes if n.type == "OUTPUT_MATERIAL" and n.target == target]
    _require(len(outputs) == 1 and not outputs[0].mute, target)
    return outputs[0]


def _source(node, index, name, kind, output: str | int = 0, *, users: int | None = 1):
    """Verify the live branch and reject extra users of a modified signal."""
    links = node.inputs[index].links
    _require(len(links) == 1 and not links[0].is_muted, node.name)
    link = links[0]
    source = link.from_node
    _require(
        source.name == name and source.type == kind and not source.mute
        and link.from_socket == source.outputs[output]
        and (users is None or len(link.from_socket.links) == users),
        name,
    )
    return source


def _constant(node, index, expected):
    socket = node.inputs[index]
    _require(not socket.is_linked and isclose(socket.default_value, expected, rel_tol=1e-6), node.name)
    return socket


def _check_ramp(node, interpolation, stops):
    ramp = node.color_ramp
    _require(ramp.interpolation == interpolation and len(ramp.elements) == len(stops), node.name)
    for element, (position, grey) in zip(ramp.elements, stops, strict=True):
        _require(
            isclose(element.position, position, abs_tol=1e-6)
            and all(isclose(channel, grey, abs_tol=1e-6) for channel in element.color[:3])
            and element.color[3] == 1.0,
            node.name,
        )


def _original(tree):
    # Follow each renderer's actual output. The old, disconnected View Vector
    # branch must stay untouched. Both live ramps consume a reciprocal depth.
    cycles = _output(tree, "CYCLES")
    eevee = _output(tree, "EEVEE")
    surface = _source(cycles, "Surface", "Mix Shader.002", "MIX_SHADER")
    line = _source(surface, 1, "转接点.009", "REROUTE")
    line = _source(line, 0, "转接点.008", "REROUTE")
    facing = _source(line, 0, "Mix Shader", "MIX_SHADER")
    opacity = _source(facing, 1, "混合着色器", "MIX_SHADER")
    line = _source(opacity, 1, "转接点", "REROUTE")
    line = _source(line, 0, "转接点.005", "REROUTE", users=None)
    _source(line, 0, "透明 BSDF", "BSDF_TRANSPARENT", users=None)
    _source(opacity, 2, "混合着色器.002", "MIX_SHADER", users=None)
    line = _source(opacity, 0, "转接点.004", "REROUTE")
    line = _source(line, 0, "转接点.012", "REROUTE")
    cycles_ramp = _source(line, 0, "颜色渐变", "VALTORGB")

    surface = _source(eevee, "Surface", "Mix Shader.003", "MIX_SHADER")
    _source(surface, 0, "光程.001", "LIGHT_PATH", "Is Camera Ray", users=None)
    mixed = _source(surface, 2, "Mix Shader.001", "MIX_SHADER")
    _source(mixed, 2, "透明 BSDF.001", "BSDF_TRANSPARENT", users=None)
    opacity = _source(mixed, 1, "混合着色器.003", "MIX_SHADER")
    _source(opacity, 1, "透明 BSDF.001", "BSDF_TRANSPARENT", users=None)
    _source(opacity, 2, "混合着色器.005", "MIX_SHADER", users=None)
    eevee_ramp = _source(opacity, 0, "颜色渐变.001", "VALTORGB")

    # The black ramp stop is the full disappearance depth. Move the numerator,
    # preserving each renderer's original interpolation, brightness and falloff.
    black = 0.3890906274318695
    bindings = []
    protected = []
    for ramp, end, math_name, camera in (
        (cycles_ramp, 0.96, "Math.005", "Camera Data.002"),
        (eevee_ramp, 1.0, "Math.006", "Camera Data.003"),
    ):
        _check_ramp(ramp, "LINEAR", ((black, 0.0), (end, 0.8142249584)))
        ratio = _source(ramp, 0, math_name, "MATH")
        _require(ratio.operation == "DIVIDE", math_name)
        _source(ratio, 1, camera, "CAMERA", "View Z Depth", users=None)
        numerator = _constant(ratio, 0, 261.199951171875)
        bindings.append((numerator, ramp.color_ramp.elements[0].position))
        protected.extend((ramp, ratio))

    # EEVEE also mixes in transparency using radial distance. Scale its
    # denominator by the same factor, keeping the two curves in phase.
    product = _source(mixed, 0, "Math.002", "MATH")
    _require(product.operation == "MULTIPLY", product.name)
    weight = _source(product, 0, "ColorRamp.001", "VALTORGB")
    _check_ramp(weight, "EASE", ((0.0, 1.0), (0.978181839, 0.0)))
    radial = _source(product, 1, "Math.003", "MATH", users=2)
    _require(radial.operation == "DIVIDE", radial.name)
    _source(radial, 0, "Camera Data.001", "CAMERA", "View Distance", users=None)
    _source(weight, 0, radial.name, "MATH", users=2)
    divisor = _constant(radial, 1, 1038.4000244140625)
    depth_socket, stop = bindings[1]
    old_depth = depth_socket.default_value / stop
    bindings.append((divisor, divisor.default_value / old_depth))
    protected.extend((product, weight, radial))
    return bindings, protected


def _soft(tree):
    out = _output(tree, "ALL")
    normal = tree.nodes.get("Shadow_Pass") is not None
    if normal:
        shadow = _source(out, "Surface", "Shadow_Pass", "MIX_SHADER")
        _source(shadow, 0, "Light_Path", "LIGHT_PATH", "Is Shadow Ray", users=None)
        mixed = _source(shadow, 1, "Cloud_AlphaMix", "MIX_SHADER")
    else:
        mixed = _source(out, "Surface", "Cloud_AlphaMix", "MIX_SHADER")
    _source(mixed, 1, "Cloud_Trans", "BSDF_TRANSPARENT", users=None)
    _source(mixed, 2, "Cloud_Plus_Lift" if normal else "Cloud_Plus_Mie", "ADD_SHADER", users=None)
    alpha = _source(mixed, 0, "Alpha_Final", "MATH")
    _require(alpha.operation == "MULTIPLY", alpha.name)
    near = _source(alpha, 0, "Near_FadeIn", "MAP_RANGE")
    far = _source(alpha, 1, "Far_FadeOut", "MAP_RANGE")
    for node in (near, far):
        _require(
            node.data_type == "FLOAT" and node.interpolation_type == "SMOOTHSTEP" and node.clamp,
            node.name,
        )
        _source(node, "Value", "Cam_Dist", "CAMERA", "View Z Depth", users=None)
    # Preserve the separate fly-through fade, scattering and shadow path.
    start = _constant(far, "From Min", 160.0)
    end = _constant(far, "From Max", 920.0 if normal else 960.0)
    _constant(far, "To Min", 0.80 if normal else 0.84)
    _constant(far, "To Max", 0.0)
    return [(start, start.default_value / end.default_value), (end, 1.0)], [alpha, far]


def _restore(tree, path, socket, value):
    if tree.animation_data and tree.animation_data.drivers.find(path) is not None:
        tree.driver_remove(path)
    socket.default_value = value


def _clear_if_empty(tree):
    data = tree.animation_data
    if data and not (data.action or data.nla_tracks or data.drivers):
        tree.animation_data_clear()


def apply(material, controller, key: str, stack: ExitStack) -> None:
    """Install only native scalar drivers. The caller owns identity and commit."""
    from . import sky, sky_repair

    tree = material.node_tree
    if tree is None or material.library or material.override_library:
        raise ValueError(f"云材质只读或缺少节点树：{material.name}")
    if key == "original_fade_distance":
        bindings, protected = _original(tree)
    elif key == "soft_fade_distance":
        bindings, protected = _soft(tree)
    else:
        raise ValueError(f"未知的云渐变距离参数：{key}")
    _require(param_native(controller, key) in controller, key)
    prefixes = tuple(node.path_from_id() + "." for node in protected)
    sky_repair._no_animation(tree, set(), prefixes=prefixes)
    if tree.animation_data:
        for curve in tree.animation_data.drivers:
            _require(not curve.data_path.startswith(prefixes), curve.data_path)
    else:
        stack.callback(_clear_if_empty, tree)

    variables = [("distance", controller, param_path(controller, key))]
    for socket, factor in bindings:
        path = socket.path_from_id("default_value")
        value = socket.default_value
        stack.callback(_restore, tree, path, socket, value)
        expression = f"distance*{factor!r} if distance>0 else {value!r}"
        sky._driver(tree, path, expression, variables)
