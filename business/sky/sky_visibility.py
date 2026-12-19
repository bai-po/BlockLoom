"""Native visibility and motion controls for the bundled sky and in-place upgrades."""

from contextlib import ExitStack

import bpy

from ...util.ownership import require_no_external_users, require_owned
from . import (
    sky_aurora_flow,
    sky_aurora_motion,
    sky_cloud_stream,
    sky_inputs,
    sky_schema,
    sky_state,
    sky_tile_edge,
    sky_tile_fade,
    sky_volume_fade,
)

REVISION = "oxal_sky_fade_distance_revision"


def _remove_input(controller, native, path):
    from .sky_repair import curve

    if curve(controller, path) is not None:
        controller.driver_remove(path)
    del controller[native]


def add_input(scene, controller, key, stack):
    from . import sky, sky_repair

    native = sky_schema.param_native(controller, key)
    path = sky_schema.param_path(controller, key)
    sky_repair._no_animation(controller, {path})
    if native in controller or sky_repair.curve(controller, path) is not None:
        raise ValueError(f"已有同名天空属性或驱动，保留原工程：{native}")
    default = sky_schema.PARAMETERS[key][1]
    controller[native] = default
    stack.callback(_remove_input, controller, native, path)
    controller.id_properties_ui(native).update(**sky_inputs.input_settings(key, default))
    if scene is not None:
        values = getattr(scene, sky_state.VALUES)
        sky_inputs.configure(scene, key, getattr(values, key))
        for index, slot in enumerate(getattr(scene, sky_state.SLOTS)):
            sky_inputs.configure(scene, key, getattr(slot.values, key), index)
        sky._bind_input(scene, controller, key)


def _add_clocks(scene, root, controller, stack):
    material, bindings = sky_aurora_motion.plan(root, controller, scene=scene)
    for key in sky_schema.AURORA_MOTION_PARAMETERS:
        add_input(scene, controller, key, stack)
    sky_aurora_motion.connect(controller, material, bindings, stack)


def _add_style(scene, controller, stack):
    """Keep a keyed A12 switch live. Convert unanimated slots to independent controls."""
    if scene is not None:
        animated = sky_inputs.animated_flow_paths(scene)
        slots = getattr(scene, sky_state.SLOTS)
        for index, values in ((None, getattr(scene, sky_state.VALUES)), *((i, s.values) for i, s in enumerate(slots))):
            style = sky_schema.legacy_aurora_style(
                values.aurora_flow_enabled, animated=sky_inputs.path("aurora_flow_enabled", index) in animated
            )
            for key, value in style.items():
                # Activating an old sky can have materialized placeholder defaults. The old
                # controller still reads only its coupled switch until this explicit upgrade.
                setattr(values, key, value)
    for key in sky_schema.AURORA_STYLE_PARAMETERS:
        add_input(scene, controller, key, stack)
    controller.update_tag()


def _add_motion(scene, root, controller, stack, resources):
    from ...util.resources import AppendTransaction
    from . import sky

    if sky_aurora_motion.needs_upgrade(root):
        _add_clocks(scene, root, controller, stack)
    if sky_aurora_flow.needs_upgrade(root):
        collection, obj, replacements, obsolete = sky_aurora_flow.plan(root, controller, scene=scene)
        if sky_aurora_flow.REVISION not in obj.active_material:
            add_input(scene, controller, "aurora_flow_enabled", stack)
        _add_style(scene, controller, stack)
        transaction = resources.enter_context(AppendTransaction(sky.SkyTool().asset_path))
        sky_aurora_flow.connect(root, controller, collection, obj, replacements, obsolete, stack, transaction)
        return transaction
    return None


def install_motion(root, controller, *, scene=None):
    """Upgrade a distance-enabled sky without touching the clouds or World."""
    from . import sky

    # Restore the original graph before rolling back its appended dependencies.
    with ExitStack() as resources, ExitStack() as stack:
        if scene is not None:
            sky._scene_input_bindings(scene, controller)
            if len(getattr(scene, sky_state.SLOTS)) > sky_state.SLOT_COUNT:
                raise ValueError("天空保存值数量异常，保留原工程")
            stack.callback(sky_state.restore_inputs, scene, sky_state.capture_inputs(scene))
            sky_state.initialize_slots(scene)
        transaction = _add_motion(scene, root, controller, stack, resources)
        controller.update_tag()
        if scene is not None:
            sky._scene_input_bindings(scene, controller)
            sky.resolve_view_layer(scene).update()
        if transaction is not None:
            transaction.commit()
        stack.pop_all()
    return "已升级极光，可分别控制循环移动、本体移动和光束效果"


def _targets(root, templates):
    from . import sky, sky_repair

    originals = {mat for mesh in templates for mat in mesh.materials}
    soft = root.get(sky.STYLE_MATERIALS)
    styles = root.get(sky.STYLE_COLLECTIONS)
    aurora = sky_repair._aurora_carrier(root)
    if (len(originals) != 1 or not soft or set(soft) != {"normal", "advanced"}
            or not styles or set(styles) != {"2", "3"} or not aurora):
        raise ValueError("天空云层或极光引用不完整，保留原工程")
    result = [(originals.pop(), None, "original_fade_distance")]
    result.extend((mat, None, "soft_fade_distance") for mat in soft.values())
    for mode, count in ((2, 1), (3, 2)):
        objects = [obj for obj in styles[str(mode)].objects if obj.type == "MESH"]
        if len(objects) != count:
            raise ValueError("天空云层承载面已更改，保留原工程")
        result.extend((obj.active_material, obj, sky_schema.CLOUD_FADE_KEYS[mode]) for obj in objects)
    result.append((aurora[1].active_material, aurora[1], "aurora_fade_distance"))
    if len({mat for mat, _, _ in result}) != len(result) or any(
        not isinstance(mat, bpy.types.Material) or not mat.node_tree for mat, _, _ in result
    ):
        raise ValueError("云或极光材质引用已更改，保留原工程")
    return result


def _stream_sources(root, controller, block):
    from . import sky, sky_repair

    sun, moon, low, high = sky_cloud_stream.sources(block, controller)
    roles = sky_repair.roles_for(root, controller)
    expected_sun, _, expected_moon = sky_repair._orbit_lights(root, roles)
    helpers = {obj for obj in root[sky.STYLE_COLLECTIONS]["2"].objects if obj.type == "EMPTY"}
    if (sun, moon) != (expected_sun, expected_moon) or {low, high} != helpers or low == high:
        raise ValueError("方块云的日月或采样对象已替换，保留原工程")
    if sun is None or moon is None or low is None or high is None:
        raise ValueError("方块云缺少采样或光照对象，保留原工程")
    require_owned(root, (sun, moon, low, high))


def _check_partial(mat, obj, controller, key):
    from . import sky_repair

    if mat[REVISION] != key or sky_schema.param_native(controller, key) not in controller:
        raise ValueError(f"未知的天空距离标记：{mat.name}")
    if obj is None:
        return
    tree = mat.node_tree
    source = tree.nodes.get("OXAL Fade Distance")
    limit = tree.nodes.get("OXAL Fade View limit")
    if (not source or not limit or not limit.inputs[0].is_linked
            or limit.inputs[0].links[0].from_socket.name != "OXAL Camera Match"
            or not sky_repair.matches(tree, source.outputs[0].path_from_id("default_value"),
                                      "distance", [("distance", controller, sky_schema.param_path(controller, key))])
            or any(sky_repair.curve(obj, "delta_scale", axis) is None for axis in (0, 1))
            or (key == "blocky_fade_distance" and not all(k in obj for k in sky_cloud_stream.ATTRIBUTES))):
        raise ValueError("已有距离驱动或材质连接被更改，保留原工程")


def install(root, controller, *, scene=None):
    """Use scene=None only to build the native source file, never during activation."""
    from . import sky, sky_repair

    if REVISION in root:
        raise ValueError("已有天空淡出距离标记，保留原工程")
    if scene is None:
        templates = [bpy.data.meshes[name] for name in sky.TEMPLATE_MESHES]
    else:
        sky._require_cloud_templates(root)
        templates = [desc["mesh"] for desc in root[sky.CLOUD_TEMPLATES].values()]
        sky._scene_input_bindings(scene, controller)
    targets = _targets(root, templates)
    clip = sky_repair._cloud_clip_group(root)
    members = {controller, clip, *templates}
    for mat, obj, _ in targets:
        members.add(mat)
        if obj is not None:
            members.update((obj, obj.data))
            name = "Aurora View Clipping" if mat.get(sky_repair.AURORA_VIEW_REVISION) else "OXAL Cloud View Clipping"
            node = mat.node_tree.nodes.get(name)
            if not node or node.type != "GROUP" or node.node_tree != clip:
                raise ValueError("云或极光的裁剪组已更改，保留原工程")
    if scene is not None:
        require_owned(root, (root, *members))
        require_no_external_users(scene, root, members)
        if any(item.library or item.override_library for item in (root, *members)):
            raise ValueError("旧天空含链接或外部覆盖，保留原工程")
        if len(getattr(scene, sky_state.SLOTS)) > sky_state.SLOT_COUNT:
            raise ValueError("天空保存值数量异常，保留原工程")
        for mat, obj, key in targets:
            if key == "blocky_fade_distance" and REVISION not in mat:
                _stream_sources(root, controller, obj)

    with ExitStack() as resources, ExitStack() as stack:
        if scene is not None:
            stack.callback(sky_state.restore_inputs, scene, sky_state.capture_inputs(scene))
            sky_state.initialize_slots(scene)
        # Earlier upgrades can already have imported some current materials.
        add_motion = sky_aurora_motion.needs_upgrade(root) or sky_aurora_flow.needs_upgrade(root)
        transaction = _add_motion(scene, root, controller, stack, resources) if add_motion else None
        for key in sky_schema.FADE_PARAMETERS:
            if sky_schema.param_native(controller, key) not in controller:
                add_input(scene, controller, key, stack)
        for mat, obj, key in targets:
            if REVISION in mat:
                _check_partial(mat, obj, controller, key)
                continue
            if obj is None:
                sky_tile_fade.apply(mat, controller, key, stack)
                sky_tile_edge.apply(mat, controller, key, stack)
            else:
                sky_volume_fade.apply(obj, controller, key, stack)
                if key == "blocky_fade_distance":
                    sky_cloud_stream.apply(obj, controller, stack)
            mat[REVISION] = key
            stack.callback(mat.__delitem__, REVISION)
        controller.update_tag()
        if scene is not None:
            sky._scene_input_bindings(scene, controller)
            sky.resolve_view_layer(scene).update()
        root[REVISION] = 1
        stack.callback(root.__delitem__, REVISION)
        if transaction is not None:
            transaction.commit()
        stack.pop_all()
    return "已添加四种云和极光的独立淡出距离，0 沿用原效果" + ("，已升级极光运动" if add_motion else "")
