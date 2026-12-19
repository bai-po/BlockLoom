"""Versioned native templates and explicit skin roles for BaiPo instances.

Template selection does not authorize ownership or migrate an existing model.
"""

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, cast

import bpy

from ...util.resources import VERSION

CURRENT = "2.4.21"
LEGACY = "2.4.0"
UNIFIED_VERSIONS = frozenset({"2.4.2", "2.4.3", "2.4.4", "2.4.5", "2.4.6", "2.4.7", "2.4.8", "2.4.9", "2.4.10", "2.4.11", "2.4.12", "2.4.13", "2.4.14", "2.4.15", "2.4.16", "2.4.17", "2.4.18", "2.4.19", "2.4.20", CURRENT})
SKIN_BOOT_VERSIONS = frozenset({"2.4.18", "2.4.19", "2.4.20", CURRENT})
HEAD_HD_MARKER = "oxal_human_head_hd_uv_schema"
DATA = Path(__file__).resolve().parents[2] / "asset/human"
HEAD_SOURCE = "头部 · 八型单网格"
SKIN_ROLE = "oxal_mc_studio_human_skin_role"
SKIN_INPUT = "oxal_mc_studio_human_skin_input"


@dataclass(frozen=True)
class NativeProfile:
    version: str
    collection: str
    body: str
    armor: str
    armor_metadata: str
    layer_metadata: str
    layer_tree_contract: str | None = None


_PROFILES = {
    LEGACY: NativeProfile(LEGACY, "baip人模2.4.0", "legacy/oxal_baipo_mc_body.blend", "legacy/oxal_armor_parts.blend", "legacy/ARMOR.json", "legacy/LAYER_RESOLUTION.json"),
    "2.4.2": NativeProfile("2.4.2", "baip人模2.4.2", "legacy/oxal_baipo_mc_body_2_4_2.blend", "oxal_armor_parts_2_4_2.blend", "ARMOR_2_4_2.json", "LAYER_RESOLUTION_UNIFIED.json"),
    "2.4.3": NativeProfile("2.4.3", "baip人模2.4.3", "legacy/oxal_baipo_mc_body_2_4_3.blend", "oxal_armor_parts_2_4_2.blend", "ARMOR_2_4_2.json", "LAYER_RESOLUTION_UNIFIED.json"),
    "2.4.4": NativeProfile("2.4.4", "baip人模2.4.4", "legacy/oxal_baipo_mc_body_2_4_4.blend", "oxal_armor_parts_2_4_2.blend", "ARMOR_2_4_2.json", "LAYER_RESOLUTION_UNIFIED.json"),
    "2.4.5": NativeProfile("2.4.5", "baip人模2.4.5", "legacy/oxal_baipo_mc_body_2_4_5.blend", "oxal_armor_parts_2_4_2.blend", "ARMOR_2_4_2.json", "LAYER_RESOLUTION_UNIFIED.json"),
    "2.4.6": NativeProfile("2.4.6", "baip人模2.4.6", "legacy/oxal_baipo_mc_body_2_4_6.blend", "oxal_armor_parts_2_4_2.blend", "ARMOR_2_4_2.json", "LAYER_RESOLUTION_UNIFIED.json"),
    "2.4.7": NativeProfile("2.4.7", "baip人模2.4.7", "oxal_baipo_mc_body_2_4_7.blend", "oxal_armor_parts_2_4_2.blend", "ARMOR_2_4_2.json", "LAYER_RESOLUTION_UNIFIED.json"),
    "2.4.8": NativeProfile("2.4.8", "baip人模2.4.8", "oxal_baipo_mc_body_2_4_8.blend", "oxal_armor_parts_2_4_2.blend", "ARMOR_2_4_2.json", "LAYER_RESOLUTION_UNIFIED.json"),
    "2.4.9": NativeProfile("2.4.9", "baip人模2.4.9", "oxal_baipo_mc_body_2_4_9.blend", "oxal_armor_parts_2_4_2.blend", "ARMOR_2_4_2.json", "LAYER_RESOLUTION_UNIFIED.json"),
    "2.4.10": NativeProfile("2.4.10", "baip人模2.4.10", "oxal_baipo_mc_body_2_4_10.blend", "oxal_armor_parts_2_4_2.blend", "ARMOR_2_4_2.json", "LAYER_RESOLUTION_UNIFIED.json", "d78c402e6076f420bb9ad9a450e7b3ab02583ef80af9ed59b378e40b9b559117"),
    "2.4.11": NativeProfile("2.4.11", "baip人模2.4.11", "oxal_baipo_mc_body_2_4_11.blend", "oxal_armor_parts_2_4_2.blend", "ARMOR_2_4_2.json", "LAYER_RESOLUTION_UNIFIED.json", "f90954756586cba4779ef8000a063aa959f424561cd04da49f27eb194bd47812"),
    "2.4.12": NativeProfile("2.4.12", "baip人模2.4.12", "oxal_baipo_mc_body_2_4_12.blend", "oxal_armor_parts_2_4_2.blend", "ARMOR_2_4_2.json", "LAYER_RESOLUTION_UNIFIED.json", "24916229605949ab611944d6c7c00296a680bc92ef7cc569df4ed3407b179265"),
    "2.4.13": NativeProfile("2.4.13", "baip人模2.4.13", "oxal_baipo_mc_body_2_4_13.blend", "oxal_armor_parts_2_4_2.blend", "ARMOR_2_4_2.json", "LAYER_RESOLUTION_UNIFIED.json", "24916229605949ab611944d6c7c00296a680bc92ef7cc569df4ed3407b179265"),
    "2.4.14": NativeProfile("2.4.14", "baip人模2.4.14", "oxal_baipo_mc_body_2_4_14.blend", "oxal_armor_parts_2_4_2.blend", "ARMOR_2_4_2.json", "LAYER_RESOLUTION_UNIFIED.json", "24916229605949ab611944d6c7c00296a680bc92ef7cc569df4ed3407b179265"),
    "2.4.15": NativeProfile("2.4.15", "baip人模2.4.14", "oxal_baipo_mc_body_2_4_14.blend", "oxal_armor_parts_2_4_2.blend", "ARMOR_2_4_2.json", "LAYER_RESOLUTION_UNIFIED.json", "24916229605949ab611944d6c7c00296a680bc92ef7cc569df4ed3407b179265"),
    "2.4.16": NativeProfile("2.4.16", "baip人模2.4.14", "oxal_baipo_mc_body_2_4_14.blend", "oxal_armor_parts_2_4_2.blend", "ARMOR_2_4_2.json", "LAYER_RESOLUTION_UNIFIED.json", "24916229605949ab611944d6c7c00296a680bc92ef7cc569df4ed3407b179265"),
    "2.4.17": NativeProfile("2.4.17", "baip人模2.4.17", "oxal_baipo_mc_body_2_4_17.blend", "oxal_armor_parts_2_4_17.blend", "ARMOR_2_4_17.json", "LAYER_RESOLUTION_UNIFIED.json", "24916229605949ab611944d6c7c00296a680bc92ef7cc569df4ed3407b179265"),
    "2.4.18": NativeProfile("2.4.18", "baip人模2.4.18", "oxal_baipo_mc_body_2_4_18.blend", "oxal_armor_parts_2_4_17.blend", "ARMOR_2_4_17.json", "LAYER_RESOLUTION_UNIFIED.json", "24916229605949ab611944d6c7c00296a680bc92ef7cc569df4ed3407b179265"),
    "2.4.19": NativeProfile("2.4.19", "baip人模2.4.19", "oxal_baipo_mc_body_2_4_19.blend", "oxal_armor_parts_2_4_17.blend", "ARMOR_2_4_17.json", "LAYER_RESOLUTION_UNIFIED.json", "24916229605949ab611944d6c7c00296a680bc92ef7cc569df4ed3407b179265"),
}
# 2.4.20 builds the lid keys on the private copy after the eight heads are joined.
_PROFILES["2.4.20"] = replace(_PROFILES["2.4.19"], version="2.4.20")
# 2.4.21 corrects UVs on private capes without replacing the shared source.
_PROFILES[CURRENT] = replace(_PROFILES["2.4.20"], version=CURRENT)


def profile(root=None) -> NativeProfile:
    version = CURRENT if root is None else root.get(VERSION)
    if version not in _PROFILES:
        raise ValueError("人模资源版本未知，未使用其它版本模板修改现有实例")
    return _PROFILES[version]


def model_version(root=None):
    return profile(root).version


def root_name(root=None):
    return profile(root).collection


def body_path(root=None):
    return DATA / profile(root).body


def armor_path(root):
    return DATA / profile(root).armor


def armor_declaration(root):
    return DATA / profile(root).armor_metadata


def layer_declaration(root=None):
    return DATA / profile(root).layer_metadata


def is_skin_material(material):
    if material.get(SKIN_ROLE) == "skin":
        return True
    from .human import source_name

    return "白珀人模V2.0" in source_name(material)


def skin_nodes(material: Any) -> tuple[bpy.types.ShaderNodeTexImage, ...]:
    if not material.node_tree:
        return ()
    if material.get(SKIN_ROLE) == "skin":
        marked = tuple(node for node in material.node_tree.nodes if node.get(SKIN_INPUT) == 1)
        samplers = tuple(node for node in material.node_tree.nodes if node.type == "TEX_IMAGE")
        if len(marked) != 1 or marked != samplers:
            raise ValueError("人模统一皮肤采样器的来源角色已改变，未替换皮肤")
        return cast(tuple[bpy.types.ShaderNodeTexImage, ...], marked)
    return tuple(cast(bpy.types.ShaderNodeTexImage, node) for node in material.node_tree.nodes if node.type == "TEX_IMAGE")


def skin_materials(root):
    current = model_version(root) in UNIFIED_VERSIONS
    materials = {slot.material for obj in tuple(root.all_objects) for slot in obj.material_slots
                 if slot.material and is_skin_material(slot.material)}
    if not materials or (current and (len(materials) != 1 or next(iter(materials)).get(SKIN_ROLE) != "skin")):
        raise ValueError("人模统一皮肤材质的来源角色缺失或不唯一")
    return materials


def skin_modifier_inputs(obj):
    """Image inputs used by the native head and by the pixel-layer geometry."""
    for modifier in obj.modifiers:
        tree = modifier.node_group if modifier.type == "NODES" else None
        skin_cap = (tree and tree.get("blockloom_cap_revision") and
                    any(slot.material and is_skin_material(slot.material) for slot in obj.material_slots))
        if tree and (tree.get("bp_second_layer_geometry") or tree.get(HEAD_HD_MARKER) or skin_cap):
            for socket in tree.interface.items_tree:
                if getattr(socket, "in_out", "") == "INPUT" and socket.name == "Image":
                    yield modifier, socket.identifier


def skin_image(root):
    images = {node.image for material in skin_materials(root) for node in skin_nodes(material)}
    if len(images) != 1 or None in images:
        raise ValueError("人模主皮肤图像缺失或不唯一")
    return next(iter(images))
