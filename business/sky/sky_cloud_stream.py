"""Keep the moving lighting and sampling frames off the block cloud shader's drivers."""

from array import array
from contextlib import ExitStack

from . import sky_repair, sky_schema

SUN, MOON, LOW, HIGH = ATTRIBUTES = ("bl46_cloud_0", "bl46_cloud_1", "bl46_cloud_6", "bl46_cloud_7")
_SIZES = {**dict.fromkeys(ATTRIBUTES, 4), LOW + "_mul": 6, HIGH + "_mul": 6,
          LOW + "_sum": 3, HIGH + "_sum": 3}
_TEXTURES = ("Texture Coordinate", "Texture Coordinate.001")
_ROTATIONS = ("Vector Rotate.001", "Vector Rotate.002")


def _path(key):
    return f'["{key}"]'


def _check(ok, name):
    if not ok:
        raise ValueError(f"方块云的采样位置、光照或动画已自定义，保留原工程：{name}")


def _available(obj):
    _check(obj.type == "MESH" and obj.animation_data and not obj.library and not obj.override_library, obj.name)
    paths = {_path(key) for key in _SIZES}
    _check(not any(key in obj for key in _SIZES), obj.name)
    _check(not any(f.data_path in paths for f in obj.animation_data.drivers), obj.name)
    sky_repair._no_animation(obj, paths)


def _identity(curve):
    return (not curve.mute and not curve.driver.use_self and not curve.keyframe_points
            and not curve.sampled_points and (not curve.modifiers or len(curve.modifiers) == 1 and all(
                m.type == "GENERATOR" and m.mode == "POLYNOMIAL" and m.poly_order == 1
                and tuple(m.coefficients) == (0.0, 1.0) and m.influence == 1 and not m.mute
                and not m.use_additive and not m.use_restricted_range for m in curve.modifiers)))


def _light(tree, name, solar):
    node = tree.nodes.get(name)
    _check(node and node.type == "VECTOR_ROTATE" and not node.mute and not node.invert
           and node.rotation_type == "EULER_XYZ", name)
    socket = node.inputs["Rotation"]
    _check(not socket.is_linked, name)
    path = socket.path_from_id("default_value")
    curves = []
    light = None
    for axis in range(3):
        f = sky_repair.curve(tree, path, axis)
        if f is None:
            raise ValueError(f"方块云缺少原始光照驱动：{name}")
        _check(_identity(f) and f.driver.type == "AVERAGE" and len(f.driver.variables) == 1, name)
        curves.append(f)
        var = f.driver.variables[0]
        target = var.targets[0]
        if solar:
            _check(var.type == "SINGLE_PROP" and target.data_path == f"rotation_euler[{axis}]", name)
        else:
            _check(var.type == "TRANSFORMS" and target.transform_space == "WORLD_SPACE"
                   and target.rotation_mode == "XYZ" and target.transform_type == "ROT_" + "XYZ"[axis], name)
        _check(target.id and target.id.type == "LIGHT" and (light is None or light == target.id), name)
        light = target.id
    return light, socket, curves


def _frame(tree, name, high, controller):
    node = tree.nodes.get(name)
    _check(node and node.type == "TEX_COORD" and not node.mute and not node.from_instancer, name)
    empty = node.object
    _check(empty and empty.type == "EMPTY" and not empty.parent and not empty.constraints
           and empty.rotation_mode == "XYZ" and not any(empty.rotation_euler[:2])
           and not any(empty.delta_rotation_euler) and not any(empty.delta_location)
           and tuple(empty.scale) == tuple(empty.delta_scale) == (1, 1, 1), name)
    anim = empty.animation_data
    _check(anim and not anim.action and not anim.nla_tracks and len(anim.drivers) == 4
           and all(_identity(f) for f in anim.drivers), name)
    height = [("height", controller, sky_schema.param_path(controller, "cloud_height"))]
    angle = [("angle", controller, sky_schema.param_path(controller, "cloud_rotation"))]
    _check(sky_repair.matches(empty, "location", "height+270.0" if high else "height+128.0", height, 2)
           and sky_repair.matches(empty, "rotation_euler", "angle*pi/180", angle, 2), name)
    for axis in (0, 1):
        f = sky_repair.curve(empty, "location", axis)
        _check(f and f.driver.type == "SCRIPTED" and f.driver.is_simple_expression
               and f.driver.variables and all(v.type == "SINGLE_PROP" and v.targets[0].id == controller
                                              for v in f.driver.variables), name)
    socket = node.outputs["Object"]
    expected = {"Separate XYZ.003", "Vector Math.036"} if high else {"Separate XYZ.002", "Vector Math.032"}
    _check(len(socket.links) == 2 and {link.to_node.name for link in socket.links} == expected
           and all(not link.is_muted and link.to_socket == link.to_node.inputs[0] for link in socket.links)
           and not any(s.is_linked for s in node.outputs if s != socket), name)
    return empty, socket, tuple(link.to_socket for link in socket.links)


def _plan(obj, controller):
    _available(obj)
    mat = obj.active_material
    _check(mat and mat.node_tree and mat.node_tree.animation_data, obj.name)
    tree = mat.node_tree
    _check(not any(getattr(n, "attribute_name", None) in _SIZES for n in tree.nodes), mat.name)
    _check("Geometry" in tree.nodes and tree.nodes["Geometry"].type == "NEW_GEOMETRY", mat.name)
    for index in (0, 1, 2, 3, 4, 5, 8, 9, 10, 11, 12, 13, 14):
        name = f"Value.{index:03}" if index else "Value"
        node = tree.nodes.get(name)
        _check(node and node.type == "VALUE", name)
        curve = sky_repair.curve(tree, node.outputs[0].path_from_id("default_value"))
        _check(curve and len(curve.driver.variables) == 1
               and curve.driver.variables[0].targets[0].id == controller, name)
    lights = [_light(tree, name, i == 0) for i, name in enumerate(_ROTATIONS)]
    frames = [_frame(tree, name, i == 1, controller) for i, name in enumerate(_TEXTURES)]
    owners = [entry[0] for entry in lights + frames]
    _check(len(set(owners)) == 4 and controller not in owners and all(
        item is not None and not item.library and not item.override_library
        for item in (controller, mat, obj.data, *owners)), mat.name)
    prefixes = tuple(tree.nodes[n].path_from_id() + "." for n in (*_TEXTURES, *_ROTATIONS))
    sky_repair._no_animation(tree, set(), prefixes=prefixes)
    expected = {f for _, _, curves in lights for f in curves}
    _check({f for f in tree.animation_data.drivers if f.data_path.startswith(prefixes)} == expected, mat.name)
    return tree, lights, frames


def sources(obj, controller):
    """Return the four actual dependencies for the caller's role and ownership checks."""
    _, lights, frames = _plan(obj, controller)
    return tuple(entry[0] for entry in lights + frames)


def _channel(obj, key, stack, values=None):
    obj[key] = array("f", values if values is not None else [0.0] * _SIZES[key])
    stack.callback(obj.__delitem__, key)
    return _path(key)


def _drive(obj, path, index, expression, inputs, stack):
    curve = obj.driver_add(path, index)
    stack.callback(obj.animation_data.drivers.remove, curve)
    driver = curve.driver
    driver.type = "SCRIPTED"
    for name, owner, source in inputs:
        variable = driver.variables.new()
        variable.type = "SINGLE_PROP"
        variable.name = name
        variable.targets[0].id = owner
        variable.targets[0].data_path = source
    driver.expression = expression
    _check(driver.is_simple_expression, expression)


def _basis(obj, key, empty, stack):
    # Match the float32 rounding in Blender's planar inverse, including the
    # intermediate products. A single double-precision dot drifts at large offsets.
    mul = _channel(obj, key + "_mul", stack)
    total = _channel(obj, key + "_sum", stack)
    path = _channel(obj, key, stack)
    matrix = ("matrix_world[0][0]", "matrix_world[0][1]", "matrix_world[3][0]", "matrix_world[3][1]")
    # Lift small determinant changes above Blender 5.3's animation epsilon.
    # A common power of two cancels in the quotient without rounding.
    for i, (u, v) in enumerate(((0, 2), (1, 3), (1, 2), (0, 3), (0, 0), (1, 1))):
        _drive(obj, mul, i, "u*v*1048576", (("u", empty, matrix[u]), ("v", empty, matrix[v])), stack)
    for i, expr in enumerate(("-u-v", "u-v", "u+v")):
        inputs = (("u", obj, f"{mul}[{2*i}]"), ("v", obj, f"{mul}[{2*i+1}]"))
        _drive(obj, total, i, expr, inputs, stack)
    for axis in (0, 1):
        _drive(obj, path, axis, "u/v", (("u", obj, f"{total}[{axis}]"), ("v", obj, total + "[2]")), stack)
    _drive(obj, path, 2, "-h", (("h", empty, "matrix_world[3][2]"),), stack)
    _drive(obj, path, 3, "r", (("r", empty, "rotation_euler[2]"),), stack)


def _restore(curves, saved, path):
    curves.from_existing(src_driver=saved).data_path = path


def _copy(obj, source, stack):
    curves = obj.animation_data.drivers
    copied = curves.from_existing(src_driver=source)
    stack.callback(curves.remove, copied)
    return copied


def copy_channels(source_obj, block, remap, changes: ExitStack) -> None:
    """Copy a verified current carrier's native channels before retiring the staged IDs."""
    _available(block)
    _check(remap.get(source_obj) == block, block.name)
    paths = set()
    for key, size in _SIZES.items():
        _check(key in source_obj and len(source_obj[key]) == size, key)
        path = _channel(block, key, changes, source_obj[key])
        paths.update((path, i) for i in range(3 if key in (SUN, MOON) else size))
    for curve in source_obj.animation_data.drivers:
        channel = curve.data_path, curve.array_index
        if channel not in paths:
            continue
        paths.remove(channel)
        copied = _copy(block, curve, changes)
        for var in copied.driver.variables:
            target = var.targets[0]
            _check(target.id in remap, curve.data_path)
            target.id = remap[target.id]
    _check(not paths, source_obj.name)
    block.update_tag()


def apply(obj, controller, stack: ExitStack) -> None:
    """Move only the four time-varying inputs onto an already verified carrier."""
    tree, lights, frames = _plan(obj, controller)
    stack.callback(obj.update_tag)
    stack.callback(tree.update_tag)
    stack.callback(setattr, tree.nodes, "active", tree.nodes.active)

    def add(kind, location):
        node = tree.nodes.new("ShaderNode" + kind)
        stack.callback(tree.nodes.remove, node)
        node.select = False
        node.location = location
        return node

    def attribute(key, location):
        node = add("Attribute", location)
        node.attribute_type = "OBJECT"
        node.attribute_name = node.label = key
        return node.outputs

    for i, (_, socket, curves) in enumerate(lights):
        path = _channel(obj, ATTRIBUTES[i], stack)
        for original in curves:
            saved = _copy(obj, original, stack)
            saved.data_path = path
            old_path = original.data_path
            tree.animation_data.drivers.remove(original)
            stack.callback(_restore, tree.animation_data.drivers, saved, old_path)
        outputs = attribute(ATTRIBUTES[i], (-2600, 860 - i * 250))
        tree.links.new(outputs["Vector"], socket)
    for i, (empty, original, destinations) in enumerate(frames):
        key = ATTRIBUTES[i + 2]
        _basis(obj, key, empty, stack)
        y = -1000 - 380 * i
        outputs = attribute(key, (-3150, y))
        inv = add("VectorRotate", (-2900, y))
        inv.rotation_type = "Z_AXIS"
        inv.invert = True
        tree.links.new(tree.nodes["Geometry"].outputs["Position"], inv.inputs["Vector"])
        tree.links.new(outputs["Alpha"], inv.inputs["Angle"])
        offset = add("VectorMath", (-2675, y))
        offset.operation = "ADD"
        tree.links.new(inv.outputs[0], offset.inputs[0])
        tree.links.new(outputs["Vector"], offset.inputs[1])
        for socket in destinations:
            stack.callback(tree.links.new, original, socket)
            tree.links.new(offset.outputs[0], socket)
        stack.callback(setattr, original.node, "object", empty)
        original.node.object = None
    obj.update_tag()
    tree.update_tag()
