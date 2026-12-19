"""Retire private V7 cloud styles only on explicit structure changes.

Keep both native collections and the common clipping group. Existing skies
without an import-time contract continue to use ordinary collection linking.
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
from ...util.packed_images import CACHE_PATH, SOURCE_PATH
from ...util.resources import ASSET_ID, INSTANCE, VERSION, AppendTransaction
from . import sky_beams, sky_contracts, sky_repair

_SOURCE = {"2": "OXAL · 方块棉花糖云", "3": "OXAL · 动漫云"}
_STATE = "oxal_sky_cloud_style_contract_"
_OFF = "off"
_CLIP = "OXAL Cloud View Clipping"


def _check(condition):
    if not condition:
        raise ValueError("天空云样式来源、依赖或私有绑定已改变，保留原数据")


def _parts(group, key, clip):
    _check(not group.children and len(group.objects) == 3)
    meshes = [obj for obj in group.objects if obj.type == "MESH"]
    _check(len(meshes) == int(key) - 1)
    for obj in meshes:
        _check(len(obj.material_slots) == 1 and obj.active_material and obj.active_material.node_tree)
        node = obj.active_material.node_tree.nodes.get(_CLIP)
        _check(node and node.type == "GROUP" and node.node_tree == clip)
    items = sky_repair._asset_dependencies(group, (), None, (group,)) - {group, clip}
    _check(len(items) == (15 if key == "2" else 10))
    return items


def _private(scene, root, group, items):
    """No internal reference other than the exact registry may survive retirement."""
    require_owned(root, (group, *items))
    require_no_external_users(scene, root, (group, *items))
    users = bpy.data.user_map(subset=items)
    for item in items:
        allowed = {root, *items}
        if isinstance(item, bpy.types.Object):
            _check(tuple(item.users_collection) == (group,) and item.mode == "OBJECT")
            allowed.update((group, scene))
        _check(not (users.get(item, set()) - allowed) and sky_contracts.only_registry_uses(root, item)
               and not (item.library or item.override_library or item.use_fake_user or item.asset_data))


def _signature(group, items, refs, *, template=False):
    """Include user edits outside the existing geometry/shader/driver contract."""
    records = []
    excluded = {META, SOURCE_PATH, CACHE_PATH}
    if template:
        excluded.update((DATA_UID, ASSET_ID, VERSION, INSTANCE))

    def identity(block):
        if block is None:
            return ""
        return sky_repair._cloud_role_name(block) if template else block.name

    for item in items:
        record = ["" if template else item[DATA_UID], identity(item), item.id_type]
        for owner in (item, getattr(item, "node_tree", None)):
            if owner is None:
                continue
            animation = getattr(owner, "animation_data", None)
            driven = set()
            if animation:
                _check(not animation.action and not animation.nla_tracks)
                for curve in animation.drivers:
                    _check(sky_contracts._identity_mapping(curve) and not curve.lock)
                    driven.add(curve.data_path)
            record.append(sorted((name, sky_contracts._value(value)) for name, value in owner.items()
                                 if name not in excluded
                                 and f'["{name}"]' not in driven))
            if isinstance(owner, bpy.types.NodeTree):
                record.append(sorted(
                    (n.name, n.label, n.mute, getattr(n, "noise_type", None), getattr(n, "normalize", None),
                     identity(getattr(n, "node_tree", None)), identity(getattr(n, "image", None)),
                     sky_contracts._value(n.location), n.width, n.hide, n.use_custom_color, sky_contracts._value(n.color))
                    for n in owner.nodes if not is_layout_frame(n)
                ))
                record.append(sorted((getattr(link.from_node, "name", ""), getattr(link.to_node, "name", ""), link.is_muted)
                                     for link in owner.links))
        if isinstance(item, bpy.types.Mesh):
            _check(not item.is_editmode and not item.shape_keys)
            record.append(sky_beams._geometry(item, None))
        elif isinstance(item, bpy.types.Object):
            _check(not item.vertex_groups and not item.instance_collection)
            record.extend((tuple(item.color), item.display_type, item.show_in_front, item.hide_select,
                           item.is_holdout, item.is_shadow_catcher))
        elif isinstance(item, bpy.types.Material):
            record.append(tuple(item.diffuse_color))
        elif isinstance(item, bpy.types.Image):
            record.append(item.alpha_mode)
        records.append(record)
    records.sort(key=repr)
    return sky_repair._v6_contract((records, sky_repair._v7_effect_contract([group], *refs, compact=True)))


def adopt(scene, root, controller, reference, source_refs, stack):
    """Opt in each unmodified old style separately. Preserve customized layers."""
    from . import sky

    sun, _, moon = sky_repair._orbit_lights(root, sky_repair.roles_for(root, controller))
    refs = controller, sun, moon
    clip, original_clip = sky_repair._cloud_clip_group(root), sky_repair._cloud_clip_group(reference)
    for key in _SOURCE:
        field = _STATE + key
        if field in root:
            continue
        try:
            group = root[sky.STYLE_COLLECTIONS][key]
            source = reference[sky.STYLE_COLLECTIONS][key]
            items = _parts(group, key, clip)
            _private(scene, root, group, items)
            originals = _parts(source, key, original_clip)
            _check(_signature(group, items, refs, template=True)
                   == _signature(source, originals, source_refs, template=True))
            digest = _signature(group, items, refs)
        except (AttributeError, KeyError, TypeError, ValueError, SyntaxError):
            continue
        root[field] = group[DATA_UID] + ":" + digest
        stack.callback(_restore, root, field, None)


def _append(scene, root, group, key, refs, clip, resources, stack):
    from . import sky

    _check(not group.objects and not group.children)
    require_no_external_users(scene, root, (group,))
    transaction = resources.enter_context(AppendTransaction(sky.SkyTool().asset_path))
    source = transaction.append_collection(_SOURCE[key])
    _check(source in transaction.owned and source.get(sky.CLOUD_VIEW_REVISION) == sky.CLOUD_VIEW_REVISIONS[key])
    objects = tuple(source.objects)
    for obj in objects:
        if obj.type == "MESH":
            node = obj.active_material.node_tree.nodes[_CLIP]
            _check(node.node_tree in transaction.owned)
            node.node_tree = clip
    items = _parts(source, key, clip)
    _check(items <= transaction.owned)
    controller, sun, moon = refs
    # Names apply only to immutable source entries. Scene roles are exact IDs.
    lights = {"Sun_Light": sun, "月光": moon}
    external = set()
    for item in items:
        for target in sky_repair._curve_targets(item):
            original = target.id
            if original is None or original in items:
                continue
            _check(original in transaction.owned and isinstance(original, bpy.types.Object))
            if original.get("oxal_sky_controller"):
                target.id = controller
            else:
                role = sky_repair._cloud_role_name(original)
                _check(original.type == "LIGHT" and role in lights)
                target.id = lights[role]
            external.add(target.id)
    _check(external == ({controller, sun, moon} if key == "2" else {controller, sun}))
    sky._audit_drivers(items)
    transaction.remove(transaction.owned - items)
    for item in items:
        item[ASSET_ID], item[VERSION], item[INSTANCE] = sky.RESOURCE_ID, root[VERSION], root[INSTANCE]
    transaction.prepare_commit()
    for obj in objects:
        group.objects.link(obj)
    stack.callback(root.__setitem__, REGISTRY, dict(root[REGISTRY].items()))
    seal_owned(root, items, scene=scene)
    return transaction, items


def _restore(root, field, previous):
    if previous is None:
        if field in root:
            del root[field]
    else:
        root[field] = previous


def _noop():
    pass


def sync(scene, root, controller, stack: ExitStack, *, fresh=None):
    """Return a finalizer to call after evaluation, immediately before pop_all()."""
    from . import sky

    ensure_mutation_allowed()
    if fresh is None and not any(_STATE + k in root for k in _SOURCE):
        return _noop
    if sky.cloud_materials_need_upgrade(root):
        return _noop
    work = []
    for key in _SOURCE:
        group = root[sky.STYLE_COLLECTIONS][key]
        field = _STATE + key
        value = root.get(field)
        active = group in root.children.values()
        if fresh is None:
            if not isinstance(value, str) or not value.startswith(str(group.get(DATA_UID)) + ":"):
                continue
            if active != value.endswith(":" + _OFF):
                continue
        work.append((key, group, field, value, active))
    if not work:
        return _noop
    _check(sky.root_for(scene) == root and sky.controller_for(root) == controller)
    sun, _, moon = sky_repair._orbit_lights(root, sky_repair.roles_for(root, controller))
    refs = controller, sun, moon
    clip = sky_repair._cloud_clip_group(root)
    require_owned(root, (*refs, clip))
    resources = stack.enter_context(ExitStack())
    transactions = []
    inactive = []
    for key, group, field, previous, active in work:
        require_owned(root, (group,))
        _check(not group.library and not group.override_library)
        prefix = group[DATA_UID] + ":"
        stack.callback(_restore, root, field, previous)
        if active:
            if fresh is not None:
                items = _parts(group, key, clip)
                _check({group, *items} <= fresh.owned)
            elif group.objects or group.children:
                # The user populated an empty container. Never take it over.
                del root[field]
                continue
            else:
                transaction, items = _append(scene, root, group, key, refs, clip, resources, stack)
                transactions.append(transaction)
            root[field] = prefix + _signature(group, items, refs)
        else:
            inactive.append((key, group, field, previous, prefix))

    def finish():
        # Validate just before deletion, after the caller's depsgraph update.
        # New external bindings created during evaluation must also survive.
        retire = set()
        for key, group, field, previous, prefix in inactive:
            try:
                items = _parts(group, key, clip)
                _private(scene, root, group, items)
                if fresh is not None:
                    _check({group, *items} <= fresh.owned)
                else:
                    _check(previous == prefix + _signature(group, items, refs))
            except (AttributeError, KeyError, TypeError, ValueError, SyntaxError):
                # Opt out permanently for this collection. Normal native
                # unlinking already happened and preserves all custom content.
                if previous is not None:
                    del root[field]
                continue
            root[field] = prefix + _OFF
            retire.update(items)
        if retire:
            registry = dict(root[REGISTRY].items())
            stack.callback(root.__setitem__, REGISTRY, registry)
            root[REGISTRY] = {k: item for k, item in registry.items() if item not in retire}
            bpy.data.batch_remove(ids=tuple(retire))
        for transaction in transactions:
            transaction.finish_commit()
        resources.close()

    return finish
