"""Explicit ACTIVATE_EXISTING switches for the two bundled v7 fog volumes.

Each slot owns one Object, Mesh and Material in the sky's volume collection.
The World, controller and both cloud light links remain instance references.
"""

from contextlib import ExitStack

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
from ...util.resources import ASSET_ID, INSTANCE, VERSION, AppendTransaction
from . import sky_contracts, sky_repair, sky_schema
from . import sky_material_stream as stream

_COLLECTION = "OXAL · 体积雾"
_ROLES = dict(zip(("fog_enabled", "tyndall_enabled"), sky_repair.FOG_MATERIALS, strict=True))
_STATE = {key: "oxal_sky_volume_" + key for key in _ROLES}


def _check(ok):
    if not ok:
        raise ValueError("体积雾已自定义、共享或来源不明，保留现有数据")


def is_managed(root, key):
    return _STATE[key] in root


def _matches(name, role):
    return name == role or (name.startswith(role + ".") and name[len(role) + 1:].isdigit())


def _candidates(collection, key):
    return [obj for obj in collection.objects if obj.type == "MESH" and obj.active_material
            and _matches(obj.active_material.name, _ROLES[key])]


def present(root, key):
    return any(_candidates(group, key) for group in root.children if _matches(group.name, _COLLECTION))


def _groups(root, controller):
    from . import sky

    layers = {part["collection"] for part in root[sky.CLOUD_TEMPLATES].values()}
    clouds = [group for group in root.children if set(group.children) == layers]
    fog = [group for group in root.children if _matches(group.name, _COLLECTION)]
    _check(len(layers) == 2 and len(clouds) == len(fog) == 1 and not fog[0].children)
    members = (root, controller, fog[0], clouds[0], *layers)
    require_owned(root, members)
    _check(not any(item.library or item.override_library for item in members))
    return fog[0], clouds[0]


def _private(obj, clouds):
    _check(obj.type == "MESH" and obj.mode == "OBJECT" and len(obj.material_slots) == 1
           and obj.material_slots[0].link == "DATA" and obj.active_material
           and obj.active_material.node_tree and not obj.parent and not obj.vertex_groups
           and obj.light_linking.receiver_collection == obj.light_linking.blocker_collection == clouds)
    items = obj, obj.data, obj.active_material
    _check(sky_repair._asset_dependencies(obj, (), None) == set(items))
    return items


def _properties(value):
    if isinstance(value, bpy.types.ID):
        raise TypeError("体积雾包含额外数据引用，保留现有数据")
    if hasattr(value, "items"):
        return sorted((k, _properties(v)) for k, v in value.items())
    return sky_contracts._value(value)


def _signature(items, controller, *, encoding=sky_contracts.NATIVE_ENCODING):
    """Extend the sky fingerprint to include visibility F-curves and custom data."""
    obj, mesh, material = items
    tree = material.node_tree
    props = []
    for item in (*items, tree):
        animation = item.animation_data
        if animation:
            _check(not animation.action and not animation.nla_tracks)
            for curve in animation.drivers:
                _check(sky_contracts._identity_mapping(curve))
                _check(not any(t.use_fallback_value for v in curve.driver.variables for t in v.targets))
        props.append(sorted((k, _properties(v)) for k, v in item.items()
                            if k not in {ASSET_ID, VERSION, INSTANCE, DATA_UID, META}))
    _check(not mesh.animation_data and not material.animation_data)
    for channel in stream.FOG.values():
        props.extend(stream.signature(tree, controller, channel))
    nodes = sorted((n.name, n.label, n.mute, getattr(n, "noise_dimensions", None),
                    getattr(n, "noise_type", None), getattr(n, "normalize", None), _properties(n))
                   for n in tree.nodes if not is_layout_frame(n))
    return sky_repair._v6_contract((
        sky_contracts.fingerprint(obj, controller, encoding=encoding),
        sky_contracts._drivers(obj, {controller: "CONTROLLER"}, dump_expression=encoding.expression),
        props, nodes, sorted((link.from_node.name, link.to_node.name, link.is_muted) for link in tree.links),
        tuple(material.diffuse_color), tuple(obj.color), obj.display_type, obj.hide_select,
        obj.visible_camera, obj.visible_shadow, obj.visible_volume_scatter, obj.visible_glossy,
        obj.visible_diffuse, obj.visible_transmission, obj.is_holdout, obj.is_shadow_catcher,
        [tuple(edge.vertices) for edge in mesh.edges],
        sorted((a.name, [v.value for v in a.data]) for a in mesh.attributes
               if a.data_type == "BOOLEAN" and not a.name.startswith(".select")),
        sorted((a.name, a.domain, a.data_type) for a in mesh.attributes if not a.name.startswith(".select")),
    ))


def _record(group, items, controller, *, encoding=sky_contracts.NATIVE_ENCODING):
    return {"group": group[DATA_UID], "object": items[0][DATA_UID],
            "object_name": items[0].name, "mesh_name": items[1].name, "material_name": items[2].name,
            "mesh": items[1][DATA_UID], "material": items[2][DATA_UID],
            "signature": _signature(items, controller, encoding=encoding)}


def _verify(saved, group, items, controller):
    from .sky_beams import _matches_signature

    _check(_matches_signature(saved, _record, group, items, controller))


def install_stream(scene, root, controller, stack):
    group, clouds = _groups(root, controller)
    for key, state in _STATE.items():
        _check(state in root and root[state].get("group") == group[DATA_UID])
        saved = dict(root[state].items())
        found = _candidates(group, key)
        if saved.get("object") == "":
            _check(not found)
            continue
        _check(len(found) == 1)
        items = _checked_items(scene, root, group, clouds, found[0])
        _verify(saved, group, items, controller)
        stream.attach(items[2].node_tree, controller, stream.FOG[key], stack)
        stack.callback(root.__setitem__, state, saved)
        root[state] = _record(group, items, controller)


def stamp(root, controller):
    """Only for a fresh, sealed sky before its first structural switch."""
    ensure_mutation_allowed()
    group, clouds = _groups(root, controller)
    slots = sky_repair._fog_slots(group)
    for key, role in _ROLES.items():
        _check(not is_managed(root, key))
        items = _private(slots[role][0], clouds)
        require_owned(root, items)
        root[_STATE[key]] = _record(group, items, controller)


def _append(transaction, key, controller, clouds):
    from . import sky

    source = transaction.append_collection(_COLLECTION)
    obj = sky_repair._fog_slots(source)[_ROLES[key]][0]
    originals = [item for item in transaction.owned
                 if isinstance(item, bpy.types.Object) and item.get("oxal_sky_controller")]
    _check(len(originals) == 1 and obj in transaction.owned)
    links = obj.light_linking
    _check(links.receiver_collection == links.blocker_collection
           and links.receiver_collection in transaction.owned)
    links.receiver_collection = links.blocker_collection = clouds
    items = _private(obj, clouds)
    _check(set(items) <= transaction.owned)
    for item in items:
        for target in sky_repair._curve_targets(item):
            _check(target.id == originals[0])
            target.id = controller
            if not sky_schema.is_grouped_controller(controller):
                target.data_path = sky_schema.remap_controller_path(target.data_path, to_legacy=True)
            controller.path_resolve(target.data_path)
    sky._audit_drivers(items)
    transaction.remove(transaction.owned - set(items))
    return items


def _enable(scene, root, controller, key, group, clouds):
    from . import sky

    saved = root[_STATE[key]]
    names = (saved["object_name"], saved["mesh_name"], saved["material_name"])
    for data, name in zip((bpy.data.objects, bpy.data.meshes, bpy.data.materials), names, strict=True):
        if data.get(name) is not None:
            raise ValueError(f"体积雾原名称已被占用，保留现有数据：{name}")
    registry = dict(root[REGISTRY].items())
    with AppendTransaction(sky.SkyTool().asset_path) as transaction, ExitStack() as stack:
        items = _append(transaction, key, controller, clouds)
        for item, name in zip(items, names, strict=True):
            item.name = name
            _check(item.name == name)
            item[ASSET_ID], item[VERSION], item[INSTANCE] = sky.RESOURCE_ID, root[VERSION], root[INSTANCE]
        transaction.prepare_commit()
        if stream.installed(root):
            stream.attach(items[2].node_tree, controller, stream.FOG[key], stack)
        try:
            group.objects.link(items[0])
            seal_owned(root, items, scene=scene)
            root[_STATE[key]] = _record(group, items, controller)
        except Exception:
            root[REGISTRY] = registry
            raise
        transaction.finish_commit()
        stack.pop_all()


def _checked_items(scene, root, group, clouds, obj):
    items = _private(obj, clouds)
    require_owned(root, items)
    _check(not any(item.library or item.override_library or item.use_fake_user for item in items))
    _check(tuple(obj.users_collection) == (group,))
    require_no_external_users(scene, root, (group, *items))
    users = bpy.data.user_map(subset=items)
    for item, parent in zip(items, (group, obj, obj.data), strict=True):
        allowed = {root, parent}
        if item == obj:
            allowed.add(scene)
        _check(not (users.get(item, set()) - allowed) and sky_contracts.only_registry_uses(root, item)
               and parent.user_of_id(item) == 1)
    return items


def _disable(scene, root, controller, key, group, clouds, obj, fresh):
    from . import sky

    items = _checked_items(scene, root, group, clouds, obj)
    state = _STATE[key]
    previous = dict(root[state].items()) if state in root else None
    if previous is not None:
        _verify(previous, group, items, controller)
    elif fresh is not None:
        _check({root, *items} <= fresh.owned)
    else:
        with AppendTransaction(sky.SkyTool().asset_path) as probe:
            reference = _append(probe, key, controller, clouds)
            for item, template in zip(items, reference, strict=True):
                _check(sky_repair._cloud_role_name(item) == sky_repair._cloud_role_name(template))
            _check(_signature(items, controller) == _signature(reference, controller))

    registry = dict(root[REGISTRY].items())
    with ExitStack() as stack:
        if stream.installed(root):
            stream.detach(items[2].node_tree, controller, stream.FOG[key], stack)
        if previous is not None:
            stack.callback(root.__setitem__, state, previous)
        root[state] = {"group": group[DATA_UID], "object": "", "object_name": obj.name,
                       "mesh_name": items[1].name, "material_name": items[2].name}
        if previous is None:
            stack.callback(root.__delitem__, state)
        stack.callback(root.__setitem__, REGISTRY, registry)
        root[REGISTRY] = {k: v for k, v in registry.items() if v not in items}
        bpy.data.batch_remove(ids=items)
        stack.pop_all()


def sync(scene, root, controller, key, *, enabled: bool, fresh=None) -> bool:
    """Run last, after the caller checks switch animation and writes the input."""
    from . import sky

    ensure_mutation_allowed()
    _check(sky.root_for(scene) == root and sky.controller_for(root) == controller)
    group, clouds = _groups(root, controller)
    found = _candidates(group, key)
    saved = root.get(_STATE[key])
    if saved is not None:
        _check(saved["group"] == group[DATA_UID])
        if not saved["object"]:
            _check(not found)
            if not enabled:
                return False
            require_no_external_users(scene, root, (group,))
            _enable(scene, root, controller, key, group, clouds)
            return True
        _check(len(found) == 1 and found[0].get(DATA_UID) == saved["object"])
        require_owned(root, found)
    _check(len(found) == 1)
    if enabled:
        return False
    _disable(scene, root, controller, key, group, clouds, found[0], fresh)
    return True
