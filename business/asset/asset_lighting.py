"""Light transport for generated Minecraft block surfaces."""

from . import asset_pbr

_DYES = [
    "white",
    "orange",
    "magenta",
    "light_blue",
    "yellow",
    "lime",
    "pink",
    "gray",
    "light_gray",
    "cyan",
    "purple",
    "blue",
    "brown",
    "green",
    "red",
    "black",
]
_GLASS = {"minecraft:glass", "minecraft:glass_pane", "minecraft:tinted_glass"} | {
    f"minecraft:{dye}_stained_{shape}"
    for dye in _DYES
    for shape in ("glass", "glass_pane")
}
_OPAQUE = "blockloom_opaque_shadow"


def _source(socket):
    return socket.links[0].from_socket if socket.is_linked else None


def _opaque_alpha(output, cache, seen=frozenset()):
    if output is None or output in seen or output.node.mute:
        return False
    node = output.node
    seen = seen | {output}
    if (
        node.type == "GROUP"
        and node.get(asset_pbr.ADAPTER)
        and node.node_tree
        and output.name == "Alpha"
    ):
        group_output = next(
            (
                n
                for n in node.node_tree.nodes
                if n.type == "GROUP_OUTPUT" and n.is_active_output
            ),
            None,
        )
        port = group_output and group_output.inputs.get("Alpha")
        upstream = _source(port) if port else None
        if (
            upstream
            and upstream.node.type == "GROUP_INPUT"
            and upstream.name == "Alpha"
        ):
            return _opaque_alpha(_source(node.inputs["Alpha"]), cache, seen)
        return False
    if (
        node.type == "MIX"
        and node.name == "OXAL Animation Mix Alpha"
        and node.data_type == "FLOAT"
    ):
        return all(
            _opaque_alpha(_source(port), cache, seen) for port in node.inputs[2:4]
        )
    if node.type != "TEX_IMAGE" or output.name != "Alpha" or node.image is None:
        return False
    image = node.image
    if image not in cache:
        import numpy as np

        cache[image] = False
        # Reading size first decodes a freshly copied packed image (e.g. pack restore).
        if (
            image.source in {"FILE", "GENERATED"}
            and all(image.size)
            and image.has_data
            and len(image.pixels)
        ):
            pixels = np.empty(len(image.pixels), dtype=np.float32)
            image.pixels.foreach_get(pixels)
            cache[image] = bool(np.all(pixels[3::4] >= 1.0 - 1e-6))
    return cache[image]


def _glass(tree, surface, original, tint):
    def add(kind, label, column, row):
        node = tree.nodes.new(kind)
        node.label = label
        node.location = (
            original.node.location.x + 220 * column,
            original.node.location.y + row,
        )
        return node

    rays = add("ShaderNodeLightPath", "玻璃光线路径", 1, 540)
    visible = add("ShaderNodeMath", "相机或镜面反射", 2, 540)
    visible.operation = "MAXIMUM"
    tree.links.new(rays.outputs["Is Camera Ray"], visible.inputs[0])
    tree.links.new(rays.outputs["Is Glossy Ray"], visible.inputs[1])
    color = _source(tint.inputs[1])
    if color and color.node.get(asset_pbr.ADAPTER):
        color = _source(color.node.inputs["Base Color"])
    transmit = add("ShaderNodeBsdfTransparent", "玻璃透光颜色", 3, 40)
    if color:
        dyed = add("ShaderNodeMixRGB", "透光染色", 1, -200)
        dyed.blend_type = "MULTIPLY"
        dyed.inputs[0].default_value = 1.0
        dyed.inputs[2].default_value = tint.inputs[2].default_value
        if tint.inputs[2].is_linked:
            tree.links.new(_source(tint.inputs[2]), dyed.inputs[2])
        tree.links.new(color, dyed.inputs[1])
        # Fully empty texels can have black RGB. They transmit white light.
        occupied = add("ShaderNodeMath", "有效玻璃像素", 1, 40)
        occupied.operation = "GREATER_THAN"
        occupied.inputs[1].default_value = 0.0
        tree.links.new(_source(original.node.inputs["Alpha"]), occupied.inputs[0])
        holes = add("ShaderNodeMixRGB", "空像素透光", 2, 40)
        holes.inputs[1].default_value = (1, 1, 1, 1)
        tree.links.new(occupied.outputs[0], holes.inputs[0])
        tree.links.new(dyed.outputs[0], holes.inputs[2])
        tree.links.new(holes.outputs[0], transmit.inputs[0])
    mix = add("ShaderNodeMixShader", "玻璃光照", 4, 250)
    tree.links.new(visible.outputs[0], mix.inputs[0])
    tree.links.new(transmit.outputs[0], mix.inputs[1])
    tree.links.new(original, mix.inputs[2])
    tree.links.new(mix.outputs[0], surface)
    surface.node.location = (mix.location.x + 220, mix.location.y)


def configure(material, identifier, cache):
    tree = material.node_tree
    if not isinstance(identifier, str) or not identifier.startswith("minecraft:"):
        return
    if tree is None or tree.nodes.get("OXAL Source Texture") is None:
        return
    outputs = [
        n for n in tree.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output
    ]
    surface = outputs[0].inputs["Surface"] if len(outputs) == 1 else None
    original = _source(surface) if surface else None
    alpha = None
    if original and original.node.type == "BSDF_PRINCIPLED":
        alpha = _source(original.node.inputs["Alpha"])
    if identifier in _GLASS:
        tint = tree.nodes.get("OXAL Tint")
        if alpha and tint and tint.type == "MIX_RGB":
            _glass(tree, surface, original, tint)
            material.use_transparent_shadow = True
    elif _opaque_alpha(alpha, cache):
        if material.use_transparent_shadow:
            material.use_transparent_shadow = False
            material[_OPAQUE] = True
        return
    if material.get(_OPAQUE):
        material.use_transparent_shadow = True
        del material[_OPAQUE]
