"""Reversible static variants of the private procedural World star group."""

from contextlib import AbstractContextManager
from typing import Any, cast

import bpy

from ...core.runtime import ensure_mutation_allowed
from ...util.node_layout import META, is_layout_frame
from ...util.ownership import DATA_UID, REGISTRY, require_owned, seal_owned
from ...util.resources import ASSET_ID, INSTANCE, VERSION, AppendTransaction
from . import sky_contracts, sky_playback, sky_refresh, sky_repair, sky_schema

_STATE = "oxal_sky_star_variant_v1"
_SOURCE = "OXAL · 星空 V0.15.001"
_INPUTS = (
    ("密度", "density", (("density", "stars_density"),)),
    ("大小", "size", (("size", "stars_size"),)),
    ("方形星星", "square", (("square", "stars_square"),)),
    ("星河强度", "strength if enabled else 0", (("strength", "milky_way_strength"), ("enabled", "milky_way_enabled"))),
    ("星河密度", "density", (("density", "milky_way_density"),)),
)
_COUNT = {"FULL": 5, "BASE": 3, "OFF": 0}


def _check(condition):
    if not condition:
        raise ValueError("星空组、动画或引用已更改，保留原 World")


def is_managed(root):
    return _STATE in root


def mode(root):
    return root[_STATE]["mode"] if is_managed(root) else None


def _has_properties(part):
    # Some 5.x sockets expose bpy_struct.keys but cannot store ID properties.
    try:
        return bool(part.keys())
    except TypeError as error:
        if "doesn't support IDProperties" not in str(error):
            raise
        return False


_METRICS = (
    ("沃罗诺伊纹理.001", "Vor_SQ1", "StarShapeMix_SQ1"),
    ("MW_MicroStar_R", "MW_MicroStar_S", "MW_MicroShape"),
)


def adaptive(root):
    return is_managed(root) and bool(root[_STATE].get("adaptive", False))


def _metric_binding(node, controller):
    # Blender's distance enum is animatable. Use the runtime's numeric identifiers.
    choices = node.bl_rna.properties["distance"].enum_items
    formula = f'{choices["CHEBYCHEV"].value} if square else {choices["EUCLIDEAN"].value}'
    return node.path_from_id("distance"), formula, [("square", controller, sky_schema.param_path(controller, "stars_square"))]


def _shape_binding(group, controller):
    factor = sky_contracts._shader_node(group, "StarShapeMix_SQ0", "MIX").inputs[0]
    return factor, ("square", [("square", controller, sky_schema.param_path(controller, "stars_square"))])


def _bind_shape(group, controller, undo=None):
    """A direct factor lets Eevee omit the square distance for round stars.

    Always retain Euclidean color. The square version uses that color too.
    """
    from . import sky

    factor, binding = _shape_binding(group, controller)
    source = group.nodes["组输入"].outputs["方形星星"]
    sky_contracts._shader_link(source, factor)
    path = factor.path_from_id("default_value")
    _check(not sky_repair.curve(group, path))
    if undo is not None:
        undo.callback(group.links.new, source, factor)
        undo.callback(setattr, factor, "default_value", factor.default_value)
        undo.callback(group.driver_remove, path)
    group.links.remove(factor.links[0])
    factor.default_value = float(controller[sky_schema.param_native(controller, "stars_square")])
    return sky._driver(group, path, *binding)


def upgrade_shape(scene, root, controller, undo):
    """Upgrade a private on-demand group in place, without replacing the user's World."""
    if not adaptive(root):
        return
    node = _parts(scene, root, controller)
    state = root[_STATE]
    _validate(node, controller, state["mode"])
    group = node.node_tree
    _check(_signature(group, controller) == state["current"])
    curve = _bind_shape(group, controller, undo)
    undo.callback(state.__setitem__, "current", state["current"])
    state["current"] = _signature(group, controller)
    return curve


def _specialize(group, controller, *, direct_shape):
    """Keep the fine-star pair: its Euclidean color is also visible for square stars."""
    from . import sky

    for name, other, mix in _METRICS:
        if name not in group.nodes:
            continue
        metric = sky_contracts._shader_node(group, name, "TEX_VORONOI")
        square = sky_contracts._shader_node(group, other, "TEX_VORONOI")
        selector = sky_contracts._shader_node(group, mix, "MIX")
        _check(metric.distance == "EUCLIDEAN" and square.distance == "CHEBYCHEV"
               and metric.feature == square.feature == "F1" and metric.voronoi_dimensions == square.voronoi_dimensions
               and selector.data_type == "FLOAT" and selector.blend_type == "MIX")
        for a, b in zip(metric.inputs, square.inputs, strict=True):
            _check([link.from_socket for link in a.links] == [link.from_socket for link in b.links])
            if not a.is_linked and hasattr(a, "default_value"):
                _check(sky_contracts._value(a.default_value) == sky_contracts._value(b.default_value))
        sky_contracts._shader_link(group.nodes["组输入"].outputs["方形星星"], selector.inputs[0])
        sky_contracts._shader_link(metric.outputs["Distance"], selector.inputs[2])
        sky_contracts._shader_link(square.outputs["Distance"], selector.inputs[3])
        edges = list(selector.outputs[0].links)
        _check(len(edges) == 1 and sum(len(s.links) for s in square.outputs) == 1)
        group.links.new(metric.outputs["Distance"], edges[0].to_socket)
        group.nodes.remove(selector)
        group.nodes.remove(square)
        sky._driver(group, *_metric_binding(metric, controller))
    if direct_shape:
        _bind_shape(group, controller)


def _group_signature(group, controller=None):
    # Only the generated distance and shape channels may vary.
    _check(not group.use_fake_user and not group.asset_data)
    driven = set()
    roles = {}
    images = {n.image for n in group.nodes if n.type == "TEX_IMAGE"}
    if images:
        _check(len(images) == 2 and None not in images and
               {tuple(image.size) for image in images} == {(4096, 64), (1152, 768)})
    if controller is None or images:
        _check(not group.animation_data)
    else:
        animation = group.animation_data
        _check(animation and not animation.action and not animation.nla_tracks)
        for name, _, _ in _METRICS:
            if name in group.nodes:
                node = sky_contracts._shader_node(group, name, "TEX_VORONOI")
                path, expression, variables = _metric_binding(node, controller)
                fc = sky_repair.curve(group, path)
                _check(fc and not fc.lock and not fc.group and fc.array_index == 0
                       and sky_contracts._identity_mapping(fc) and len(fc.driver.variables) == 1
                       and not fc.driver.variables[0].targets[0].use_fallback_value
                       and sky_repair.matches(group, path, expression, variables))
                driven.add(name)
        factor, binding = _shape_binding(group, controller)
        if not factor.is_linked:
            path = factor.path_from_id("default_value")
            fc = sky_repair.curve(group, path)
            _check(fc and not fc.lock and not fc.group and fc.array_index == 0
                   and sky_contracts._identity_mapping(fc) and sky_repair.matches(group, path, *binding)
                   and not fc.driver.variables[0].targets[0].use_fallback_value)
        _check(driven and len(animation.drivers) == len(driven) + int(not factor.is_linked))
        roles[controller] = "CONTROLLER"
    _check(not any(link.is_muted or not link.is_valid for link in group.links))
    members = set()
    graph = sky_contracts._tree(group, roles, members)
    _check(members == {group, *images})
    nodes = []
    for node in group.nodes:
        if is_layout_frame(node):
            continue
        _check(not any(_has_properties(part) for part in (node, *node.inputs, *node.outputs)))
        fields = [(key, getattr(node, key)) for key in (
            "label", "mute", "hide", "use_clamp", "clamp", "clamp_factor", "clamp_result",
            "factor_mode", "interpolation_type", "use_alpha", "noise_dimensions", "noise_type",
            "voronoi_dimensions", "feature", "distance", "normalize", "rotation_type", "invert",
        ) if hasattr(node, key) and (key != "distance" or node.name not in driven)]
        nodes.append((node.name, node.bl_idname, fields))
    interface = []
    for item in group.interface.items_tree:
        _check(item.item_type == "SOCKET" and not _has_properties(item))
        interface.append([sky_contracts._value(getattr(item, key, None)) for key in (
            "identifier", "name", "description", "in_out", "socket_type", "default_value",
            "min_value", "max_value", "hide_value", "hide_in_modifier",
        )])
    return sky_repair._v6_contract((graph, sorted(nodes), interface))


def _parts(scene, root, controller):
    from . import sky

    world = root.get(sky.WORLD_REFERENCE)
    _check(world and world == scene.world and world.node_tree
           and world.get(sky.WORLD_SHADER_REVISION) == sky.CURRENT_WORLD_SHADER)
    node = sky_contracts._shader_node(world.node_tree, "OXAL_Stars", "GROUP")
    group = node.node_tree
    _check(group and len(node.inputs) == 6 and len(node.outputs) == 2)
    require_owned(root, (root, controller, world, group))
    _check(all(not item.library and not item.override_library for item in (root, controller, world, group)))
    users = bpy.data.user_map(subset=(world, group))
    _check(not (users.get(world, set()) - {root, scene}) and scene.user_of_id(world) == 1)
    _check(not (users.get(group, set()) - {world, root}) and world.user_of_id(group) == 1
           and sky_contracts.only_registry_uses(root, group))
    tree = world.node_tree
    gate = sky_contracts._shader_node(tree, "BlockLoom · 星河可见分支", "MIX")
    _check(gate.data_type == "VECTOR" and gate.factor_mode == "UNIFORM" and not gate.inputs[0].is_linked)
    _check(sky_repair.matches(
        tree, gate.inputs[0].path_from_id("default_value"), "1.0 if (strength if enabled else 0) != 0.0 else 0.0",
        [(var, controller, sky_schema.param_path(controller, key)) for var, key in _INPUTS[3][2]],
    ))
    for name, socket in (("基础星光", "A_Vector"), ("星光", "B_Vector")):
        output = node.outputs.get(name)
        _check(output and len(output.links) == 1 and output.links[0].to_node == gate
               and output.links[0].to_socket.identifier == socket and not output.links[0].is_muted)
    sky_repair._no_animation(tree, prefixes=(node.path_from_id(), gate.path_from_id()))
    sky_repair._no_animation(world, prefixes=("node_tree." + node.path_from_id(), "node_tree." + gate.path_from_id()))
    return node


def _bindings(node, controller):
    result = []
    for i, (name, expression, fields) in enumerate(_INPUTS, 1):
        socket = node.inputs[i]
        _check(socket.name == name and not socket.is_linked)
        variables = [(var, controller, sky_schema.param_path(controller, key)) for var, key in fields]
        result.append((socket.path_from_id("default_value"), expression, variables))
    return result


def _validate(node, controller, variant):
    tree = node.id_data
    _check(tree.animation_data)
    bindings = _bindings(node, controller)
    expected = bindings[:_COUNT[variant]]
    actual = [fc for fc in tree.animation_data.drivers if fc.data_path.startswith(node.path_from_id())]
    _check(len(actual) == len(expected))
    for path, expression, variables in expected:
        fc = sky_repair.curve(tree, path)
        _check(fc and not fc.lock and not fc.group and sky_contracts._identity_mapping(fc)
               and fc.array_index == 0 and fc.driver.expression == expression
               and not any(v.targets[0].use_fallback_value for v in fc.driver.variables)
               and sky_repair.matches(tree, path, expression, variables))
    return bindings


def _signature(group, controller=None, *, template=False):
    tags = {ASSET_ID, VERSION, INSTANCE, DATA_UID} if template else set()
    # Blender stores layout metadata in an IDPropertyGroup whose repr contains a pointer.
    tags.add(META)
    props = sorted((key, str(value)) for key, value in group.items() if key not in tags)
    layout = sorted((n.name, tuple(n.location), n.width, n.use_custom_color, tuple(n.color),
                     n.parent.name if n.parent else None) for n in group.nodes)
    identity = "source" if template else group.name
    return sky_repair._v6_contract((_group_signature(group, controller), identity, props, layout))


def adopt(scene, root, controller, world, stack):
    """Only a verified stock group may be retired in an existing project."""
    if is_managed(root):
        return
    node = _parts(scene, root, controller)
    reference = sky_contracts._shader_node(world.node_tree, "OXAL_Stars", "GROUP")
    _check(_signature(node.node_tree, template=True) == _signature(reference.node_tree, template=True))
    stamp(root, controller)
    stack.callback(root.__delitem__, _STATE)


def stamp(root, controller):
    """Record an initial import or an explicitly verified unmodified group."""
    ensure_mutation_allowed()
    _check(not is_managed(root) and len(controller.users_scene) == 1)
    node = _parts(controller.users_scene[0], root, controller)
    group = node.node_tree
    _check(not sky_contracts._star_base_output(group, node)[2])
    _validate(node, controller, "FULL")
    root[_STATE] = {"mode": "FULL", "full": _group_signature(group), "current": _signature(group)}


def _replacement(transaction, old, state, target, controller, *, direct_shape, playback):
    # Copy only unmodified full sources or when retiring the entire branch.
    if playback:
        group = sky_playback.load_stars(transaction, old)
    elif _COUNT[target] <= _COUNT[state["mode"]] and (not state.get("adaptive") or target == "OFF"):
        group = old.copy()
        transaction.track(group)
        if state.get("adaptive"):
            group.animation_data_clear()
    else:
        # Only the pure shader is appended. The source World, controller and
        # other scene assets never enter the user's file.
        context = cast(AbstractContextManager[tuple[Any, Any]], bpy.data.libraries.load(str(transaction.path), link=False))
        with context as (source, output):
            _check(_SOURCE in source.node_groups)
            output.node_groups = [_SOURCE]
        group = cast(bpy.types.NodeTree, output.node_groups[0])
        _check(group is not None)
        transaction.track(group)
        _check(_group_signature(group) == state["full"])
    if target != "FULL":
        output_node: Any = group.nodes["组输出"]
        keep = {output_node}
        pending: list[Any] = [link.from_node for link in output_node.inputs["基础星光"].links] if target == "BASE" else []
        while pending:
            node = pending.pop()
            if node not in keep:
                keep.add(node)
                pending.extend(link.from_node for socket in node.inputs for link in socket.links)
        for node in tuple(group.nodes):
            if node not in keep:
                group.nodes.remove(node)
        _check(not output_node.inputs["星光"].is_linked
               and output_node.inputs["基础星光"].is_linked == (target == "BASE"))
    if controller is not None and not playback:
        _specialize(group, controller, direct_shape=direct_shape)
    for key in (ASSET_ID, VERSION, INSTANCE):
        group[key] = old[key]
    transaction.prepare_commit()
    return group


def sync(scene, root, controller, *, enabled: bool, milky: bool, optimize=False) -> bool:
    """Commit last. The caller keeps both switches on the full graph for animation."""
    from . import sky

    ensure_mutation_allowed()
    target = ("FULL" if milky else "BASE") if enabled else "OFF"
    current = mode(root)
    optimize = optimize and enabled
    playback = bool(optimize and target == "FULL" and scene.world.get(sky_refresh.REVISION) == 1)
    if current is None or (current == target and adaptive(root) == optimize
                           and bool(root[_STATE].get("playback")) == playback):
        return False
    _check(current in _COUNT and sky.root_for(scene) == root and sky.controller_for(root) == controller)
    node = _parts(scene, root, controller)
    old = node.node_tree
    state = dict(root[_STATE].items())
    _check(_signature(old, controller if adaptive(root) else None) == state["current"])
    bindings = _validate(node, controller, current)
    registry = dict(root[REGISTRY].items())
    tree = node.id_data
    with AppendTransaction(sky.SkyTool().asset_path) as transaction:
        binding = controller if optimize else None
        group = _replacement(transaction, old, state, target, binding,
                             direct_shape=scene.world.get(sky.WORLD_SAMPLERS) == 1, playback=playback)
        changed = []
        adding = _COUNT[target] > _COUNT[current]
        try:
            node.node_tree = group
            lo, hi = sorted((_COUNT[current], _COUNT[target]))
            for path, expression, variables in bindings[lo:hi]:
                if adding:
                    changed.append((path, expression, variables))
                    sky._driver(tree, path, expression, variables)
                else:
                    _check(tree.driver_remove(path))
                    changed.append((path, expression, variables))
            _validate(node, controller, target)
            seal_owned(root, transaction.owned, scene=scene)
            del root[REGISTRY][old[DATA_UID]]
            _check(_parts(scene, root, controller) == node)
            root[_STATE] = {**state, "mode": target, "adaptive": optimize,
                            "playback": playback, "current": _signature(group, binding)}
            # Blender 5 can keep a mirrored registry link after a 4.x load.
            mirror = sky_contracts.mirrored_registration(root, old)
            _check(old.users == root.user_of_id(old) == int(mirror))
            retired = {n.image for n in old.nodes if n.type == "TEX_IMAGE"}
            bpy.data.node_groups.remove(old, do_unlink=mirror)
        except Exception:
            root[REGISTRY] = registry
            root[_STATE] = state
            node.node_tree = old
            for path, expression, variables in changed:
                if adding:
                    tree.driver_remove(path)
                else:
                    sky._driver(tree, path, expression, variables)
            raise
        transaction.finish_commit()
    for image in retired:
        if (image and image.users == 1 and not image.use_fake_user
                and root[REGISTRY].get(image.get(DATA_UID, "")) == image):
            del root[REGISTRY][image[DATA_UID]]
            bpy.data.images.remove(image, do_unlink=False)
    return True
