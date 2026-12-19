"""Native daytime and nighttime tints for the owned world background."""



import bpy

from .sky_repair import _no_animation, curve, matches, world_contract
from .sky_schema import (
    CELESTIAL_COLORS,
    LIGHT_COLOR_SOURCES,
    PARAMETERS,
    SKY_COLORS,
    native_path,
    param_native,
    param_path,
)

MARKER = "blockloom_sky_color_inputs"
NODE = "BlockLoom · 昼夜天空配色"
CELESTIAL_MARKER = "blockloom_celestial_color_inputs"
CELESTIAL_VERSION = 2
SUN_NODE = "BlockLoom · 太阳配色"
MOON_NODE = "BlockLoom · 月亮配色"
_CELESTIAL_TARGETS = (
    ("sun_color", "sun_light_color", SUN_NODE, "太阳", "Sun_Light", "sun_saturation",
     "0.8743", ("1.0000", "0.8336", "0.7350")),
    ("moon_color", "moon_light_color", MOON_NODE, "月亮", "月光", "moon_saturation",
     "0.9000", ("0.6200", "0.7500", "1.0000")),
)
SATURATION_EXPRESSION = "day if (t>=6 and t<18) else night"
TINT_EXPRESSION = (
    "night if t<=rise or t>=dark else day if t>=light and t<=fall else "
    "night+(day-night)*((t-rise)/(light-rise) if t<light else (dark-t)/(dark-fall))"
)


def insertion_point(scene, world, controller):
    """Locate the authored sockets before editing the legacy scene."""
    tree = world.node_tree if isinstance(world, bpy.types.World) else None
    if not tree or world.library or world.override_library:
        raise ValueError("天空 World 不可编辑，无法添加配色")
    if any(other != scene and other.world == world for other in bpy.data.scenes):
        raise ValueError("天空 World 被多个场景共用，未改写配色节点")
    paths = {
        key: param_path(controller, key)
        for key in SKY_COLORS
    }
    for key, path in paths.items():
        if param_native(controller, key) in controller or any(
            curve(controller, path, index) for index in range(3)
        ):
            raise ValueError("天空已有同名颜色属性或驱动，未覆盖")
    saturation = tree.nodes.get("OXAL天空·昼夜饱和度")
    if not saturation or saturation.type != "HUE_SAT" or tree.nodes.get(NODE):
        raise ValueError("原生天空饱和度节点已更改，未覆盖世界节点")
    source_variables = [
        ("t", controller, native_path(controller, "计算时间")),
        ("day", controller, native_path(controller, "白天天空饱和度")),
        ("night", controller, native_path(controller, "夜晚天空饱和度")),
    ]
    if not matches(
        tree,
        saturation.inputs["Saturation"].path_from_id("default_value"),
        SATURATION_EXPRESSION,
        source_variables,
    ):
        raise ValueError("天空昼夜饱和度绑定已被更改，未覆盖世界节点")
    socket = saturation.inputs["Color"]
    if len(socket.links) != 1:
        raise ValueError("天空背景颜色连接已更改，未覆盖世界节点")
    return paths, saturation, socket


def install(scene, world, controller):
    """Insert upstream of the existing saturation control. Return an exact undo."""
    from .sky import _bind_input, _driver

    if controller.get(MARKER):
        return None
    paths, saturation, socket = insertion_point(scene, world, controller)
    tree = world.node_tree
    src = socket.links[0].from_socket
    node = tree.nodes.new("ShaderNodeMixRGB")
    node.name = NODE
    node.label = "白天／夜晚天空颜色"
    node.location = (saturation.location.x - 190, saturation.location.y - 170)
    node.blend_type = "MULTIPLY"
    node.inputs[0].default_value = 1.0
    rgb = node.inputs[2]
    rgb.default_value = (1.0, 1.0, 1.0, 1.0)

    def undo():
        for index in range(3):
            if curve(tree, rgb.path_from_id("default_value"), index):
                rgb.driver_remove("default_value", index)
        tree.nodes.remove(node)
        if not socket.is_linked:
            tree.links.new(src, socket)
        for key, path in paths.items():
            for index in range(3):
                if curve(controller, path, index):
                    controller.driver_remove(path, index)
            native = param_native(controller, key)
            if native in controller:
                del controller[native]
        if MARKER in controller:
            del controller[MARKER]

    try:
        for key in paths:
            native = param_native(controller, key)
            controller[native] = list(PARAMETERS[key][1])
            for index in range(3):
                _bind_input(scene, controller, key, index)
        for index in range(3):
            variables = [
                ("t", controller, native_path(controller, "计算时间")),
                ("day", controller, paths["day_color"] + f"[{index}]"),
                ("night", controller, paths["night_color"] + f"[{index}]"),
            ]
            for variable, setting in (
                ("rise", "sunrise_start"),
                ("light", "sunrise_end"),
                ("fall", "sunset_start"),
                ("dark", "night_start"),
            ):
                variables.append(
                    (variable, controller, param_path(controller, setting))
                )
            _driver(rgb, "default_value", TINT_EXPRESSION, variables, index)
        tree.links.new(src, node.inputs[1])
        tree.links.new(node.outputs[0], socket)
        controller[MARKER] = True
    except Exception:
        undo()
        raise
    return undo


def enable(scene, root, controller, world):
    """Only add missing color inputs; preserve old Scene paths, Actions and slots."""
    from ...util.ownership import require_owned
    from . import sky_inputs, sky_state

    require_owned(root, (controller, world))
    if controller.get(MARKER):
        return "天空配色已启用"
    insertion_point(scene, world, controller)
    if "oxal_mc_studio_selected_slot" not in controller:
        raise ValueError("请先激活天空的原生参数绑定")
    slots = getattr(scene, sky_state.SLOTS)
    created = []
    undo = None
    try:
        for index in (None, *range(sky_state.SLOT_COUNT)):
            group = getattr(scene, sky_state.VALUES) if index is None else (
                slots[index].values if index < len(slots) else None
            )
            for key in SKY_COLORS:
                field = sky_inputs.key(key, index)
                if field in scene:
                    continue
                value = PARAMETERS[key][1] if group is None else getattr(group, key)
                created.append(field)
                sky_inputs.configure(scene, key, value, index)
        undo = install(scene, world, controller)
        controller.update_tag()
        scene.update_tag()
    except Exception:
        if undo:
            undo()
        for field in created:
            if field in scene:
                del scene[field]
        raise
    return "已启用白天和夜晚天空配色"


def celestial_is_coupled(controller):
    return controller.get(CELESTIAL_MARKER) == 1


def celestial_input_enabled(controller, key):
    version = controller.get(CELESTIAL_MARKER)
    return version == CELESTIAL_VERSION or (version == 1 and key not in LIGHT_COLOR_SOURCES)


def celestial_insertion_point(scene, world, controller, root):
    """Validate both 2D/3D color paths and only the known native light drivers."""
    tree = world.node_tree if isinstance(world, bpy.types.World) else None
    if not tree or world.library or world.override_library:
        raise ValueError("天空 World 不可编辑，无法添加日月配色")
    if any(other != scene and other.world == world for other in bpy.data.scenes):
        raise ValueError("天空 World 被多个场景共用，未改写日月配色节点")
    from .sky import WORLD_SAMPLERS

    switch, _images = world_contract(world, controller)
    coupled = celestial_is_coupled(controller)
    paths = {
        key: param_path(controller, key)
        for key in CELESTIAL_COLORS
    }
    added_paths = {key: path for key, path in paths.items()
                   if not coupled or key in LIGHT_COLOR_SOURCES}
    for key, path in added_paths.items():
        if param_native(controller, key) in controller or any(
            curve(controller, path, index) for index in range(3)
        ):
            raise ValueError("天空已有同名日月颜色属性或驱动，未覆盖")
    textures, lamps = [], []
    for key, light_key, node_name, body, object_name, sat_key, gray, native_rgb in _CELESTIAL_TARGETS:
        prefix = f"OXAL世界{body}·"
        bg = tree.nodes.get(prefix + "世界画面")
        mask = tree.nodes.get(prefix + "画面遮罩")
        selector = tree.nodes.get(prefix + "日月贴图切换")
        tint = tree.nodes.get(node_name)
        if (not bg or bg.type != "BACKGROUND" or not mask or mask.type != "MIX_RGB"
                or not selector or selector.type != "MIX_RGB"
                or not _linked_from(selector.inputs[0], switch.outputs[0])
                or (WORLD_SAMPLERS not in world and not _linked_from(mask.inputs[1], selector.outputs[0]))
                or tree.nodes.get(node_name + " · 保留明暗")):
            raise ValueError(f"原生{body}贴图节点已更改，未覆盖 World")
        socket = bg.inputs["Color"]
        if coupled:
            if (not tint or tint.type != "MIX_RGB" or tint.blend_type != "MULTIPLY"
                    or tint.use_clamp or tint.inputs[0].default_value != 1.0
                    or tint.inputs[0].is_linked or tint.inputs[2].is_linked
                    or not _linked_from(socket, tint.outputs[0])
                    or not _linked_from(tint.inputs[1], mask.outputs[0])):
                raise ValueError(f"已有{body}配色已更改，未覆盖用户节点")
            rgb_path = tint.inputs[2].path_from_id("default_value")
            fac_path = tint.inputs[0].path_from_id("default_value")
            _no_animation(tree, {rgb_path, fac_path})
            if curve(tree, fac_path) or not all(
                matches(tree, rgb_path, "c", [("c", controller, paths[key] + f"[{i}]")], i)
                for i in range(3)
            ):
                raise ValueError(f"已有{body}配色驱动已更改，未覆盖用户绑定")
        elif tint or not _linked_from(socket, mask.outputs[0]):
            raise ValueError(f"原生{body}贴图连接已更改，未覆盖 World")
        textures.append((key, node_name, bg, mask.outputs[0], tint))

        candidates = [obj for obj in root.all_objects
                      if obj.type == "LIGHT" and obj.name.split(".")[0] == object_name]
        if len(candidates) != 1:
            raise ValueError(f"找不到唯一的{body}灯光，未覆盖其它灯光")
        light = candidates[0]
        data = light.data
        if (data.type != "SUN" or data.library or data.override_library
                or any(obj != light and obj.data == data for obj in bpy.data.objects)
                or any(other != scene and other.objects.get(light.name) == light for other in bpy.data.scenes)):
            raise ValueError(f"{body}灯光不可编辑或被共用，未覆盖其它灯光")
        _no_animation(data, {"color"})
        native = [("sat", controller, param_path(controller, sat_key))]
        for i, channel in enumerate(native_rgb):
            expression = f"max(0,min(1,{gray}+({channel}-{gray})*2*sat))"
            old_path = paths[key] + f"[{i}]"
            item = curve(data, "color", i)
            if item is None:
                raise ValueError(f"{body}灯光颜色驱动缺失，未覆盖用户绑定")
            driver = item.driver
            if coupled and matches(data, "color", f"({expression})*c",
                                   [*native, ("c", controller, old_path)], i):
                lamps.append((driver, driver.variables["c"], paths[light_key] + f"[{i}]"))
            elif matches(data, "color", expression, native, i):
                lamps.append((driver, None, paths[light_key] + f"[{i}]"))
            else:
                raise ValueError(f"{body}灯光颜色驱动已更改，未覆盖用户绑定")
    return paths, added_paths, textures, lamps


def _linked_from(socket, source):
    return len(socket.links) == 1 and socket.links[0].from_socket == source


def install_celestial(scene, world, controller, *, root, plan=None):
    """Tint only the visible World images, and independently tint native lamps."""
    from .sky import _bind_input, _driver

    if controller.get(CELESTIAL_MARKER) == CELESTIAL_VERSION:
        return None
    paths, added_paths, textures, lamps = plan or celestial_insertion_point(scene, world, controller, root)
    tree = world.node_tree
    old_marker = controller.get(CELESTIAL_MARKER)
    created_nodes = []
    restored_links = []
    lamp_backups = []

    def undo():
        for driver, variable, expression, previous in reversed(lamp_backups):
            driver.expression = expression
            if previous is None:
                driver.variables.remove(variable)
            else:
                variable.targets[0].data_path = previous
        for node in reversed(created_nodes):
            for socket in node.inputs:
                path = socket.path_from_id("default_value")
                for fc in tuple(tree.animation_data.drivers) if tree.animation_data else ():
                    if fc.data_path == path:
                        tree.animation_data.drivers.remove(fc)
            tree.nodes.remove(node)
        for src, socket in reversed(restored_links):
            if not socket.is_linked:
                tree.links.new(src, socket)
        for key, path in added_paths.items():
            for index in range(3):
                if curve(controller, path, index):
                    controller.driver_remove(path, index)
            native = param_native(controller, key)
            if native in controller:
                del controller[native]
        if old_marker is not None:
            controller[CELESTIAL_MARKER] = old_marker
        elif CELESTIAL_MARKER in controller:
            del controller[CELESTIAL_MARKER]

    try:
        for key in added_paths:
            native = param_native(controller, key)
            controller[native] = list(PARAMETERS[key][1])
            for index in range(3):
                _bind_input(scene, controller, key, index)
        for key, node_name, bg, src, node in textures:
            if node is None:
                restored_links.append((src, bg.inputs["Color"]))
                node = tree.nodes.new("ShaderNodeMixRGB")
                created_nodes.append(node)
                node.name = node_name
                node.label = PARAMETERS[key][0]
                node.location = (bg.location.x - 190, bg.location.y)
                node.blend_type = "MULTIPLY"
                node.inputs[0].default_value = 1.0
                rgb = node.inputs[2]
                rgb.default_value = (1.0, 1.0, 1.0, 1.0)
                for index in range(3):
                    _driver(rgb, "default_value", "c", [("c", controller, paths[key] + f"[{index}]")], index)
                tree.links.new(node.outputs[0], bg.inputs["Color"])
            else:
                restored_links.append((src, node.inputs[1]))

            # A saturated target can replace warm source colors even when the
            # image has little blue. A neutral target leaves the source hue alone.
            saturation = tree.nodes.new("ShaderNodeHueSaturation")
            created_nodes.append(saturation)
            saturation.name = node_name + " · 保留明暗"
            saturation.label = PARAMETERS[key][0] + " · 保留明暗"
            x, y = node.location
            saturation.location = (x - 190, y - 190)
            _driver(
                saturation.inputs["Saturation"], "default_value",
                "min(r,g,b)/max(r,g,b) if max(r,g,b)>0 else 1",
                [(channel, controller, paths[key] + f"[{i}]") for i, channel in enumerate("rgb")],
            )
            tree.links.new(src, saturation.inputs["Color"])
            tree.links.new(saturation.outputs[0], node.inputs[1])

        for driver, variable, path in lamps:
            expression = driver.expression
            if variable is None:
                variable = driver.variables.new()
                lamp_backups.append((driver, variable, expression, None))
                variable.name = "c"
                variable.type = "SINGLE_PROP"
                variable.targets[0].id_type = controller.id_type
                variable.targets[0].id = controller
                driver.expression = f"({expression})*c"
            else:
                lamp_backups.append((driver, variable, expression, variable.targets[0].data_path))
            variable.targets[0].data_path = path
        controller[CELESTIAL_MARKER] = CELESTIAL_VERSION
    except Exception:
        undo()
        raise
    return undo


def enable_celestial(scene, root, controller, world):
    """Add missing sun/moon color inputs on existing skies without altering old paths."""
    from ...util.ownership import require_owned
    from . import sky_inputs, sky_state

    require_owned(root, (controller, world))
    if controller.get(CELESTIAL_MARKER) == CELESTIAL_VERSION:
        return "日月贴图和灯光配色已独立启用"
    if "oxal_mc_studio_selected_slot" not in controller:
        raise ValueError("请先激活天空的原生参数绑定")
    plan = celestial_insertion_point(scene, world, controller, root)
    coupled = celestial_is_coupled(controller)
    slots = getattr(scene, sky_state.SLOTS)
    created = []
    undo = None
    try:
        for index in (None, *range(sky_state.SLOT_COUNT)):
            group = getattr(scene, sky_state.VALUES) if index is None else (
                slots[index].values if index < len(slots) else None
            )
            for key in CELESTIAL_COLORS:
                field = sky_inputs.key(key, index)
                if field in scene:
                    continue
                source = LIGHT_COLOR_SOURCES.get(key) if coupled else None
                value = sky_inputs.color_upgrade_value(scene, group, key, index, source)
                created.append(field)
                sky_inputs.configure(scene, key, value, index)
        undo = install_celestial(scene, world, controller, root=root, plan=plan)
        controller.update_tag()
        scene.update_tag()
    except Exception:
        if undo:
            undo()
        for field in created:
            if field in scene:
                del scene[field]
        raise
    return "已独立启用日月贴图颜色和日光／月光颜色"
