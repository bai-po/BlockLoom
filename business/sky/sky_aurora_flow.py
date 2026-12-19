"""Move the original aurora samples and their matching filaments on one native clock."""

import json

import bpy

from ...util.ownership import (
    REGISTRY,
    require_no_external_users,
    require_owned,
    seal_owned,
)
from ...util.resources import ASSET_ID, INSTANCE, VERSION
from . import sky_aurora_motion, sky_schema

REVISION = "oxal_sky_aurora_flow_revision"
CURRENT = 4
FILAMENTS = "oxal_sky_aurora_filaments"
_PREFIX = "极光光束·"
_OLD = "极光流动·"
FOLD = "(sw if mode==4 else (amount if mode==2 or mode==3 else 0))"
PHASES = (
    ("相位一", "-0.05*sw*(sin(pi*t/12)+.12*sin(pi*t/6))"),
    ("相位二", "-0.05*sw*(1-cos(pi*t/12)+.09*sin(pi*t/6))"),
)


def needs_upgrade(root):
    from . import sky_repair

    carrier = sky_repair._aurora_carrier(root)
    return carrier is not None and carrier[1].active_material.get(REVISION) != CURRENT


def _require(ok, name):
    if not ok:
        raise ValueError(f"极光的采样或绑定已自定义，保留原工程：{name}")


def _a8_drivers(obj, controller):
    """Only retire the known A8 displacement drivers. Keep users' original animation paths."""
    from . import sky, sky_repair

    controls = {
        "enabled": "极光本体流动", "phase": "极光流动相位", "speed": "极光流动速度",
        "amount": "极光摆动幅度", "scale": "极光褶皱尺度", "shimmer": "极光明暗起伏", "direction": "极光流动方向",
    }
    for attr, channels in (
        ("bl46_aurora_wave", (
            ("2*pi*((phase/360+(frame-1)*speed/240)%1) if enabled else 0", ("enabled", "phase", "speed")),
            ("0.018*amount*min(1,scale) if enabled else 0", ("enabled", "amount", "scale")),
            ("shimmer if enabled else 0", ("enabled", "shimmer")),
        )),
        ("bl46_aurora_axis", (
            ("-direction*pi/180", ("direction",)),
            ("4.8*pi/max(0.25,scale)", ("scale",)),
        )),
    ):
        path = f'["{attr}"]'
        sky_repair._no_animation(obj, {path})
        _require(attr in obj, attr)
        for index, (expr, names) in enumerate(channels):
            variables = [(name, controller, sky_schema.native_path(controller, controls[name])) for name in names]
            _require(sky_repair.matches(obj, path, sky._native_expression(expr), variables, index), attr)
            yield sky_repair.curve(obj, path, index)


def _radiance_signature(tree):
    """Fingerprint only the retired A9 branch, independent of node layout or frame."""
    from .sky_contracts import _value
    from .sky_repair import _v6_contract

    nodes = []
    for n in tree.nodes:
        if not n.name.startswith(_PREFIX):
            continue
        settings = [(k, getattr(n, k)) for k in ("operation", "noise_dimensions", "noise_type",
                    "normalize", "use_clamp") if hasattr(n, k)]
        inputs = [(s.identifier, _value(s.default_value)) for s in n.inputs
                  if s.enabled and not s.is_linked and hasattr(s, "default_value")]
        ramp = getattr(n, "color_ramp", None)
        stops = (ramp.interpolation, ramp.color_mode,
                 [(_value(p.position), _value(p.color)) for p in ramp.elements]) if ramp else None
        nodes.append((n.name, n.type, n.mute, settings, inputs, stops))
    links = sorted((l.from_node.name, l.from_socket.identifier, l.to_node.name, l.to_socket.identifier,
                    l.is_muted, l.is_valid) for l in tree.links
                   if l.from_node.name.startswith(_PREFIX) or l.to_node.name.startswith(_PREFIX))
    return _v6_contract((sorted(nodes), links))


def _a9_drivers(tree, controller):
    from . import sky, sky_repair

    provenance = json.loads(sky.SkyTool().asset_path.with_name("SOURCE.json").read_text(encoding="utf8"))
    _require(_radiance_signature(tree) in provenance["v7_aurora_radiance_contracts"], "光束亮度")
    for name, expr, binding in (
        ("进度", "x/24", sky_schema.native_path(controller, sky_aurora_motion.MOTION)),
        ("开关", "x", sky_schema.param_path(controller, "aurora_flow_enabled")),
    ):
        path = tree.nodes[_PREFIX + name].outputs[0].path_from_id("default_value")
        _require(sky_repair.matches(tree, path, expr, [("x", controller, binding)]), name)
        yield sky_repair.curve(tree, path)


def _check_warp(group):
    """Protect the existing curtain and its two phase inputs during a controls upgrade."""
    def upstream(socket, kind, operation=None):
        _require(len(socket.links) == 1, group.name)
        link = socket.links[0]
        node = link.from_node
        _require(link.is_valid and not link.is_muted and not node.mute and node.type == kind
                 and link.from_socket == node.outputs[0], group.name)
        if operation:
            _require(node.operation == operation, node.name)
        return node

    outputs = [n for n in group.nodes if n.type == "GROUP_OUTPUT" and n.is_active_output]
    _require(len(outputs) == 1 and len(outputs[0].inputs) > 0, group.name)
    point = upstream(outputs[0].inputs[0], "VECT_MATH", "ADD")
    upstream(point.inputs[0], "GROUP_INPUT")
    scale = upstream(point.inputs[1], "VECT_MATH", "SCALE")
    offset = upstream(scale.inputs[0], "VECT_MATH", "ADD")
    for index, phase in enumerate(("相位一", "相位二")):
        vector = upstream(offset.inputs[index], "VECT_MATH", "SCALE")
        _require(upstream(vector.inputs["Scale"], "VALUE").name == phase, group.name)


def plan(root, controller, *, scene):
    """Check source and destination links before any change to a scene material."""
    from . import sky_repair

    carrier = sky_repair._aurora_carrier(root)
    if not carrier:
        raise ValueError("极光承载面不唯一，保留原工程")
    collection, obj = carrier
    mat = obj.active_material
    tree = mat.node_tree
    users = bpy.data.user_map(subset=(mat,))[mat]
    revision = mat.get(REVISION)
    modern = revision == 3
    _require(revision in (None, 1, 2, 3) and len(collection.all_objects) == 1 + modern, mat.name)
    members = (controller, collection, obj, obj.data, mat)
    allowed = {root, obj, obj.data}
    if modern:
        ray = next((o for o in collection.all_objects if o.get(FILAMENTS)), None)
        group = tree.nodes.get("光帘 · 光柱定位 1") if tree else None
        if (not ray or ray.type != "MESH" or not ray.data.shape_keys or not ray.active_material
                or not group or group.type != "GROUP" or not group.node_tree):
            raise ValueError("极光光束或位移组已自定义，保留原工程")
        _check_warp(group.node_tree)
        members += (ray, ray.data, ray.data.shape_keys, ray.active_material, group.node_tree)
        allowed.add(ray)
    _require(tree and users <= allowed, mat.name)
    if scene is not None:
        require_owned(root, (root, *members))
        require_no_external_users(scene, root, members)
        _require(not any(item.library or item.override_library for item in (root, *members)), obj.name)
    if revision != 2:
        _require(not any(n.name.startswith(_PREFIX) for n in tree.nodes), mat.name)
    _require(sum(n.name.startswith("光帘 · 光柱定位 ") for n in tree.nodes) == (8 if modern else 0), mat.name)

    def node(name, kind, operation=None):
        n = tree.nodes.get(name)
        _require(n and n.type == kind and not n.mute and (not operation or n.operation == operation), name)
        return n

    def source(socket, expected):
        links = socket.links
        _require(len(links) == 1 and links[0].from_node == expected and links[0].is_valid
                 and not links[0].is_muted, socket.node.name)

    old = revision == 1
    replacements = []
    drift = node("Drift_UV", "COMBXYZ")
    node("Seed_Rot_Pos", "VECTOR_ROTATE")
    for i in range(8):
        uv = node(f"UV_{i}", "VECT_MATH", "ADD")
        mix = node(f"BMix_{i}", "MIX")
        _require(mix.data_type == "VECTOR", mix.name)
        source(uv.inputs[0], mix)
        tex = node(f"Tex_{i}", "TEX_IMAGE")
        height = node(f"H_{i}", "MATH", "MULTIPLY")
        if modern:
            branch = node(f"光帘 · 光柱定位 {i + 1}", "GROUP")
            _require(branch.node_tree == tree.nodes["光帘 · 光柱定位 1"].node_tree, branch.name)
            source(tex.inputs[0], branch)
            source(branch.inputs[0], uv)
            source(branch.inputs[1], height)
        else:
            source(tex.inputs[0], uv)
        if old:
            offset = node(_OLD + f"沿幕高度{i}", "VECT_MATH", "MULTIPLY_ADD")
            source(uv.inputs[1], offset)
            source(offset.inputs[1], tree.nodes[f"H_{i}"])
            source(offset.inputs[2], node(_OLD + "幕底", "VECT_MATH", "MULTIPLY_ADD"))
            replacements.append((uv.inputs[1], drift.outputs[0]))
        else:
            source(uv.inputs[1], drift)

    final = node("Final_RGB", "VECT_MATH", "SCALE")
    gain = node("Gain1", "MATH", "MULTIPLY")
    if old:
        light = node(_OLD + "光带增益", "MATH", "MULTIPLY")
        source(final.inputs["Scale"], light)
        source(light.inputs[0], gain)
        source(light.inputs[1], node(_OLD + "起伏幅度", "MATH", "MULTIPLY_ADD"))
        replacements.append((final.inputs["Scale"], gain.outputs[0]))
        _require(sky_schema.param_native(controller, "aurora_flow_enabled") in controller, mat.name)
        for n in tree.nodes:
            if n.name.startswith(_OLD):
                _require(all(link.to_node.name.startswith(_OLD) or any(link.to_socket == socket for socket, _ in replacements)
                             for out in n.outputs for link in out.links), n.name)
    else:
        source(final.inputs["Scale"], gain)
    color = node("Emission", "EMISSION").inputs["Color"]
    if revision == 2:
        source(color, node(_PREFIX + "光幕", "VECT_MATH", "SCALE"))
        obsolete = tuple(_a9_drivers(tree, controller))
        replacements.append((color, final.outputs[0]))
    else:
        source(color, final)
        obsolete = tuple(_a8_drivers(obj, controller)) if old else ()
    paths = {socket.path_from_id("default_value") for socket, _ in replacements} | {color.path_from_id("default_value")}
    paths.update(tree.nodes[f"Tex_{i}"].inputs[0].path_from_id("default_value") for i in range(8))
    prefixes = (f'nodes["{_PREFIX}', 'nodes["光帘 · 光柱定位 ')
    sky_repair._no_animation(tree, paths, prefixes=prefixes)
    _require(not tree.animation_data or not any(
        f not in obsolete and (f.data_path in paths or f.data_path.startswith(prefixes))
        for f in tree.animation_data.drivers
    ), mat.name)
    return collection, obj, replacements, obsolete


def _append_curtain(transaction, controller, mat):
    """Read only the shipped aurora collection. Never import a second world or controller into the scene."""
    from . import sky, sky_repair

    template = transaction.append_collection(sky_repair.AURORA_COLLECTION)
    _require(len(template.all_objects) == 2, template.name)
    ray, carrier = sorted(template.all_objects, key=lambda ob: not ob.get(FILAMENTS))
    _require(ray.get(FILAMENTS) == 1 and ray.data.shape_keys is not None, ray.name)
    source_mat = carrier.active_material
    _require(source_mat.get(REVISION) == CURRENT, source_mat.name)
    group = source_mat.node_tree.nodes["光帘 · 光柱定位 1"].node_tree
    source = next((o for o in transaction.owned if isinstance(o, bpy.types.Object)
                   and o.get("oxal_sky_controller")), None)
    _require(source is not None, "内置极光控制器")
    # Both surfaces must use the project's existing camera/free-view clipping group.
    clip = mat.node_tree.nodes.get("Aurora View Clipping")
    _require(clip and clip.type == "GROUP" and clip.node_tree is not None, "极光裁剪")
    ray.active_material.node_tree.nodes["Aurora View Clipping"].node_tree = clip.node_tree
    keep = sky_repair._asset_dependencies(group, (ray,), None) - {clip.node_tree}
    _require(keep <= transaction.owned, "光帘依赖")
    for item in keep:
        for target in sky_repair._curve_targets(item):
            if target.id == source:
                target.id = controller
                if not sky_schema.is_grouped_controller(controller):
                    target.data_path = sky_schema.remap_controller_path(target.data_path, to_legacy=True)
            elif target.id == source_mat:
                target.id = mat
            else:
                _require(target.id in keep, item.name)
    sky._audit_drivers(keep)
    transaction.remove(transaction.owned - keep)
    return group, ray


def _split_controls(obj, controller, group, ray, stack, *, from_library=False):
    """Extend the A12 F-curves in place, keeping the original material, mesh and optical path."""
    from . import sky, sky_repair

    tree = obj.active_material.node_tree

    def param(name, key):
        return name, controller, sky_schema.param_path(controller, key)

    def value(nodes, label):
        node = nodes.get(label)
        _require(node and node.type == "VALUE" and not node.mute and node.outputs[0].is_linked, label)
        return node.outputs[0].path_from_id("default_value")

    mode = param("mode", "aurora_pattern")
    amount = param("amount", "aurora_fold_strength")
    beams = param("beams", "aurora_beams")

    def amend(owner, path, original, variables, expression, *extra):
        sky_repair._no_animation(owner, {path})
        _require(sky_repair.matches(owner, path, sky._native_expression(original), variables), path)
        curve = sky_repair.curve(owner, path)
        if curve is None:
            raise ValueError(f"极光驱动缺失，保留原工程：{path}")
        driver = curve.driver
        stack.callback(setattr, driver, "expression", driver.expression)
        for name, target, data_path in (mode, *extra):
            variable = driver.variables.new()
            stack.callback(driver.variables.remove, variable)
            variable.name = name
            variable.type = "SINGLE_PROP"
            variable.targets[0].id = target
            variable.targets[0].data_path = data_path
        native = sky._native_expression(expression)
        _require(len(native.encode("utf8")) <= 255, path)
        driver.expression = native
        _require(driver.is_simple_expression, path)

    clock = sky_schema.native_path(controller, sky_aurora_motion.MOTION)
    drift = {value(tree.nodes, "OXAL极光·漂移" + axis) for axis in ("X", "Y")}
    for owner, path, _, expr, args in sky_aurora_motion._channels(obj):
        if owner == tree and path in drift:
            inputs = [("t", controller, clock), *(param(name, key) for name, key in args)]
            # The saved orbit radius stays intact even when the selected mode omits orbit.
            amend(tree, path, expr, inputs, expr.replace("spd", "(spd if mode==1 or mode>=3 else 0)"))

    if from_library:
        # Older skies already received the updated filament object and warp group from the library.
        return

    # Mode 4 preserves the coupled, animated switch in old projects and slots.
    coupled = "aurora_flow_enabled"
    wave_inputs = [("t", controller, clock), param("sw", coupled)]
    for phase, expr in PHASES:
        amend(group, value(group.nodes, phase), expr, wave_inputs, expr.replace("sw", FOLD), amount)
    for harmonic in range(1, 5):
        for axis, expr in (("横向", f"sw*sin({harmonic}*pi*t/12)"), ("纵向", f"sw*(1-cos({harmonic}*pi*t/12))*.5")):
            path = f'key_blocks["光帘 · {axis} {harmonic}"].value'
            amend(ray.data.shape_keys, path, expr, wave_inputs, expr.replace("sw", FOLD), amount)

    rays = ray.active_material.node_tree
    amend(rays, value(rays.nodes, _PREFIX + "开关"), "x", [param("x", coupled)],
          "x if mode==4 else beams", beams)
    amend(rays, value(rays.nodes, _PREFIX + "进度"), "x/24", [("x", controller, clock)],
          "x/24 if mode==4 or ((mode==2 or mode==3) and amount) else 0", amount)
    light = ("light", obj.active_material, "node_tree." + value(tree.nodes, "OXAL极光·可见度"))
    for path in ("hide_viewport", "hide_render"):
        amend(ray, path, "not enable or light<0.000001", [param("enable", coupled), light],
              "not (enable if mode==4 else beams) or light<0.000001", beams)


def connect(root, controller, collection, obj, replacements, obsolete, stack, transaction):
    """Keep the editable curtain, palette, scene bindings, animation and eight optical samples."""
    from . import sky

    mat = obj.active_material
    tree = mat.node_tree
    prepared = mat.get(REVISION) != 3
    if prepared:
        group, ray = _append_curtain(transaction, controller, mat)
    else:
        group = tree.nodes["光帘 · 光柱定位 1"].node_tree
        ray = next(o for o in collection.all_objects if o.get(FILAMENTS))
    stack.callback(setattr, tree.nodes, "active", tree.nodes.active)
    link = tree.links.new

    # Retire the old displacement/brightness branch without deleting keyed data.
    for socket, value in replacements:
        stack.callback(link, socket.links[0].from_socket, socket)
        link(value, socket)
    for curve in obsolete:
        stack.callback(setattr, curve, "mute", curve.mute)
        curve.mute = True

    for i in range(8 if prepared else 0):
        uv = tree.nodes[f"UV_{i}"]
        tex = tree.nodes[f"Tex_{i}"].inputs[0]
        node = tree.nodes.new("ShaderNodeGroup")
        stack.callback(tree.nodes.remove, node)
        node.node_tree = group
        node.name = node.label = f"光帘 · 光柱定位 {i + 1}"
        node.parent = uv.parent
        node.location = (uv.location.x + 160, uv.location.y - 220)
        node.width = 150
        node.select = False
        link(uv.outputs[0], node.inputs[0])
        link(tree.nodes[f"H_{i}"].outputs[0], node.inputs[1])
        stack.callback(link, tex.links[0].from_socket, tex)
        link(node.outputs[0], tex)

    if prepared:
        collection.objects.link(ray)
        stack.callback(collection.objects.unlink, ray)
    _split_controls(obj, controller, group, ray, stack, from_library=prepared)
    if prepared and INSTANCE in root:
        for item in transaction.owned:
            item[ASSET_ID], item[VERSION], item[INSTANCE] = sky.RESOURCE_ID, sky.RESOURCE_VERSION, root[INSTANCE]
        stack.callback(root.__setitem__, REGISTRY, dict(root[REGISTRY].items()))
        seal_owned(root, transaction.owned)
    if REVISION in mat:
        stack.callback(mat.__setitem__, REVISION, mat[REVISION])
    else:
        stack.callback(mat.__delitem__, REVISION)
    mat[REVISION] = CURRENT
    obj.update_tag()
