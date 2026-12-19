"""Explicit filament structure for one managed sky (ACTIVATE_EXISTING).

The matching A13 curtain in SkyTool.asset_path supplies only the private
filament IDs. The project controller, curtain material and clip group survive.
"""

from array import array
from contextlib import ExitStack
from hashlib import sha256

import bpy

from ...core.runtime import ensure_mutation_allowed
from ...util.node_layout import META, is_layout_frame
from ...util.ownership import (
    DATA_UID,
    REGISTRY,
    require_no_external_users,
    require_owned,
    seal_owned,
)
from ...util.packed_images import CACHE_PATH, SOURCE_PATH
from ...util.resources import ASSET_ID, INSTANCE, VERSION, AppendTransaction
from . import sky_aurora_flow as flow
from . import sky_material_stream as stream
from .sky_contracts import NATIVE_ENCODING, ShaderEncoding, only_registry_uses

_STATE = "oxal_sky_filament_contract"
_OFF = "off"
_CLIP = "Aurora View Clipping"


def is_managed(root):
    return _STATE in root


def present(root):
    from .sky_repair import _aurora_carrier

    pair = _aurora_carrier(root)
    return bool(pair and any(obj.get(flow.FILAMENTS) for obj in pair[0].objects))


def _check(ok):
    if not ok:
        raise ValueError("极光光幕或光束已自定义、共享或来源不明，保留现有数据")


def _parts(root, controller):
    from .sky_repair import _aurora_carrier

    pair = _aurora_carrier(root)
    if not pair:
        raise ValueError("未找到唯一的极光光幕，请先升级天空")
    collection, carrier = pair
    mat = carrier.active_material
    if mat.get(flow.REVISION) != flow.CURRENT:
        raise ValueError("请先升级天空，再切换独立光束")
    clip = mat.node_tree.nodes.get(_CLIP) if mat.node_tree else None
    if not clip or clip.type != "GROUP" or not clip.node_tree:
        raise ValueError("缺少极光裁剪组，保留现有数据")
    members = (root, collection, controller, carrier, carrier.data, mat, clip.node_tree)
    require_owned(root, members)
    _check(not any(item.library or item.override_library for item in members))
    _check(not collection.children and carrier in tuple(collection.objects))
    rays = [obj for obj in collection.objects if obj != carrier]
    _check(len(rays) <= 1 and all(obj.get(flow.FILAMENTS) == 1 for obj in rays))
    return collection, mat, rays[0] if rays else None


def _private(ray, mat):
    """Only the five shipped IDs can retire. Never follow a user-added branch."""
    from .sky_repair import _asset_dependencies

    _check(ray.type == "MESH" and ray.data.shape_keys and len(ray.material_slots) == 1
           and ray.material_slots[0].link == "DATA" and ray.active_material
           and ray.active_material != mat and ray.active_material.node_tree)
    tree = ray.active_material.node_tree
    clip = mat.node_tree.nodes[_CLIP].node_tree
    node = tree.nodes.get(_CLIP)
    _check(node and node.type == "GROUP" and node.node_tree == clip)
    images = {node.image for node in tree.nodes if getattr(node, "image", None)}
    _check(len(images) == 1)
    items = (ray, ray.data, ray.data.shape_keys, ray.active_material, *images)
    _check(_asset_dependencies(ray, (), None) == {*items, clip})
    return items


def _geometry(mesh, keys):
    """Hash native arrays in bulk, without building Python tuples per vertex."""
    digest = sha256()

    def feed(data, field, width, code="f"):
        values = array(code, [0]) * (len(data) * width)
        if values:
            data.foreach_get(field, values)
        digest.update(values)

    feed(mesh.vertices, "co", 3)
    feed(mesh.edges, "vertices", 2, "i")
    feed(mesh.loops, "vertex_index", 1, "i")
    feed(mesh.polygons, "loop_start", 1, "i")
    feed(mesh.polygons, "material_index", 1, "i")
    for layer in mesh.uv_layers:
        feed(layer.data, "uv", 2)
    # Preserve edits to any source color / weight channels as well as the UVs.
    for attr in sorted(mesh.attributes, key=lambda a: a.name):
        if attr.name.startswith(".select"):
            continue
        if attr.data_type in {"FLOAT_COLOR", "BYTE_COLOR"}:
            feed(attr.data, "color", 4)
        elif attr.data_type == "FLOAT":
            feed(attr.data, "value", 1)
        elif attr.data_type == "FLOAT_VECTOR" and attr.name != "position":
            feed(attr.data, "vector", 3)
        elif attr.data_type == "BOOLEAN":
            feed(attr.data, "value", 1, "b")
    for block in keys.key_blocks if keys else ():
        feed(block.data, "co", 3)
    return digest.hexdigest()


def _matches_signature(expected, signature, *args):
    # Match the complete saved digest, including shader drivers and geometry.
    # Only retry prior native encodings when the current representation differs.
    for encoding in (NATIVE_ENCODING, ShaderEncoding(vector_only=True),
                     ShaderEncoding(vector_only=True, explicit_calls=True),
                     ShaderEncoding(vector_only=True, explicit_calls=True, migrated_probe=True)):
        if signature(*args, encoding=encoding) == expected:
            return True
    return False


def _signature(items, controller, mat, *, encoding=NATIVE_ENCODING):
    from .sky_contracts import _drivers, _identity_mapping, _tree, _value
    from .sky_repair import _v6_contract

    ray, mesh, keys, shader, image = items
    tree = shader.node_tree
    _check(not (ray.parent or ray.modifiers or ray.constraints or ray.vertex_groups
                or mesh.is_editmode or image.is_dirty or not image.packed_file))
    roles = {controller: "controller", mat: "curtain", shader: "shader", ray: "filament"}
    owners = (*items, tree)
    for item in owners:
        animation = getattr(item, "animation_data", None)
        if animation:
            _check(not animation.action and not animation.nla_tracks)
            for curve in animation.drivers:
                _check(_identity_mapping(curve) and not any(
                    target.use_fallback_value for var in curve.driver.variables for target in var.targets
                ))
    drivers = [_drivers(owner, roles, dump_expression=encoding.expression) for owner in items
               if hasattr(owner, "animation_data")]
    animated = {(entry[0], entry[1]) for entry in drivers[0]}
    transforms = [
        (name, [(index, _value(value)) for index, value in enumerate(getattr(ray, name))
                if (name, index) not in animated])
        for name in ("location", "rotation_euler", "scale", "delta_location",
                     "delta_rotation_euler", "delta_scale")
    ]
    blocks = [(key.name, key.relative_key.name, key.vertex_group, key.mute,
               key.slider_min, key.slider_max, key.interpolation) for key in keys.key_blocks]
    flags = [(name, getattr(ray, name)) for name in (
        "visible_camera", "visible_shadow", "visible_diffuse", "visible_glossy",
        "visible_transmission", "visible_volume_scatter", "rotation_mode",
        "show_in_front", "display_type", "hide_select", "is_holdout", "is_shadow_catcher",
    )]
    props = [sorted((key, _value(value)) for key, value in owner.items()
                    if key not in {ASSET_ID, VERSION, INSTANCE, DATA_UID, META, CACHE_PATH, SOURCE_PATH}) for owner in owners]
    attributes = sorted((a.name, a.data_type, a.domain) for a in mesh.attributes
                        if not a.name.startswith(".select"))
    nodes = sorted((n.name, n.mute, n.label, getattr(n, "noise_dimensions", None),
                    getattr(n, "normalize", None), getattr(n, "noise_type", None))
                   for n in tree.nodes if not is_layout_frame(n))
    return _v6_contract((
        props, transforms, flags, drivers, blocks, keys.use_relative, attributes,
        _geometry(mesh, keys), shader.surface_render_method, shader.use_transparency_overlap,
        shader.use_backface_culling, shader.use_transparent_shadow, _value(shader.diffuse_color),
        nodes, _tree(tree, roles, set(), encoding=encoding), image.alpha_mode, _value(ray.color),
        sorted((link.from_node.name, link.to_node.name, link.is_muted) for link in tree.links),
        [(layer.name, layer.active_render) for layer in mesh.uv_layers],
    ))


def stamp(root, controller):
    """Called only by the initial importer after preparing its own new sky."""
    ensure_mutation_allowed()
    _, mat, ray = _parts(root, controller)
    if ray is None or is_managed(root):
        raise ValueError("极光光束资源不完整或已经登记")
    items = _private(ray, mat)
    require_owned(root, items)
    root[_STATE] = _signature(items, controller, mat)
    carrier = next(obj for obj in ray.users_collection[0].objects if obj != ray)
    root[_CURTAIN] = _surface_signature(_surface(carrier, mat.node_tree.nodes[_CLIP].node_tree), controller)


def _append(transaction, controller, mat):
    _, ray = flow._append_curtain(transaction, controller, mat)
    items = _private(ray, mat)
    _check(set(items) <= transaction.owned)
    # The warp group and its displacement texture belong to the main curtain.
    # _append_curtain loaded another pair, which this toggle never publishes.
    transaction.remove(transaction.owned - set(items))
    return items


def _enable(scene, root, controller, collection, mat):
    from . import sky

    registry = dict(root[REGISTRY].items())
    with AppendTransaction(sky.SkyTool().asset_path) as transaction, ExitStack() as stack:
        items = _append(transaction, controller, mat)
        for item in items:
            item[ASSET_ID], item[VERSION], item[INSTANCE] = sky.RESOURCE_ID, root[VERSION], root[INSTANCE]
        transaction.prepare_commit()
        if stream.installed(root):
            stream.bind_filaments(items[0], mat, controller, stack)
        signature = _signature(items, controller, mat)
        try:
            collection.objects.link(items[0])
            seal_owned(root, items, scene=scene)
            root[_STATE] = signature
        except Exception:
            root[REGISTRY] = registry
            raise
        transaction.finish_commit()
        stack.pop_all()


def _checked_filaments(scene, root, collection, mat, ray):
    items = _private(ray, mat)
    require_owned(root, items)
    _check(ray.mode == "OBJECT" and tuple(ray.users_collection) == (collection,)
           and collection.user_of_id(ray) == 1)
    _check(not any(item.library or item.override_library or item.use_fake_user for item in items))
    require_no_external_users(scene, root, (collection, *items))
    users = bpy.data.user_map(subset=items)
    for item in items:
        # Even another member of this sky must not lose a reference.
        allowed = {root, *items}
        if item == ray:
            allowed.update((collection, scene))
        _check(not (users.get(item, set()) - allowed))
        _check(only_registry_uses(root, item))
    return items


def _disable(scene, root, controller, collection, mat, ray, fresh):
    from . import sky

    items = _checked_filaments(scene, root, collection, mat, ray)
    if fresh is not None:
        _check(set(items) <= fresh.owned and root in fresh.owned)
    else:
        if not is_managed(root):
            actual = _signature(items, controller, mat)
            # An older, already-owned A13 project has no baseline. Compare it
            # with a temporary library append before making any scene change.
            with AppendTransaction(sky.SkyTool().asset_path) as probe:
                reference = _append(probe, controller, mat)
                _check(actual == _signature(reference, controller, mat))
        else:
            _check(_matches_signature(root[_STATE], _signature, items, controller, mat))

    registry = dict(root[REGISTRY].items())
    previous = root.get(_STATE)
    try:
        root[_STATE] = _OFF
        root[REGISTRY] = {key: value for key, value in registry.items() if value not in items}
        # Blender releases the Key with its Mesh and the tree with its Material.
        bpy.data.batch_remove(ids=(ray, items[1], items[3], items[4]))
    except Exception:
        root[REGISTRY] = registry
        if previous is None:
            if _STATE in root:
                del root[_STATE]
        else:
            root[_STATE] = previous
        raise


def sync(scene, root, controller, *, enabled: bool, fresh=None) -> bool:
    """Final structural commit. Caller owns switch values and legacy animation policy.

    Pass fresh only during initial import, after prepare_commit(). A successful
    disable must be followed solely by the caller's pure-Python finalization.
    """
    from . import sky

    ensure_mutation_allowed()
    _check(sky.root_for(scene) == root and sky.controller_for(root) == controller)
    collection, mat, ray = _parts(root, controller)
    if ray is None:
        _check(root.get(_STATE) == _OFF)
        if not enabled:
            return False
        require_no_external_users(scene, root, (collection,))
        _enable(scene, root, controller, collection, mat)
    else:
        _check(root.get(_STATE) != _OFF)
        if enabled:
            return False
        _disable(scene, root, controller, collection, mat, ray, fresh)
    return True


_CURTAIN = "oxal_sky_curtain_contract"


_WARP_IDLE = "oxal_sky_curtain_direct_uv_v1"


def adopt_curtain(scene, root, controller, source, original, stack):
    """Opt an older stock curtain into the bypass only after an explicit policy change."""
    from . import sky_repair

    if _CURTAIN in root or _WARP_IDLE in root:
        return
    current = sky_repair._aurora_carrier(root)
    baseline = sky_repair._aurora_carrier(source)
    if current is None or baseline is None:
        return
    items = _surface(current[1], sky_repair._cloud_clip_group(root))
    require_owned(root, items)
    require_no_external_users(scene, root, items)
    tree = baseline[1].active_material.node_tree
    reference = _surface(baseline[1], tree.nodes[_CLIP].node_tree)
    if (_surface_signature(items, controller, identity=False)
            == _surface_signature(reference, original, identity=False)):
        root[_CURTAIN] = _surface_signature(items, controller)
        stack.callback(root.__delitem__, _CURTAIN)


def warp_enabled(root):
    return not root.get(_WARP_IDLE, False)


def sync_warp(scene, root, controller, *, enabled, fresh=None):
    """Bypass the eight displacement lookups only when the pattern guarantees zero warp."""
    from . import sky, sky_repair

    ensure_mutation_allowed()
    if warp_enabled(root) == enabled or _CURTAIN not in root:
        return False
    _check(sky.root_for(scene) == root and sky.controller_for(root) == controller)
    pair = sky_repair._aurora_carrier(root)
    if pair is None:
        raise ValueError("未找到唯一的极光光幕，保留现有数据")
    items = _surface(pair[1], sky_repair._cloud_clip_group(root))
    require_owned(root, items)
    require_no_external_users(scene, root, items)
    previous = root[_CURTAIN]
    _check(_matches_signature(previous, _surface_signature, items, controller))
    tree = items[2].node_tree
    samples = [tree.nodes.get(f"光帘 · 光柱定位 {i}") for i in range(1, 9)]
    # Only Blender's verified vector passthrough is equivalent to a zero displacement.
    _check(all(n and n.type == "GROUP" and n.node_tree == items[3] and n.mute == enabled
               and len(n.internal_links) == 1 and n.internal_links[0].from_socket == n.inputs[0]
               and n.internal_links[0].to_socket == n.outputs[0] for n in samples))
    with ExitStack() as stack:
        if stream.installed(root):
            stream.switch_warp(items[3], controller, enabled, stack)
        for node in samples:
            stack.callback(setattr, node, "mute", node.mute)
            node.mute = not enabled
        stack.callback(root.__setitem__, _CURTAIN, previous)
        root[_CURTAIN] = _surface_signature(items, controller)
        if enabled:
            del root[_WARP_IDLE]
        else:
            root[_WARP_IDLE] = True
        stack.pop_all()
    return True


def curtain_present(root):
    """A retired curtain keeps its empty owned collection and the shared cloud clip group."""
    return root.get(_CURTAIN) != _OFF


def _surface(obj, clip):
    from . import sky_repair

    _check(obj.type == "MESH" and obj.mode == "OBJECT" and obj.active_material
           and len(obj.material_slots) == 1 and obj.material_slots[0].link == "DATA"
           and not obj.parent and not obj.constraints and not obj.modifiers and not obj.vertex_groups
           and not obj.data.shape_keys and not obj.data.is_editmode)
    mat = obj.active_material
    tree = mat.node_tree
    _check(tree and mat.get(flow.REVISION) == flow.CURRENT and tree.nodes[_CLIP].node_tree == clip)
    warp = tree.nodes["光帘 · 光柱定位 1"].node_tree
    images = {node.image for owner in (tree, warp) for node in owner.nodes if getattr(node, "image", None)}
    _check(len(images) == 2)
    items = obj, obj.data, mat, warp, *sorted(images, key=lambda image: image.name)
    _check(sky_repair._asset_dependencies(obj, (), None) == {*items, clip})
    return items


def _surface_signature(items, controller, *, identity=True, encoding=NATIVE_ENCODING):
    from . import sky_contracts, sky_repair

    obj, mesh, mat, warp, *images = items
    owners = (*items, mat.node_tree)
    for owner in owners:
        animation = getattr(owner, "animation_data", None)
        if animation:
            _check(not animation.action and not animation.nla_tracks and all(
                sky_contracts._identity_mapping(fc) for fc in animation.drivers))
    _check(not mesh.animation_data and not mat.animation_data)
    props: list[object] = [
        sorted((key, sky_contracts._value(value)) for key, value in owner.items()
               if key not in {ASSET_ID, VERSION, INSTANCE, DATA_UID, META, SOURCE_PATH, CACHE_PATH})
        for owner in owners
    ]
    props.extend(stream.signature(mat.node_tree, controller, stream.CURTAIN))
    props.extend(stream.signature(warp, controller, stream.WARP,
                                  active=not mat.node_tree.nodes["光帘 · 光柱定位 1"].mute))
    return sky_repair._v6_contract((
        [(item.name, item.get(DATA_UID)) for item in items] if identity else None,
        sky_contracts.fingerprint(obj, controller, encoding=encoding),
        sky_contracts._drivers(obj, {controller: "CONTROLLER"}, dump_expression=encoding.expression),
        props, tuple(mat.diffuse_color), tuple(obj.color), obj.display_type, obj.hide_select,
        obj.visible_camera, obj.visible_shadow, obj.visible_diffuse, obj.visible_glossy,
        obj.visible_transmission, obj.visible_volume_scatter, obj.is_holdout, obj.is_shadow_catcher,
        [image.alpha_mode for image in images],
        sorted((node.name, node.mute, node.label, getattr(node, "noise_type", None))
               for tree in (mat.node_tree, warp) for node in tree.nodes if not is_layout_frame(node)),
        sorted((link.from_node.name, link.to_node.name, link.is_muted)
               for tree in (mat.node_tree, warp) for link in tree.links),
        _geometry(mesh, None),
    ))


def _load_surface(transaction, controller, clip):
    from . import sky, sky_repair, sky_schema

    source = transaction.append_collection(sky_repair.AURORA_COLLECTION)
    controls = [x for x in transaction.owned if isinstance(x, bpy.types.Object) and x.get("oxal_sky_controller")]
    surfaces = [obj for obj in source.objects if not obj.get(flow.FILAMENTS)]
    _check(len(controls) == len(surfaces) == 1)
    obj = surfaces[0]
    obj.active_material.node_tree.nodes[_CLIP].node_tree = clip
    items = _surface(obj, clip)
    _check(set(items) <= transaction.owned)
    for item in items:
        for target in sky_repair._curve_targets(item):
            if target.id == controls[0]:
                target.id = controller
                if not sky_schema.is_grouped_controller(controller):
                    target.data_path = sky_schema.remap_controller_path(target.data_path, to_legacy=True)
            else:
                _check(target.id in items or target.id is None)
    sky._audit_drivers(items)
    transaction.remove(transaction.owned - set(items))
    return items


def _checked_surface(scene, root, group, carrier, clip, ray=None):
    items = _surface(carrier, clip)
    require_owned(root, items)
    require_no_external_users(scene, root, (group, *items))
    _check(tuple(carrier.users_collection) == (group,))
    users = bpy.data.user_map(subset=items)
    for item in items:
        allowed = {root, *items}
        if item == carrier:
            allowed.update((group, scene))
        if item == items[2] and ray is not None:
            allowed.add(ray)
        _check(not (users.get(item, set()) - allowed) and only_registry_uses(root, item)
               and not (item.library or item.override_library or item.use_fake_user))
    return items


def _attach_surface(items, controller, stack, *, warp):
    stream.attach(items[2].node_tree, controller, stream.CURTAIN, stack)
    stream.attach(items[3], controller, stream.WARP, stack, active=warp)


def install_stream(scene, root, controller, stack):
    """Verify both signatures before touching the surface or its dependent filaments."""
    from . import sky_repair

    if not curtain_present(root):
        groups = [g for g in root.children if g.name.split(".")[0] == sky_repair.AURORA_COLLECTION]
        _check(len(groups) == 1 and not groups[0].children and not groups[0].objects
               and root.get(_STATE) == _OFF and warp_enabled(root))
        require_owned(root, groups)
        return
    group, mat, ray = _parts(root, controller)
    carrier = next(obj for obj in group.objects if obj != ray)
    items = _checked_surface(scene, root, group, carrier, sky_repair._cloud_clip_group(root), ray)
    _check(_matches_signature(root.get(_CURTAIN), _surface_signature, items, controller))
    _check(all(mat.node_tree.nodes[f"光帘 · 光柱定位 {i}"].mute != warp_enabled(root)
               for i in range(1, 9)))
    rays = None
    if ray is None:
        _check(root.get(_STATE) == _OFF)
    else:
        rays = _checked_filaments(scene, root, group, mat, ray)
        _check(_matches_signature(root.get(_STATE), _signature, rays, controller, mat))
    _attach_surface(items, controller, stack, warp=warp_enabled(root))
    if rays:
        stream.bind_filaments(ray, mat, controller, stack)
        stack.callback(root.__setitem__, _STATE, root[_STATE])
        root[_STATE] = _signature(rays, controller, mat)
    stack.callback(root.__setitem__, _CURTAIN, root[_CURTAIN])
    root[_CURTAIN] = _surface_signature(items, controller)


def sync_curtain(scene, root, controller, *, enabled, fresh=None):
    """Unload the private main surface only after its optional filaments have gone."""
    from . import sky, sky_repair

    ensure_mutation_allowed()
    _check(sky.root_for(scene) == root and sky.controller_for(root) == controller)
    if enabled == curtain_present(root):
        return False
    collections = [x for x in root.children if x.name.split(".")[0] == sky_repair.AURORA_COLLECTION]
    _check(len(collections) == 1 and not collections[0].children and root.get(_STATE) == _OFF)
    group = collections[0]
    clip = sky_repair._cloud_clip_group(root)
    require_owned(root, (controller, group, clip))
    registry = dict(root[REGISTRY].items())
    if enabled:
        _check(not group.objects)
        require_no_external_users(scene, root, (group,))
        with AppendTransaction(sky.SkyTool().asset_path) as transaction, ExitStack() as stack:
            items = _load_surface(transaction, controller, clip)
            for item in items:
                item[ASSET_ID], item[VERSION], item[INSTANCE] = sky.RESOURCE_ID, root[VERSION], root[INSTANCE]
            transaction.prepare_commit()
            if stream.installed(root):
                _attach_surface(items, controller, stack, warp=True)
            try:
                group.objects.link(items[0])
                seal_owned(root, items, scene=scene)
                root[_CURTAIN] = _surface_signature(items, controller)
            except Exception:
                root[REGISTRY] = registry
                raise
            transaction.finish_commit()
            stack.pop_all()
        return True
    _check(len(group.objects) == 1)
    items = _checked_surface(scene, root, group, group.objects[0], clip)
    previous = root.get(_CURTAIN)
    if fresh is not None:
        _check(set(items) <= fresh.owned)
    elif previous is None:
        with AppendTransaction(sky.SkyTool().asset_path) as probe:
            reference = _load_surface(probe, controller, clip)
            _check(_surface_signature(items, controller, identity=False)
                   == _surface_signature(reference, controller, identity=False))
    else:
        _check(_matches_signature(previous, _surface_signature, items, controller))
    with ExitStack() as stack:
        if stream.installed(root):
            stream.detach(items[2].node_tree, controller, stream.CURTAIN, stack)
            stream.detach(items[3], controller, stream.WARP, stack)
        if previous is not None:
            stack.callback(root.__setitem__, _CURTAIN, previous)
        root[_CURTAIN] = _OFF
        if previous is None:
            stack.callback(root.__delitem__, _CURTAIN)
        stack.callback(root.__setitem__, REGISTRY, registry)
        root[REGISTRY] = {k: v for k, v in registry.items() if v not in items}
        bpy.data.batch_remove(ids=items)
        stack.pop_all()
    return True
