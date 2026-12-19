"""Flatten the evaluated villager skin, before expression and damage effects."""

import struct
import zlib
from array import array
from math import ceil, floor

import bpy

from .creature_packs import KEY


def is_villager(root) -> bool:
    return root is not None and root.get("blockloom_creature_key") in (
        "villager",
        "zombie_villager",
        "baby_villager",
        "baby_zombie_villager",
    )


def _selection(root):
    if not is_villager(root):
        raise ValueError("需要村民或僵尸村民")
    key = root["blockloom_creature_key"]
    baby = key.startswith("baby_")
    family = key.removeprefix("baby_")
    prefix = "minecraft:entity/" + family + "/"
    base = prefix + family + ("_baby" if baby else "")
    graph = bpy.context.evaluated_depsgraph_get()
    seen = set()
    for obj in root.all_objects:
        for slot in obj.material_slots:
            mat = slot.material
            if not mat or mat in seen or not mat.node_tree:
                continue
            seen.add(mat)
            nodes = mat.node_tree.nodes
            images = {
                n[KEY]: n.image for n in nodes if n.type == "TEX_IMAGE" and n.get(KEY)
            }
            if base not in images:
                continue
            tree = mat.evaluated_get(graph).node_tree
            chosen = {}
            for n in tree.nodes:
                if (
                    n.type == "VALUE"
                    and n.label.startswith("贴图选择 · ")
                    and n.outputs[0].default_value > 0.5
                ):
                    _, group, variant = n.label.split(" · ")
                    chosen[group] = variant
            if "type" not in chosen or "profession" not in chosen:
                continue
            keys = [base, prefix + ("baby/" if baby else "type/") + chosen["type"]]
            if chosen["profession"] != "none":
                keys.append(prefix + "profession/" + chosen["profession"])
            if all(images.get(k) for k in keys):
                return keys, [images[k] for k in keys], tree, baby
    raise ValueError("找不到已求值的村民外观贴图")


def active_keys(root) -> list[str]:
    return _selection(root)[0]


def _scalar(socket):
    if not socket.is_linked:
        return socket.default_value
    node = socket.links[0].from_node
    if node.type == "VALUE":
        return node.outputs[0].default_value
    if node.type == "MATH" and node.operation in {"ADD", "MULTIPLY"}:
        a, b = (_scalar(s) for s in node.inputs[:2])
        return a + b if node.operation == "ADD" else a * b
    raise ValueError("村民头饰遮罩节点不兼容")


def _show_hat(tree):
    # MAXIMUM(non-head UV.x, sum of allowed biome/profession pairs)
    for n in tree.nodes:
        if n.type == "MATH" and n.operation == "MAXIMUM" and n.inputs[0].is_linked:
            source = n.inputs[0].links[0].from_node
            if (
                source.type == "SEPXYZ"
                and source.inputs[0].links[0].from_node.uv_map == "白珀外观·非头部"
            ):
                return _scalar(n.inputs[1]) > 0.5
    raise ValueError("村民头饰遮罩缺失")


def _uv_samples(mesh, size, adult):
    # Map each covered texel centre from the skin to the adult profession UV.
    uv = mesh.uv_layers.get("原版 UV") or mesh.uv_layers.get("UVMap")
    if not uv:
        return
    for tri in mesh.loop_triangles:
        i, j, k = tri.loops
        a, b, c = (uv.data[t].uv * size for t in (i, j, k))
        ab, ac = b - a, c - a
        det = ab.x * ac.y - ab.y * ac.x
        if abs(det) < 1e-9:
            continue
        p, q, r = a, b, c
        if adult:
            p, q, r = (adult.data[t].uv.copy() for t in (i, j, k))
        for y in range(
            max(0, floor(min(a.y, b.y, c.y))), min(size, ceil(max(a.y, b.y, c.y)))
        ):
            for x in range(
                max(0, floor(min(a.x, b.x, c.x))), min(size, ceil(max(a.x, b.x, c.x)))
            ):
                dx, dy = x + 0.5 - a.x, y + 0.5 - a.y
                u = (dx * ac.y - dy * ac.x) / det
                v = (dy * ab.x - dx * ab.y) / det
                if min(u, v, 1 - u - v) >= -1e-6:
                    yield (
                        y * size + x,
                        (p * (1 - u - v) + q * u + r * v if adult else None),
                    )


def _mapping(root, size, baby, hide_hat, job_size):
    hidden = bytearray(size * size) if hide_hat else None
    remap = array("i", [-1]) * (size * size) if baby and job_size else None
    if hide_hat or (baby and job_size):
        for obj in root.all_objects:
            if obj.type != "MESH":
                continue
            layers = obj.data.uv_layers
            mask = layers.get("白珀外观·非头部")
            if not mask or not mask.data:
                continue
            hide = hide_hat and mask.data[0].uv.x < 0.5
            adult = layers.get("白珀外观·成年职业UV") if baby and job_size else None
            if not hide and not adult:
                continue
            for index, uv in _uv_samples(obj.data, size, adult):
                if hide and hidden is not None:
                    hidden[index] = 1
                if uv is not None and remap is not None:
                    remap[index] = (
                        int(uv.y * job_size) % job_size * job_size
                        + int(uv.x * job_size) % job_size
                    )
    return hidden, remap


def _linear(v):
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


_BYTE_LINEAR = tuple(_linear(i / 255) for i in range(256))


def _pixels(image):
    pixels = array("f", [0]) * len(image.pixels)
    image.pixels.foreach_get(pixels)
    if len(pixels) != 4 * image.size[0] ** 2:
        raise ValueError("村民贴图像素格式不兼容")
    # Image.pixels exposes normalized file bytes for byte-backed PNGs. Decode
    # RGB before linear MixRGB, leaving alpha and float buffers untouched.
    settings = image.colorspace_settings
    if not image.is_float and settings and settings.name == "sRGB":
        for i in range(0, len(pixels), 4):
            for channel in (i, i + 1, i + 2):
                pixels[channel] = _BYTE_LINEAR[round(pixels[channel] * 255)]
    return pixels


def _srgb(v):
    return round(
        255
        * min(
            1, max(0, 12.92 * v if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055)
        )
    )


def _chunk(kind, data):
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data))
    )


def merge_png(root) -> bytes:
    _, images, tree, baby = _selection(root)
    if any(not im.size[0] or im.size[0] != im.size[1] for im in images):
        raise ValueError("村民贴图必须为有效的正方形图片")
    sizes = [im.size[0] for im in images]
    size = max(sizes)
    # The remap and float buffers coexist during the synchronous Blender command.
    if size > 2048:
        raise ValueError("合并贴图最大支持 2048×2048，高清贴图可继续分层使用")
    job_size = sizes[2] if len(images) == 3 else 0
    hidden, remap = _mapping(root, size, baby, not _show_hat(tree), job_size)
    layers = [_pixels(im) for im in images]
    raw = bytearray()
    for y in reversed(range(size)):
        raw.append(0)
        for x in range(size):
            index = y * size + x
            red = green = blue = alpha = 0.0
            for layer, (pixels, width) in enumerate(zip(layers, sizes, strict=True)):
                if layer == 1 and hidden is not None and hidden[index]:
                    continue
                if layer == 2 and remap is not None:
                    if remap[index] < 0:
                        continue
                    offset = 4 * remap[index]
                else:
                    offset = 4 * (
                        int((y + 0.5) * width / size) * width
                        + int((x + 0.5) * width / size)
                    )
                r, g, b, a = pixels[offset : offset + 4]
                # Shader uses MixRGB in linear light and MAXIMUM for alpha.
                if layer == 0 or a == 1:
                    red, green, blue, alpha = r, g, b, a
                elif a:
                    red += (r - red) * a
                    green += (g - green) * a
                    blue += (b - blue) * a
                    alpha = max(alpha, a)
            raw.extend((_srgb(red), _srgb(green), _srgb(blue), round(alpha * 255)))
    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", zlib.compress(raw))
        + _chunk(b"IEND", b"")
    )
