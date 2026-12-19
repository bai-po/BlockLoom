"""Native view-distance controls on the four verified v7 sky carriers."""

from contextlib import ExitStack
from math import isclose

from .sky_schema import param_native, param_path

_MATCH = "OXAL Camera Match"
_BLOCK = "blocky_fade_distance"
_ANIME = "anime_fade_distance"
_AURORA = "aurora_fade_distance"


def _require(ok, name):
    if not ok:
        raise ValueError(f"天空渐变距离的节点或绑定已自定义，保留原设置：{name}")


def _node(tree, name, kind, operation=None):
    node = tree.nodes.get(name)
    _require(node and node.type == kind and not node.mute, name)
    if operation:
        _require(node.operation == operation and not node.use_clamp, name)
    return node


def _unanimated(node):
    """Also reject dormant keys or drivers on currently linked sockets."""
    from . import sky_repair

    tree = node.id_data
    prefix = node.path_from_id() + "."
    sky_repair._no_animation(tree, set(), prefixes=(prefix,))
    if tree.animation_data:
        _require(not any(c.data_path.startswith(prefix) for c in tree.animation_data.drivers), node.name)


def _source(socket, name, output: int | str = 0):
    links = socket.links
    _require(len(links) == 1 and not links[0].is_muted, socket.node.name)
    node = links[0].from_node
    _require(node.name == name and not node.mute and links[0].from_socket == node.outputs[output], name)
    return links[0].from_socket


def _constant(socket, expected):
    _require(not socket.is_linked and isclose(socket.default_value, expected, rel_tol=1e-6), socket.node.name)
    return socket


def _range(tree, name, source, *, ascending=False, smoother=False):
    node = _node(tree, name, "MAP_RANGE")
    _unanimated(node)
    interpolation = "SMOOTHERSTEP" if smoother else "SMOOTHSTEP"
    _require(node.data_type == "FLOAT" and node.interpolation_type == interpolation and node.clamp, name)
    _require(len(node.outputs[0].links) == 1, name)
    if source:
        _source(node.inputs["Value"], source, "Value")
    _constant(node.inputs["To Min"], 0.0 if ascending else 1.0)
    _constant(node.inputs["To Max"], 1.0 if ascending else 0.0)
    return node


def ensure_clip_output(group, stack: ExitStack) -> None:
    # Expose the group's existing position/axis test once. A free view cannot
    # be distinguished by Clip End alone: a real camera can also end at 1000.
    _require(group and not group.library and not group.override_library, "天空裁剪组")
    out = _node(group, "View-appropriate clip distances", "GROUP_OUTPUT")
    match = _node(group, "Camera framing match", "MATH", "MULTIPLY")
    blend = _node(group, "Blend Clip End", "MATH", "MULTIPLY_ADD")
    _require(out.is_active_output, out.name)
    _source(match.inputs[0], "Camera origin within four millimeters")
    _source(match.inputs[1], "Camera optical axis agreement")
    _unanimated(match)
    _unanimated(blend)
    _source(blend.inputs[0], match.name)
    _source(blend.inputs[1], "Relative to free view Clip End")
    _constant(blend.inputs[2], 1000.0)
    _source(out.inputs["Clip End"], blend.name)
    if _MATCH not in out.inputs:
        _require(_MATCH not in group.interface.items_tree, _MATCH)
        socket = group.interface.new_socket(name=_MATCH, in_out="OUTPUT", socket_type="NodeSocketFloat")
        stack.callback(group.interface.remove, socket)
        group.links.new(match.outputs[0], out.inputs[_MATCH])
    _source(out.inputs[_MATCH], match.name)


def _restore_socket(socket, value):
    socket.driver_remove("default_value")
    socket.default_value = value


def _restore_scale(obj, axis):
    obj.driver_remove("delta_scale", axis)
    obj.delta_scale[axis] = 1.0


class _Fade:
    def __init__(self, tree, controller, key, stack):
        self.tree = tree
        self.stack = stack
        self.variables = [("distance", controller, param_path(controller, key))]
        self.x = min(n.location.x for n in tree.nodes)
        self.y = min(n.location.y for n in tree.nodes) - 550

    def drive(self, socket, expression):
        from . import sky, sky_repair

        path = socket.path_from_id("default_value")
        sky_repair._no_animation(self.tree, {path})
        _require(sky_repair.curve(self.tree, path) is None, path)
        self.stack.callback(_restore_socket, socket, socket.default_value)
        sky._driver(self.tree, path, expression, self.variables)

    def add(self, kind, label, column, row=0):
        name = "OXAL Fade " + label
        _require(name not in self.tree.nodes, name)
        node = self.tree.nodes.new("ShaderNode" + kind)
        self.stack.callback(self.tree.nodes.remove, node)
        node.name = node.label = name
        node.location = (self.x + 220 * column, self.y - 340 * row)
        node.select = False
        return node

    def connect(self, source, socket):
        if socket.is_linked:
            _unanimated(socket.node)
            self.stack.callback(self.tree.links.new, socket.links[0].from_socket, socket)
        self.tree.links.new(source, socket)

    def math(self, op, a, b, name, column, row=0):
        node = self.add("Math", name, column, row)
        node.operation = op
        self.connect(a, node.inputs[0])
        if isinstance(b, float):
            node.inputs[1].default_value = b
        else:
            self.connect(b, node.inputs[1])
        return node.outputs[0]

    def mix(self, factor, a, b, name, column, row=0):
        node = self.add("Mix", name, column, row)
        node.data_type = "FLOAT"
        for index, source in ((0, factor), (2, a), (3, b)):
            self.connect(source, node.inputs[index])
        return node.outputs[0]

    def view(self, key):
        tree = self.tree
        aurora = key == _AURORA
        clip = _node(tree, "Aurora View Clipping" if aurora else "OXAL Cloud View Clipping", "GROUP")
        camera = _node(tree, "Aurora View Depth" if aurora else "Camera Data", "CAMERA")
        ensure_clip_output(clip.node_tree, self.stack)
        match = clip.outputs[_MATCH]
        far = clip.outputs["Clip End"]
        if aurora:
            ratio = _node(tree, "Aurora Relative View Depth", "MATH", "DIVIDE")
            fade = _range(tree, "Aurora Far Clip Fade", ratio.name, smoother=True)
            _constant(fade.inputs["From Min"], 0.72)
            _constant(fade.inputs["From Max"], 0.98)
            _source(_node(tree, "Emission", "EMISSION").inputs["Strength"], "Aurora Faded Emission")
            emission = _node(tree, "Aurora Faded Emission", "MATH", "MULTIPLY")
            _source(emission.inputs[1], fade.name)
            depth, targets = ratio.inputs[0], [ratio.inputs[1]]
        else:
            names = ("Map Range.009", "Math.073", "Math.074") if key == _BLOCK else (
                "Map Range.004", "Math.068", "Math.069")
            fade = _range(tree, names[0], None)
            mask = _node(tree, "Math.076" if key == _BLOCK else "Math.071", "MATH", "MULTIPLY")
            _source(mask.inputs[0], fade.name)
            depth, targets = fade.inputs["Value"], []
            for socket, name, factor in zip(("From Min", "From Max"), names[1:], (0.64, 0.96), strict=True):
                node = _node(tree, name, "MATH", "MULTIPLY")
                _source(fade.inputs[socket], name)
                _require(len(node.outputs[0].links) == 1, name)
                _constant(node.inputs[1], factor)
                targets.append(node.inputs[0])
        for target in targets:
            _source(target, clip.name, "Clip End")
        original = _source(depth, camera.name, "View Z Depth")

        # Leave both original transfer curves intact. In manual mode convert
        # the requested zero-opacity radius back to the graph's reference plane.
        distance = self.add("Value", "Distance", 0).outputs[0]
        self.drive(distance, "distance")
        enabled = self.math("GREATER_THAN", distance, 0.0, "Manual", 1, 1)
        plane = self.math("DIVIDE", distance, 0.98 if aurora else 0.96, "Reference", 1)
        limited = self.math("MINIMUM", plane, far, "Camera limit", 2)
        manual = self.mix(match, plane, limited, "View limit", 3)
        effective = self.mix(enabled, far, manual, "Clip end", 4)
        measured = self.mix(enabled, original, camera.outputs["View Distance"], "View distance", 4, 1)
        for target in targets:
            self.connect(effective, target)
        self.connect(measured, depth)
        return distance, enabled

    def horizon(self, block):
        # Preserve the shape of the low-angle feather and the safe reciprocal
        # below it while extending the same layer to shallower viewing angles.
        name, source, low, high, ref = (
            ("Map Range.004", "Math", 0.035, 0.105, 1990) if block
            else ("Map Range.003", "Math.073", 0.022, 0.060, 3850))
        horizon = _range(self.tree, name, source, ascending=True)
        _source(_node(self.tree, "Math.014" if block else "Math.065", "MATH", "MULTIPLY").inputs[1], name)
        safe = _node(self.tree, "Math.001", "MATH", "MAXIMUM")
        _source(safe.inputs[1 if block else 0], "Math" if block else "Math.072")
        for socket, value in (
            (horizon.inputs["From Min"], low), (horizon.inputs["From Max"], high),
            (safe.inputs[0 if block else 1], 0.014 if block else 0.008),
        ):
            self.drive(_constant(socket, value), f"{socket.default_value!r}*{ref}/max(distance,{ref})")

    def block(self):
        self.horizon(True)
        edge = _range(self.tree, "Map Range.003", "Math.035")
        _constant(edge.inputs["From Min"], 3780.0)
        _constant(edge.inputs["From Max"], 5238.0)
        for name, source, mask, low, high in (
            ("Map Range.005", "Math.112", "Math.113", 780.0, 1990.0),
            ("Map Range.007", "Math.139", "Math.140", 1220.0, 2210.0),
        ):
            layer = _range(self.tree, name, source)
            combined = _node(self.tree, mask, "MATH", "MULTIPLY")
            _source(combined.inputs[0], "Math.076")
            _source(combined.inputs[1], layer.name)
            self.drive(_constant(layer.inputs["From Min"], low), f"max({low},distance*{low/high!r})")
            self.drive(_constant(layer.inputs["From Max"], high), f"max({high},distance)")

    def anime(self, distance, enabled):
        self.horizon(False)
        limit = _node(self.tree, "Math.009", "MATH", "MINIMUM")
        _source(limit.inputs[0], "Math.008")
        self.drive(_constant(limit.inputs[1], 5500.0), "max(5500,distance*1.5)")
        aerial = _range(self.tree, "Map Range.002", "Math.005")
        _source(self.tree.nodes["Math.065"].inputs[0], aerial.name)
        half = _node(self.tree, "Math.063", "MATH", "MULTIPLY")
        _source(aerial.inputs["From Min"], half.name)
        _constant(half.inputs[1], 0.5)
        original = _source(aerial.inputs["From Max"], "Value.004")
        _source(half.inputs[0], original.node.name)
        adjusted = self.mix(enabled, original, distance, "Aerial range", 2, 1)
        self.connect(adjusted, half.inputs[0])
        self.connect(adjusted, aerial.inputs["From Max"])

        # Also feather the actual proxy when the view has moved off-centre.
        mask = _node(self.tree, "Math.078", "MATH", "MULTIPLY")
        _source(mask.inputs[0], "Math.071")
        old = _source(mask.inputs[1], "Math.066")
        local = self.add("TexCoord", "Carrier coordinates", 0, 2)
        radius = self.add("VectorMath", "Carrier radius", 1, 2)
        radius.operation = "LENGTH"
        self.connect(local.outputs["Object"], radius.inputs[0])
        edge = self.add("MapRange", "Carrier edge", 2, 2)
        edge.interpolation_type = "SMOOTHSTEP"
        edge.clamp = True
        self.connect(radius.outputs["Value"], edge.inputs["Value"])
        edge.inputs["From Min"].default_value = 4200.0
        edge.inputs["From Max"].default_value = 5400.0
        edge.inputs["To Min"].default_value = 1.0
        self.drive(edge.inputs["To Max"], "0 if distance>0 else 1")
        self.connect(self.math("MULTIPLY", old, edge.outputs[0], "Carrier mask", 3, 2), mask.inputs[1])

    def aurora(self):
        edge = _range(self.tree, "Disk_EdgeFade", "Pos_Radius")
        _source(_node(self.tree, "Gain0", "MATH", "MULTIPLY").inputs[0], edge.name)
        self.drive(_constant(edge.inputs["From Min"], 1085.0), "max(1085,distance)")
        self.drive(_constant(edge.inputs["From Max"], 1627.5), "max(1627.5,distance*1.5)")


def apply_geometry(obj, controller, key: str, stack: ExitStack) -> None:
    """Attach the distance to a stock carrier, including one with a replaced material."""
    from . import sky, sky_repair

    # Delta scale keeps the authored N × N scale, slab Z and moving sampling
    # frames independent. Only the distance and (for blocks) N are dependencies.
    _require(key in {_BLOCK, _ANIME, _AURORA} and param_native(controller, key) in controller, key)
    reference = {_BLOCK: 5400.0, _ANIME: 5500.0, _AURORA: 1680.0}[key]
    levels = {_BLOCK: (0, 1), _ANIME: (-1, 1), _AURORA: (-1380,)}[key]
    corners = (-reference, reference)
    expected = {(x, y, z) for x in corners for y in corners for z in levels}
    verts = obj.data.vertices
    _require(len(verts) == len(expected) and {tuple(v.co) for v in verts} == expected, obj.name)
    variables = [("distance", controller, param_path(controller, key))]
    expression = "max(1,distance/1085)" if key == _AURORA else "max(1,1.5*distance/5500)"
    if key == _BLOCK:
        variables.append(("n", controller, param_path(controller, "blocky_extent")))
        expression = "max(1,1.5*distance/(400*min(max(n,2),8)))"
    sky_repair._no_animation(obj, {"delta_scale", "scale"})
    if obj.animation_data is None:
        stack.callback(obj.animation_data_clear)
    for axis in (0, 1):
        if key == _BLOCK:
            _require(sky_repair.matches(obj, "scale", sky.BLOCKY_EXTENT_SCALE, variables[1:], axis), obj.name)
        else:
            _require(obj.scale[axis] == 1.0 and sky_repair.curve(obj, "scale", axis) is None, obj.name)
        _require(obj.delta_scale[axis] == 1.0 and sky_repair.curve(obj, "delta_scale", axis) is None, obj.name)
        stack.callback(_restore_scale, obj, axis)
        sky._driver(obj, "delta_scale", expression, variables, axis)


def apply(obj, controller, key: str, stack: ExitStack) -> None:
    """Extend a single owned carrier and journal all changes on the caller's stack."""
    _require(key in {_BLOCK, _ANIME, _AURORA} and param_native(controller, key) in controller, key)
    material = obj.active_material
    _require(material and material.node_tree and not material.library and not material.override_library, obj.name)
    tree = material.node_tree
    output = tree.get_output_node("ALL")
    _require(output and output.target == "ALL", material.name)
    _source(output.inputs["Surface"], "Additive_Aurora" if key == _AURORA else "Mix Shader")
    if tree.animation_data is None:
        stack.callback(tree.animation_data_clear)
    edit = _Fade(tree, controller, key, stack)
    apply_geometry(obj, controller, key, stack)
    distance, enabled = edit.view(key)
    if key == _BLOCK:
        edit.block()
    elif key == _ANIME:
        edit.anime(distance, enabled)
    else:
        edit.aurora()
