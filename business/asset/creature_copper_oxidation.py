"""Four native texture stages for the Copper Golem's viewport pose control."""

import re
from typing import Any, cast

import bpy

from ...util.geometry_nodes import input_path
from .asset_catalog import resource
from .creature_controls import (
    _EYE_SLIDER,
    _add_vertical_toggle,
    _ensure_single_prop_driver,
)

SLIDER = "外观 · 氧化"
STAGE = "oxal_copper_oxidation"
MODIFIER = "铜傀儡 · 氧化"
_TEXTURES = {"copper_golem", "copper_golem_eyes"}
_STAGES = ("", "_exposed", "_weathered", "_oxidized")


def _texture_key(node):
    if node.type == "TEX_IMAGE" and node.image:
        return re.sub(r"\.\d+$", "", node.image.name).removesuffix(".png")
    return ""


def _stage_materials(sources, track):
    images = {}
    variants = {}
    for material in sources:
        stages = [material]
        for suffix in _STAGES[1:]:
            variant = material.copy()
            track(variant)
            variant.name = material.name + suffix
            for node in variant.node_tree.nodes:
                key = _texture_key(node)
                if key not in _TEXTURES:
                    continue
                name = key + suffix
                if name not in images:
                    path = resource("entity/copper_golem/" + name, "textures", ".png")
                    image = bpy.data.images.load(str(path), check_existing=False)
                    track(image)
                    original = cast(bpy.types.ShaderNodeTexImage, node).image
                    if original is not None and original.colorspace_settings and image.colorspace_settings:
                        image.colorspace_settings.name = original.colorspace_settings.name
                    image.pack()
                    images[name] = image
                node.image = images[name]
            stages.append(variant)
        variants[material] = stages
    return variants


def _material_group(variants, track):
    group = cast(bpy.types.GeometryNodeTree, bpy.data.node_groups.new(MODIFIER, "GeometryNodeTree"))
    track(group)
    interface = cast(bpy.types.NodeTreeInterface, group.interface)
    interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    stage = cast(bpy.types.NodeTreeInterfaceSocketInt,
                 interface.new_socket(name="氧化阶段", in_out="INPUT", socket_type="NodeSocketInt"))
    stage.min_value, stage.max_value = 0, len(_STAGES) - 1
    nodes, links = group.nodes, group.links
    source = nodes.new("NodeGroupInput")
    output = nodes.new("NodeGroupOutput")
    switch = cast(bpy.types.GeometryNodeIndexSwitch, nodes.new("GeometryNodeIndexSwitch"))
    switch.data_type = "GEOMETRY"
    switch.index_switch_items.clear()
    for _ in _STAGES:
        switch.index_switch_items.new()
    # Blender's stubs describe only the static sockets; the four stage
    # sockets are created by index_switch_items above.
    switch_inputs = cast(Any, switch.inputs)
    switch_outputs = cast(Any, switch.outputs)
    links.new(source.outputs["氧化阶段"], switch_inputs["Index"])
    links.new(source.outputs["Geometry"], switch_inputs[1])
    for index in range(1, len(_STAGES)):
        geometry = source.outputs["Geometry"]
        for material, stages in variants.items():
            selection = nodes.new("GeometryNodeMaterialSelection")
            cast(bpy.types.NodeSocketMaterial, selection.inputs["Material"]).default_value = material
            replace = nodes.new("GeometryNodeSetMaterial")
            cast(bpy.types.NodeSocketMaterial, replace.inputs["Material"]).default_value = stages[index]
            links.new(geometry, replace.inputs["Geometry"])
            links.new(selection.outputs["Selection"], replace.inputs["Selection"])
            geometry = replace.outputs["Geometry"]
        links.new(geometry, switch_inputs[index + 1])
    links.new(switch_outputs[0], output.inputs["Geometry"])
    return group, stage.identifier


def install(root, rig, track):
    eye = rig.data.bones[_EYE_SLIDER]
    head = rig.data.bones["头"]
    position = eye.head_local.copy()
    position.x = 2 * head.head_local.x - position.x
    span = float(eye["oxal_selector_span"])
    position.z += span
    rig[STAGE] = 0
    rig.id_properties_ui(STAGE).update(
        min=0, max=3, description="0 未氧化，1 斑驳，2 锈蚀，3 完全氧化")
    _add_vertical_toggle(root, rig, SLIDER, STAGE, position, span, track, stops=len(_STAGES))
    sources = set()
    objects = []
    for obj in root.all_objects:
        if obj.type != "MESH":
            continue
        materials = {
            slot.material for slot in obj.material_slots
            if slot.material and slot.material.node_tree
            and any(_texture_key(node) in _TEXTURES for node in slot.material.node_tree.nodes)
        }
        if materials:
            sources.update(materials)
            objects.append(obj)
    group, stage = _material_group(_stage_materials(sorted(sources, key=lambda m: m.name), track), track)
    for obj in objects:
        modifier = cast(bpy.types.NodesModifier, obj.modifiers.new(MODIFIER, "NODES"))
        modifier.node_group = group
        _ensure_single_prop_driver(
            obj, input_path(modifier, stage), rig, f'["{STAGE}"]', "stage", "stage")
