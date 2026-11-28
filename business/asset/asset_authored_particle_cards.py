"""Preserve the authored UVs while giving flat V1.4 sprites a solid-view silhouette."""

from array import array

import bpy

from .asset_geometry import mesh_object


def prepare(tx, obj, cache):
    mesh = obj.data
    if (
        not isinstance(mesh, bpy.types.Mesh)
        or len(mesh.polygons) != 1
        or mesh.shape_keys
        or obj.vertex_groups
        or not mesh.uv_layers.active
        or not obj.material_slots
    ):
        return
    face = mesh.polygons[0]
    mat = obj.material_slots[face.material_index].material
    if len(face.vertices) != 4 or not mat or not mat.node_tree:
        return
    key = mesh, mat
    if key in cache:
        obj.data = cache[key]
        return
    textures = [n for n in mat.node_tree.nodes if n.type == "TEX_IMAGE" and n.image]
    if len(textures) != 1:
        return
    sampler = textures[0]
    image = sampler.image
    w, h = image.size
    if w * h > 262144:
        return
    source = sampler.inputs["Vector"].links
    upstream = source[0].from_node if source else None
    atlas_rows, atlas_cols = 1, 1
    if (
        upstream
        and upstream.type == "GROUP"
        and upstream.inputs.get("行数")
        and upstream.inputs.get("列数")
    ):
        atlas_rows = max(1, round(upstream.inputs["行数"].default_value))
        atlas_cols = max(1, round(upstream.inputs["列数"].default_value))
    elif upstream and upstream.type not in {"TEX_COORD", "UVMAP"}:
        # Arbitrary shader mappings can sample another part of the sheet.
        return
    if w % atlas_cols or h % atlas_rows:
        return
    uvs = [mesh.uv_layers.active.data[i].uv.copy() for i in face.loop_indices]
    points = [mesh.vertices[i].co.copy() for i in face.vertices]
    tw, th = w // atlas_cols, h // atlas_rows

    def steps(delta):
        return min(32, max(1, round(max(abs(delta.x) * tw, abs(delta.y) * th))))

    nx, ny = steps(uvs[1] - uvs[0]), steps(uvs[3] - uvs[0])
    pixels = array("f", [0]) * len(image.pixels)
    image.pixels.foreach_get(pixels)
    verts, polys, coords, indices = [], [], [], []
    palette = {}
    materials = []
    for y in range(ny):
        for x in range(nx):
            u, v = (
                uvs[0]
                + (uvs[1] - uvs[0]) * ((x + 0.5) / nx)
                + (uvs[3] - uvs[0]) * ((y + 0.5) / ny)
            )
            px, py = min(tw - 1, max(0, int(u * tw))), min(th - 1, max(0, int(v * th)))
            offset = next(
                (
                    i
                    for row in range(atlas_rows)
                    for col in range(atlas_cols)
                    if pixels[(i := 4 * ((row * th + py) * w + col * tw + px)) + 3]
                    > 0.06
                ),
                None,
            )
            if offset is None:
                continue
            rgb = tuple(round(pixels[offset + i], 2) for i in range(3))
            if rgb not in palette:
                if len(palette) < 8:
                    material = tx.track(mat.copy())
                    material.diffuse_color = (*rgb, 1)
                    material.node_tree.nodes.active = material.node_tree.nodes[
                        sampler.name
                    ]
                    palette[rgb] = len(materials)
                    materials.append(material)
                else:
                    rgb = min(
                        palette, key=lambda c: sum((a - b) ** 2 for a, b in zip(c, rgb))
                    )
            corners = (
                (x / nx, y / ny),
                ((x + 1) / nx, y / ny),
                ((x + 1) / nx, (y + 1) / ny),
                (x / nx, (y + 1) / ny),
            )

            def quad(values, u, v):
                return (
                    values[0].lerp(values[1], u).lerp(values[3].lerp(values[2], u), v)
                )

            start = len(verts)
            verts.extend(quad(points, u, v) for u, v in corners)
            polys.append(tuple(range(start, start + 4)))
            coords.append([quad(uvs, u, v) for u, v in corners])
            indices.append(palette[rgb])
    if not polys:
        return
    proxy = mesh_object(
        tx, mesh.name + " · 像素轮廓", verts, polys, coords, materials, indices
    )
    cache[key] = obj.data = proxy.data
    tx.forget(proxy)
    bpy.data.objects.remove(proxy)
