"""Replace only the selected creature's actual, independently appended components."""

from array import array
from contextlib import ExitStack
from hashlib import blake2b

import bpy

from ...util.animation_edit import require_property_edit
from ...util.ownership import (
    REGISTRY,
    prune_owned,
    require_no_external_users,
    require_owned,
    seal_owned,
)
from ...util.resources import AppendTransaction

COMPONENT = "blockloom_component"
SOCKET = "blockloom_socket_id"
ARM_SWITCH = "blockloom_native_arm_switch"
ARMOR = {"HEAD", "CHEST", "LEGS", "FEET"}
_ARMOR_UNSUPPORTED = frozenset({
    "enderman", "iron_golem", "snow_golem", "copper_golem", "warden", "creaking", "allay", "vex",
})
MESH_SIGNATURE = "blockloom_mesh_signature"
LEG_ARMOR_MEMBERS = {
    "LEGS": {"盔甲左腿": "L", "盔甲右腿": "R"},
    "FEET": {"盔甲左脚": "L", "盔甲右脚": "R"},
}
_OFFICIAL_LEG_ARMOR_CONSTRAINT = "官方动画腿 · 盔甲跟随"
_OFFICIAL_ARMOR = "官方动画腿 · 腿甲骨架"
_OFFICIAL_WEIGHTS = "blockloom_official_armor_weights"
_NATIVE_LEG_CAGE = "白珀 · 原生关节晶格"
_ARMOR_LATTICE = "腿甲 · 原生晶格"
_BOOT_SHIN = "blockloom_segment_boot_shin"
_MEDIAL_CLEARANCE = "blockloom_medial_leg_clearance"
RIG_FIELDS = {
    "arm_mode": "blockloom_slim",
    "leg_mode": "blockloom_official",
    "player_arms": "oxal_humanoid_player_arms",
    "name": "blockloom_name",
}


def use_double_sided_materials(transaction):
    # Blender 5.x can restore light-probe culling while converting a 4.5 material.
    # Touch only IDs actually created by this library append.
    for material in transaction.owned:
        if isinstance(material, bpy.types.Material):
            material.use_backface_culling = False
            material.use_backface_culling_shadow = False
            material.use_backface_culling_lightprobe_volume = False


def _components(root):
    pairs = [(c[COMPONENT], c) for c in root.children if COMPONENT in c]
    if len(dict(pairs)) != len(pairs):
        raise ValueError("生物实例有重复的部件合集")
    return dict(pairs)


def option_value(root, rig, field):
    parts = _components(root)
    if field == "arm_mode":
        return (
            "SLIM"
            if "SLIM" in parts or ("FOLDED" in parts and rig.get("blockloom_slim"))
            else "WIDE"
        )
    if field == "leg_mode":
        return "OFFICIAL" if "OFFICIAL" in parts else "NORMAL"
    if field == "player_arms":
        if rig.get(ARM_SWITCH):
            return bool(rig[RIG_FIELDS["player_arms"]])
        return "FOLDED" not in parts
    if field == "name":
        return "NAME" in parts
    if field.removeprefix("armor_") in ARMOR and field.startswith("armor_"):
        return field[6:] in parts
    raise ValueError("未知生物部件")


def require_armor_support(root, rig):
    if (root.get("blockloom_creature_key") in _ARMOR_UNSUPPORTED
            or not root.get("blockloom_parts_version") or not rig.get("oxal_humanoid_armor_supported")):
        raise ValueError(f"{root.name}的生物资源未提供兼容的盔甲部件")


def _desired(root, rig, parts, field, value):
    desired = set(parts)
    if field in {"arm_mode", "player_arms"}:
        if field == "player_arms":
            if type(value) is not bool or not rig.get("oxal_humanoid_can_fold"):
                raise ValueError("该生物不支持当前手臂姿势")
            target = option_value(root, rig, "arm_mode") if value else "FOLDED"
        else:
            if value not in ("WIDE", "SLIM"):
                raise ValueError("未知生物手臂宽度")
            target = value
        desired.difference_update(("WIDE", "SLIM", "FOLDED"))
        desired.add(target)
        if rig.get(ARM_SWITCH):
            desired.add("FOLDED")
    elif field == "leg_mode":
        if value not in ("NORMAL", "OFFICIAL"):
            raise ValueError("未知生物腿型")
        desired.difference_update(("NORMAL", "OFFICIAL"))
        desired.add(value)
    elif field == "armor_ALL":
        if type(value) is not bool:
            raise ValueError("请选择添加或移除盔甲")
        if value:
            desired.update(ARMOR)
        else:
            desired.difference_update(ARMOR)
    else:
        token = "NAME" if field == "name" else field.removeprefix("armor_")
        if type(value) is not bool or (
            token != "NAME"
            and (
                field != "armor_" + token
                or token not in ARMOR
            )
        ):
            raise ValueError("不支持给该生物添加所选部件")
        if value:
            desired.add(token)
        else:
            desired.discard(token)
    desired.difference_update(("CHEST_FOLDED", "CHEST_PLAYER"))
    if "CHEST" in desired and rig.get("oxal_humanoid_can_fold"):
        if rig.get(ARM_SWITCH):
            desired.update(("CHEST_FOLDED", "CHEST_PLAYER"))
        else:
            desired.add("CHEST_FOLDED" if "FOLDED" in desired else "CHEST_PLAYER")
    return desired


def mesh_signature(mesh):
    """Fingerprint authored base geometry so replacing a limb cannot discard modelling edits."""
    digest = blake2b(digest_size=16)

    def capture(domain, field, width, kind):
        values = array(kind, [0]) * (len(domain) * width)
        domain.foreach_get(field, values)
        digest.update(values)

    capture(mesh.vertices, "co", 3, "f")
    capture(mesh.loops, "vertex_index", 1, "i")
    capture(mesh.polygons, "loop_start", 1, "i")
    for layer in mesh.uv_layers:
        capture(layer.uv, "vector", 2, "f")
    if mesh.shape_keys:
        for block in mesh.shape_keys.key_blocks:
            digest.update(block.name.encode("utf8"))
            capture(block.data, "co", 3, "f")
    return digest.hexdigest()


def fit_baby_zombie_villager_shoulders(transaction, key, objects):
    """Separate the sleeves from the head's side planes in a raised-arm pose."""
    if key != "baby_zombie_villager":
        return
    for obj in objects:
        if obj.get("oxal_humanoid_part") not in {"base/left_arm", "base/right_arm"}:
            continue
        mesh = obj.data
        if obj not in transaction.owned or not isinstance(mesh, bpy.types.Mesh) or mesh.shape_keys:
            raise ValueError("幼年僵尸村民的袖子网格不符合导入契约")

        x_min = min(v.co.x for v in mesh.vertices)
        x_max = max(v.co.x for v in mesh.vertices)
        z_min = min(v.co.z for v in mesh.vertices)
        z_max = max(v.co.z for v in mesh.vertices)
        width = x_max - x_min
        half_height = (z_max - z_min) / 2
        if width <= 0.002 or half_height <= 0:
            raise ValueError("幼年僵尸村民的袖子尺寸不符合导入契约")

        if mesh not in transaction.owned or mesh.users > 1:
            mesh = mesh.copy()
            transaction.track(mesh)
            obj.data = mesh
        x_center = (x_min + x_max) / 2
        elbow = z_max - half_height
        # Take 0.001 off each side at the shoulder, fading to zero above
        # the elbow. The authored X center, lower arm and UVs stay in place.
        for vertex in mesh.vertices:
            if vertex.co.z > elbow:
                taper = (vertex.co.z - elbow) / half_height
                weight = taper * taper * (3 - 2 * taper)
                vertex.co.x -= (vertex.co.x - x_center) * (0.002 / width) * weight
        mesh.update()
        obj[MESH_SIGNATURE] = mesh_signature(mesh)


def native_villager_leg(obj):
    return (obj.type == "MESH" and obj.get("oxal_humanoid_role") in {"left_leg", "right_leg"}
            and any(group.get(COMPONENT) == "NORMAL" for group in obj.users_collection))


def separate_villager_inner_plane(obj):
    """Inset the shared sagittal plane while keeping the outside of each leg fixed."""
    mesh = obj.data
    if mesh.get(_MEDIAL_CLEARANCE):
        return
    xs = [v.co.x for v in mesh.vertices]
    inner, outer = (min(xs), max(xs)) if obj.get("oxal_humanoid_role") == "left_leg" else (max(xs), min(xs))
    if abs(inner) < 1e-5:
        for vertex in mesh.vertices:
            vertex.co.x = outer + 0.998 * (vertex.co.x - outer)
        mesh.update()
    mesh[_MEDIAL_CLEARANCE] = True


def fit_imported_limbs(transaction, key, objects):
    fit_baby_zombie_villager_shoulders(transaction, key, objects)
    if key != "villager":
        return
    for obj in objects:
        if not native_villager_leg(obj):
            continue
        mesh = obj.data
        if obj not in transaction.owned or mesh.shape_keys:
            raise ValueError("村民原生腿网格不符合导入契约：" + obj.name)
        if mesh not in transaction.owned or mesh.users > 1:
            mesh = mesh.copy()
            transaction.track(mesh)
            obj.data = mesh
        separate_villager_inner_plane(obj)
        obj[MESH_SIGNATURE] = mesh_signature(mesh)


def _component_library(root):
    from . import creatures

    version = root.get("blockloom_creature_version")
    if version in {"0.1.37", "0.1.38", "0.1.39", "0.1.40", "0.1.41", creatures.CREATURE_VERSION}:
        return creatures.LIBRARY
    raise ValueError("该生物由旧资源版本创建，组件库已不再随插件提供；请重新导入生物后再编辑")


def _matches_legacy_helmet(root, rig, obj, signature):
    """Check helmets saved with the stock fingerprint before the plugin pre-cut."""
    from . import creature_head_squish

    if obj.data.get(creature_head_squish._PRECUT_MARK) != creature_head_squish._PRECUT_VERSION:
        return False
    with AppendTransaction(_component_library(root)) as txn:
        group = _append(txn, root, root["blockloom_creature_key"], "HEAD")
        sources = [source for source in group.objects if source.type == "MESH"
                   and source.get("oxal_humanoid_part") == obj.get("oxal_humanoid_part")]
        if len(sources) != 1:
            return False
        source = sources[0]
        if mesh_signature(source.data) != obj.get(MESH_SIGNATURE):
            return False
        # Reuse the instance's rest cage and the stock helmet geometry. The
        # temporary append rolls back on exit and never touches the live helmet.
        creature_head_squish.bind(root, rig, (source,), txn.track, geometry_only=True)
        return mesh_signature(source.data) == signature


def _preflight(scene, root, rig, outgoing):
    groups = {obj: group for group in outgoing for obj in group.objects}
    objects = set(groups)
    if any(
        len(group.objects) != group.get("blockloom_part_count") or group.children
        for group in outgoing
    ):
        raise ValueError("待替换的生物部件合集已修改，请先检查合集成员")
    require_owned(root, (*outgoing, *objects, *(obj.data for obj in objects)))
    require_no_external_users(scene, root, (*outgoing, *objects))
    users = bpy.data.user_map(subset=tuple(objects))
    for obj in objects:
        if set(obj.users_collection) - outgoing or users[obj] - {
            root,
            scene,
            *outgoing,
            *objects,
        }:
            raise ValueError("其它对象或合集仍引用生物部件：" + obj.name)
        for owner in (obj, obj.data, getattr(obj.data, "shape_keys", None)):
            anim = getattr(owner, "animation_data", None)
            if anim and (anim.action or anim.nla_tracks):
                raise ValueError("待替换的部件有独立动画：" + obj.name)
        if obj.type == "MESH":
            signature = mesh_signature(obj.data)
            if obj.get(MESH_SIGNATURE) != signature and not (
                groups[obj].get(COMPONENT) == "HEAD"
                and _matches_legacy_helmet(root, rig, obj, signature)
            ):
                raise ValueError("待替换部件的网格或 UV 已编辑：" + obj.name)
    return objects


def name_component(group):
    labels = {"WIDE": "四格手臂", "SLIM": "三格手臂", "FOLDED": "交叉手臂",
              "NORMAL": "常规腿型", "OFFICIAL": "官方动画腿型", "HEAD": "头盔",
              "CHEST": "胸甲", "LEGS": "护腿", "FEET": "靴子", "NAME": "名字",
              "CHEST_PLAYER": "展开手臂胸甲", "CHEST_FOLDED": "交叉手臂胸甲"}
    if label := labels.get(group.get(COMPONENT)):
        group.name = label


def _drive_leg_armor(obj, owner, channel, rig, controls, expression, rollback):
    path = owner.path_from_id(channel)
    previous = getattr(owner, channel)
    animation = obj.animation_data
    curve = animation.drivers.find(path) if animation else None
    if curve is not None:
        driver = curve.driver
        old_controls = {
            var.name: var.targets[0].data_path for var in driver.variables
            if var.type == "SINGLE_PROP" and var.targets[0].id == rig
        }
        old_expression = driver.expression
        if len(old_controls) == len(driver.variables) and old_controls == controls and old_expression == expression:
            return
        known = {"official": '["blockloom_official"]', "raised": '["blockloom_creature_armor_legs_3d"]'}
        if (len(old_controls) != len(driver.variables) or any(known.get(k) != v for k, v in old_controls.items())
                or old_expression not in {"0", "official", "not official", "not official and not raised",
                                          "raised and not official"}):
            raise ValueError("生物腿甲绑定的驱动已修改：" + obj.name)
        rollback.callback(obj.update_tag)
        rollback.callback(setattr, driver, "expression", old_expression)
    else:
        require_property_edit(obj, path)
        driver = obj.driver_add(path).driver
        driver.type = "SCRIPTED"
        rollback.callback(setattr, owner, channel, previous)
        rollback.callback(obj.driver_remove, path)
        old_controls = {}
    for name in controls.keys() - old_controls.keys():
        variable = driver.variables.new()
        variable.name, variable.type = name, "SINGLE_PROP"
        target = variable.targets[0]
        target.id, target.data_path = rig, controls[name]
        rollback.callback(driver.variables.remove, variable)
    driver.expression = expression
    obj.update_tag()


def _armor_constraint(obj, rig, name, bone, rollback):
    if bone not in rig.data.bones or not rig.data.bones[bone].use_deform:
        raise ValueError("该生物缺少对应的腿甲绑定骨：" + bone)
    if binding := obj.constraints.get(name):
        if binding.type == "ARMATURE" and len(binding.targets) == 1:
            target = binding.targets[0]
            if target.target == rig and target.subtarget == bone and target.weight == 1.0:
                return binding
        raise ValueError("该生物的腿甲约束已修改：" + obj.name)
    binding = obj.constraints.new("ARMATURE")
    rollback.callback(obj.constraints.remove, binding)
    binding.name = name
    target = binding.targets.new()
    target.target, target.subtarget, target.weight = rig, bone, 1.0
    return binding


def _armor_deform_rig(modifier):
    if modifier.type == "ARMATURE":
        return modifier.object
    if modifier.type == "LATTICE":
        return getattr(modifier.object, "parent", None)
    if modifier.type == "NODES" and modifier.node_group:
        references = {
            ref for node in modifier.node_group.nodes if node.type == "OBJECT_INFO"
            for socket in node.inputs if (ref := getattr(socket, "default_value", None))
            and isinstance(ref, bpy.types.Object) and SOCKET in ref
        }
        if len(references) == 1:
            ref = next(iter(references))
            # Skeleton-family armor reads its lattice through a per-leg
            # section proxy object, rather than from a Lattice modifier.
            if ref.type == "LATTICE" or (ref.type == "MESH" and any(
                isinstance(m, bpy.types.LatticeModifier) and m.object and m.object.parent == ref.parent
                for m in ref.modifiers
            )):
                return ref.parent
    return None


def _set_boot_weights(obj, weights):
    vertices = list(range(len(obj.data.vertices)))
    used = {w.group for v in obj.data.vertices for w in v.groups}
    for index in used:
        obj.vertex_groups[index].remove(vertices)
    for name, (indices, values) in weights.items():
        group = obj.vertex_groups[name]
        if all(weight == 1 for weight in values):
            group.add(indices, 1, "REPLACE")
        else:
            for index, weight in zip(indices, values, strict=True):
                group.add([index], weight, "REPLACE")


def _switch_armor_weights(obj, bone_name, enabled, saved_key, rollback):
    saved = obj.get(saved_key)
    if enabled == (saved is not None):
        return
    if any(isinstance(user, bpy.types.Object) and user != obj
           for user in bpy.data.user_map(subset=(obj.data,))[obj.data]):
        raise ValueError("生物腿甲的网格由其它对象共享：" + obj.name)
    bone = obj.parent.data.bones.get(bone_name)
    if bone is None or not bone.use_deform:
        raise ValueError("生物腿甲缺少对应的变形骨：" + obj.name)
    added_group = bone_name not in obj.vertex_groups
    if added_group:
        if not enabled:
            raise ValueError("生物腿甲的刚性权重组已删除：" + obj.name)
        group = obj.vertex_groups.new(name=bone_name)
        rollback.callback(obj.vertex_groups.remove, group)
    current = {}
    for v in obj.data.vertices:
        for w in v.groups:
            indices, values = current.setdefault(obj.vertex_groups[w.group].name, ([], []))
            indices.append(v.index)
            values.append(w.weight)
    rollback.callback(_set_boot_weights, obj, current)
    if enabled:
        # Keep the exact source memberships through save/reopen and style changes.
        obj[saved_key] = {
            "vertex_count": len(obj.data.vertices),
            "groups": {name: {"indices": indices, "weights": values} for name, (indices, values) in current.items()},
            "added_group": added_group,
        }
        rollback.callback(obj.pop, saved_key)
        indices = list(range(len(obj.data.vertices)))
        _set_boot_weights(obj, {bone_name: (indices, [1.0] * len(indices))})
    else:
        previous = saved.to_dict()
        groups = previous["groups"]
        if (set(current) != {bone_name} or current[bone_name][1] != [1.0] * len(obj.data.vertices)
                or previous["vertex_count"] != len(obj.data.vertices)
                or previous.get("added_group") and obj.vertex_groups[bone_name].index != len(obj.vertex_groups) - 1
                or any(name not in obj.vertex_groups for name in groups)):
            raise ValueError("生物腿甲的刚性权重已修改：" + obj.name)
        _set_boot_weights(obj, {name: (entry["indices"], entry["weights"]) for name, entry in groups.items()})
        if previous.get("added_group"):
            obj.vertex_groups.remove(obj.vertex_groups[bone_name])
            rollback.callback(obj.vertex_groups.new, name=bone_name)
        del obj[saved_key]
        rollback.callback(obj.__setitem__, saved_key, previous)


def _section_lattice(modifier):
    for node in modifier.node_group.nodes:
        if node.type != "OBJECT_INFO":
            continue
        proxy = node.inputs["Object"].default_value
        if isinstance(proxy, bpy.types.Object) and SOCKET in proxy:
            if proxy.type == "LATTICE":
                return proxy
            if proxy.type == "MESH":
                return next(m.object for m in proxy.modifiers if isinstance(m, bpy.types.LatticeModifier))
    return None


def bind_leg_armor(rig, obj, side, rollback, track):
    from .creature_armor_fit import (
        NATIVE_BOOT_DEFORM,
        SHIN_DEFORM,
        SHIN_WEIGHTS,
    )
    from .segmented_limbs import SEG_MARK

    if obj.get(SEG_MARK):
        return
    deforms = [m for m in obj.modifiers if m.name not in {NATIVE_BOOT_DEFORM, SHIN_DEFORM, _ARMOR_LATTICE, _OFFICIAL_ARMOR}
               and (m.type in {"ARMATURE", "LATTICE"} or m.name == _NATIVE_LEG_CAGE)]
    if (obj.type != "MESH" or obj.parent != rig or obj.parent_type != "OBJECT"
            or len(deforms) != 1 or _armor_deform_rig(deforms[0]) != rig
            or any(c.name != _OFFICIAL_LEG_ARMOR_CONSTRAINT for c in obj.constraints)):
        raise ValueError("该生物的护腿或靴子绑定已修改：" + obj.name)
    modifier = deforms[0]
    retired = [m for m in obj.modifiers if m.name in {NATIVE_BOOT_DEFORM, SHIN_DEFORM, SHIN_WEIGHTS}]
    if modifier.name == _NATIVE_LEG_CAGE:
        lattice = _section_lattice(modifier)
        if not lattice or lattice.parent != rig:
            raise ValueError("生物腿甲缺少原生晶格：" + obj.name)
        retired.append(modifier)
        if (native := obj.modifiers.get(_ARMOR_LATTICE)) is None:
            native = obj.modifiers.new(_ARMOR_LATTICE, "LATTICE")
            rollback.callback(obj.modifiers.remove, native)
            native.object = lattice
            obj.modifiers.move(obj.modifiers.find(native.name), obj.modifiers.find(modifier.name))
        elif not isinstance(native, bpy.types.LatticeModifier) or native.object != lattice:
            raise ValueError("生物腿甲的晶格绑定已修改：" + obj.name)
        modifier = native
    controls = {"official": '["blockloom_official"]'}
    if _OFFICIAL_LEG_ARMOR_CONSTRAINT in obj.constraints:
        expected = _armor_constraint(obj, rig, _OFFICIAL_LEG_ARMOR_CONSTRAINT,
                                     side + ".小腿-官方版IK-绑定", rollback)
        _drive_leg_armor(obj, expected, "influence", rig, {}, "0", rollback)
    official = obj.modifiers.get(_OFFICIAL_ARMOR)
    if official is None:
        official = obj.modifiers.new(_OFFICIAL_ARMOR, "ARMATURE")
        rollback.callback(obj.modifiers.remove, official)
        official.object = rig
        official.use_bone_envelopes = False
    elif not isinstance(official, bpy.types.ArmatureModifier) or official.object != rig:
        raise ValueError("生物腿甲的官方骨架绑定已修改：" + obj.name)
    for channel in ("show_viewport", "show_render"):
        _drive_leg_armor(obj, modifier, channel, rig, controls, "not official", rollback)
        _drive_leg_armor(obj, official, channel, rig, controls, "official", rollback)
        for deform in retired:
            _drive_leg_armor(obj, deform, channel, rig, {}, "0", rollback)
    if _BOOT_SHIN in obj:
        _switch_armor_weights(obj, side + ".小腿IK", False, _BOOT_SHIN, rollback)
    _switch_armor_weights(obj, side + ".小腿-官方版IK-绑定", bool(rig.get("blockloom_official")),
                          _OFFICIAL_WEIGHTS, rollback)


def fit_leg_armor(rig, group, rollback, track):
    pieces = [(side, obj) for obj in group.objects if (side := leg_armor_role(obj))]
    if len(pieces) != 2 or {side for side, _ in pieces} != {"L", "R"}:
        raise ValueError("该生物的护腿或靴子缺少原生左右部件，无法绑定腿甲")
    for side, obj in pieces:
        bind_leg_armor(rig, obj, side, rollback, track)


def _fit_retained_leg_armor(scene, root, rig, groups, rollback):
    trees = []

    def remember(tree):
        trees.append(tree)
        rollback.callback(bpy.data.node_groups.remove, tree)

    for group in groups:
        fit_leg_armor(rig, group, rollback, remember)
    if trees:
        registry = dict(root[REGISTRY].items())
        rollback.callback(root.__setitem__, REGISTRY, registry)
        seal_owned(root, trees, scene=scene)


def _append(transaction, root, key, token, *, verify_owner=True):
    group = transaction.append_collection("BL." + key + "." + token)
    use_double_sided_materials(transaction)
    if digest := root.get("oxal_mc_studio_pack_digest"):
        from .creature_packs import replace

        replace(group, digest, transaction.track)
    from .creature_skins import inherit
    inherit(root, group)
    if (
        group.get(COMPONENT) != token
        or not group.objects
        or len(group.objects) != group.get("blockloom_part_count")
    ):
        raise ValueError("生物部件资源缺失或不完整")
    members = set(group.objects)
    sockets = {obj[SOCKET]: obj for obj in root.objects if SOCKET in obj}
    # Blender 4.5 does not attach library_weak_reference to Object IDs. A local Geometry
    # Nodes Object Info socket is also a native source reference to its deformation cage.
    # Walk that specific authored edge while the append still proves which IDs are new.
    for obj in members:
        for mod in obj.modifiers:
            if mod.type != "NODES" or mod.node_group is None:
                continue
            for node in mod.node_group.nodes:
                for socket in node.inputs:
                    ref = getattr(socket, "default_value", None)
                    if not isinstance(ref, bpy.types.Object):
                        continue
                    target = sockets.get(ref.get(SOCKET))
                    if target is None:
                        raise ValueError("几何节点缺少实例中的变形参照")
                    if ref == target:
                        continue
                    if mod.node_group not in transaction.owned:
                        raise ValueError("待绑定的变形节点组正在由其它数据共用")
                    for dependency in (
                        ref,
                        *(getattr(m, "object", None) for m in ref.modifiers),
                    ):
                        if (
                            dependency is not None
                            and dependency not in transaction.owned
                            and dependency not in sockets.values()
                        ):
                            transaction.track(dependency)
                    socket.default_value = target
    dependencies = {
        obj
        for obj in transaction.owned
        if isinstance(obj, bpy.types.Object) and obj not in members
    }
    for obj in dependencies:
        if SOCKET in obj:
            target = sockets.get(obj[SOCKET])
            if target is None or target.type != obj.type:
                raise ValueError("生物实例缺少骨架或变形晶格")
            if verify_owner:
                require_owned(root, (target,))
            obj.user_remap(target)
    # Custom bone shapes belong to the discarded template rig. Their existing instance counterparts
    # stay intact; only this append's proven native IDs can be retired.
    transaction.remove(dependencies)
    fit_imported_limbs(transaction, key, members)
    if token in ARMOR or token.startswith("CHEST_"):
        from .creature_armor_fit import fit
        from .creatures import RIG

        fit(root, root[RIG], members, transaction.track)
    name_component(group)
    return group


def leg_armor_role(obj):
    members = LEG_ARMOR_MEMBERS.get(obj.get("oxal_humanoid_armor_slot"), {})
    name, _, suffix = obj.name.rpartition(".")
    return members.get(name if suffix.isdecimal() else obj.name)


def needs_raised_leg_binding(obj):
    from .segmented_limbs import SEG_MARK

    if not leg_armor_role(obj):
        return False
    return (not obj.get(SEG_MARK) and _OFFICIAL_ARMOR not in obj.modifiers
            and _OFFICIAL_LEG_ARMOR_CONSTRAINT not in obj.constraints)


def needs_boot_reweight(rig, obj):
    from .segmented_limbs import SEG_MARK

    return (obj.get("oxal_humanoid_armor_slot") == "FEET" and leg_armor_role(obj)
            and rig.get("blockloom_limb_style") == 2 and not rig.get("blockloom_official")
            and (not obj.get(SEG_MARK) or len(obj.vertex_groups) != 2))


def component_member_key(obj):
    if part := obj.get("oxal_humanoid_part"):
        return part
    if obj.get("oxal_humanoid_armor_slot") in {"LEGS", "FEET"}:
        name, _, suffix = obj.name.rpartition(".")
        return name if suffix.isdecimal() else obj.name
    return None


def repair_native_boots(scene, root, rig):
    if not root.get("blockloom_parts_version"):
        return
    group = _components(root).get("FEET")
    if group and any(needs_raised_leg_binding(obj) for obj in group.objects):
        apply_option(scene, root, rig, "repair_native_boots", True)


def apply_option(scene, root, rig, field: str, value):
    require_owned(root, (root, rig, rig.data))
    if field.startswith("armor_"):
        require_armor_support(root, rig)
    if field == "player_arms" and (control_name := rig.get(ARM_SWITCH)):
        if type(value) is not bool:
            raise ValueError("手臂姿势须为展开或交叉")
        control = rig.pose.bones.get(control_name)
        if control is None:
            raise ValueError("所选生物的手臂姿势控制骨已改名或删除")
        travel = control.bone["blockloom_arm_switch_travel"]
        axis = int(control.bone.get("oxal_selector_axis", 2))
        require_property_edit(rig, control.path_from_id("location"))
        control.location[axis] = travel if value else 0.0
        return
    if bpy.context.mode != "OBJECT":
        raise ValueError("请先进入物体模式再替换生物部件")
    current = _components(root)
    repairing_boots = field == "repair_native_boots"
    desired = set(current) if repairing_boots else _desired(root, rig, current, field, value)
    if repairing_boots or field == "leg_mode" or (desired - current.keys()) & LEG_ARMOR_MEMBERS.keys():
        from .segmented_limbs import ensure_creature_sockets, segmented_creature_proxies

        if segmented_creature_proxies(root):
            ensure_creature_sockets(scene, root, rig)
    retained_armor = ()
    replace = set()
    if ((repairing_boots or field == "leg_mode") and (boots := current.get("FEET"))
            and any(needs_raised_leg_binding(obj) for obj in boots.objects)):
        replace.add("FEET")
    if field == "leg_mode":
        from .segmented_limbs import SEG_MARK, SEG_OFFICIAL

        want_segmented = int(rig.get("blockloom_limb_style", 0)) == 2
        if "FEET" in current and any(
            _BOOT_SHIN in obj or bool(obj.get(SEG_MARK)) != (want_segmented and value == "NORMAL")
            for obj in current["FEET"].objects if leg_armor_role(obj)
        ):
            replace.add("FEET")
        for part in {"LEGS"} & current.keys():
            if any(bool(obj.get(SEG_MARK)) != want_segmented
                   or (want_segmented and bool(obj.get(SEG_OFFICIAL)) != (value == "OFFICIAL"))
                   for obj in current[part].objects if leg_armor_role(obj)):
                replace.add(part)
        retained_armor = tuple(current[part] for part in LEG_ARMOR_MEMBERS if part in current and part not in replace)
        require_owned(root, (*retained_armor, *(obj for group in retained_armor for obj in group.objects)))
    if desired == set(current) and not replace:
        with ExitStack() as rollback:
            _fit_retained_leg_armor(scene, root, rig, retained_armor, rollback)
            rollback.pop_all()
        return
    prop = RIG_FIELDS[field] if field in RIG_FIELDS else "oxal_humanoid_" + field
    changed = {"oxal_humanoid_armor_" + part: value for part in sorted(ARMOR)} if field == "armor_ALL" else {prop: value}
    if repairing_boots:
        changed.clear()
    elif field == "arm_mode":
        changed[prop] = value == "SLIM"
        if rig.get("oxal_humanoid_can_fold") and not rig.get(ARM_SWITCH):
            changed[RIG_FIELDS["player_arms"]] = True
    elif field == "leg_mode":
        changed[prop] = value == "OFFICIAL"
    for name in changed:
        require_property_edit(rig, '["' + name + '"]')
    outgoing = {group for label, group in current.items() if label not in desired or label in replace}
    incoming = (desired - current.keys()) | replace
    retiring = outgoing | _preflight(scene, root, rig, outgoing)
    if int(rig.get("blockloom_limb_style", 0)) == 2 and incoming:
        from .segmented_limbs import ensure_creature_sockets
        ensure_creature_sockets(scene, root, rig)
    from .asset_geometry import Creation
    from .creature_armor_fit import fit_armored_skin, sync_armored_robe

    with ExitStack() as stack, ExitStack() as armor_rollback, Creation() as robe:
        if field.startswith("armor_") and value:
            from .creature_armor_fit import initialize

            initialize(rig, armor_rollback.callback)
        staged = []
        for token in sorted(incoming):
            txn = stack.enter_context(AppendTransaction(_component_library(root)))
            group = _append(txn, root, root["blockloom_creature_key"], token)
            staged.append((txn, group))
        old_parts = {
            key: obj
            for group in outgoing
            for obj in group.objects
            if (key := component_member_key(obj)) is not None
        }
        for _, group in staged:
            part = group.get(COMPONENT)
            if part in replace and {component_member_key(obj) for obj in current[part].objects} != {
                component_member_key(obj) for obj in group.objects
            }:
                raise ValueError("护腿或靴子对象已改名，无法保留材质并切换腿型")
        for _, group in staged:
            for obj in group.objects:
                old = old_parts.get(component_member_key(obj))
                if old is not None and old.type == "MESH" and obj.type == "MESH":
                    # The native 3/4-grid and two leg templates use the same material-slot contract.
                    if len(old.material_slots) != len(obj.material_slots):
                        raise ValueError("原部件材质槽已修改：" + old.name)
                    for new_slot, old_slot in zip(
                        obj.material_slots, old.material_slots
                    ):
                        new_slot.material = old_slot.material
        previous = {key: rig.get(key) for key in changed}
        registry = dict(root[REGISTRY].items())
        try:
            for key, state in changed.items():
                rig[key] = state
            _fit_retained_leg_armor(scene, root, rig, retained_armor, armor_rollback)
            rig.update_tag()
            if "oxal_humanoid_armor_LEGS" in changed:
                sync_armored_robe(root, rig, root.all_objects, robe.track, robe.on_rollback)
            for _, group in staged:
                root.children.link(group)
            for txn, group in staged:
                if "blockloom_limb_style" in rig:
                    from .creature_limb_styles import ensure_creature
                    ensure_creature(root, rig, tuple(group.objects), txn.track)
                if group.get(COMPONENT) in {"NORMAL", "OFFICIAL"}:
                    fit_armored_skin(root, rig, tuple(group.objects), txn.track)
                from .creature_head_squish import bind as bind_head_squish
                bind_head_squish(root, rig, tuple(group.objects), txn.track)
                if group.get(COMPONENT) in LEG_ARMOR_MEMBERS:
                    with ExitStack() as bindings:
                        fit_leg_armor(rig, group, bindings, txn.track)
                        bindings.pop_all()
                if rig.get(ARM_SWITCH):
                    from .creature_controls import wire_arm_part_drivers
                    wire_arm_part_drivers(root, rig)
                txn.prune_unused()
                txn.prepare_commit()
                seal_owned(root, txn.owned, scene=scene)
            if robe.ids:
                seal_owned(root, robe.ids, scene=scene)
            table = root[REGISTRY]
            for key, member in tuple(table.items()):
                if member in retiring:
                    del table[key]
            if retiring:
                bpy.data.batch_remove(ids=tuple(retiring))
            for txn, _ in staged:
                txn.finish_commit()
            robe.finish_commit()
            armor_rollback.pop_all()
        except Exception:
            root[REGISTRY] = registry
            for key, state in previous.items():
                if state is None:
                    rig.pop(key, None)
                else:
                    rig[key] = state
            rig.update_tag()
            raise
    prune_owned(root)
