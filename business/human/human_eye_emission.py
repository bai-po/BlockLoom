"""Editable emission for the native BaiPo iris and sclera surfaces."""

from array import array
from typing import Any, cast

import bpy

from ...util.geometry_nodes import input_path
from ...util.ownership import require_no_external_users, require_owned
from ..asset.asset_geometry import Creation
from .human_source import SKIN_ROLE
from .human_state import EYE_EMISSION_CHANNELS

NODE = "眼睛自发光"
_SCHEMA = "blockloom_eye_emission"
_MASK = "BlockLoom_EyeEmission"
_ROLES = "BP_EyeSpriteFace"
_VARIANT = "V3_HeadVariant"
_BACKING = "BP_SkinFaceHalf"
_WINDOW_UV = "V3_EyeWindowUV"
_SCLERA_CENTER = 32
_BLINK = ("左眼闭合", "右眼闭合")


def target(root: Any) -> tuple[Any, Any] | None:
    heads = [obj for obj in root.all_objects if obj.type == "MESH"
             and all(name in obj.data.attributes for name in (_ROLES, _VARIANT, _BACKING))]
    if len(heads) != 1:
        return None
    head = heads[0]
    skins = {slot.material for slot in head.material_slots
             if slot.material and slot.material.get(SKIN_ROLE) == "skin"}
    return (head, skins.pop()) if len(skins) == 1 else None


def controls(material: Any) -> Any:
    tree = material.node_tree
    if tree:
        return next((node for node in tree.nodes
                     if node.type == "GROUP" and node.get(_SCHEMA) == 1), None)
    return None


def _mask_values(mesh: Any) -> array:
    attrs = mesh.attributes
    variant, roles, half = (attrs[name] for name in (_VARIANT, _ROLES, _BACKING))
    if any(attr.domain != "FACE" or attr.data_type != "INT" for attr in (variant, roles, half)):
        raise ValueError("原生眼部面的标识格式已改变")
    basis = mesh.shape_keys.reference_key.data
    uv = attrs.get(_WINDOW_UV)
    if uv is None or uv.domain != "CORNER" or uv.data_type != "FLOAT_VECTOR":
        raise ValueError("缺少原生眼孔 UV")
    values = array("f", [0]) * (3 * len(mesh.loops))
    uv.data.foreach_get("vector", values)
    if any(values[2::3]):
        raise ValueError("原眼孔 UV 的第三分量已有用途，保留原材质")

    def write(loop, vector):
        start = 3 * loop
        if any(values[start:start + 3]):
            raise ValueError("原眼球或眼白面已有眼孔 UV，保留原材质")
        values[start:start + 3] = array("f", vector)

    for style in range(7):
        faces = [face for face in mesh.polygons if variant.data[face.index].value == style]
        backing = [face for face in faces if half.data[face.index].value == 2]
        eyes = [tuple([face for face in faces if roles.data[face.index].value == side * role]
                      for role in (1, 2)) for side in (1, -1)]
        if any(not pupil or not window for pupil, window in eyes):
            raise ValueError(f"眼型 T{style} 缺少原生眼球或眼孔")
        if not backing:
            # The refined T4/T6 layouts use recessed plates instead of a
            # crossing face. Their calibrated plane is 0.0035 behind the iris
            # and remains identifiable after the native face subdivision.
            depth = min(basis[i].co.x for pupils, _ in eyes for pupil in pupils for i in pupil.vertices) - 0.0035
            backing = [face for face in faces if roles.data[face.index].value == 0
                       and abs(face.normal.x) > 0.999
                       and all(abs(basis[i].co.x - depth) < 0.0002 for i in face.vertices)]
        if not backing:
            raise ValueError(f"眼型 T{style} 缺少原生眼球、眼孔或眼白底片")

        # The unified head's rest mesh faces local +X. Use the authored
        # windows to project onto its backing, in local Z (across) and Y (up).
        openings = [[basis[i].co for face in window for i in face.vertices] for _, window in eyes]
        widths = [(min(p.z for p in points), max(p.z for p in points)) for points in openings]
        bottom = max(min(p.y for p in points) for points in openings)
        top = min(max(p.y for p in points) for points in openings)
        if top - bottom < 1e-5 or any(end - start < 1e-5 for start, end in widths):
            raise ValueError(f"眼型 T{style} 的眼孔范围无效")

        for side, (pupils, _window) in enumerate(eyes):
            mask = (0, 2, -1) if side == 0 else (2, 0, -1)
            for pupil in pupils:
                for loop in pupil.loop_indices:
                    write(loop, mask)
        for face in backing:
            for loop in face.loop_indices:
                p = basis[mesh.loops[loop].vertex_index].co
                across = [(2 * p.z - start - end) / (end - start) for start, end in widths]
                height = (2 * p.y - bottom - top) / (top - bottom)
                if _SCLERA_CENTER + height < 1:
                    raise ValueError("眼白底片的坐标超出可编码范围")
                # Z=0 preserves original eye-window UV; -1 identifies iris.
                write(loop, (*across, _SCLERA_CENTER + height))
    return values


def _graph(tx: Creation) -> Any:
    tree: Any = tx.track(bpy.data.node_groups.new("白珀 · " + NODE, "ShaderNodeTree"))
    socket = tree.interface.new_socket
    for color, strength, default in EYE_EMISSION_CHANNELS:
        socket(name=color, in_out="INPUT", socket_type="NodeSocketColor").default_value = default
        amount = socket(name=strength, in_out="INPUT", socket_type="NodeSocketFloat")
        amount.min_value = 0.0
        amount.default_value = 0.0
        amount.description = "亮度为 0 时关闭此区域的自发光"
    for name in _BLINK:
        socket(name=name, in_out="INPUT", socket_type="NodeSocketFloat").hide_value = True
    socket(name="眼孔坐标与遮罩", in_out="INPUT", socket_type="NodeSocketVector").hide_value = True
    socket(name="颜色", in_out="OUTPUT", socket_type="NodeSocketColor")
    socket(name="亮度", in_out="OUTPUT", socket_type="NodeSocketFloat")
    socket(name="原眼孔 UV", in_out="OUTPUT", socket_type="NodeSocketVector")
    nodes, link = tree.nodes, tree.links.new
    source, output = nodes.new("NodeGroupInput"), nodes.new("NodeGroupOutput")
    region = nodes.new("ShaderNodeSeparateXYZ")
    packed = source.outputs["眼孔坐标与遮罩"]
    link(packed, region.inputs[0])

    def scalar(op, label, first, second):
        node = nodes.new("ShaderNodeMath")
        node.operation, node.label = op, label
        for index, value in enumerate((first, second)):
            if isinstance(value, (int, float)):
                node.inputs[index].default_value = value
            else:
                link(value, node.inputs[index])
        return node.outputs[0]

    left, right, zone = region.outputs
    original_uv = nodes.new("ShaderNodeVectorMath")
    original_uv.operation = "SCALE"
    link(packed, original_uv.inputs[0])
    link(scalar("LESS_THAN", "还原原生眼孔 UV", scalar("ABSOLUTE", "", zone, 0), 0.5),
         original_uv.inputs["Scale"])
    link(original_uv.outputs["Vector"], output.inputs["原眼孔 UV"])
    visible = []
    for side, blink in zip((left, right), _BLINK, strict=True):
        inside = scalar("LESS_THAN", "眼孔横向范围", scalar("ABSOLUTE", "", side, 0), 1)
        opened = scalar("LESS_THAN", "眨眼全闭时熄灭", source.outputs[blink], 0.999)
        visible.append(scalar("MULTIPLY", "仅开放的眼孔", inside, opened))
    eye = scalar("MAXIMUM", "左右眼", *visible)
    pupil = scalar("LESS_THAN", "眼球面", zone, -0.5)
    height = scalar("SUBTRACT", "眼孔高度", zone, _SCLERA_CENTER)
    white = scalar("LESS_THAN", "眼白底片的眼孔高度", scalar("ABSOLUTE", "", height, 0), 1)
    amounts = []
    for mask, (_color, strength, _default) in zip((pupil, white), EYE_EMISSION_CHANNELS, strict=True):
        amounts.append(scalar("MULTIPLY", strength, mask, source.outputs[strength]))

    mix = nodes.new("ShaderNodeMixRGB")
    mix.label = "按表面选择发光颜色"
    link(pupil, mix.inputs[0])
    link(source.outputs[EYE_EMISSION_CHANNELS[1][0]], mix.inputs[1])
    link(source.outputs[EYE_EMISSION_CHANNELS[0][0]], mix.inputs[2])
    link(mix.outputs[0], output.inputs["颜色"])
    total = scalar("ADD", "眼球与眼白", *amounts)
    link(scalar("MULTIPLY", "仅开放眼部发光", eye, total), output.inputs["亮度"])
    return tree


def install(tx: Creation, head: Any, material: Any) -> None:
    if controls(material):
        return
    tree = material.node_tree
    surface_outputs = [node for node in tree.nodes if node.type == "OUTPUT_MATERIAL"
                       and node.is_active_output] if tree else []
    surfaces = {edge.from_node for node in surface_outputs for edge in node.inputs["Surface"].links}
    if len(surfaces) != 1 or any(node.type != "BSDF_PRINCIPLED" for node in surfaces):
        raise ValueError("皮肤表面已自定义，保留原材质")
    surface = surfaces.pop()
    color, strength = (surface.inputs[name] for name in ("Emission Color", "Emission Strength"))
    from .human_armor import animated

    if (NODE in tree.nodes or any(port.is_linked or animated(tree, port.path_from_id("default_value"))
                                 for port in (color, strength))
            or (strength.default_value and any(color.default_value[:3]))):
        raise ValueError("皮肤已有自发光设置，保留原材质")
    readers = [node for node in tree.nodes if node.type == "ATTRIBUTE"
               and node.attribute_type == "GEOMETRY" and node.attribute_name == _WINDOW_UV]
    if len(readers) != 1 or any(port.is_linked for port in readers[0].outputs if port.name != "Vector"):
        raise ValueError("皮肤眼孔 UV 接线已自定义，保留原材质")
    reader = readers[0]
    source = reader.outputs["Vector"]
    consumers = [edge.to_socket for edge in source.links]
    if not consumers:
        raise ValueError("材质缺少原生眼孔 UV 接线，保留原材质")
    mesh = head.data
    if _MASK in mesh.attributes:
        raise ValueError("头部已有同名眼部遮罩，保留原网格")
    keys = mesh.shape_keys
    blink = [keys.key_blocks.get(f"T0::闭{side}眼") if keys else None for side in ("左", "右")]
    if keys is None or any(key is None for key in blink):
        raise ValueError("缺少原生眼皮闭合控制")
    values = _mask_values(mesh)
    mask = mesh.attributes.new(_MASK, "FLOAT_VECTOR", "CORNER")
    tx.on_rollback(lambda: mesh.attributes.remove(mesh.attributes[_MASK]))
    mask.data.foreach_set("vector", values)

    graph = _graph(tx)
    def restore_uv():
        reader.attribute_name = _WINDOW_UV
        for port in consumers:
            tree.links.new(source, port)

    tx.on_rollback(restore_uv)
    node = tree.nodes.new("ShaderNodeGroup")
    tx.on_rollback(lambda: tree.nodes.remove(node))
    node.name = node.label = NODE
    node.node_tree = graph
    node[_SCHEMA] = 1
    node.width = 245
    node.location = (surface.location_absolute.x, surface.location_absolute.y + 310)
    # Reuse the UV attribute slot. The unified material is at EEVEE's limit.
    reader.attribute_name = _MASK
    tree.links.new(source, node.inputs["眼孔坐标与遮罩"])
    for port in consumers:
        tree.links.new(node.outputs["原眼孔 UV"], port)
    expressions = head.modifiers.get("白珀 · 原生瞳孔表情")
    for name, key in zip(_BLINK, blink, strict=True):
        port = node.inputs[name]
        port.hide = True
        path = port.path_from_id("default_value")
        driver = tree.driver_add(path).driver
        tx.on_rollback(lambda p=path: tree.driver_remove(p))
        driver.type = "AVERAGE"
        var = driver.variables.new()
        var.name = "blink"
        var.type = "SINGLE_PROP"
        var.targets[0].id_type = "KEY"
        var.targets[0].id = keys
        var.targets[0].data_path = cast(bpy.types.ShapeKey, key).path_from_id("value")
        if expressions and expressions.node_group and head.animation_data:
            mode = expressions.node_group.interface.items_tree.get(name[0] + "眼表情")
            curve = head.animation_data.drivers.find(input_path(expressions, mode.identifier)) if mode else None
            if (curve and not curve.mute and curve.driver.type == "SCRIPTED"
                    and {v.name for v in curve.driver.variables} == {"v", "emote"}
                    and all(v.type == "TRANSFORMS" for v in curve.driver.variables)):
                # Read the same rig controls as the glyph selector. Reading
                # the modifier input itself would lag its evaluated driver.
                for source in curve.driver.variables:
                    var = driver.variables.new()
                    var.name, var.type = source.name, source.type
                    for field in ("id", "bone_target", "transform_type", "transform_space", "rotation_mode"):
                        setattr(var.targets[0], field, getattr(source.targets[0], field))
                driver.type = "SCRIPTED"
                driver.expression = f"max(blink, 1 <= ({curve.driver.expression}) <= 3)"
    tree.links.new(node.outputs["颜色"], color)
    tree.links.new(node.outputs["亮度"], strength)


def prepare(scene: Any, root: Any) -> str:
    binding = target(root)
    if binding is None:
        raise ValueError("该人模缺少可识别的原生眼球和眼白")
    head, material = binding
    if controls(material):
        return "已具备眼睛自发光控件"
    require_owned(root, (head, head.data, material))
    require_no_external_users(cast(bpy.types.Scene, scene), root, (head.data, material))
    with Creation() as tx:
        install(tx, head, material)
        tx.prepare_commit(root)
        tx.finish_commit()
    return "已添加眼睛自发光控件，亮度 0 时关闭"
