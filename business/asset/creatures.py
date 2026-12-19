"""Import a new, independently editable creature collection into the target scene."""

import json
import math
from contextlib import ExitStack
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

import bpy
from mathutils import Vector

from ...core.runtime import ensure_mutation_allowed
from ...util.animation_edit import require_property_edit
from ...util.bone_visibility import assign_hidden_collection, set_bone_hidden
from ...util.ownership import (
    owned_ids,
    owns,
    release_owned,
    remove_unused_owned,
    require_no_external_users,
    require_owned,
    seal_owned,
)
from ...util.resources import (
    ASSET_ID,
    INSTANCE,
    VERSION,
    AppendTransaction,
    instance_creation_id,
    resolve_view_layer,
)

if TYPE_CHECKING:
    from bpy.stub_internal.rna_enums import CollectionColorItems

ROOT = Path(__file__).resolve().parents[2] / "asset" / "creature"
LIBRARY = ROOT / "creatures_0_1_32.blend"
CREATURE_ID = "blockloom.creature"
CREATURE_SOURCE_VERSION = "0.1.32"
CREATURE_VERSION = "0.1.42"
CREATURE_REVISION = 22
RIG = "blockloom_creature_rig"


@lru_cache(maxsize=1)
def catalog():
    return json.loads((ROOT / "catalog.json").read_text(encoding="utf8"))


GROUPS: "dict[str, CollectionColorItems]" = {"亡灵生物": "COLOR_01", "袭击生物": "COLOR_03", "村民": "COLOR_04",
          "猪灵": "COLOR_02", "末地生物": "COLOR_06", "动物": "COLOR_05", "幼年体": "COLOR_07",
          "傀儡": "COLOR_08", "幽匿生物": "COLOR_06", "嘎枝": "COLOR_05", "精灵": "COLOR_04"}


def categories(name):
    family = catalog()[name].removeprefix("幼年")
    species = name.split(" · ")[-1]
    if family in {"僵尸", "骷髅"} or species == "zombified_piglin":
        group = "亡灵生物"
    else:
        group = {"刌民": "袭击生物", "女巫": "袭击生物", "流浪商人": "村民",
                 "末影人": "末地生物"}.get(family, family)
    return (group, "幼年体") if name.startswith("幼年") else (group,)


def icon_path(name):
    species = name.split(" · ")[-1]
    return ROOT / "icons" / (("baby_" if name.startswith("幼年") else "") + species + ".png")


@lru_cache(maxsize=64)
def display_name(name):
    from .asset_catalog import read, resource

    family = catalog()[name]
    species = name.rsplit(" · ", 1)[-1]
    language = read(resource("minecraft:zh_cn", "lang"))
    label = "僵尸猪人" if species == "zombie_pigman" else language["entity.minecraft." + species]
    return ("幼年" if family.startswith("幼年") else "") + label


def _has_wrist_controls(rig):
    return rig.type == "ARMATURE" and all(
        side + name in rig.pose.bones
        for side in ("L.", "R.") for name in ("手腕", "胳膊控制器")
    )


def _revised_face(root):
    from .creature_controls import PIGLIN_NOSES
    from .creature_eye_opening import SKELETON_EYES

    key = root.get("blockloom_creature_key")
    return key in PIGLIN_NOSES or key in SKELETON_EYES


def needs_upgrade(root):
    from . import creature_mouth
    from .creature_split_lift import has_split_sockets

    version = root.get("blockloom_creature_version")
    revision = root.get("blockloom_creature_asset_revision", 0)
    if creature_mouth.supports(root) and root.get(creature_mouth.VERSION, 0) < creature_mouth.REVISION:
        return True
    if version == "0.1.41" and revision >= 21:
        return _revised_face(root)
    if version == "0.1.40" and revision >= 20:
        return has_split_sockets(root) or _revised_face(root)
    rig = root.get(RIG)
    # Revision 20 only affects characters with a functional blink control.
    # Earlier revisions also changed wrists (19) and armor (18).
    if rig and rig.type == "ARMATURE" and "双眼 · 眨眼" not in rig.pose.bones:
        if version == "0.1.39" and revision >= 19:
            return False
        if ((version == "0.1.38" and revision >= 18)
                or (version == "0.1.37" and revision >= 17 and not rig.get("oxal_humanoid_armor_supported"))):
            return _has_wrist_controls(rig)
    return version != CREATURE_VERSION or revision < CREATURE_REVISION


def instances(scene):
    return tuple(root for root in scene.collection.children_recursive
                 if root.get(ASSET_ID) == CREATURE_ID and owns(root, root))


def find_instance(scene, identity):
    matches = [root for root in instances(scene) if root.get(INSTANCE) == identity]
    if len(matches) != 1:
        raise ValueError("生物实例已移除或标识重复")
    return matches[0]

def selected_instance(scene, selection):
    selected = set(selection)
    if not selected:
        return None
    matches = [
        root for root in instances(scene)
        if any(owns(root, obj) for obj in selected.intersection(root.all_objects))
        and root.get(RIG) and owns(root, root[RIG])
    ]
    return matches[0] if len(matches) == 1 else None


def selected_rig(scene, obj):
    root = selected_instance(scene, (obj,)) if obj else None
    return root[RIG] if root else None


def load(scene, options, *, source_rig=None, bake_parent=False):
    name = options["creature"]
    identity = instance_creation_id(options)
    if name not in catalog():
        raise ValueError("未知生物资产")
    position = options["position"]
    if (
        not isinstance(position, (tuple, list))
        or len(position) != 3
        or any(
            isinstance(v, bool)
            or not isinstance(v, (int, float))
            or not math.isfinite(v)
            for v in position
        )
    ):
        raise ValueError("生物导入位置必须包含三个有限坐标")
    if any(c.get(INSTANCE) == identity for c in scene.collection.children_recursive):
        raise ValueError("该生物实例已存在")
    with AppendTransaction(LIBRARY) as txn, ExitStack() as links:
        root = txn.append_collection(name)
        from . import creature_packs
        from .creature_parts import (
            fit_imported_limbs,
            use_double_sided_materials,
        )
        use_double_sided_materials(txn)
        digest = options.get("pack_digest", scene.get("oxal_mc_studio_future_pack", ""))
        if digest:
            creature_packs.replace(root, digest, txn.track)
        root[creature_packs.PACK] = digest
        rigs = [
            obj
            for obj in root.all_objects
            if obj.type == "ARMATURE" and (
                obj.get("oxal_humanoid_mob")
                or (root.get("blockloom_native_creature")
                    and obj.get("资产ID") == "mob/" + root["blockloom_creature_key"])
            )
        ]
        if len(rigs) != 1 or root.get("blockloom_creature_version") != CREATURE_SOURCE_VERSION:
            raise ValueError("生物资源版本或骨架不匹配")
        rig = rigs[0]
        if rig.pose and _has_wrist_controls(rig):
            bones = rig.pose.bones
            for side in ("L.", "R."):
                tip = bones.get(side + "手端IK")
                if (tip is None or tip.parent != bones[side + "手腕"]
                        or bones[side + "胳膊控制器"].custom_shape_transform != tip):
                    raise ValueError("生物资源缺少手端跟随骨，请检查插件安装包")
                assign_hidden_collection(rig, tip.bone)
                set_bone_hidden(tip)
        fit_imported_limbs(txn, root.get("blockloom_creature_key"), tuple(root.all_objects))
        for key in (
            "oxal_humanoid_player_arms",
            "oxal_humanoid_armor_HEAD",
            "oxal_humanoid_armor_CHEST",
            "oxal_humanoid_armor_LEGS",
            "oxal_humanoid_armor_FEET",
        ):
            if key in rig and type(rig[key]) in (int, float):
                metadata = rig.id_properties_ui(key)
                if metadata is not None:
                    metadata.update(min=0, max=1, soft_min=0, soft_max=1)
        root[ASSET_ID], root[VERSION], root[INSTANCE] = (
            CREATURE_ID,
            CREATURE_VERSION,
            identity,
        )
        root["blockloom_creature_version"] = CREATURE_VERSION
        root[RIG] = rig
        root["blockloom_creature_asset_revision"] = CREATURE_REVISION
        if root.get("blockloom_parts_version") and rig.get("oxal_humanoid_armor_supported"):
            from .creature_armor_fit import fit, initialize

            initialize(rig)
            fit(root, rig, tuple(root.all_objects), txn.track)
        # Compute the authored origin from local transforms even before the dependency graph sees the new collection.
        matrix = rig.matrix_basis.copy()
        child = rig
        while child.parent:
            matrix = child.parent.matrix_basis @ child.matrix_parent_inverse @ matrix
            child = child.parent
        offset = Vector(position) - matrix.translation
        for obj in root.all_objects:
            if obj.parent is None:
                obj.location += offset
        copied = {}
        if source_rig is not None:
            from .limb_styles import STYLE
            if STYLE in source_rig:
                rig[STYLE] = int(source_rig[STYLE])
            rig.rotation_mode = source_rig.rotation_mode
            if bake_parent:
                rig.matrix_world = source_rig.matrix_world.copy()
            else:
                rig.parent = source_rig.parent
                rig.parent_type = source_rig.parent_type
                rig.parent_bone = source_rig.parent_bone
                rig.matrix_parent_inverse = source_rig.matrix_parent_inverse.copy()
                rig.matrix_basis = source_rig.matrix_basis.copy()
        from .asset_collections import library_parent, subgroup
        library = library_parent(scene, links.callback)
        group = subgroup(library, "生物", "COLOR_05", links.callback)
        kind = categories(name)[-1]
        if kind is None or kind not in GROUPS:
            raise ValueError("未知生物资源分组：" + name)
        color = GROUPS[kind]
        parent = group
        from .creature_parts import ARM_SWITCH, _append, _components, name_component
        arm_txn = None
        if (
            rig.get("oxal_humanoid_can_fold")
            and not rig.get(ARM_SWITCH)
            and isinstance(rig.data, bpy.types.Armature)
            and "外观 · hand" in rig.data.bones
        ):
            parts = _components(root)
            if "WIDE" not in parts and "SLIM" not in parts:
                arm_txn = links.enter_context(AppendTransaction(LIBRARY))
                wide_group = _append(
                    arm_txn,
                    root,
                    root["blockloom_creature_key"],
                    "WIDE",
                    verify_owner=False,
                )
                root.children.link(wide_group)
                arm_txn.prune_unused()
                arm_txn.prepare_commit()
                txn.owned.update(arm_txn.owned)
        for child in root.children:
            name_component(child)
        root.name = display_name(name)
        root.color_tag = color
        parent.children.link(root)
        layer = resolve_view_layer(scene)
        layer.update()
        from . import creature_mouth, creature_split_lift
        from .asset_geometry import Creation
        from .creature_controls import ensure as ensure_creature_controls
        from .creature_eye_emission import install as install_eye_emission
        from .creature_eye_opening import ensure as ensure_eye_opening
        from .creature_head_squish import ensure as ensure_head_squish
        from .creature_limb_styles import ensure_creature
        ensure_creature(root, rig, tuple(root.all_objects), txn.track)
        ensure_head_squish(root, rig, tuple(root.all_objects), txn.track, species=name.rsplit(" · ", 1)[-1])
        ensure_creature_controls(root, rig, tuple(root.all_objects), txn.track, species=name.rsplit(" · ", 1)[-1])
        eye_tx = links.enter_context(Creation())
        if install_eye_emission(eye_tx, root, proven=txn.owned):
            txn.owned.update(eye_tx.ids)
        ensure_eye_opening(root, rig, txn.track)
        creature_split_lift.ensure(root, rig, txn.track)
        creature_mouth.ensure(root, rig, txn.track)
        if source_rig is not None:
            from ..human.human_migrate_animation import copy_animation
            from .creature_skins import copy_overrides

            if _revised_face(root) or creature_split_lift.has_split_sockets(root) or creature_mouth.supports(root):
                source = selected_instance(scene, (source_rig,))
                if source is None or source[RIG] != source_rig:
                    raise ValueError("无法确认旧生物的贴图归属")
                creature_mouth.retain_original_face(source, rig)
                copy_overrides(source, root, txn.track)
            skipped_paths = set()
            copied = {**copy_animation(txn, source_rig, rig, skipped_paths=skipped_paths),
                      "skipped_paths": sorted(skipped_paths)}
            layer.update()
        if not any(obj.type == "MESH" and not obj.hide_render and obj.visible_get(view_layer=layer)
                   for obj in root.all_objects):
            raise ValueError("生物身体网格在当前视图层不可见，已撤回导入")
        select = bpy.context.scene == scene and bpy.context.mode == "OBJECT"
        previous = layer.objects.active
        selected = tuple(bpy.context.selected_objects) if select else ()
        try:
            if select:
                for obj in selected:
                    obj.select_set(False, view_layer=layer)
                rig.select_set(True, view_layer=layer)
                layer.objects.active = rig
                if not rig.select_get(view_layer=layer):
                    raise ValueError("生物骨架在当前视图层无法选中，已撤回导入")
            seal_owned(root, txn.owned, scene=scene)
            txn.commit()
            eye_tx.finish_commit()
            if arm_txn is not None:
                arm_txn.finish_commit()
            links.pop_all()
        except Exception:
            if select:
                rig.select_set(False, view_layer=layer)
                layer.objects.active = previous
                for obj in selected:
                    obj.select_set(True, view_layer=layer)
            if owns(root, root):
                release_owned(root)
            raise
    return {"message": "已导入 " + display_name(name), **copied}


def _style(scene, root, rig, field, value):
    from ..human.human import _set_ankles
    from ..human.human_back import object_mode
    from ..human.human_compat import LegacyHuman
    from ..human.human_compat_controls import _ankle_parents, _foot_value, apply
    from .asset_geometry import Creation
    from .creature_parts import ARM_SWITCH, apply_option

    if field == "repair_armor_surfaces":
        from .creature_armor_fit import repair

        repair(root, rig)
        return
    if field == "restore_robe_controls":
        from .creature_controls import restore_robe_controls

        restore_robe_controls(rig)
        return
    if field == "limb_style":
        from .limb_styles import STYLE
        from .segmented_limbs import apply_creature_style
        if type(value) is not int or value not in (0, 1, 2):
            raise ValueError("四肢弯折档位无效")
        require_property_edit(rig, f'["{STYLE}"]')
        if bpy.context.mode == "POSE":
            with object_mode(root, rig):
                apply_creature_style(scene, root, rig, value)
        else:
            apply_creature_style(scene, root, rig, value)
        return
    if field.startswith("armor_") or (field in {"arm_mode", "leg_mode", "name", "player_arms"}
                                      and root.get("blockloom_parts_version")):
        if bpy.context.mode == "POSE" and (field != "player_arms" or not rig.get(ARM_SWITCH)):
            with object_mode(root, rig):
                apply_option(scene, root, rig, field, value)
        else:
            apply_option(scene, root, rig, field, value)
        if field == "leg_mode" and value == "OFFICIAL" and root.get("blockloom_creature_key") == "villager":
            from .creature_controls import ensure_official_robe_clearance

            ensure_official_robe_clearance(rig, (obj for obj in root.all_objects if owns(root, obj)))
        return

    if field in {"arm_mode", "leg_mode"}:
        from .segmented_limbs import sync_native_official_segmented
        key, modes = (
            ("blockloom_slim", ("WIDE", "SLIM"))
            if field == "arm_mode"
            else ("blockloom_official", ("NORMAL", "OFFICIAL"))
        )
        if value not in modes or key not in rig:
            raise ValueError("该生物资源不支持所选样式")
        require_property_edit(rig, f'["{key}"]')
        rig[key] = value == modes[1]
        rig.update_tag()
        if field == "leg_mode":
            if bpy.context.mode == "POSE":
                with object_mode(root, rig):
                    sync_native_official_segmented(scene, root, rig)
            else:
                sync_native_official_segmented(scene, root, rig)
        return
    if field not in {"leg_fixed", "foot_fixed"} or type(value) is not bool:
        raise ValueError("未知的生物基础设置")
    target = LegacyHuman(rig, "", tuple(root.all_objects), (root,), True, "")
    if field == "foot_fixed":
        if _foot_value(target) == value:
            return
        if _ankle_parents(target) is None:
            raise ValueError("脚腕骨骼已修改，无法切换固定状态")
        # The provenance registry also references the Armature. Only another actual rig shares its bones.
        if any(o != rig and o.data == rig.data for o in bpy.data.objects):
            raise ValueError("脚腕骨架已由多个物体共用")
        _set_ankles(rig, value)
        return
    with Creation() as transaction:
        apply(transaction, scene, target, {field: value})
        transaction.finish_commit()


def edit(scene, options):
    from ..human.human import bind_rig_items

    ensure_mutation_allowed()
    root = find_instance(scene, options["instance"])
    rig = root.get(RIG)
    if (
        not rig
        or rig.type != "ARMATURE"
        or tuple(rig.users_scene) != (scene,)
        or rig not in set(root.all_objects)
    ):
        raise ValueError("生物骨架不再属于此场景中的该实例")
    require_owned(root, (rig, rig.data))
    action = options["action"]
    if action == "CREATURE_EYE_EMISSION":
        from .creature_eye_emission import prepare

        return {"message": prepare(scene, root)}
    if action == "CREATURE_FACE_REPAIR":
        if needs_upgrade(root):
            raise ValueError("请在生物资产库点击「更新所选生物资源」，以原生面控替换旧版附加表情")
        return {"message": "所选生物已使用原生面控"}
    if action == "CREATURE_UPGRADE":
        from .creature_upgrade import upgrade
        return upgrade(scene, root, rig, options)
    if action == "CREATURE_REMOVE":
        require_owned(root, (*root.children_recursive, *root.all_objects))
        proven = owned_ids(root)
        objects = {item for item in proven if isinstance(item, bpy.types.Object)}
        collections = {root, *(item for item in proven if isinstance(item, bpy.types.Collection))}
        if any(any(c not in collections for c in obj.users_collection) for obj in objects):
            raise ValueError("该生物有对象被其它合集共用")
        # Shared mesh/material data can survive independently. Only objects and
        # collections are deleted unconditionally after the registry is released.
        from .asset_collections import creature_parent
        require_no_external_users(scene, root, objects | collections,
                                  collection_parent=creature_parent(scene, root))
        captured = release_owned(root)
        bpy.data.batch_remove(ids=list(objects | collections))
        remove_unused_owned(captured)
        return {"message": "已移除生物实例"}
    if action in {"CREATURE_BIND", "CREATURE_UNBIND"}:
        bind_rig_items(scene, root, rig, options, unbind=action == "CREATURE_UNBIND")
    elif action == "CREATURE_STYLE":
        _style(scene, root, rig, options["field"], options["value"])
    else:
        raise ValueError("未知生物操作")
    return {"message": "已更新生物实例"}
