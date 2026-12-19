"""Retire a single generated slot relationship without replacing any old IDs."""

import json

import bpy

from ...util import drivers
from ...util.ownership import owned_ids, require_owned
from ...util.resources import INSTANCE
from ..asset import asset_contracts, asset_removal, asset_rigs, assets
from ..asset.asset_rebuild import _animated_channels
from .inventory_projection import HELD_FIT, TRIDENT_HELD_FIT
from .inventory_slots import ACTIVE, ANCHOR, HOST, RIG, SLOT, visibility_driver

_REFS = "oxal_mc_studio_contract_refs"
_VISIBILITY = ("hide_viewport", "hide_render")


def _check(condition):
    if not condition:
        raise ValueError("原物品栏绑定不唯一或已修改，保留现状，未替换")


def _check_animation(owner, paths, *, generated=False):
    _check(owner.is_editable and not owner.library and not owner.override_library)
    _check(not any(path.startswith(paths) for path, _ in _animated_channels(owner)))
    if not generated and owner.animation_data:
        _check(not any(curve.data_path.startswith(paths) for curve in owner.animation_data.drivers))


def _check_driver(record, expected):
    _, index, kind, expression, variables = record
    _check(index == 0 and kind == "SCRIPTED" and expression == expected[0])
    _check(len(variables) == len(expected[1]))
    for (name, kind, targets), (key, owner, path) in zip(variables, expected[1], strict=True):
        _check(name == key and kind == "SINGLE_PROP" and len(targets) == 1)
        target = targets[0]
        _check(target["id"] == owner and target["data_path"] == path and not target.get("use_fallback_value"))


def _anchor(root, target, pivot, gui):
    if pivot is None or pivot.type != "EMPTY":
        raise ValueError("格子资产缺少原生表示，未替换")
    _check(pivot.get("oxal_mc_studio_representation") == ("GUI" if gui else "HELD"))
    frame = pivot.parent
    if frame is None or frame.type != "EMPTY" or frame.parent != root:
        raise ValueError("格子资产的锚点已变化，未替换")
    require_owned(root, (frame, pivot))
    _check(len(frame.constraints) == 1)
    constraint = frame.constraints[0]
    _check(constraint.name == ANCHOR and constraint.type == "COPY_TRANSFORMS"
           and constraint.target == target.rig and constraint.subtarget == (target.gui_bone if gui else target.hand_bone)
           and constraint.owner_space == constraint.target_space == "WORLD"
           and constraint.mix_mode == "REPLACE" and not constraint.remove_target_shear
           and not constraint.mute and constraint.influence == 1 and constraint.head_tail == 0)
    _check_animation(frame, (constraint.path_from_id(),))
    return constraint


def _depth(root, target, held, meshes):
    """Match the shared HUD modifier, its two Object Info inputs and native drivers."""
    camera = target.root.get("独立物品栏相机")
    if camera is None or camera.type != "CAMERA" or root.get("oxal_inventory_held_projection") != 2:
        raise ValueError("持物的相机或深度分层版本不匹配，未替换")
    require_owned(target.root, (camera, camera.data))
    bounds = [obj for obj in held.children if obj.get("oxal_inventory_depth_bounds")]
    _check(len(bounds) == 1 and bounds[0].type == "MESH")
    require_owned(root, (bounds[0], bounds[0].data))
    modifiers = []
    for obj in meshes:
        modifier = obj.modifiers.get("原生HUD前后层级")
        if modifier is None or modifier.type != "NODES" or modifier.node_group is None:
            raise ValueError("持物的深度分层修改器已变化，未替换")
        _check_animation(obj, (modifier.path_from_id(),))
        modifiers.append(modifier)
    group = modifiers[0].node_group
    require_owned(root, (group,))
    _check(all(modifier.node_group == group for modifier in modifiers))
    infos = [node for node in group.nodes if node.bl_idname == "GeometryNodeObjectInfo"]
    _check(len(infos) == 2 and all(node.transform_space == "RELATIVE" for node in infos))
    sockets = [node.inputs["Object"] for node in infos]
    _check({socket.default_value for socket in sockets} == {camera, bounds[0]}
           and not any(socket.is_linked for socket in sockets))
    camera_input = next(socket for socket in sockets if socket.default_value == camera)
    state = target.rig.data
    expected = {"depth+.002": [("depth", state, '["HUD有效深度"]')]}
    if held.get(HELD_FIT) == TRIDENT_HELD_FIT:
        height = ("h", state, '["投影高度"]')
        expected[".5*d/max(h,.00001)"] = [("d", state, '["HUD有效深度"]'), height]
        expected[".75-.5*abs(shift)*max(w/max(h,.00001),1)"] = [
            ("shift", camera.data, "shift_y"), ("w", state, '["投影宽度"]'), height]
    paths = tuple(node.outputs[0].path_from_id("default_value") for node in group.nodes if node.type == "VALUE")
    records = asset_rigs.driver_records(group)
    _check(len(paths) == len(records) == len(expected) and {row[0] for row in records} == set(paths))
    _check_animation(group, paths, generated=True)
    _check(not any(curve.mute for curve in group.animation_data.drivers))
    for record in records:
        expression = record[3]
        _check(expression in expected)
        _check_driver(record, (expression, expected.pop(expression)))
    return group, paths, camera_input, modifiers


def _contract(root, target, meshes):
    """Subtract only verified visibility channels. Never re-sign edited meshes."""
    _check(asset_contracts.PROPERTY in root and _REFS in root)
    contract = json.loads(root[asset_contracts.PROPERTY])
    references = dict(root[_REFS].items())
    tokens = {value: key for key, value in references.items()}
    _check(len(tokens) == len(references) and target.rig in tokens)
    expected = {}
    for obj, gui in meshes.items():
        _check_animation(obj, _VISIBILITY, generated=True)
        spec = visibility_driver(target, root, gui)
        rows = [record for record in asset_rigs.driver_records(obj) if record[0] in _VISIBILITY]
        _check(len(rows) == 2 and {record[0] for record in rows} == set(_VISIBILITY))
        _check(not any(curve.mute for curve in obj.animation_data.drivers if curve.data_path in _VISIBILITY))
        for row in rows:
            _check_driver(row, spec)
            for _, _, targets in row[4]:
                for entry in targets:
                    entry["id"] = "SELF" if entry["id"] == root else tokens[entry["id"]]
        expected[tokens[obj]] = json.loads(json.dumps(sorted(rows)))
    remaining = []
    for encoded in contract["child_drivers"]:
        owner, records = json.loads(encoded)
        if owner in expected:
            _check(sorted(row for row in records if row[0] in _VISIBILITY) == expected.pop(owner))
            records = [row for row in records if row[0] not in _VISIBILITY]
        if records:
            remaining.append(json.dumps((owner, records), sort_keys=True))
    _check(not expected)
    contract["child_drivers"] = sorted(remaining)
    del references[tokens[target.rig]]
    return json.dumps(contract, sort_keys=True, separators=(",", ":")), references


def _set(transaction, owner, field, value):
    before = getattr(owner, field)
    transaction.on_rollback(lambda: setattr(owner, field, before))
    setattr(owner, field, value)


def _remove_drivers(transaction, owner, paths):
    before = drivers.capture(owner)
    transaction.on_rollback(lambda: drivers.restore(owner, before))
    for path in paths:
        _check(owner.driver_remove(path))


def prepare_detach(transaction, scene, root, target):
    """Check exact ownership and conflicts before the incoming slot is published."""
    _check(assets.find_root(scene, root.get(INSTANCE)) == root)
    _check(root.get(HOST) == target.root and root.get(RIG) == target.rig and root.get(SLOT) == target.slot
           and root.get(ACTIVE) and root.get("oxal_inventory_binding_schema") == 1
           and root.get("oxal_mc_studio_presentation_context") == "slot")
    # Reuse the library's exact external-user and category checks, never remove().
    asset_removal.plan(scene, root)
    domain = {root, *owned_ids(root)}
    require_owned(root, domain)
    domain.update(item for owner in tuple(domain) for key in ("node_tree", "shape_keys")
                  if (item := getattr(owner, key, None)) is not None)
    _check_animation(root, tuple('["' + key + '"]' for key in (ACTIVE, HOST, RIG, SLOT)))
    gui, held = root.get("oxal_inventory_gui"), root.get("oxal_inventory_held")
    _check((held is not None) == (target.view_mode == "FIRST_PERSON"))
    anchors = []
    meshes = {}
    depth = None
    for pivot, icon in ((gui, True), (held, False)):
        if not icon and pivot is None:
            continue
        anchors.append(_anchor(root, target, pivot, icon))
        parts = tuple(obj for obj in pivot.children_recursive if obj.type == "MESH"
                      and not obj.get("oxal_inventory_depth_bounds"))
        _check(parts and not meshes.keys() & set(parts))
        require_owned(root, parts)
        meshes.update(dict.fromkeys(parts, icon))
        if not icon:
            depth = _depth(root, target, pivot, parts)
    contract, references = _contract(root, target, meshes)

    def detach():
        before = {key: root[key] for key in (ACTIVE, HOST, RIG, SLOT, asset_contracts.PROPERTY)}
        before[_REFS] = dict(root[_REFS].items())

        def restore():
            for key, value in before.items():
                root[key] = value
            root.update_tag()

        transaction.on_rollback(restore)
        for constraint in anchors:
            _set(transaction, constraint, "mute", True)
            _set(transaction, constraint, "subtarget", "")
            _set(transaction, constraint, "target", None)
        if depth:
            group, paths, camera_input, modifiers = depth
            for modifier in modifiers:
                _set(transaction, modifier, "show_viewport", False)
                _set(transaction, modifier, "show_render", False)
            _set(transaction, camera_input, "default_value", None)
            _remove_drivers(transaction, group, paths)
        for obj in meshes:
            _remove_drivers(transaction, obj, _VISIBILITY)
            for path in _VISIBILITY:
                _set(transaction, obj, path, True)
        root[ACTIVE] = False
        for key in (HOST, RIG, SLOT):
            del root[key]
        root[asset_contracts.PROPERTY], root[_REFS] = contract, references
        root.update_tag()
        # Unknown links, even on a known owner, must survive a refused replacement.
        users = bpy.data.user_map(subset=(target.root, *owned_ids(target.root)))
        if any(domain.intersection(refs) for refs in users.values()):
            raise ValueError("旧资产仍有用户引用指向物品栏，保留绑定，未替换")

    return detach
