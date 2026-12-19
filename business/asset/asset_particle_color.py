"""Expose the native emitter sources and their shared, instance-private tint."""

import bpy

from ...util.animation import action_fcurves
from ...util.ownership import owns, require_no_external_users, require_owned

SOURCE_COLLECTION = "blockloom_particle_sources"
COLOR_GROUP = "blockloom_particle_color"
COLOR_NAME = "粒子颜色"
HEART = "oxal:v14_heart"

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


def _outline_material(obj):
    # The native heart has a solid body and a second, inverted solidify shell.
    # Neither translated names nor the colour of the material identify a shell.
    if obj.type != "MESH" or len(obj.material_slots) != 2:
        return None
    solids = [mod for mod in obj.modifiers if mod.type == "SOLIDIFY"]
    if (len(solids) != 2 or solids[0].use_flip_normals or solids[0].material_offset != 0
            or not solids[1].use_flip_normals or solids[1].material_offset != 1):
        return None
    material = obj.material_slots[1].material
    if (material and material != obj.material_slots[0].material and material.use_backface_culling
            and material.node_tree and material.use_nodes):
        return material
    return None


def needs_outline_repair(collection):
    """Read only the selected heart's published prototype, never the whole scene."""
    if collection is None or len(collection.children) != 1:
        return False
    objects = collection.children[0].objects
    material = _outline_material(objects[0]) if len(objects) == 1 else None
    if material is None:
        return False
    tree = material.node_tree
    output = tree.get_output_node("CYCLES")
    return output is not None and output.target == "ALL"


def _add_cycles_outline(material):
    tree = material.node_tree
    output = tree.get_output_node("EEVEE")
    if (output is None or output.target != "ALL" or output.mute
            or sum(n.type == "OUTPUT_MATERIAL" for n in tree.nodes) != 1
            or any(port.is_linked for port in output.inputs if port.name != "Surface")):
        raise ValueError("爱心描边已有自定义输出，已保留原材质")
    links = output.inputs["Surface"].links
    if (not links or links[0].is_muted or not links[0].is_valid
            or links[0].from_node.type != "BSDF_PRINCIPLED" or links[0].from_node.mute):
        raise ValueError("爱心描边着色器已更改，已保留原材质")
    original = links[0].from_socket
    active = tree.nodes.active
    created = []

    def add(kind, label, x, y):
        node = tree.nodes.new(kind)
        created.append(node)
        node.label = label
        node.select = False
        node.location = (output.location_absolute.x + x, output.location_absolute.y + y)
        return node

    try:
        # Cycles ignores Eevee's backface culling. Simply hiding the near side
        # still lets the luminous inside bounce white light onto the red heart.
        rays = add("ShaderNodeLightPath", "镜头射线", -680, 960)
        geometry = add("ShaderNodeNewGeometry", "描边朝向", -680, 500)
        visible = add("ShaderNodeMath", "镜头可见的正面", -440, 680)
        visible.operation = "GREATER_THAN"
        clear = add("ShaderNodeBsdfTransparent", "背面及间接光透过", -440, 420)
        mix = add("ShaderNodeMixShader", "爱心描边", -210, 620)
        cycles = add("ShaderNodeOutputMaterial", "Cycles · 爱心描边", 0, 620)
        cycles.target = "CYCLES"
        tree.links.new(rays.outputs["Is Camera Ray"], visible.inputs[0])
        tree.links.new(geometry.outputs["Backfacing"], visible.inputs[1])
        tree.links.new(visible.outputs[0], mix.inputs[0])
        tree.links.new(clear.outputs[0], mix.inputs[1])
        tree.links.new(original, mix.inputs[2])
        tree.links.new(mix.outputs[0], cycles.inputs["Surface"])
        if tree.get_output_node("EEVEE") != output or tree.get_output_node("CYCLES") != cycles:
            raise ValueError("爱心描边输出未正确区分渲染引擎")
    except Exception:
        for node in reversed(created):
            tree.nodes.remove(node)
        output.is_active_output = True
        raise
    finally:
        tree.nodes.active = active


def repair_outline(scene, root):
    """Upgrade only this emitter's private shell, preserving animation and tint."""
    from .assets import IDENTIFIER, members

    collection = source_collection(root)
    if root.get(IDENTIFIER) != HEART or collection is None or not needs_outline_repair(collection):
        raise ValueError("请选择需要修复 Cycles 描边的旧版爱心粒子")
    group = collection.children[0]
    obj = group.objects[0]
    material = _outline_material(obj)
    emitters = [(member, ps.settings) for member in members(root) for ps in member.particle_systems]
    mesh = obj.data
    if (material is None or not isinstance(mesh, bpy.types.Mesh) or len(emitters) != 1
            or emitters[0][1].render_type != "COLLECTION" or emitters[0][1].instance_collection != group
            or group.children):
        raise ValueError("爱心粒子源已更改，未修改材质")
    emitter, settings = emitters[0]
    checked = (settings, group, obj, mesh, material)
    require_owned(root, (emitter, *checked))
    require_no_external_users(scene, root, checked)
    _add_cycles_outline(material)
    return {"message": "已修复当前爱心粒子的 Cycles 描边"}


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

    from .assets import IDENTIFIER, _private_material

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
    if root.get(IDENTIFIER) == HEART:
        shell = _outline_material(next(iter(prototypes))) if len(prototypes) == 1 else None
        if shell is None or shell not in replacements.values():
            raise ValueError("爱心粒子缺少独立的描边材质")
        _add_cycles_outline(shell)
