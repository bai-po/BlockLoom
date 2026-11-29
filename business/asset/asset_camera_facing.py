"""Per-instance camera-facing controls for generated asset geometry."""

import bpy

from ...util.animation_edit import require_property_edit
from ...util.ownership import owned_ids, require_owned
from .asset_geometry import Creation, driver

PROPERTY = "始终朝镜头"
_BILLBOARD = "原生镜头朝向"
_TORCH_FRAME = "火把209 ·"
_BLOCKS = {
    "fishing_rod", "redstone_torch", "redstone_wall_torch", "end_rod",
    "brewing_stand", "spawner", "trial_spawner", "sculk_sensor", "calibrated_sculk_sensor",
    "enchanting_table", "jukebox", "note_block", "pointed_dripstone", "icicle",
}
_PROJECTILES = {
    "ice_ball", "snowball", "egg", "splash_potion", "lingering_potion",
    "arrow", "tipped_arrow", "spectral_arrow", "wind_charge", "firework_rocket",
}


def _enable(root):
    if PROPERTY not in root:
        root[PROPERTY] = True
        root.id_properties_ui(PROPERTY).update(
            description="关闭后使用资产自身朝向，保留粒子和其他特效", default=True)


def bind(owner, path, root):
    _enable(root)
    driver(owner, path, "v", root, PROPERTY)


def switch_input(tree, root):
    value = tree.nodes.new("ShaderNodeValue")
    value.label = PROPERTY
    value.outputs[0].default_value = 1
    bind(value.outputs[0], "default_value", root)
    return value.outputs[0]


def rotation(tree, source, root):
    """Gate camera rotation while keeping the rest of the effect graph live."""
    destinations = [link.to_socket for link in source.links]
    if not destinations:
        return
    select = tree.nodes.new("GeometryNodeSwitch")
    select.input_type = "ROTATION"
    select.label = PROPERTY
    tree.links.new(switch_input(tree, root), select.inputs["Switch"])
    tree.links.new(source, select.inputs["True"])
    for destination in destinations:
        tree.links.new(select.outputs[0], destination)


def native_projectile(tree, root):
    for info in _camera_objects(tree):
        rotation(tree, info.outputs["Rotation"], root)


def _camera_objects(tree):
    return {
        link.to_node for node in tree.nodes if node.bl_idname == "GeometryNodeInputActiveCamera"
        for link in node.outputs[0].links
        if link.to_node is not None and link.to_node.bl_idname == "GeometryNodeObjectInfo"
    }


def torch_switch(tree, switch, root):
    source = switch.inputs["Switch"].links[0].from_socket
    both = tree.nodes.new("FunctionNodeBooleanMath")
    both.operation = "AND"
    tree.links.new(source, both.inputs[0])
    tree.links.new(switch_input(tree, root), both.inputs[1])
    tree.links.new(both.outputs[0], switch.inputs["Switch"])


def available(root):
    if PROPERTY in root:
        return False
    identifier = root.get("oxal_mc_studio_library_identifier", "")
    if not root.get("oxal_mc_studio_special"):
        return False
    if identifier.startswith(("oxal:v14_", "oxal:java_")) or identifier in {"oxal:spores", "oxal:fireworks"}:
        return True
    from .asset_torch_particles import TORCHES

    short = identifier.removeprefix("minecraft:")
    return short in _BLOCKS or short in TORCHES or short in _PROJECTILES


def _torch_selectors(tree):
    return [node for node in tree.nodes
            if node.bl_idname == "GeometryNodeSwitch" and node.input_type == "GEOMETRY"
            and node.inputs["Switch"].is_linked
            and all(socket.is_linked and socket.links[0].from_node.bl_idname == "GeometryNodeTransform"
                    for socket in (node.inputs["True"], node.inputs["False"]))]


def upgrade(root):
    """Attach the switch to existing generated nodes without rebuilding assets or caches."""
    if not available(root):
        raise ValueError("当前资产无需补加朝向开关")
    require_owned(root, (root,))
    from . import asset_contracts

    asset_contracts.validate(root, beta=True)
    channels, effects = [], []
    for obj in owned_ids(root):
        if not isinstance(obj, bpy.types.Object):
            continue
        for modifier in obj.modifiers:
            if not isinstance(modifier, bpy.types.NodesModifier) or modifier.node_group is None:
                continue
            tree = modifier.node_group
            infos = _camera_objects(tree)
            if not infos:
                continue
            if modifier.name.startswith(_BILLBOARD) and any(
                    node.bl_idname == "GeometryNodeSetPosition" for node in tree.nodes):
                channels.extend((obj, modifier.path_from_id(channel))
                                for channel in ("show_render", "show_viewport"))
            elif (
                tree.name.startswith(_TORCH_FRAME) and _torch_selectors(tree)
                or tree.name.startswith(("投射特效 · ", "箭飞行粒子 · 原生逐帧逐龄", "酿造台"))
                and any(info.outputs["Rotation"].is_linked for info in infos)
            ):
                effects.append((obj, modifier))
        if obj.get("oxal_mc_studio_particle_kind") or obj.get("oxal_mc_studio_native_book_rune"):
            channels.extend((obj, constraint.path_from_id("influence"))
                            for constraint in obj.constraints
                            if isinstance(constraint, bpy.types.TrackToConstraint) and constraint.target
                            and constraint.target.type == "CAMERA" and constraint.track_axis == "TRACK_NEGATIVE_Y")
    if not channels and not effects:
        raise ValueError("此实例没有已生成的镜头朝向可补加")
    require_owned(root, {obj for obj, _ in channels} | {obj for obj, _ in effects}
                  | {modifier.node_group for _, modifier in effects})
    for obj, path in channels:
        require_property_edit(obj, path)
    with Creation() as transaction:
        transaction.owner = root
        _enable(root)
        transaction.on_rollback(lambda: root.pop(PROPERTY, None))
        for obj, path in channels:
            strength = float(obj.path_resolve(path))
            if strength:
                transaction.on_rollback(lambda obj=obj, path=path: obj.driver_remove(path))
                driver(obj, path, f"v*{strength!r}", root, PROPERTY)
        copies = {}
        for _, modifier in effects:
            original = modifier.node_group
            if original not in copies:
                group = transaction.track(original.copy())
                if original.name.startswith(_TORCH_FRAME):
                    for selector in _torch_selectors(group):
                        torch_switch(group, selector, root)
                else:
                    native_projectile(group, root)
                copies[original] = group
            transaction.on_rollback(lambda modifier=modifier, original=original: setattr(modifier, "node_group", original))
            modifier.node_group = copies[original]
        root.update_tag()
        contract = root.get(asset_contracts.PROPERTY)

        def restore_contract():
            if contract is None:
                root.pop(asset_contracts.PROPERTY, None)
            else:
                root[asset_contracts.PROPERTY] = contract

        transaction.on_rollback(restore_contract)
        asset_contracts.stamp(root, transaction=transaction)
        transaction.commit()
    return {"message": "已补加「始终朝镜头」开关"}
