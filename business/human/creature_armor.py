"""Route the human armor controls to owned, equipped creature components."""

import math

import bpy

from ...util.animation_edit import require_property_edit
from ...util.ownership import require_no_external_users, require_owned
from ..asset import creature_parts, creatures
from ..asset.asset_geometry import Creation
from ..enchantment import enchantment
from .human_armor import prepare_controls
from .human_compat import _ARMOR, _selector
from .human_state import PARAMETERS, PARTS


def selected(context):
    obj = context.view_layer.objects.active
    root = creatures.selected_instance(context.scene, (obj,)) if obj and obj.select_get() else None
    if root and root.get("blockloom_parts_version") and root[creatures.RIG].get("oxal_humanoid_armor_supported"):
        return root
    return None


def _members(root, target):
    for group in root.children:
        token = group.get(creature_parts.COMPONENT, "")
        if ((token in creature_parts.ARMOR or token in {"CHEST_PLAYER", "CHEST_FOLDED"})
                and target in {"ALL", token.split("_", 1)[0]}):
            yield from (obj for obj in group.objects if obj.type == "MESH")


def _apply_settings(materials, values):
    if not isinstance(values, dict) or set(values) != set(_ARMOR):
        raise ValueError("生物盔甲材质参数无效")
    for field, value in values.items():
        _, default, low, high = PARAMETERS["head_" + field]
        if isinstance(default, tuple):
            valid = (isinstance(value, (tuple, list)) and len(value) == len(default)
                     and all(isinstance(c, (float, int)) and math.isfinite(c) and low <= c <= high for c in value))
        else:
            valid = type(value) is int and low <= value <= high
        if not valid:
            raise ValueError("生物盔甲材质参数超出范围：" + field)
    updates = []
    for material in materials:
        selector = _selector(material)
        if selector is None:
            raise ValueError("生物盔甲材质缺少选择器：" + material.name)
        for field, label in _ARMOR.items():
            socket = selector.inputs[label]
            if socket.is_linked:
                raise ValueError("生物盔甲材质选择器输入已连接：" + material.name)
            require_property_edit(material.node_tree, socket.path_from_id("default_value"))
            before = socket.default_value
            updates.append((socket, tuple(before) if hasattr(before, "__len__") else before, values[field]))
    with Creation() as transaction:
        for socket, before, value in updates:
            transaction.on_rollback(lambda s=socket, v=before: setattr(s, "default_value", v))
            socket.default_value = value
        transaction.commit()


def execute(scene, options):
    root = creatures.find_instance(scene, str(options.get("instance_id", "")))
    rig = root[creatures.RIG]
    require_owned(root, (rig, rig.data))
    target, action = options.get("target"), options.get("operation")
    if (not root.get("blockloom_parts_version") or not rig.get("oxal_humanoid_armor_supported")
            or target not in ("ALL", *(part.upper() for part in PARTS))):
        raise ValueError("所选生物或盔甲部位无效")
    if action in {"armor_enable", "armor_disable"}:
        creature_parts.apply_option(scene, root, rig, "armor_" + target, action == "armor_enable")
        return "已更新所选生物盔甲部位"
    members = tuple(_members(root, target))
    slots = tuple(slot for obj in members for slot in obj.material_slots if slot.material)
    materials = {slot.material for slot in slots}
    if not materials:
        raise ValueError("请先添加所选生物的盔甲")
    require_owned(root, (*members, *(obj.data for obj in members), *materials))
    require_no_external_users(scene, root, materials)
    if action == "armor_apply":
        other_users = {value for obj in root.all_objects if obj.type == "MESH" and obj not in members
                       for value in (obj, obj.data)}
        users = bpy.data.user_map(subset=tuple(materials))
        if any(refs & other_users for refs in users.values()):
            raise ValueError("所选盔甲和其它部位共用材质，请先独立材质")
        _apply_settings(materials, options.get("values"))
        return "已应用所选生物盔甲材质与纹饰"
    if action not in {"armor_enchant", "armor_unenchant"}:
        raise ValueError("未知生物盔甲操作")
    with Creation() as transaction:
        transaction.owner = root
        if action == "armor_enchant":
            prepare_controls(transaction, root, (rig,))
            replacements = {m: enchantment.apply(transaction, rig, m, geometry_kind="ARMOR", scene=scene)
                            for m in materials}
        else:
            replacements = {m: enchantment.remove(transaction, rig, m) for m in materials}
        for slot in slots:
            old = slot.material
            if replacements[old] != old:
                transaction.on_rollback(lambda s=slot, m=old: setattr(s, "material", m))
                slot.material = replacements[old]
        transaction.commit(root)
    return "已更新所选生物盔甲附魔"
