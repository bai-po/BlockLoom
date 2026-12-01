"""Expose the native emitter sources and their shared, instance-private tint."""

import bpy

from ...util.animation import action_fcurves
from ...util.ownership import owns

SOURCE_COLLECTION = "blockloom_particle_sources"
COLOR_GROUP = "blockloom_particle_color"
COLOR_NAME = "粒子颜色"

_COLOR_INPUTS = {
    "BSDF_PRINCIPLED": ("Base Color", "Emission Color"),
    "BSDF_DIFFUSE": ("Color",),
    "BSDF_GLOSSY": ("Color",),
    "BSDF_GLASS": ("Color",),
    "BSDF_REFRACTION": ("Color",),
    "BSDF_TRANSLUCENT": ("Color",),
    "EMISSION": ("Color",),
}


def _active_color_inputs(tree):
    animation = tree.animation_data
    animated = set()
    if animation:
        animated.update(curve.data_path for curve in animation.drivers)
        bindings = [animation, *(strip for track in animation.nla_tracks for strip in track.strips)]
        while bindings:
            binding = bindings.pop()
            animated.update(curve.data_path for curve in action_fcurves(binding.action, slot=binding.action_slot))
            bindings.extend(getattr(binding, "strips", ()))
    outputs = {tree.get_output_node(target) for target in ("ALL", "EEVEE", "CYCLES")}
    pending = [output.inputs["Surface"] for output in outputs if output is not None]
    visited = set()
    while pending:
        for link in pending.pop().links:
            if link.is_muted or not link.is_valid or link.from_socket in visited:
                continue
            visited.add(link.from_socket)
            node = link.from_node
            if node.mute:
                pending.extend(
                    internal.from_socket for internal in node.internal_links
                    if internal.to_socket == link.from_socket
                )
            elif node.type == "REROUTE":
                pending.append(node.inputs[0])
            elif node.type in {"MIX_SHADER", "ADD_SHADER"}:
                pending.extend(socket for socket in node.inputs if socket.type == "SHADER")
            else:
                for name in _COLOR_INPUTS.get(node.type, ()):
                    socket = node.inputs.get(name)
                    if socket is None:
                        continue
                    if socket.is_linked:
                        source = socket.links[0]
                        if source.is_muted or not source.is_valid:
                            continue
                    elif socket.path_from_id("default_value") in animated:
                        continue
                    yield socket


def _color_group(transaction):
    group = transaction.track(bpy.data.node_groups.new("BlockLoom · 粒子颜色", "ShaderNodeTree"))
    group.interface.new_socket(name=COLOR_NAME, in_out="OUTPUT", socket_type="NodeSocketColor")
    color = group.nodes.new("ShaderNodeRGB")
    color.name = color.label = COLOR_NAME
    color.outputs[0].default_value = (1.0, 1.0, 1.0, 1.0)
    output = group.nodes.new("NodeGroupOutput")
    group.links.new(color.outputs[0], output.inputs[0])
    return group


def color_socket(root):
    group = root.get(COLOR_GROUP)
    if isinstance(group, bpy.types.ShaderNodeTree) and owns(root, group):
        color = group.nodes.get(COLOR_NAME)
        if isinstance(color, bpy.types.ShaderNodeRGB):
            return color.outputs[0]
    return None


def source_collection(root):
    collection = root.get(SOURCE_COLLECTION)
    return collection if isinstance(collection, bpy.types.Collection) and owns(root, collection) else None


def _add_tint(tree, sockets, group):
    control = tree.nodes.new("ShaderNodeGroup")
    control.name = control.label = COLOR_NAME
    control.node_tree = group
    control.select = False
    for socket in sockets:
        blend = tree.nodes.new("ShaderNodeMixRGB")
        blend.label = COLOR_NAME + " · " + socket.name
        blend.blend_type = "MULTIPLY"
        blend.inputs[0].default_value = 1.0
        blend.select = False
        if socket.is_linked:
            tree.links.new(socket.links[0].from_socket, blend.inputs[1])
        else:
            blend.inputs[1].default_value = tuple(socket.default_value)
        tree.links.new(control.outputs[0], blend.inputs[2])
        tree.links.new(blend.outputs[0], socket)


def _publish_sources(transaction, destination, root, objects, groups):
    sources = transaction.track(bpy.data.collections.new("粒子源 · " + root.name))
    root[SOURCE_COLLECTION] = sources
    for group in sorted(groups, key=lambda group: group.name):
        sources.children.link(group)
    for obj in sorted(objects, key=lambda obj: obj.name):
        sources.objects.link(obj)
        if destination.objects.get(obj.name) == obj:
            destination.objects.unlink(obj)
        obj.hide_select = False
    # The folder is never a particle settings target. Disabling it hides only
    # the original Outliner objects, including in newly created view layers.
    # Its viewport switch can be enabled separately to edit their shaders.
    sources.hide_viewport = True
    sources.hide_render = True
    destination.children.link(sources)


def prepare(transaction, destination, root):
    """Publish the exact source IDs of this new import, then tint its surfaces."""
    owned = set(transaction.ids)
    settings = {
        system.settings for obj in (root, *root.children_recursive) if obj in owned
        for system in obj.particle_systems
        if system.settings in owned and system.settings.type == "EMITTER"
    }
    if not settings:
        return
    objects = {item.instance_object for item in settings if item.render_type == "OBJECT"}
    groups = {item.instance_collection for item in settings if item.render_type == "COLLECTION"}
    groups.update(root.get("blockloom_leaf_" + variant) for variant in ("normal", "pale"))
    objects.discard(None)
    groups.discard(None)
    if not (objects or groups):
        return
    nested_groups = {child for group in groups for child in group.children_recursive}
    grouped_objects = {obj for group in groups for obj in group.all_objects}
    prototypes = objects | grouped_objects
    if not (groups | nested_groups | prototypes) <= owned:
        raise ValueError("粒子源含非本次导入的数据，未接管原型")
    _publish_sources(transaction, destination, root, objects - grouped_objects, groups)

    from .assets import _private_material

    # Snapshot slot bindings before changing any mesh that other prototypes use.
    slots = [(obj, slot, slot.material) for obj in prototypes for slot in obj.material_slots if slot.material is not None]
    replacements = {}
    group = None
    for material in dict.fromkeys(material for _, _, material in slots):
        copy = _private_material(transaction, material)
        replacements[material] = copy
        tree = copy.node_tree
        if tree is None or not copy.use_nodes:
            continue
        sockets = tuple(_active_color_inputs(tree))
        if not sockets:
            continue
        if group is None:
            group = _color_group(transaction)
            root[COLOR_GROUP] = group
        _add_tint(tree, sockets, group)
    for obj, slot, material in slots:
        if slot.link == "DATA" and (obj.data not in owned or obj.data.users != 1):
            slot.link = "OBJECT"
        slot.material = replacements[material]
