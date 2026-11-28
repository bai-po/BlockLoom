"""Minecraft particle cards with a pixel silhouette in solid and textured views."""

import json
from array import array

import bpy

from .asset_geometry import driver, mesh_object


def textured_card(transaction, material_for, texture, color, label):
    material = material_for("minecraft:" + texture, slot=label)
    tree = material.node_tree
    sampler = tree.nodes["OXAL Source Texture"]
    tree.nodes.active = sampler
    tree.nodes["OXAL Tint"].inputs[2].default_value = (*color, 1)
    image = sampler.image
    width, height = image.size
    pixels = array("f", [0]) * (width * height * 4)
    image.pixels.foreach_get(pixels)
    # Bound workbench topology for HD packs. UVs still sample the full image.
    animation = json.loads(material.get("oxal_mc_studio_texture_animation", "null"))
    tiles_x, tiles_y, sequence, _ = animation or (1, 1, [(0, 1)], False)
    tile_w, tile_h = width // tiles_x, height // tiles_y
    cols, rows = min(64, tile_w), min(64, tile_h)
    tile_offsets = [
        (index % tiles_x * tile_w, height - (index // tiles_x + 1) * tile_h)
        for index in dict.fromkeys(index for index, _ in sequence)
    ]
    vertices, faces, uvs, indices = [], [], [], []
    palette = {}
    materials = []
    for y in range(rows):
        for x in range(cols):
            px, py = int((x + 0.5) * tile_w / cols), int((y + 0.5) * tile_h / rows)
            offset = next(
                (
                    pos
                    for ox, oy in tile_offsets
                    if pixels[(pos := 4 * ((oy + py) * width + ox + px)) + 3] >= 0.08
                ),
                None,
            )
            if offset is None:
                continue
            rgb = tuple(
                round(min(1, pixels[offset + i] * color[i]), 2) for i in range(3)
            )
            if rgb not in palette and len(palette) == 16:
                rgb = min(
                    palette, key=lambda c: sum((c[i] - rgb[i]) ** 2 for i in range(3))
                )
            if rgb not in palette:
                slot = material if not materials else transaction.track(material.copy())
                slot.diffuse_color = (*rgb, 1)
                palette[rgb] = len(materials)
                materials.append(slot)
            u0, v0, u1, v1 = x / cols, y / rows, (x + 1) / cols, (y + 1) / rows
            corners = [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]
            first = len(vertices)
            vertices.extend((u - 0.5, v - 0.5, 0) for u, v in corners)
            faces.append(tuple(range(first, first + 4)))
            uvs.append(corners)
            indices.append(palette[rgb])
    if not faces:
        raise ValueError("粒子贴图没有可见像素：" + texture)
    xmin, xmax = min(p[0] for p in vertices), max(p[0] for p in vertices)
    ymin, ymax = min(p[1] for p in vertices), max(p[1] for p in vertices)
    span = max(xmax - xmin, ymax - ymin)
    vertices = [
        ((x - (xmin + xmax) / 2) / span, (y - (ymin + ymax) / 2) / span, z)
        for x, y, z in vertices
    ]
    obj = mesh_object(transaction, label, vertices, faces, uvs, materials, indices)
    if animation:
        _animated_silhouette(transaction, obj, image, tiles_x, tiles_y, sequence)
    return obj


def _animated_silhouette(tx, obj, image, columns, rows, sequence):
    """Sample the current tile at each face centre, including in Workbench."""
    group = tx.track(bpy.data.node_groups.new("粒子 · 动画帧轮廓", "GeometryNodeTree"))
    for direction in ("INPUT", "OUTPUT"):
        group.interface.new_socket(
            name="Geometry", in_out=direction, socket_type="NodeSocketGeometry"
        )
    nodes, link = group.nodes, group.links.new
    source, output = nodes.new("NodeGroupInput"), nodes.new("NodeGroupOutput")
    tile = nodes.new("ShaderNodeValue")
    total = sum(duration for _, duration in sequence)
    curve = driver(
        tile.outputs[0], "default_value", f"((frame-1)*20*base/max(fps,1))%{total}"
    )
    for name, path in (("base", "render.fps_base"), ("fps", "render.fps")):
        var = curve.driver.variables.new()
        var.name = name
        var.targets[0].id_type = "SCENE"
        var.targets[0].id = bpy.context.scene
        var.targets[0].data_path = path

    def scalar(op, socket, amount):
        n = nodes.new("ShaderNodeMath")
        n.operation = op
        link(socket, n.inputs[0])
        n.inputs[1].default_value = amount
        return n.outputs[0]

    indices = [index for index, _ in sequence]
    durations = [duration for _, duration in sequence]
    if indices == list(range(len(sequence))) and len(set(durations)) == 1:
        index_socket = scalar(
            "FLOOR", scalar("DIVIDE", tile.outputs[0], durations[0]), 0
        )
    else:
        # Non-uniform or repeated tiles use the same cumulative-duration rule as the shader.
        last = nodes.new("ShaderNodeValue")
        last.outputs[0].default_value = indices[-1]
        index_socket, elapsed = last.outputs[0], 0
        for i, duration in enumerate(durations[:-1]):
            elapsed += duration
            if indices[i] == indices[i + 1]:
                continue
            before = scalar("LESS_THAN", tile.outputs[0], elapsed)
            jump = scalar("MULTIPLY", before, indices[i] - indices[i + 1])
            add = nodes.new("ShaderNodeMath")
            add.operation = "ADD"
            link(index_socket, add.inputs[0])
            link(jump, add.inputs[1])
            index_socket = add.outputs[0]

    attr = nodes.new("GeometryNodeInputNamedAttribute")
    attr.data_type = "FLOAT_VECTOR"
    attr.inputs["Name"].default_value = "UVMap"
    uv = nodes.new("ShaderNodeVectorMath")
    uv.operation = "MULTIPLY"
    link(attr.outputs["Attribute"], uv.inputs[0])
    uv.inputs[1].default_value = (1 / columns, 1 / rows, 1)
    x = scalar("DIVIDE", scalar("MODULO", index_socket, columns), columns)
    row = scalar("FLOOR", scalar("DIVIDE", index_socket, columns), 0)
    y = scalar("ADD", scalar("MULTIPLY", row, -1 / rows), 1 - 1 / rows)
    offset = nodes.new("ShaderNodeCombineXYZ")
    link(x, offset.inputs[0])
    link(y, offset.inputs[1])
    mapped = nodes.new("ShaderNodeVectorMath")
    mapped.operation = "ADD"
    link(uv.outputs[0], mapped.inputs[0])
    link(offset.outputs[0], mapped.inputs[1])
    tex = nodes.new("GeometryNodeImageTexture")
    tex.inputs["Image"].default_value = image
    tex.interpolation = "Closest"
    link(mapped.outputs[0], tex.inputs["Vector"])
    delete = nodes.new("GeometryNodeDeleteGeometry")
    delete.domain = "FACE"
    link(source.outputs["Geometry"], delete.inputs["Geometry"])
    link(scalar("LESS_THAN", tex.outputs["Alpha"], 0.08), delete.inputs["Selection"])
    link(delete.outputs["Geometry"], output.inputs["Geometry"])
    obj.modifiers.new("原生粒子帧轮廓", "NODES").node_group = group
