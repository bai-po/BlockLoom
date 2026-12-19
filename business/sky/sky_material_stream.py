"""Drive private A16 sky materials from the active World's native controller."""

from array import array
from contextlib import ExitStack

import bpy

from ...core.runtime import ensure_mutation_allowed
from ...util.ownership import require_no_external_users, require_owned
from . import sky_aurora_flow as flow
from . import sky_contracts, sky_playback, sky_repair, sky_schema

_REVISION = "oxal_sky_material_stream"
CURTAIN = "99·31_极光光帘"
WARP = "99·32_光柱相位"
FOG = {"fog_enabled": "99·33_天空雾", "tyndall_enabled": "99·34_丁达尔雾"}
_PACKS = {
    CURTAIN: ("OXAL极光·可见度", "OXAL极光·漂移X", "OXAL极光·漂移Y"),
    WARP: tuple(name for name, _ in flow.PHASES),
    FOG["fog_enabled"]: ("OXAL_天空雾时段色_t",),
    FOG["tyndall_enabled"]: (
        "OXAL_丁达尔Cycles基础密度", "OXAL_丁达尔基础密度", "OXAL_丁达尔时段色_t",
    ),
}


def installed(root):
    return root is not None and root.get(_REVISION) == 1


def _check(ok, name):
    if not ok:
        raise ValueError(f"天空动态材质的归属、连接或驱动已改变，保留原工程：{name}")


def _path(key):
    return f'["{key}"]'


def _label(key):
    return "BlockLoom · " + key.split("_", 1)[1] + "动态输入"


def _curves(controller, key):
    path = _path(key)
    sky_repair._no_animation(controller, set(), prefixes=(path,))
    curves = [f for f in controller.animation_data.drivers if f.data_path.startswith(path)]
    _check(all(f.data_path == path for f in curves), key)
    return sorted(curves, key=lambda f: f.array_index)


def _binding(owner, fc, controller):
    """Accept native identity curves, with or without the legacy generator."""
    driver = fc.driver
    inputs = [(v.name, controller, v.targets[0].data_path) for v in driver.variables]
    _check(not fc.lock and not fc.group and sky_contracts._identity_mapping(fc)
           and driver.is_simple_expression
           and not any(v.targets[0].use_fallback_value for v in driver.variables)
           and sky_repair.matches(owner, fc.data_path, driver.expression, inputs, fc.array_index)
           and any(path.startswith('["99·') for _, _, path in inputs), fc.data_path)
    for _, _, path in inputs:
        controller.path_resolve(path)
    return driver.expression, [(name, path) for name, _, path in inputs]


def _phase(controller, index):
    return flow.PHASES[index][1].replace("sw", flow.FOLD), [
        ("t", controller, sky_schema.native_path(controller, "极光运动时间")),
        ("sw", controller, sky_schema.param_path(controller, "aurora_flow_enabled")),
        ("mode", controller, sky_schema.param_path(controller, "aurora_pattern")),
        ("amount", controller, sky_schema.param_path(controller, "aurora_fold_strength")),
    ]


def signature(tree, controller, key, *, active=True):
    """Extend an existing asset signature only for a converted material.

    The shader fingerprint covers the links, but not the attribute address
    or the curves now living outside the material.
    """
    attr = tree.nodes.get(_label(key))
    if attr is None:
        return ()
    _check(attr.type == "ATTRIBUTE" and attr.attribute_type == "VIEW_LAYER"
           and attr.attribute_name == sky_playback._path(key), key)
    curves = _curves(controller, key)
    count = len(_PACKS[key]) if active else 0
    values = controller.get(key)
    _check(getattr(values, "typecode", None) == "f" and len(values) == 3
           and not any(values[count:]) and [f.array_index for f in curves] == list(range(count)), key)
    return ((key, [_binding(controller, fc, controller) for fc in curves]),)


def _restore_copy(tree, saved, path):
    curve = tree.animation_data_create().drivers.from_existing(src_driver=saved)
    curve.data_path, curve.array_index = path, 0


def _restore_identity(owner, path, index, saved, generator):
    """Recreate the original curve encoding when rolling a 4.5 file back on 5.x."""
    sky_repair._restore(owner, path, index, saved)
    fc = sky_repair.curve(owner, path, index)
    if fc is None:
        raise ValueError(f"无法恢复天空材质驱动：{path}")
    if generator and not fc.modifiers:
        fc.keyframe_points.clear()
        fc.modifiers.new("GENERATOR")


def attach(tree, controller, key, stack: ExitStack, *, active=True):
    """Move only the signed Value outputs. Their unconnected nodes remain editable."""
    _check(key not in controller and not _curves(controller, key), key)
    sockets = [sky_contracts._shader_node(tree, name, "VALUE").outputs[0] for name in _PACKS[key]]
    values = [socket.default_value for socket in sockets] if active else []
    stack.callback(controller.update_tag)
    stack.callback(tree.update_tag)
    controller[key] = array("f", values + [0.0] * (3 - len(values)))
    stack.callback(controller.__delitem__, key)
    previous = tree.nodes.active
    stack.callback(setattr, tree.nodes, "active", previous)

    def node(kind, name, offset):
        _check(name not in tree.nodes, name)
        result = tree.nodes.new("ShaderNode" + kind)
        stack.callback(tree.nodes.remove, result)
        result.name = result.label = name
        _check(result.name == name, name)
        result.select = False
        anchor = sockets[0].node
        result.parent = anchor.parent
        result.location = anchor.location.x + offset, anchor.location.y - 240
        return result

    attr = node("Attribute", _label(key), -230)
    attr.attribute_type = "VIEW_LAYER"
    attr.attribute_name = sky_playback._path(key)
    scenes = controller.users_scene
    _check(len(scenes) == 1 and tuple(scenes[0].path_resolve(attr.attribute_name)) == tuple(controller[key]), key)
    split = node("SeparateXYZ", _label(key) + "分量", 0)
    tree.links.new(attr.outputs["Vector"], split.inputs[0])
    for index, socket in enumerate(sockets):
        path = socket.path_from_id("default_value")
        fc = sky_repair.curve(tree, path)
        if fc is None:
            raise ValueError(f"天空材质缺少原始驱动：{path}")
        _check(fc.array_index == 0 and socket.is_linked, path)
        _binding(tree, fc, controller)
        if key == WARP:
            _check(sky_repair.matches(tree, path, *_phase(controller, index)), path)
        for dest in [link.to_socket for link in socket.links]:
            sky_contracts._shader_link(socket, dest)
            stack.callback(tree.links.new, socket, dest)
            tree.links.new(split.outputs[index], dest)
        if active:
            drivers = controller.animation_data.drivers
            copy = drivers.from_existing(src_driver=fc)
            stack.callback(drivers.remove, copy)
            copy.data_path, copy.array_index = _path(key), index
            tree.animation_data.drivers.remove(fc)
            stack.callback(_restore_copy, tree, copy, path)
        else:
            saved = sky_repair._capture(tree, path)
            generator = bool(fc.modifiers)
            tree.animation_data.drivers.remove(fc)
            stack.callback(_restore_identity, tree, path, None, saved, generator)
    tree.nodes.active = previous
    controller.update_tag()
    tree.update_tag()


def _remove(controller, key, stack, *, keep_vector=False):
    path = _path(key)
    # The filament object is retired before the curtain. No other native
    # driver should lose an input when a material or its phase goes idle.
    users = bpy.data.user_map(subset=(controller,)).get(controller, set())
    _check(not any(target.id == controller and target.data_path.startswith(path)
                   for user in (*users, controller) for target in sky_repair._curve_targets(user)), key)
    stack.callback(controller.update_tag)
    for fc in _curves(controller, key):
        index = fc.array_index
        saved = sky_repair._capture(controller, path, index)
        generator = bool(fc.modifiers)
        controller.animation_data.drivers.remove(fc)
        stack.callback(_restore_identity, controller, path, index, saved, generator)
    stack.callback(controller.__setitem__, key, array("f", controller[key]))
    if keep_vector:
        controller[key] = array("f", (0.0, 0.0, 0.0))
    else:
        del controller[key]
    controller.update_tag()


def detach(tree, controller, key, stack):
    """Called after the complete material and controller signature has matched."""
    _check(_label(key) in tree.nodes, key)
    _remove(controller, key, stack)


def switch_warp(tree, controller, enabled, stack):
    from . import sky

    _check(_label(WARP) in tree.nodes, WARP)
    if not enabled:
        _remove(controller, WARP, stack, keep_vector=True)
        return
    _check(not _curves(controller, WARP), WARP)
    for i in range(len(flow.PHASES)):
        stack.callback(controller.driver_remove, _path(WARP), i)
        sky._driver(controller, _path(WARP), *_phase(controller, i), index=i)
    controller.update_tag()


def _target(target, owner, path):
    target.id_type = owner.id_type
    target.id = owner
    target.data_path = path


def bind_filaments(ray, material, controller, stack):
    """The two XY curves and both visibility switches read the original drape."""
    _check(signature(material.node_tree, controller, CURTAIN), CURTAIN)
    paths = {
        "node_tree." + material.node_tree.nodes[name].outputs[0].path_from_id("default_value"): i
        for i, name in enumerate(_PACKS[CURTAIN])
    }
    targets = [(t, paths[t.data_path]) for t in sky_repair._curve_targets(ray)
               if t.id == material and t.data_path in paths]
    _check(sorted(i for _, i in targets) == [0, 0, 1, 1, 2, 2], ray.name)
    stack.callback(ray.update_tag)
    for target, index in targets:
        stack.callback(_target, target, material, target.data_path)
        _target(target, controller, f"{_path(CURTAIN)}[{index}]")
    ray.update_tag()


def install(root, controller, stack: ExitStack):
    """Only a new sky or an explicit upgrade may opt into streamed materials."""
    from . import sky, sky_beams, sky_fog_switch

    ensure_mutation_allowed()
    if installed(root):
        return
    scenes = controller.users_scene
    _check(_REVISION not in root and len(scenes) == 1 and sky.root_for(scenes[0]) == root
           and sky.controller_for(root) == controller, controller.name)
    scene = scenes[0]
    world = root.get(sky.WORLD_REFERENCE)
    _check(world and scene.world == world and not world.library and not world.override_library, "World")
    require_owned(root, (root, controller, world))
    require_no_external_users(scene, root, (controller,))
    sky_playback.validate(world, controller)
    for key in _PACKS:
        _check(key not in controller and not _curves(controller, key), key)
    sky_beams.install_stream(scene, root, controller, stack)
    sky_fog_switch.install_stream(scene, root, controller, stack)
    root[_REVISION] = 1
    stack.callback(root.__delitem__, _REVISION)
