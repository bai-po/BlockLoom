"""Native cloth shading for ordered loom layers and the raid captain preset."""

import json

import bpy

from . import asset_geometry as geometry

OMINOUS = "blockloom:ominous_banner"
GROUP = "BlockLoom 旗面图案"
SIGNATURE = "blockloom_banner_design"
# The voluntary_exile advancement icon specifies the eight layers, bottom to top.
CAPTAIN = (
    ("rhombus", "cyan"), ("stripe_bottom", "light_gray"), ("stripe_center", "gray"),
    ("border", "light_gray"), ("stripe_middle", "black"), ("half_horizontal", "light_gray"),
    ("circle", "light_gray"), ("border", "black"),
)


def design(state, original):
    if state.get("banner_mode") == "ominous":
        return "white", CAPTAIN
    layers = tuple((state[f"banner_pattern_{i}"], state[f"banner_dye_{i}"])
                   for i in range(1, 1 + int(state.get("banner_layers", 0))))
    return state.get("banner_base", original), layers


def dye(color):
    from .asset_special import DYE_COLORS

    rgb = [((DYE_COLORS[color] >> shift) & 255) / 255 for shift in (16, 8, 0)]
    return tuple(v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb) + (1.0,)


def _connect(tree, group):
    tint = tree.nodes["OXAL Tint"]
    node = tree.nodes.get(GROUP)
    if node is None:
        consumers = [link.to_socket for link in tint.outputs[0].links]
        node = tree.nodes.new("ShaderNodeGroup")
        node.name = GROUP
        node.label = GROUP
        node.node_tree = group
        tree.links.new(tint.outputs[0], node.inputs[0])
        for socket in consumers:
            tree.links.new(node.outputs[0], socket)
    else:
        node.node_tree = group


def install(tx, cloth, color, layers, scene, digest):
    from .assets import _texture

    tree = cloth.node_tree
    tint = tree.nodes["OXAL Tint"]
    tint.inputs[2].default_value = cloth.diffuse_color = dye(color)
    cloth[SIGNATURE] = json.dumps([color, layers])
    group = tx.track(bpy.data.node_groups.new(GROUP, "ShaderNodeTree"))
    group.interface.new_socket(name="旗底", in_out="INPUT", socket_type="NodeSocketColor")
    group.interface.new_socket(name="旗面", in_out="OUTPUT", socket_type="NodeSocketColor")
    previous = group.nodes.new("NodeGroupInput").outputs[0]
    images = {}
    for i, (pattern, pigment) in enumerate(layers):
        key = "minecraft:entity/banner/" + pattern
        path, original = _texture(scene, key, pack_digest=digest)
        if key not in images:
            image = tx.track(bpy.data.images.load(str(path), check_existing=False))
            image.pack()
            images[key] = image
        sample = group.nodes.new("ShaderNodeTexImage")
        sample.label = pattern
        sample.image = images[key]
        sample.interpolation = "Closest"
        sample.extension = "CLIP"
        sample[geometry.TEXTURE_KEY] = key
        sample[geometry.ORIGINAL_PATH] = str(original)
        sample.location = (230*i, -180)
        multiply = group.nodes.new("ShaderNodeMixRGB")
        multiply.blend_type = "MULTIPLY"
        multiply.inputs[0].default_value = 1
        multiply.inputs[2].default_value = dye(pigment)
        multiply.location = (230*i, -480)
        group.links.new(sample.outputs["Color"], multiply.inputs[1])
        overlay = group.nodes.new("ShaderNodeMixRGB")
        overlay.location = (230*i+160, 90)
        overlay.label = f"图层 {i+1}"
        group.links.new(sample.outputs["Alpha"], overlay.inputs[0])
        group.links.new(previous, overlay.inputs[1])
        group.links.new(multiply.outputs[0], overlay.inputs[2])
        previous = overlay.outputs[0]
    output = group.nodes.new("NodeGroupOutput")
    output.location = (230*len(layers)+200, 80)
    group.links.new(previous, output.inputs[0])
    _connect(tree, group)


def bridge(tx, previous, staged):
    if SIGNATURE not in staged or previous.get(SIGNATURE) == staged[SIGNATURE]:
        return previous
    from .assets import _private_material

    result = _private_material(tx, previous)
    tree = result.node_tree
    if tree.nodes.get("OXAL Tint") is None:
        raise ValueError("旗面缺少原生染色节点，请先检查自定义材质")
    _connect(tree, staged.node_tree.nodes[GROUP].node_tree)
    tree.nodes["OXAL Tint"].inputs[2].default_value = staged.diffuse_color
    result.diffuse_color = staged.diffuse_color
    result[SIGNATURE] = staged[SIGNATURE]
    return result
