"""Validate owned Beta skies and upgrade their environment in place."""

import ast
import hashlib
import json
from contextlib import ExitStack
from pathlib import Path
from typing import Any

import bpy

from ...core.runtime import ensure_mutation_allowed
from ...util.animation import action_fcurves
from ...util.ownership import (
    DATA_UID,
    REGISTRY,
    owned_ids,
    prune_owned,
    remove_unused_owned,
    require_no_external_users,
    require_owned,
    seal_owned,
)
from ...util.resources import ASSET_ID, INSTANCE, VERSION, AppendTransaction
from . import sky_aurora_flow, sky_aurora_motion, sky_schema

ROLES = "oxal_mc_studio_sky_roles"
CLIP_REFERENCE = "oxal_sky_cloud_clip_group"
CLIP_UID = "oxal_sky_cloud_clip_uid"
AURORA_COLLECTION = "OXAL · 极光"
AURORA_VIEW_REVISION = "oxal_sky_aurora_view_revision"
CURRENT_AURORA_VIEW = 1
FOG_MATERIALS = ("WXR · 天空雾 · 参数整理", "OXAL · 丁达尔体积雾")
ELEVATION_INPUTS = ("太阳高度正弦", "月亮高度正弦")


def _formula(expression):
    try:
        return ast.dump(ast.parse(expression, mode="eval"))
    except (SyntaxError, ValueError):
        return None


def curve(owner, path, index=None):
    animation = owner.animation_data
    found = [c for c in animation.drivers if c.data_path == path and (index is None or c.array_index == index)] if animation else []
    if len(found) > 1:
        raise ValueError("天空包含重复驱动，未覆盖用户绑定")
    return found[0] if found else None


def matches(owner, path, expression, variables, index=None):
    item = curve(owner, path, index)
    if item is None or item.driver.type != "SCRIPTED" or item.mute or item.driver.use_self:
        return False
    # Native driver_add and the immutable source use this identity generator.
    # Anything which changes the evaluated curve is a user conflict.
    if item.modifiers and not (len(item.modifiers) == 1 and all(
        modifier.type == "GENERATOR" and modifier.mode == "POLYNOMIAL"
        and modifier.poly_order == 1 and tuple(modifier.coefficients) == (0.0, 1.0)
        and not modifier.use_additive and not modifier.use_restricted_range
        and not modifier.mute and modifier.influence == 1
        for modifier in item.modifiers
    )):
        return False
    driver = item.driver
    expected = {name: (target, data_path) for name, target, data_path in variables}
    actual = {v.name: v for v in driver.variables}
    return (
        _formula(driver.expression) == _formula(expression)
        and set(actual) == set(expected)
        and all(actual[name].type == "SINGLE_PROP" and actual[name].targets[0].id == target
                and actual[name].targets[0].data_path == data_path
                for name, (target, data_path) in expected.items())
    )


def _no_animation(owner, paths=None, *, prefixes=()):
    animation = owner.animation_data
    if animation is None:
        return
    bindings = [animation] if animation.action else []
    strips = [strip for track in animation.nla_tracks for strip in track.strips]
    while strips:
        strip = strips.pop()
        if strip.action:
            bindings.append(strip)
        strips.extend(getattr(strip, "strips", ()))
    for binding in bindings:
        for item in action_fcurves(binding.action, slot=getattr(binding, "action_slot", None)):
            if paths is None or item.data_path in paths or item.data_path.startswith(prefixes):
                raise ValueError("待修复的模式或可见性通道已有动画，未改写：" + item.data_path)


def initial_roles(root, controller):
    """Names are source-entry contracts here, before publication or user edits."""
    from . import sky

    objects = tuple(root.all_objects)
    def one(predicate, caption):
        found = [obj for obj in objects if predicate(obj)]
        if len(found) != 1:
            raise ValueError("天空资源缺少唯一角色：" + caption)
        return found[0]
    return {
        "controller": controller,
        "world": root[sky.WORLD_REFERENCE],
        "cloud_light": one(lambda o: o.type == "LIGHT" and o.get("oxal_cloud_light"), "云光照"),
        "sun_mesh": one(lambda o: o.type == "MESH" and o.name.split(".")[0] == "Sun", "太阳存档平面"),
        "moon_mesh": one(lambda o: o.type == "MESH" and o.name.split(".")[0] == "MC月亮", "月亮存档平面"),
    }


def roles_for(root, controller):
    from . import sky

    saved = root.get(ROLES)
    if saved is not None:
        roles = dict(saved.items())
        if set(roles) != {"controller", "world", "cloud_light", "sun_mesh", "moon_mesh"}:
            raise ValueError("天空角色登记已损坏，未按显示名接管")
    else:
        # Beta.2 did not record object roles. Identify only its exact generated
        # visibility bindings and native parent relationships, even after rename.
        candidates = [obj for obj in root.all_objects if obj.type == "MESH" and all(
            matches(obj, flag, "not enabled", [("enabled", controller, '["使用3D日月贴图"]')])
            for flag in ("hide_render", "hide_viewport"))]
        suns = [obj for obj in candidates if obj.parent and obj.parent.type == "LIGHT"]
        moons = [obj for obj in candidates if obj.parent and obj.parent.type == "EMPTY"]
        lights = [obj for obj in root.all_objects if obj.type == "LIGHT" and obj.get("oxal_cloud_light")]
        if len(suns) != 1 or len(moons) != 1 or len(lights) != 1:
            raise ValueError("已有 Beta 日月或云灯角色不唯一，未覆盖用户数据")
        roles = {"controller": controller, "world": root.get(sky.WORLD_REFERENCE),
                 "cloud_light": lights[0], "sun_mesh": suns[0], "moon_mesh": moons[0]}
    if roles["controller"] != controller or roles["world"] != root.get(sky.WORLD_REFERENCE):
        raise ValueError("天空角色引用已被替换，未接管其它实例")
    require_owned(root, roles.values())
    require_owned(root, (roles["cloud_light"].data,))
    return roles


def world_contract(world, controller):
    """The original 3D option selects packed World images, not distant meshes."""
    tree = world.node_tree
    if tree is None:
        raise ValueError("天空 World 节点已移除，未重建用户材质")
    switches = [node for node in tree.nodes if node.type == "VALUE" and matches(
        tree, node.outputs[0].path_from_id("default_value"), "use3d",
        [("use3d", controller, sky_schema.native_path(controller, "使用3D日月贴图"))])]
    if len(switches) != 1:
        raise ValueError("World 的 3D 日月选择绑定已修改，未覆盖用户材质")
    switch = switches[0]
    mixes = [link.to_node for link in switch.outputs[0].links if link.to_socket.identifier == "Fac"]
    if len(mixes) != 4 or any(node.type != "MIX_RGB" for node in mixes):
        raise ValueError("World 日月颜色／透明度选择结构已修改")
    images = set()
    for node in mixes:
        for name in ("Color1", "Color2"):
            links = tuple(node.inputs[name].links)
            if len(links) != 1:
                raise ValueError("World 日月贴图连接已修改，未覆盖用户绑定")
            source = links[0].from_node
            if (
                source.type == "VECT_MATH"
                and source.operation == "SCALE"
                and source.name == "OXAL世界月亮·2D防串边遮罩"
                and len(source.inputs[0].links) == 1
            ):
                source = source.inputs[0].links[0].from_node
            if source.type != "TEX_IMAGE":
                raise ValueError("World 日月贴图连接已修改，未覆盖用户绑定")
            image = source.image
            if image is None or image.size[0] < 1 or image.size[1] < 1:
                raise ValueError("World 日月贴图缺失或无法解码")
            images.add(image)
    outputs = [node for node in tree.nodes if node.type == "OUTPUT_WORLD" and node.is_active_output]
    if len(outputs) != 1:
        raise ValueError("天空 World 缺少唯一活动输出")
    pending, reachable = [outputs[0]], set()
    while pending:
        node = pending.pop()
        if node in reachable:
            continue
        reachable.add(node)
        pending.extend(link.from_node for socket in node.inputs for link in socket.links)
    from . import sky, sky_contracts

    if sky.WORLD_SAMPLERS in world:
        if world[sky.WORLD_SAMPLERS] != 1:
            raise ValueError("日月采样版本无法识别，保留原 World")
        selectors = sky_contracts.texture_selectors(world, controller, switch, installed=True)
        if any(tree.nodes[name] not in reachable for name, *_ in selectors):
            raise ValueError("日月采样未连接至当前 World 输出，未重接用户图")
    elif switch not in reachable or not set(mixes) <= reachable:
        raise ValueError("日月贴图未连接至当前 World 输出，未重接用户图")
    if sky.WORLD_ZERO in world:
        from . import sky_world_idle

        if world[sky.WORLD_ZERO] != 1 or sky.WORLD_SAMPLERS not in world:
            raise ValueError("World 强度分支版本无法识别，保留原 World")
        from . import sky_playback, sky_refresh

        if sky_refresh.REVISION in world:
            sky_playback.validate(world, controller)
        else:
            sky_world_idle.validate(world, controller)
    return switch, tuple(images)


def _legacy_contracts(controller, light):
    def variables(*pairs):
        return [(name, controller, f'[{json.dumps(prop, ensure_ascii=False)}]') for name, prop in pairs]
    return [
        (controller, '["oxal_mc_studio_cloud_day"]', None,
         "min(1,max(0,(t-r)*u/max(.001,e-r)),max(0,(n-t)*v/max(.001,n-d)))",
         variables(("t", "计算时间"), ("r", "日出开始时间"), ("e", "日出完成时间"),
                   ("d", "日落开始时间"), ("n", "夜晚完成过渡时间"),
                   ("u", "云光照日出过渡倍率"), ("v", "云光照日落过渡倍率"))),
        (light.data, "energy", None,
         "(day*w+night*(1-w))*(o or a) if automatic else day*(o or a)",
         variables(("day", "云光照日间强度"), ("night", "云光照夜间强度"),
                   ("w", "oxal_mc_studio_cloud_day"), ("o", "云光照启用"),
                   ("a", "Eevee高级云光照"), ("automatic", "云光照自动过渡"))),
        (light, "rotation_euler", 1,
         "(day*w+night*(1-w))*pi/180 if automatic else day*pi/180",
         variables(("day", "云光照日间角度"), ("night", "云光照夜间角度"),
                   ("w", "oxal_mc_studio_cloud_day"), ("automatic", "云光照自动过渡"))),
    ]


def _source_angle_matches(controller, light):
    """Recognize the immutable X binding by target semantics, not symbols."""
    from . import sky

    item = curve(light, "rotation_euler", 0)
    if item is None:
        return False
    expression, variables = sky.cloud_angle_contract(controller, automatic=False, legacy=True)
    expected = {path: name for name, _owner, path in variables}
    actual = {}
    for variable in item.driver.variables:
        target = variable.targets[0]
        if variable.type != "SINGLE_PROP" or target.id != controller or target.data_path not in expected:
            return False
        if target.data_path in actual:
            return False
        actual[target.data_path] = variable.name
    if set(actual) != set(expected):
        return False
    aliases = {expected[path]: actual[path] for path in expected}
    tree = ast.parse(expression, mode="eval")
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in aliases:
            node.id = aliases[node.id]
    return matches(light, "rotation_euler", ast.unparse(tree),
                   [(actual[path], controller, path) for path in expected], 0)


def cloud_angle_needs_upgrade(root):
    """Cheap sidebar check for the old generated sunset arc. Validate the full binding on click."""
    from . import sky

    roles = root.get(ROLES)
    lamp = roles.get("cloud_light") if hasattr(roles, "get") else None
    if not isinstance(lamp, bpy.types.Object) or not lamp.animation_data:
        return False
    angle = lamp.animation_data.drivers.find("rotation_euler", index=0)
    return bool(angle and angle.driver and angle.driver.expression == sky.cloud_angle_expression(legacy=True))


def _upgrade_cloud_angle(scene, root, controller, changes):
    from . import sky

    lamp = roles_for(root, controller)["cloud_light"]
    if (lamp.library or lamp.override_library or lamp.type != "LIGHT" or not lamp.get("oxal_cloud_light")
            or tuple(lamp.users_scene) != (scene,) or lamp not in root.all_objects.values()):
        raise ValueError("云灯被共享或不属于当前天空，保留原有光照")
    _no_animation(lamp, {"rotation_euler"})
    old, variables = sky.cloud_angle_contract(controller, legacy=True)
    angle = curve(lamp, "rotation_euler", 0)
    if angle is None or not matches(lamp, "rotation_euler", old, variables, 0):
        raise ValueError("云灯角度绑定已自定义，保留原有光照")
    driver = angle.driver
    changes.callback(lamp.update_tag)
    changes.callback(setattr, driver, "expression", driver.expression)
    driver.expression = sky.cloud_angle_expression()
    if not driver.is_simple_expression:
        raise ValueError("云灯角度未能使用原生驱动，已保留原有光照")
    lamp.update_tag()
    sky.resolve_view_layer(scene).update()


def preflight(scene, root, controller):
    from . import sky, sky_celestial, sky_inputs, sky_modes, sky_state

    roles = roles_for(root, controller)
    input_targets,_ = sky._scene_input_bindings(scene,controller)
    sky_inputs.migration_plan(scene,input_targets)
    if any(item.library or item.override_library for item in (root, *owned_ids(root)) if VERSION in item):
        raise ValueError("天空包含链接或库覆盖数据，未改写版本及原生绑定")
    world_contract(roles["world"], controller)
    sky_celestial.plan(roles["world"], controller, root=root, scene=scene)
    light = roles["cloud_light"]
    _no_animation(light, {"rotation_euler"})
    _no_animation(light.data, {"energy", "use_shadow"})
    domain = sky._dependency_domain(root)
    if any(user not in domain for user in bpy.data.user_map(subset=(light.data,)).get(light.data, ())):
        raise ValueError("云灯数据被外部共享，未修改其它实例")
    sky._require_cloud_templates(root)
    _no_animation(controller, {sky_schema.param_path(controller, name)
                               for name in sky_schema.CLOUD_STRUCTURE_KEYS})
    if root[VERSION] == "2":
        from .sky_contracts import validate

        validate(root, controller, roles)
        for owner, path, index, expression, variables in _legacy_contracts(controller, light):
            if not matches(owner, path, expression, variables, index):
                raise ValueError("已有 Beta 云光照驱动被自定义，未覆盖：" + path)
        mode_paths = {f'{sky_state.VALUES}.{name}' for name in sky_schema.CLOUD_STRUCTURE_KEYS}
        mode_paths.update(f'{sky_state.SLOTS}[{index}].values.cloud_light' for index in range(sky_state.SLOT_COUNT))
        mode_paths.update(sky_inputs.aliases()[path] for path in tuple(mode_paths))
        _no_animation(scene, mode_paths)
        expression = "base"
        variables = [("base", scene, f"{sky_state.VALUES}.cloud_light"),
                     ("s", controller, '["oxal_mc_studio_selected_slot"]')]
        for index in reversed(range(sky_state.SLOT_COUNT)):
            variables.append((f"v{index}", scene, f"{sky_state.SLOTS}[{index}].values.cloud_light"))
            expression = f"v{index} if s=={index + 1} else {expression}"
        native_variables = [(name,owner,sky_inputs.aliases().get(path,path)) for name,owner,path in variables]
        if not matches(controller, '["云光照启用"]', expression, variables) and not matches(controller, '["云光照启用"]', expression, native_variables):
            raise ValueError("已有 Beta 普通云模式绑定被修改，未移除用户驱动")
    else:
        if curve(controller, sky_schema.native_path(controller, "云光照启用")) is not None:
            raise ValueError("当前普通云模式已有用户驱动，未覆盖")
        for owner, path, index, expression, variables in sky.cloud_lighting_contracts(
            controller, light, angle_axis=1 if root[VERSION] == "3" else 0
        ):
            if not matches(owner, path, expression, variables, index):
                if path == "rotation_euler" and matches(
                    owner, path, sky.cloud_angle_expression(legacy=True), variables, index
                ):
                    continue
                raise ValueError("当前云光照驱动被修改，未覆盖：" + path)
    if root[VERSION] in {"2", "3"} and not _source_angle_matches(controller, light):
        raise ValueError("已有 Beta 云灯原始 X 角度绑定已修改，未覆盖用户受光设置")
    before = sky_modes.actual_structure(controller)
    after = sky_modes.normalize_modes(before)
    from .sky_linking import plan

    plan(root, controller, after)
    def casters(settings):
        return settings["cloud_enabled"] and (settings["cloud_shadow"] or (
            settings["cloud_advanced"] if settings["cloud_shadow_auto"] else settings["cloud_light_shadow"]))
    if casters(before) != casters(after):
        raise ValueError("已有云模式冲突会改变投射器结构，未移除带材质或绑定的对象")
    return roles


def _capture(owner, path, index=None):
    item = curve(owner, path, index)
    if item is None:
        return None
    driver = item.driver
    return {
        "index": item.array_index, "expression": driver.expression, "type": driver.type,
        "mute": item.mute, "use_self": driver.use_self,
        "variables": [(v.name, v.type, [(t.id_type, t.id, t.data_path, t.bone_target,
                                       t.transform_type, t.transform_space) for t in v.targets])
                      for v in driver.variables],
    }


def _restore(owner, path, index, saved, *, preserve_curve=False):
    item = curve(owner, path, index)
    if item is not None and (saved is None or not preserve_curve):
        owner.animation_data.drivers.remove(item)
        item = None
    if saved is None:
        return
    if item is None:
        item = owner.driver_add(path) if index is None else owner.driver_add(path, saved["index"])
    for variable in tuple(item.driver.variables):
        item.driver.variables.remove(variable)
    item.mute, item.driver.type, item.driver.expression = saved["mute"], saved["type"], saved["expression"]
    item.driver.use_self = saved["use_self"]
    for name, kind, targets in saved["variables"]:
        variable = item.driver.variables.new()
        variable.name, variable.type = name, kind
        for target, values in zip(variable.targets, targets, strict=True):
            id_type, identity, data_path, bone, transform, space = values
            if kind == "SINGLE_PROP":
                target.id_type = id_type
            target.id, target.data_path = identity, data_path
            if kind == "TRANSFORMS":
                target.bone_target, target.transform_type, target.transform_space = bone, transform, space


def _fog_slots(root):
    slots = {}
    for obj in root.all_objects:
        if obj.type != "MESH" or len(obj.material_slots) != 1:
            continue
        slot = obj.material_slots[0]
        material = slot.material
        if material is None:
            continue
        role = next((name for name in FOG_MATERIALS if material.name == name
                     or material.name.removeprefix(name + ".").isdigit()), None)
        if role is None:
            continue
        if role in slots:
            raise ValueError("体积雾角色不唯一，未覆盖用户材质")
        slots[role] = (obj, slot)
    if set(slots) != set(FOG_MATERIALS):
        raise ValueError("找不到完整的原生体积雾，未覆盖用户材质")
    return slots


def _orbit_lights(root, roles):
    sun = roles["sun_mesh"].parent
    orbit = roles["moon_mesh"].parent
    moons = [obj for obj in root.all_objects if obj.parent == orbit and obj.type == "LIGHT"]
    if sun is None or sun.type != "LIGHT" or orbit is None or len(moons) != 1:
        raise ValueError("天体轨道或灯光角色不完整")
    return sun, orbit, moons[0]


def _asset_dependencies(world, fog, aurora, styles=()):
    items = {world, *fog, *styles}
    if aurora is not None:
        items.update((aurora, *aurora.all_objects))
    for item in styles:
        if isinstance(item, bpy.types.Collection):
            items.update(item.all_objects)
    pending = list(items)
    while pending:
        item = pending.pop()
        tree = getattr(item, "node_tree", None)
        nodes = getattr(tree or item, "nodes", ())
        dependencies = [getattr(item, "data", None), getattr(item, "shape_keys", None),
                        *getattr(item, "materials", ())]
        for node in nodes:
            dependencies.extend((getattr(node, "node_tree", None), getattr(node, "image", None)))
        for dependency in dependencies:
            if dependency is not None and dependency not in items:
                items.add(dependency)
                pending.append(dependency)
    return items


def _curve_targets(item):
    for owner in (item, getattr(item, "node_tree", None)):
        animation = getattr(owner, "animation_data", None)
        for fc in animation.drivers if animation else ():
            for var in fc.driver.variables:
                yield from var.targets


def _cloud_y_curves(root, controller):
    from . import sky

    records = []
    for obj in root.all_objects:
        if not obj.get("oxal_mc_studio_cloud_tile"):
            continue
        require_owned(root, (obj, obj.data))
        layer, ix = obj["oxal_cloud_layer"], obj["oxal_mc_studio_cloud_ix"]
        description = root[sky.CLOUD_TEMPLATES][layer]
        bx, by = description["location"][:2]
        cx = (ix - 3.5) * 800
        delta = f"(x-({cx}))"
        variables = [("x", obj, '["oxal_mc_studio_cloud_x"]'),
                     ("angle", controller, sky_schema.native_path(controller, "云旋转角度"))]
        for index, (base, suffix) in enumerate((
            (f"{bx}+{delta}*cos(angle*pi/180)", "-y*sin(angle*pi/180)"),
            (f"{by}+{delta}*sin(angle*pi/180)", "+y*cos(angle*pi/180)"),
        )):
            if not matches(obj, "location", base, variables, index):
                raise ValueError("旧云位移动画或驱动已自定义，未改写：" + obj.name)
            records.append((obj, index, _capture(obj, "location", index), base + suffix))
    return records


def _add_cloud_y(controller, records):
    from . import sky

    for obj, index, _saved, expression in records:
        item = curve(obj, "location", index)
        if item is None:
            raise ValueError("旧云位置驱动已改变，无法添加 Y 位移")
        driver = item.driver
        var = driver.variables.new()
        var.name = "y"
        var.type = "SINGLE_PROP"
        var.targets[0].id = controller
        var.targets[0].data_path = sky_schema.param_path(controller, "cloud_offset_y")
        driver.expression = sky._native_expression(expression)


def _restore_cloud_y(records):
    for obj, index, saved, _expression in records:
        _restore(obj, "location", index, saved, preserve_curve=True)


def _style_fields(staged):
    from . import sky

    return {name: dict(staged[name].items()) for name in (sky.STYLE_COLLECTIONS, sky.STYLE_MATERIALS)}


def _v6_contract(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode()).hexdigest()


def _cloud_role_name(obj):
    base, dot, suffix = obj.name.rpartition(".")
    return base if dot and suffix.isdecimal() else obj.name


def _v7_effect_contract(collections, controller, sun, moon, *, compact=False):
    """Fingerprint the inputs and content of the unedited v7 effect collections."""
    from .sky_contracts import _animation, _drivers, _tree, _value

    name = _cloud_role_name
    group_cache = {} if compact else None

    objects = sorted((obj for collection in collections for obj in collection.objects), key=name)
    if len({name(obj) for obj in objects}) != len(objects) or any(c.children for c in collections):
        raise ValueError("旧天空效果的对象角色不唯一或有附加合集")
    ids = {controller: "controller", sun: "sun", moon: "moon"} | {
        obj: name(obj) for obj in objects
    }
    records = []
    for obj in objects:
        if obj.parent or obj.constraints or obj.modifiers or obj.type not in {"MESH", "EMPTY"}:
            raise ValueError("旧天空效果含自定义父级、约束、修改器或对象")
        drivers = _drivers(obj, ids)
        driven = {(entry[0], entry[1]) for entry in drivers}
        transform = [
            (field, [(i, _value(value)) for i, value in enumerate(getattr(obj, field)) if (field, i) not in driven])
            for field in ("location", "rotation_euler", "rotation_quaternion", "scale",
                          "delta_location", "delta_rotation_euler", "delta_scale")
        ]
        flags = [
            (field, getattr(obj, field))
            for field in ("hide_render", "hide_viewport", "visible_camera", "visible_shadow",
                          "visible_diffuse", "visible_glossy", "visible_transmission", "visible_volume_scatter")
            if (field, 0) not in driven
        ]
        geometry = None
        materials = []
        if obj.type == "MESH":
            mesh = obj.data
            _animation(mesh)
            if mesh.shape_keys or mesh.animation_data:
                raise ValueError("旧天空效果含网格动画，保留原工程")
            geometry = (
                [_value(vertex.co) for vertex in mesh.vertices],
                [(tuple(face.vertices), face.material_index, face.use_smooth) for face in mesh.polygons],
                [(layer.name, [_value(uv.uv) for uv in layer.data]) for layer in mesh.uv_layers],
            )
            for slot in obj.material_slots:
                material = slot.material
                if slot.link != "DATA" or material is None or not material.use_nodes:
                    raise ValueError("旧天空效果材质有自定义绑定，保留原工程")
                _animation(material)
                if material.animation_data:
                    raise ValueError("旧天空效果材质有动画，保留原工程")
                tree = material.node_tree
                members = set()
                records_tree = _tree(tree, ids, members, compact=group_cache)
                options = sorted(
                    (node.name, node.mute, node.type,
                     ids[target] if (target := getattr(node, "object", None)) is not None else None,
                     getattr(node, "interpolation_type", None), getattr(node, "noise_dimensions", None))
                    for item in members if isinstance(item, bpy.types.ShaderNodeTree)
                    for node in item.nodes if node.type != "FRAME"
                )
                materials.append((material.surface_render_method, material.use_backface_culling,
                                  material.use_backface_culling_shadow, material.use_transparent_shadow,
                                  material.use_transparency_overlap, records_tree, options))
        records.append((name(obj), obj.type, obj.rotation_mode, transform, flags, drivers, geometry, materials))
    return _v6_contract(([(name(c), sorted(name(o) for o in c.objects)) for c in collections], records))


def _upgrade_managed_v7_effects(scene, root, controller):
    """Replace only an owned, verified A29 cloud and aurora revision."""
    from . import sky, sky_inputs, sky_modes, sky_state

    require_owned(root, (root, controller))
    sky._scene_input_bindings(scene, controller)
    roles = roles_for(root, controller)
    sun, _, moon = _orbit_lights(root, roles)
    fields = sky_schema.OPTIONAL_PARAMETERS
    _no_animation(controller, {sky_schema.param_path(controller, key) for key in fields})
    if any(sky_schema.param_native(controller, key) in controller
           or curve(controller, sky_schema.param_path(controller, key)) is not None for key in fields):
        raise ValueError("旧天空有同名自定义图层参数，保留原工程")
    clouds = dict(root[sky.STYLE_COLLECTIONS].items())
    auroras = [c for c in root.children if c.name.split(".")[0] == AURORA_COLLECTION]
    if set(clouds) != {"2", "3"} or len(auroras) != 1:
        raise ValueError("旧天空效果合集不完整，保留原工程")
    aurora = auroras[0]
    old = (clouds["2"], clouds["3"], aurora)
    members = _asset_dependencies(None, (), aurora, old) - {None}
    require_owned(root, members)
    require_no_external_users(scene, root, members)
    provenance = json.loads(sky.SkyTool().asset_path.with_name("SOURCE.json").read_text(encoding="utf8"))
    try:
        signature = _v7_effect_contract(old, controller, sun, moon)
    except (KeyError, TypeError, ValueError, SyntaxError) as error:
        raise ValueError("旧天空效果含自定义内容，保留原工程") from error
    if signature not in provenance["v7_effect_upgrade_contracts"]:
        raise ValueError("旧天空效果与 A29 发布素材不一致，保留原工程")

    settings = sky_modes.actual_structure(controller)
    input_state = sky_state.capture_inputs(scene)
    registry = dict(root[REGISTRY].items())
    linked = tuple(c for c in old if c in root.children.values())
    completed = []
    with ExitStack() as changes, AppendTransaction(sky.SkyTool().asset_path) as transaction:
        staged, worlds, _ = transaction.append_bundle(sky.COLLECTION_NAME, worlds=(sky.WORLD_NAME,))
        source = sky.controller_for(staged)
        staged[sky.WORLD_REFERENCE] = worlds[sky.WORLD_NAME]
        src_sun, _, src_moon = _orbit_lights(staged, initial_roles(staged, source))
        styles = dict(staged[sky.STYLE_COLLECTIONS].items())
        replacement = next(c for c in staged.children if c.name.split(".")[0] == AURORA_COLLECTION)
        keep = transaction.owned & _asset_dependencies(None, (), replacement, styles.values())
        remap = {source: controller, src_sun: sun, src_moon: moon}
        for item in keep:
            for target in _curve_targets(item):
                if target.id in remap:
                    original = target.id
                    target.id = remap[original]
                    if original == source and not sky_schema.is_grouped_controller(controller):
                        target.data_path = sky_schema.remap_controller_path(target.data_path, to_legacy=True)
        try:
            sky_state.initialize_slots(scene)
            values = getattr(scene, sky_state.VALUES)
            groups = ((None, values), *((i, slot.values) for i, slot in enumerate(getattr(scene, sky_state.SLOTS))))
            for key in fields:
                for index, group in groups:
                    sky_inputs.configure(scene, key, getattr(group, key), index)
                native = sky_schema.param_native(controller, key)
                controller[native] = getattr(values, key)
                completed.append((key, native))
                controller.id_properties_ui(native).update_from(
                    source.id_properties_ui(sky_schema.param_native(source, key))
                )
                sky._bind_input(scene, controller, key)
            sky_aurora_motion.add_clocks(controller, changes)
            for collection in linked:
                root.children.unlink(collection)
            root[sky.STYLE_COLLECTIONS] = styles
            root.children.link(replacement)
            sky._link_style(root, settings)
            for item in keep:
                item[ASSET_ID], item[VERSION], item[INSTANCE] = sky.RESOURCE_ID, sky.RESOURCE_VERSION, root[INSTANCE]
            sky._audit_drivers(keep)
            seal_owned(root, keep)
            controller.update_tag()
            sky.resolve_view_layer(scene).update()
            transaction.remove(transaction.owned - keep)
            transaction.commit()
            changes.pop_all()
        except Exception:
            for collection in (*styles.values(), replacement):
                if collection in root.children.values():
                    root.children.unlink(collection)
            root[sky.STYLE_COLLECTIONS] = clouds
            for collection in linked:
                if collection not in root.children.values():
                    root.children.link(collection)
            root[REGISTRY] = registry
            for key, native in completed:
                path = sky_schema.param_path(controller, key)
                if curve(controller, path) is not None:
                    controller.driver_remove(path)
                del controller[native]
            sky_state.restore_inputs(scene, input_state)
            raise
    return "已更新方块云、动漫云和极光，保留原天空控制器、预设槽及动画"


def _replace_cloud_clip_nodes(material, group):
    tree = material.node_tree
    values = {node.label: node for node in tree.nodes if node.type == "VALUE"}
    old_end = values["Active camera far clip"]
    old_start = values["Active camera near clip"]
    node = tree.nodes.new("ShaderNodeGroup")
    node.node_tree = group
    node.name = "OXAL Cloud View Clipping"
    node.label = "Camera or free-view clipping"
    node.location = old_end.location
    node.width = 200
    for source, key in ((old_end, "Clip End"), (old_start, "Clip Start")):
        for link in tuple(source.outputs[0].links):
            tree.links.new(node.outputs[key], link.to_socket)
        source.outputs[0].driver_remove("default_value")
        tree.nodes.remove(source)


def _aurora_carrier(root):
    collections = [child for child in root.children if child.name.split(".")[0] == AURORA_COLLECTION]
    if len(collections) == 1:
        carriers = [o for o in collections[0].all_objects if not o.get(sky_aurora_flow.FILAMENTS)]
        if len(carriers) == 1 and carriers[0].type == "MESH" and carriers[0].active_material is not None:
            return collections[0], carriers[0]
    return None


def aurora_view_needs_upgrade(root, *, include_motion=False):
    aurora = _aurora_carrier(root)
    if aurora is None:
        return False
    material = aurora[1].active_material
    return AURORA_VIEW_REVISION not in material or (
        include_motion and (
            sky_aurora_motion.REVISION not in material
            or material.get(sky_aurora_flow.REVISION) != sky_aurora_flow.CURRENT
        )
    )


def _add_aurora_view_fade(material, clip_group):
    """Fade the additive emission before the view clips the existing carrier."""
    tree = material.node_tree
    emission = tree.nodes.get("Emission") if tree else None
    additive = tree.nodes.get("Additive_Aurora") if tree else None
    output = tree.nodes.get("Output") if tree else None
    if (emission is None or emission.type != "EMISSION" or additive is None
            or additive.type != "ADD_SHADER" or output is None or output.type != "OUTPUT_MATERIAL"
            or not output.is_active_output
            or not any(link.to_node == additive for link in emission.outputs[0].links)
            or not any(link.to_socket == output.inputs["Surface"] for link in additive.outputs[0].links)):
        raise ValueError("旧极光的发光输出已修改，保留原材质")
    strength = emission.inputs["Strength"]
    path = strength.path_from_id("default_value")
    _no_animation(tree, {path})
    if strength.is_linked or curve(tree, path) is not None:
        raise ValueError("旧极光的发光强度已有自定义绑定，保留原材质")

    nodes = []
    try:
        def add(kind, label, offset, vertical=0):
            node = tree.nodes.new(kind)
            nodes.append(node)
            node.name = node.label = label
            node.location = (emission.location.x - offset, emission.location.y - 280 - vertical)
            return node

        camera = add("ShaderNodeCameraData", "Aurora View Depth", 820)
        clip = add("ShaderNodeGroup", "Aurora View Clipping", 820, 175)
        clip.node_tree = clip_group
        fraction = add("ShaderNodeMath", "Aurora Relative View Depth", 620)
        fraction.operation = "DIVIDE"
        tree.links.new(camera.outputs["View Z Depth"], fraction.inputs[0])
        tree.links.new(clip.outputs["Clip End"], fraction.inputs[1])

        fade = add("ShaderNodeMapRange", "Aurora Far Clip Fade", 420)
        fade.interpolation_type = "SMOOTHERSTEP"
        fade.clamp = True
        fade.inputs["From Min"].default_value = .72
        fade.inputs["From Max"].default_value = .98
        fade.inputs["To Min"].default_value = 1.0
        fade.inputs["To Max"].default_value = 0.0
        tree.links.new(fraction.outputs[0], fade.inputs["Value"])

        attenuated = add("ShaderNodeMath", "Aurora Faded Emission", 210)
        attenuated.operation = "MULTIPLY"
        attenuated.inputs[0].default_value = strength.default_value
        tree.links.new(fade.outputs[0], attenuated.inputs[1])
        tree.links.new(attenuated.outputs[0], strength)
        material[AURORA_VIEW_REVISION] = CURRENT_AURORA_VIEW
    except Exception:
        for node in reversed(nodes):
            tree.nodes.remove(node)
        raise


def _cloud_clip_group(root):
    from . import sky

    uid = root.get(CLIP_UID)
    if uid is not None:
        group = root[REGISTRY].get(uid)
        if (not isinstance(group, bpy.types.ShaderNodeTree) or group.get(DATA_UID) != uid
                or root.get(CLIP_REFERENCE) != group):
            raise ValueError("云层裁剪组的归属已改变，保留原工程")
        require_owned(root, (group,))
        return group
    for obj in root[sky.STYLE_COLLECTIONS]["2"].objects:
        tree = obj.active_material.node_tree if obj.type == "MESH" and obj.active_material else None
        node = tree.nodes.get("OXAL Cloud View Clipping") if tree is not None else None
        if node is not None and node.type == "GROUP" and node.node_tree is not None and "Clip End" in node.outputs:
            return node.node_tree
    raise ValueError("天空缺少可复用的云层裁剪设置，保留原极光")


def _upgrade_aurora_view(scene, root):
    aurora = _aurora_carrier(root)
    if aurora is None:
        raise ValueError("天空缺少唯一的极光光幕，保留原工程")
    collection, carrier = aurora
    material = carrier.active_material
    group = _cloud_clip_group(root)
    ids = (collection, carrier, carrier.data, material, group)
    require_owned(root, ids)
    require_no_external_users(scene, root, (material,))
    if any(item.library or item.override_library for item in ids):
        raise ValueError("旧极光含链接或外部覆盖，保留原工程")
    _add_aurora_view_fade(material, group)
    return "已添加极光远端淡出，保留原极光控件和动画"


def _upgrade_cloud_view(scene, root, controller):
    """Upgrade verified v7 cloud materials and the original blocky carrier."""
    from . import (
        sky,
        sky_cloud_stream,
        sky_inputs,
        sky_state,
        sky_visibility,
        sky_volume_fade,
    )

    styles = root.get(sky.STYLE_COLLECTIONS)
    if not hasattr(styles, "keys") or set(styles.keys()) != {"2", "3"}:
        raise ValueError("旧版云层合集不完整，保留原工程")
    clouds = (styles["2"], styles["3"])
    if any(not isinstance(collection, bpy.types.Collection) for collection in clouds):
        raise ValueError("旧版云层合集不完整，保留原工程")
    previous = tuple(collection.get(sky.CLOUD_VIEW_REVISION) for collection in clouds)
    if previous == (None, None):
        original = "A30"
        changed = clouds
        contract = "v7_cloud_view_upgrade_contracts"
    elif previous == (1, 1):
        original = "A31"
        changed = clouds[:1]
        contract = "v7_blocky_cloud_upgrade_contracts"
    elif previous == (2, 1):
        original = "A32"
        changed = clouds[:1]
        contract = "v7_blocky_extent_upgrade_contracts"
    else:
        raise ValueError("未知云层修订，保留原工程")
    members = _asset_dependencies(None, (), None, changed) - {None}
    require_owned(root, (root, controller, *members))
    require_no_external_users(scene, root, members)
    if any(item.library or item.override_library for item in (root, controller, *members)):
        raise ValueError("旧版云层含链接或外部覆盖，保留原工程")
    sun, _, moon = _orbit_lights(root, roles_for(root, controller))
    path = sky.SkyTool().asset_path
    provenance = json.loads(path.with_name("SOURCE.json").read_text(encoding="utf8"))
    try:
        signature = _v7_effect_contract(changed, controller, sun, moon)
    except (KeyError, TypeError, ValueError, SyntaxError) as error:
        raise ValueError("旧版云层含自定义模型、材质或动画，保留原工程") from error
    if signature not in provenance[contract]:
        raise ValueError(f"旧版云层与 {original} 发布素材不一致，保留原工程")

    block = next(obj for obj in clouds[0].objects if obj.type == "MESH")
    original_scale = tuple(block.scale)
    extent = "blocky_extent"
    native = sky_schema.param_native(controller, extent)
    path_extent = sky_schema.param_path(controller, extent)
    _no_animation(controller, {path_extent})
    if native in controller or curve(controller, path_extent) is not None:
        raise ValueError("旧天空已有同名覆盖范围属性，保留原工程")
    input_state = sky_state.capture_inputs(scene)
    slots = [(block.data.materials, 0, block.active_material)]
    if original == "A30":
        slots.extend((obj.data.materials, index, material)
                     for obj in clouds[1].objects if obj.type == "MESH"
                     for index, material in enumerate(obj.data.materials))
    follow_controls = []
    for name in ("blocky_upper_coverage", "blocky_upper_softness"):
        for index in (None, *range(10)):
            key = sky_inputs.key(name, index)
            if key in scene:
                metadata = scene.id_properties_ui(key)
                follow_controls.append((metadata, metadata.as_dict()["soft_min"]))
    registry = dict(root[REGISTRY].items())
    with ExitStack() as changes, AppendTransaction(path) as transaction:
        stage, worlds, _ = transaction.append_bundle(sky.COLLECTION_NAME, worlds=(sky.WORLD_NAME,))
        stage[sky.WORLD_REFERENCE] = worlds[sky.WORLD_NAME]
        if sky.cloud_materials_need_upgrade(stage):
            raise ValueError("内置天空缺少新版云层材质，保留原工程")
        source = sky.controller_for(stage)
        source_extent_ui = source.id_properties_ui(sky_schema.param_native(source, extent))
        if source_extent_ui is None:
            raise ValueError("内置天空缺少原生覆盖范围，保留原工程")
        source_extent_metadata = source_extent_ui.as_dict()
        src_sun, _, src_moon = _orbit_lights(stage, initial_roles(stage, source))
        stage_cloud = stage[sky.STYLE_COLLECTIONS]["2"]
        source_block = next(obj for obj in stage_cloud.objects if obj.type == "MESH")
        material = source_block.active_material
        clipping = material.node_tree.nodes["OXAL Cloud View Clipping"]
        if original != "A30":
            group = block.active_material.node_tree.nodes["OXAL Cloud View Clipping"].node_tree
            require_no_external_users(scene, root, (group,))
            sky_volume_fade.ensure_clip_output(group, changes)
            clipping.node_tree = group
            material.node_tree.links.new(clipping.outputs["OXAL Camera Match"],
                                         material.node_tree.nodes["OXAL Fade View limit"].inputs[0])
        group = clipping.node_tree
        objects = {_cloud_role_name(obj): obj for obj in clouds[0].objects}
        remap = {source: controller, src_sun: sun, src_moon: moon}
        remap.update({obj: objects[_cloud_role_name(obj)] for obj in stage_cloud.objects})
        sky_cloud_stream.copy_channels(source_block, block, remap, changes)
        keep = _asset_dependencies(material, (), None) - {None, group}
        if original == "A30":
            keep.add(group)
        if not keep <= transaction.owned:
            raise ValueError("内置云层材质的依赖来源未知，保留原工程")
        for item in keep:
            for target in _curve_targets(item):
                if target.id in remap:
                    old_target = target.id
                    target.id = remap[old_target]
                    if old_target == source and not sky_schema.is_grouped_controller(controller):
                        target.data_path = sky_schema.remap_controller_path(target.data_path, to_legacy=True)
            for node in getattr(getattr(item, "node_tree", item), "nodes", ()):
                if getattr(node, "object", None) in remap:
                    node.object = remap[node.object]
        transaction.remove(transaction.owned - keep)
        replacements = {slots[0][2]: material}
        scale_axes = []
        try:
            sky_state.initialize_slots(scene)
            values = getattr(scene, sky_state.VALUES)
            groups = ((None, values), *((i, slot.values) for i, slot in enumerate(getattr(scene, sky_state.SLOTS))))
            for index, group_values in groups:
                if extent not in group_values and sky_inputs.key(extent, index) not in scene:
                    setattr(group_values, extent, sky_schema.LEGACY_CLOUD_RANGES[extent])
                sky_inputs.configure(scene, extent, getattr(group_values, extent), index)
            controller[native] = getattr(values, extent)
            controller.id_properties_ui(native).update(**source_extent_metadata)
            sky._bind_input(scene, controller, extent)
            for axis in (0, 1):
                scale_axes.append(axis)
                sky._driver(block, "scale", sky.BLOCKY_EXTENT_SCALE, [("n", controller, path_extent)], axis)
            sky_visibility.add_input(scene, controller, "blocky_fade_distance", changes)
            sky_volume_fade.apply_geometry(block, controller, "blocky_fade_distance", changes)
            for old_material in dict.fromkeys(material for _, _, material in slots[1:]):
                replacement = old_material.copy()
                transaction.track(replacement)
                _replace_cloud_clip_nodes(replacement, group)
                replacements[old_material] = replacement
            for materials, index, old_material in slots:
                materials[index] = replacements[old_material]
            for item in transaction.owned:
                item[ASSET_ID], item[VERSION], item[INSTANCE] = sky.RESOURCE_ID, sky.RESOURCE_VERSION, root[INSTANCE]
            sky._audit_drivers(transaction.owned)
            seal_owned(root, transaction.owned)
            for key, revision in sky.CLOUD_VIEW_REVISIONS.items():
                styles[key][sky.CLOUD_VIEW_REVISION] = revision
            for metadata, _ in follow_controls:
                metadata.update(soft_min=0.0)
            sky.resolve_view_layer(scene).update()
            transaction.commit()
            changes.pop_all()
        except Exception:
            for axis in scale_axes:
                block.driver_remove("scale", axis)
                block.scale[axis] = original_scale[axis]
            if curve(controller, path_extent) is not None:
                controller.driver_remove(path_extent)
            if native in controller:
                del controller[native]
            sky_state.restore_inputs(scene, input_state)
            for materials, index, old_material in slots:
                materials[index] = old_material
            for collection, marker in zip(clouds, previous, strict=True):
                if marker is not None:
                    collection[sky.CLOUD_VIEW_REVISION] = marker
                elif sky.CLOUD_VIEW_REVISION in collection:
                    del collection[sky.CLOUD_VIEW_REVISION]
            for metadata, minimum in follow_controls:
                metadata.update(soft_min=minimum)
            root[REGISTRY] = registry
            raise

    try:
        retired = [material for material in replacements if material.users == 1 and not material.use_fake_user]
        for material in retired:
            del root[REGISTRY][material[DATA_UID]]
        remove_unused_owned(retired)
    except (KeyError, ReferenceError, RuntimeError, TypeError):
        sky.logger.exception("Unused previous cloud materials could not be retired")
    if original == "A30":
        return "已更新方块棉花糖云的覆盖范围和散射及动漫云裁剪，保留原天空控制器、预设槽及动画"
    return "已更新方块棉花糖云的覆盖范围和散射，保留原天空控制器、预设槽及动画"


def _upgrade_managed_v6(scene, root, controller):
    """Keep the existing World, user animation and clouds. Replace only verified v6 effects."""
    from . import sky, sky_state
    from .sky_contracts import _drivers, _tree, fingerprint

    roles = roles_for(root, controller)
    world = roles["world"]
    tree = world.node_tree
    world_contract(world, controller)
    require_owned(root, (world,))
    if bpy.data.user_map(subset=(world,)).get(world, set()) - {scene, *sky._dependency_domain(root)}:
        raise ValueError("旧天空 World 被其它场景或数据使用，未覆盖共享节点")
    stars = tree.nodes.get("OXAL_Stars")
    moon = tree.nodes.get("OXAL_StarMoonOcclusion")
    if stars is None or stars.type != "GROUP" or stars.node_tree is None or moon is None or moon.type != "MIX_SHADER":
        raise ValueError("旧天空星空或月面遮罩不符合 v6 结构，保留现有 World")
    names = ("OXAL_MoonOccLuma", "OXAL_MoonOccTight")
    mask_links = tuple(moon.inputs[0].links)
    if len(mask_links) != 1:
        raise ValueError("v6 月面遮罩已断开或重接，未覆盖用户 World")
    old_mask = mask_links[0]
    moon_image = tree.nodes.get("OXAL世界月亮·画面遮罩")
    contracts = json.loads(Path(sky.SkyTool().asset_path).with_name("SOURCE.json").read_text(encoding="utf8"))["v6_upgrade_contracts"]
    if (any(name in tree.nodes for name in names) or moon_image is None
            or old_mask.from_node.name != "OXAL世界月亮·Alpha贴图遮罩"
            or _v6_contract(_tree(stars.node_tree, {}, set())) != contracts["star_group"]):
        raise ValueError("v6 星点节点或月面遮罩已修改，未覆盖用户 World")
    old_mask_socket = old_mask.from_socket
    old_star_tree = stars.node_tree
    star_inputs = [(socket.name, socket.identifier,
                    tuple(socket.default_value) if hasattr(socket.default_value, "__len__") else socket.default_value,
                    tuple(link.from_socket for link in socket.links)) for socket in stars.inputs]
    star_outputs = [(socket.name, tuple(link.to_socket for link in socket.links)) for socket in stars.outputs]
    auroras = tuple(c for c in root.children if c.name.split(".")[0] == AURORA_COLLECTION)
    if len(auroras) != 1 or len(auroras[0].all_objects) != 1:
        raise ValueError("旧极光存在多个光幕或合集，保留原项目")
    old_aurora = auroras[0]
    old_obj = old_aurora.all_objects[0]
    require_owned(root, (old_aurora, old_obj))
    require_no_external_users(scene, root, (old_aurora, old_obj))
    signature = _v6_contract((fingerprint(old_obj, controller, root=root), _drivers(old_obj, {controller: "CONTROLLER"})))
    replace_aurora = signature in contracts["aurora_old"]
    if not replace_aurora and signature not in contracts["aurora_optimized"]:
        raise ValueError("旧极光网格、材质、驱动或动画已自定义，保持原场景")

    new_asset_fields = {*sky_schema.V7_PARAMETERS, *sky_schema.BLOCKY_LAYER_PARAMETERS, *sky_schema.FADE_PARAMETERS}
    if replace_aurora:
        new_asset_fields.update(sky_schema.AURORA_MOTION_PARAMETERS)
        new_asset_fields.update(sky_schema.AURORA_FLOW_PARAMETERS)
        new_asset_fields.update(sky_schema.AURORA_STYLE_PARAMETERS)
    additional = new_asset_fields | {"aurora_seed", "aurora_voxel_density"}
    new_fields = {
        key: sky_schema.param_native(controller, key) for key in additional
        if key in new_asset_fields or sky_schema.param_native(controller, key) not in controller
    }
    if (any(native in controller or curve(controller, sky_schema.param_path(controller, key)) is not None
            for key, native in new_fields.items())
            or any(name in root for name in (sky.STYLE_COLLECTIONS, sky.STYLE_MATERIALS))):
        raise ValueError("旧天空已有同名云样式或星空输入，未覆盖用户数据")
    _no_animation(controller, {sky_schema.param_path(controller, key) for key in new_fields})
    cloud_y = _cloud_y_curves(root, controller)
    input_state = sky_state.capture_inputs(scene)
    registry = dict(root[REGISTRY].items())
    prior_structure = root["oxal_mc_studio_cloud_structure"]
    versions = [(item, item[VERSION]) for item in (root, *owned_ids(root)) if VERSION in item]
    created_nodes = []
    installed_drivers = []

    def publish_stars(group):
        stars.node_tree = group
        for name, identifier, default, links in star_inputs:
            socket = stars.inputs[name]
            if socket.identifier != identifier:
                raise ValueError("星点接口标识改变，未迁移世界")
            socket.default_value = default
            for source_socket in links:
                tree.links.new(source_socket, socket)
        for name, links in star_outputs:
            for target_socket in links:
                tree.links.new(stars.outputs[name], target_socket)

    with ExitStack() as changes, AppendTransaction(sky.SkyTool().asset_path) as transaction:
        staged, worlds, _ = transaction.append_bundle(sky.COLLECTION_NAME, worlds=(sky.WORLD_NAME,))
        source = sky.controller_for(staged)
        source_world = worlds[sky.WORLD_NAME]
        staged[sky.WORLD_REFERENCE] = source_world
        source_stars = source_world.node_tree.nodes["OXAL_Stars"]
        replacement = next(c for c in staged.children if c.name.split(".")[0] == AURORA_COLLECTION)
        style_fields = _style_fields(staged)
        dependencies = [entry for group in style_fields.values() for entry in group.values()]
        source_sun, _, source_moon = _orbit_lights(staged, initial_roles(staged, source))
        sun, _, moon_light = _orbit_lights(root, roles)
        effect_scope = set(dependencies)
        for entry in dependencies:
            if isinstance(entry,bpy.types.Collection):
                effect_scope.update(entry.all_objects)
        pending = list(effect_scope | {source_stars.node_tree})
        if replace_aurora:
            pending.extend((replacement, *replacement.all_objects))
        keep = set()
        while pending:
            item = pending.pop()
            if item not in transaction.owned or item in keep:
                continue
            keep.add(item)
            if isinstance(item,bpy.types.Collection):
                pending.extend(item.all_objects)
            item_tree = getattr(item, "node_tree", None)
            material_data = getattr(item, "data", None)
            pending.extend((material_data, getattr(item, "shape_keys", None), *getattr(item, "materials", ())))
            for node in getattr(item_tree or item, "nodes", ()):
                pending.extend((getattr(node, "node_tree", None), getattr(node, "image", None)))
        for item in keep:
            for target in _curve_targets(item):
                if target.id == source:
                    target.id = controller
                    if not sky_schema.is_grouped_controller(controller):
                        target.data_path = sky_schema.remap_controller_path(target.data_path, to_legacy=True)
                elif target.id == source_sun:
                    target.id = sun
                elif target.id == source_moon:
                    target.id = moon_light
        try:
            sky_state.materialize_inputs(scene)
            values = getattr(scene, sky_state.VALUES)
            for key, native in new_fields.items():
                controller[native] = 0 if key == "cloud_type" else getattr(values, key)
                controller.id_properties_ui(native).update_from(source.id_properties_ui(sky_schema.param_native(source,key)))
                if key != "cloud_type":
                    sky._bind_input(scene, controller, key)
            _add_cloud_y(controller, cloud_y)
            publish_stars(source_stars.node_tree)
            for name in names:
                source_node = source_world.node_tree.nodes[name]
                node = tree.nodes.new(source_node.bl_idname)
                created_nodes.append(node)
                node.name = node.label = name
                node.location = source_node.location
                if node.type == "MAP_RANGE":
                    node.interpolation_type = source_node.interpolation_type
                    for field in ("From Min", "From Max", "To Min", "To Max"):
                        node.inputs[field].default_value = source_node.inputs[field].default_value
            bw, mask = created_nodes
            tree.links.new(moon_image.outputs[0], bw.inputs[0])
            tree.links.new(bw.outputs[0], mask.inputs[0])
            tree.links.new(mask.outputs[0], moon.inputs[0])
            for name, expression, args in (
                ("方形星星", "square", [("square", "stars_square")]),
                ("星河强度", "strength if enabled else 0", [("strength", "milky_way_strength"), ("enabled", "milky_way_enabled")]),
                ("星河密度", "density", [("density", "milky_way_density")]),
            ):
                path = stars.inputs[name].path_from_id("default_value")
                if curve(tree, path) is not None:
                    raise ValueError("新星空插槽已有用户驱动，保留原天空")
                sky._driver(tree, path, expression, [(variable, controller, sky_schema.param_path(controller, key)) for variable, key in args])
                installed_drivers.append(path)
            for key, entries in style_fields.items():
                root[key] = entries
            if replace_aurora:
                sky_aurora_motion.add_clocks(controller, changes)
                root.children.link(replacement)
                root.children.unlink(old_aurora)
            root["oxal_mc_studio_cloud_structure"] = json.dumps({**json.loads(prior_structure), "cloud_type": 0})
            for item in keep:
                item[ASSET_ID], item[VERSION], item[INSTANCE] = sky.RESOURCE_ID, sky.RESOURCE_VERSION, root[INSTANCE]
            for item, _ in versions:
                item[VERSION] = sky.RESOURCE_VERSION
            sky._audit_drivers(keep)
            seal_owned(root, keep)
            controller.update_tag()
            sky.resolve_view_layer(scene).update()
            transaction.remove(transaction.owned - keep)
            transaction.commit()
            changes.pop_all()
        except Exception:
            if replacement in root.children.values():
                root.children.unlink(replacement)
            if old_aurora not in root.children.values():
                root.children.link(old_aurora)
            for key in style_fields:
                if key in root:
                    del root[key]
            for path in installed_drivers:
                tree.driver_remove(path)
            for node in reversed(created_nodes):
                tree.nodes.remove(node)
            publish_stars(old_star_tree)
            tree.links.new(old_mask_socket, moon.inputs[0])
            _restore_cloud_y(cloud_y)
            for key, native in new_fields.items():
                path = sky_schema.param_path(controller, key)
                if curve(controller, path) is not None:
                    controller.driver_remove(path)
                if native in controller:
                    del controller[native]
            root["oxal_mc_studio_cloud_structure"] = prior_structure
            root[REGISTRY] = registry
            for item, version in versions:
                item[VERSION] = version
            sky_state.restore_inputs(scene, input_state)
            raise
    return "已升级至天空 v7，保留原天空、云设置和动画"


def _install_v6(scene, root, controller, roles):
    """Publish the new World/fog/aurora while retaining the owned objects and cloud pool."""
    from . import sky, sky_color, sky_state

    old_world = roles["world"]
    fog = _fog_slots(root)
    sun, orbit, moon = _orbit_lights(root, roles)
    require_no_external_users(scene, root, (sun.data, moon.data, *(obj for obj, _slot in fog.values())))
    for _obj, slot in fog.values():
        require_owned(root, (slot.material,))
        _no_animation(slot.material.node_tree)
    _no_animation(old_world.node_tree)
    split_colors = controller.get(sky_color.CELESTIAL_MARKER) == sky_color.CELESTIAL_VERSION
    if not split_colors:
        sky_color.celestial_insertion_point(scene, old_world, controller, root)
    new_colors = {
        key for key in sky_schema.COLOR_KEYS
        if (not controller.get(sky_color.MARKER) if key in sky_schema.SKY_COLORS
            else not sky_color.celestial_input_enabled(controller, key))
    }
    has_driven = (
        *sky_schema.V6_PARAMETERS, *sky_schema.V7_PARAMETERS, *sky_schema.OPTIONAL_PARAMETERS, *new_colors
    )
    keys = [sky_schema.param_native(controller, key) for key in has_driven]
    keys.extend(ELEVATION_INPUTS)
    if any(key in controller for key in (*keys, sky.V6_SOURCE)):
        raise ValueError("旧控制器已有同名新版输入，未覆盖用户属性")
    old_markers = {key: controller.get(key) for key in (sky_color.MARKER, sky_color.CELESTIAL_MARKER)}
    old_scene_world = scene.world
    old_registry = dict(root[REGISTRY].items())
    old_slots = [(slot, slot.link, slot.material) for _obj, slot in fog.values()]
    mesh_users = bpy.data.user_map(subset=tuple(obj.data for obj, _slot in fog.values()))
    snapshots = []
    cloud_y = _cloud_y_curves(root, controller)

    with ExitStack() as changes, AppendTransaction(sky.SkyTool().asset_path) as transaction:
        staged, worlds, _ = transaction.append_bundle(sky.COLLECTION_NAME, worlds=(sky.WORLD_NAME,))
        source = sky.controller_for(staged)
        if not source.get(sky.V6_SOURCE):
            raise ValueError("内置天空缺少 v6 原生资源标识")
        world = worlds[sky.WORLD_NAME]
        staged[sky.WORLD_REFERENCE] = world
        src_sun, src_orbit, src_moon = _orbit_lights(staged, initial_roles(staged, source))
        src_fog = _fog_slots(staged)
        aurora = next(c for c in staged.children if c.name.split(".")[0] == AURORA_COLLECTION)
        if _aurora_carrier(staged) is None or len(aurora.all_objects) != 2:
            raise ValueError("内置天空缺少完整极光光幕")

        sky_color.install(scene, world, source)
        sky_color.install_celestial(scene, world, source, root=staged)
        for node in world.node_tree.nodes:
            if node.type != "TEX_IMAGE":
                continue
            previous = old_world.node_tree.nodes.get(node.name)
            if previous is None or previous.type != "TEX_IMAGE" or previous.image is None:
                raise ValueError("旧天空缺少原生 World 贴图槽")
            node.image = previous.image

        style_fields = _style_fields(staged)
        styles = [entry for group in style_fields.values() for entry in group.values()]
        keep = transaction.owned & _asset_dependencies(
            world, (slot.material for _obj, slot in src_fog.values()), aurora, styles
        )
        for item in keep:
            for target in _curve_targets(item):
                if target.id == source:
                    target.id = controller
                    if not sky_schema.is_grouped_controller(controller):
                        target.data_path = sky_schema.remap_controller_path(target.data_path, to_legacy=True)
                elif target.id == src_sun:
                    target.id = sun
                elif target.id == src_moon:
                    target.id = moon
        replacements: list[tuple[Any, Any, str, int | None]] = [
            (sun, src_sun, "rotation_euler", 1),
            (orbit, src_orbit, "rotation_euler", 1),
        ]
        for light, src in ((sun, src_sun), (moon, src_moon)):
            replacements.extend((light.data, src.data, path, None) for path in ("angle", "energy", "use_shadow"))
            if not split_colors:
                replacements.extend((light.data, src.data, "color", i) for i in range(3))
        for key in ELEVATION_INPUTS:
            replacements.append((controller, source, sky_schema.native_path(controller, key), None))
        for owner, _src, path, index in replacements:
            _no_animation(owner, {path})
            snapshots.append((owner, path, index, _capture(owner, path, index)))
        try:
            values = getattr(scene, sky_state.VALUES)
            for key in has_driven:
                native = sky_schema.param_native(controller, key)
                value = getattr(values, key)
                controller[native] = tuple(value) if key in sky_schema.COLOR_KEYS else value
                controller.id_properties_ui(native).update_from(source.id_properties_ui(sky_schema.param_native(source, key)))
                if key not in sky_schema.CLOUD_STRUCTURE_KEYS:
                    for index in range(3) if key in sky_schema.COLOR_KEYS else (None,):
                        sky._bind_input(scene, controller, key, index)
            sky_aurora_motion.add_clocks(controller, changes)
            _add_cloud_y(controller, cloud_y)
            for key in ELEVATION_INPUTS:
                src_key = sky_schema.native_name(source, key)
                controller[key] = source[src_key]
                controller.id_properties_ui(key).update_from(source.id_properties_ui(src_key))
            for owner, src, path, index in replacements:
                src_path = sky_schema.remap_controller_path(path, to_legacy=False) if owner == controller and sky_schema.is_grouped_controller(src) else path
                generated = _capture(src, src_path, index)
                if generated is None:
                    raise ValueError("内置天空缺少新版驱动：" + path)
                generated["variables"] = [
                    (name, kind, [(id_type, controller if target == source else target,
                                   sky_schema.remap_controller_path(metadata[0], to_legacy=True)
                                   if target == source and not sky_schema.is_grouped_controller(controller) else metadata[0],
                                   *metadata[1:])
                                  for id_type, target, *metadata in targets])
                    for name, kind, targets in generated["variables"]
                ]
                _restore(owner, path, index, generated, preserve_curve=True)
            controller[sky.V6_SOURCE] = True
            controller[sky_color.MARKER] = True
            controller[sky_color.CELESTIAL_MARKER] = sky_color.CELESTIAL_VERSION
            sky._audit_drivers(keep)
            for role, (obj, slot) in fog.items():
                if mesh_users.get(obj.data, set()) - {obj, root}:
                    slot.link = "OBJECT"
                slot.material = src_fog[role][1].material
            for item in keep:
                item[ASSET_ID], item[VERSION], item[INSTANCE] = sky.RESOURCE_ID, sky.RESOURCE_VERSION, root[INSTANCE]
            root.children.link(aurora)
            for key, entries in style_fields.items():
                root[key] = entries
            root[sky.WORLD_REFERENCE] = world
            root[ROLES] = {**roles, "world": world}
            if old_scene_world == old_world:
                scene.world = world
            seal_owned(root, keep)
            controller.update_tag()
            sky.resolve_view_layer(scene).update()
            transaction.remove(transaction.owned - keep)
            transaction.commit()
            changes.pop_all()
        except Exception:
            for key in style_fields:
                if key in root:
                    del root[key]
            if aurora in root.children.values():
                root.children.unlink(aurora)
            scene.world = old_scene_world
            root[sky.WORLD_REFERENCE] = old_world
            root[ROLES] = roles
            root[REGISTRY] = old_registry
            for slot, link, material in old_slots:
                slot.link, slot.material = link, material
            for owner, path, index, saved in reversed(snapshots):
                _restore(owner, path, index, saved, preserve_curve=True)
            _restore_cloud_y(cloud_y)
            for key in has_driven:
                native = sky_schema.param_native(controller, key)
                path = f"[{json.dumps(native, ensure_ascii=False)}]"
                for index in range(3) if key in sky_schema.COLOR_KEYS else (None,):
                    item = curve(controller, path, index)
                    if item is not None:
                        controller.animation_data.drivers.remove(item)
            for key in (*keys, sky.V6_SOURCE):
                if key in controller:
                    del controller[key]
            for key, value in old_markers.items():
                if value is None:
                    if key in controller:
                        del controller[key]
                else:
                    controller[key] = value
            raise


def apply(scene, root, controller, settings):
    from . import sky, sky_celestial, sky_color, sky_inputs, sky_linking, sky_state

    ensure_mutation_allowed()
    if root.get(VERSION) == "6":
        return _upgrade_managed_v6(scene, root, controller)
    roles = preflight(scene, root, controller)
    inputs,_ = sky._scene_input_bindings(scene,controller)
    if root[VERSION] == "2":
        removed = {sky_inputs.path("cloud_light",index) for index in (None,*range(sky_state.SLOT_COUNT))}
        inputs = [(target,path) for target,path in inputs if path not in removed]
    migration = sky_inputs.migration_plan(scene,sky._scene_input_bindings(scene,controller)[0])
    previous_inputs = [(target,target.data_path) for target,_ in inputs]
    stored_inputs = sky_state.capture_inputs(scene)
    light = roles["cloud_light"]
    links = sky_linking.plan(root, controller, settings)
    paths = [(owner, path, index) for owner, path, index, _, _ in sky.cloud_lighting_contracts(controller, light)]
    previous_beta = root[VERSION] in {"2", "3"}
    if previous_beta:
        paths.append((light, "rotation_euler", 1))
    previous_y_angle = light.rotation_euler[1]
    paths.append((controller, sky_schema.native_path(controller, "云光照启用"), None))
    if root[VERSION] == "2":
        paths.extend((obj, flag, None) for obj in (roles["sun_mesh"], roles["moon_mesh"])
                     for flag in ("hide_render", "hide_viewport"))
    snapshots = [(owner, path, index, _capture(owner, path, index)) for owner, path, index in paths]
    properties = {name: (name in controller, controller.get(name)) for name in (
        "oxal_mc_studio_cloud_day", "oxal_mc_studio_cloud_night",
        *(sky_schema.param_native(controller, key) for key in sky_schema.CLOUD_STRUCTURE_KEYS))}
    hidden = [(obj, obj.hide_render, obj.hide_viewport) for obj in (roles["sun_mesh"], roles["moon_mesh"])]
    versions = [(item, item.get(VERSION)) for item in (root, *owned_ids(root)) if VERSION in item]
    old_roles = dict(root[ROLES].items()) if ROLES in root else None
    old_structure = root.get("oxal_mc_studio_cloud_structure")
    registry = dict(root[REGISTRY].items())
    upgrade_resource = root[VERSION] != sky.RESOURCE_VERSION
    celestial_images = None
    try:
        sky_state.materialize_inputs(scene, inherit_light_colors=sky_color.celestial_is_coupled(controller))
        sky_inputs.apply_migration(migration)
        for target,path in inputs:
            target.data_path = path
        if root[VERSION] == "2":
            regular = curve(controller, '["云光照启用"]')
            if regular is not None:
                controller.animation_data.drivers.remove(regular)
        for name, value in settings.items():
            controller[sky_schema.param_native(controller, name)] = value
        if root[VERSION] == "2":
            for obj, _, _ in hidden:
                for flag in ("hide_render", "hide_viewport"):
                    generated = curve(obj, flag)
                    if generated is not None:
                        obj.animation_data.drivers.remove(generated)
                obj.hide_render = obj.hide_viewport = True
        if previous_beta:
            generated = curve(light, "rotation_euler", 1)
            if generated is not None:
                light.animation_data.drivers.remove(generated)
            light.rotation_euler[1] = 0.0
        sky.install_cloud_lighting(controller, light)
        sky_linking.apply(links)
        celestial_images = sky_celestial.Replacement(
            sky_celestial.plan(roles["world"], controller, root=root, scene=scene)
        ).apply()
        for image in celestial_images.images:
            image[ASSET_ID], image[VERSION], image[INSTANCE] = sky.RESOURCE_ID, sky.RESOURCE_VERSION, root[INSTANCE]
        if celestial_images.images:
            seal_owned(root, celestial_images.images)
        root[ROLES] = roles
        root["oxal_mc_studio_cloud_structure"] = json.dumps(settings)
        for item, _ in versions:
            item[VERSION] = sky.RESOURCE_VERSION
        if upgrade_resource:
            _install_v6(scene, root, controller, roles)
        else:
            controller.update_tag()
            sky.resolve_view_layer(scene).update()
    except Exception:
        root[REGISTRY] = registry
        if celestial_images is not None:
            celestial_images.rollback()
        sky_inputs.apply_migration(migration,restore=True)
        for target,path in previous_inputs:
            target.data_path = path
        sky_state.restore_inputs(scene,stored_inputs)
        sky_linking.apply(links, restore=True)
        for owner, path, index, saved in reversed(snapshots):
            _restore(owner, path, index, saved)
        light.rotation_euler[1] = previous_y_angle
        for name, (present, value) in properties.items():
            if present:
                controller[name] = value
            elif name in controller:
                del controller[name]
        for obj, render, viewport in hidden:
            obj.hide_render, obj.hide_viewport = render, viewport
        for item, version in versions:
            item[VERSION] = version
        if old_roles is None:
            if ROLES in root:
                del root[ROLES]
        else:
            root[ROLES] = old_roles
        if old_structure is None:
            if "oxal_mc_studio_cloud_structure" in root:
                del root["oxal_mc_studio_cloud_structure"]
        else:
            root["oxal_mc_studio_cloud_structure"] = old_structure
        raise
    if upgrade_resource:
        _clear_clipboard_flag(light)
        try:
            prune_owned(root)
        except (RuntimeError, ValueError, ReferenceError):
            sky.logger.exception("Unused sky dependencies could not be pruned after the upgrade")
        return f"已升级至天空 v{sky.RESOURCE_VERSION}，保留云对象、配色及场景动画"
    _clear_clipboard_flag(light)
    return "已修复已有 Beta 天空并恢复 193 原始 3D 日月图；动画、材质与云对象保持"


def _clear_clipboard_flag(obj):
    """Replace a local object with a clean copy to clear Blender's legacy clipboard flag."""
    if obj is None or obj.library or obj.override_library:
        return obj
    clean = obj.copy()
    for collection in list(obj.users_collection):
        collection.objects.link(clean)
        collection.objects.unlink(obj)
    orig_name = obj.name
    obj.user_remap(clean)
    bpy.data.objects.remove(obj, do_unlink=True)
    clean.name = orig_name
    return clean


def _transfer_legacy_values(old_owner, old_controller, values):
    """Best-effort, range-clamped transfer of scalar parameters from legacy skies."""
    import math

    from . import sky_legacy

    transferred = {}
    for key, (_caption, default, native) in sky_schema.PARAMETERS.items():
        if key in sky_schema.COLOR_KEYS:
            continue
        raw = None
        if not isinstance(old_owner, bpy.types.Object) and hasattr(old_owner, key):
            raw = getattr(old_owner, key)
        elif native in old_controller:
            raw = old_controller[native]
        elif sky_legacy.input_path(old_owner, key) is not None and isinstance(old_owner, bpy.types.Object):
            raw = old_owner.get(native)
        if raw is None:
            continue
        if isinstance(default, bool):
            transferred[key] = bool(raw)
        elif isinstance(default, str):
            if isinstance(raw, str) and raw in {item[0] for item in sky_schema.SPEED_ITEMS}:
                transferred[key] = raw
            elif isinstance(raw, int) and 0 <= raw < len(sky_schema.SPEED_ITEMS):
                transferred[key] = sky_schema.SPEED_ITEMS[raw][0]
        elif isinstance(raw, (int, float)) and not isinstance(raw, bool) and math.isfinite(raw):
            lo, hi = sky_schema.RANGES[key]
            clamped = min(hi, max(lo, raw))
            transferred[key] = round(clamped) if isinstance(default, int) else float(clamped)

    # Ensure day/night transition times remain strictly ordered.
    s0 = transferred.get("sunrise_start", values.sunrise_start)
    s1 = transferred.get("sunrise_end", values.sunrise_end)
    s2 = transferred.get("sunset_start", values.sunset_start)
    s3 = transferred.get("night_start", values.night_start)
    if not (s0 < s1 <= s2 < s3):
        for key in ("sunrise_start", "sunrise_end", "sunset_start", "night_start"):
            transferred.pop(key, None)

    for key, val in transferred.items():
        setattr(values, key, val)
    return transferred


def _position_control(tree, node, anchor, *, fresh):
    """Preserve authored positions, including in files with no evaluated node dimensions."""
    node.parent = anchor.parent
    node.width = 145
    x, y = anchor.location.x - 225, anchor.location.y - 200
    if not fresh:
        for n in sorted(tree.nodes, key=lambda n: -n.location.x):
            if n == node or n.parent != anchor.parent:
                continue
            bottom = n.location.y - max(155, n.height, n.dimensions.y)
            if (y - 130 < n.location.y and y > bottom - 30
                    and x - 20 < n.location.x + n.width and x + 165 > n.location.x):
                x = n.location.x - 225
    node.location = (x, y)
    node.select = False


def _install_samplers(scene, root, controller, world, undo, *, fresh):
    """Keep the source selectors for repair and packed image replacement.

    Only the typed Mix nodes feed the output. An unlinked binary factor prunes
    the other image, including its alpha reader, without a per-frame callback.
    """
    from . import sky, sky_contracts, sky_stars

    tree = world.node_tree
    switch, _images = world_contract(world, controller)
    selectors = sky_contracts.texture_selectors(world, controller, switch, installed=False)
    drivers = []
    for name, legacy, alpha, sources, destinations in selectors:
        node = tree.nodes.new("ShaderNodeMix")
        undo.callback(tree.nodes.remove, node)
        node.name = node.label = name
        node.data_type = "FLOAT" if alpha else "VECTOR"
        node.hide = True
        _position_control(tree, node, legacy, fresh=fresh)
        for port, source in enumerate(sources, 2 if alpha else 4):
            tree.links.new(source, node.inputs[port])
        factor = node.inputs[0]
        factor.default_value = switch.outputs[0].default_value
        path = factor.path_from_id("default_value")
        undo.callback(tree.driver_remove, path)
        drivers.append(sky._driver(tree, path, *sky_contracts._sampler_driver(controller)))
        for dest in destinations:
            undo.callback(tree.links.new, legacy.outputs[0], dest)
            tree.links.new(node.outputs[0 if alpha else 1], dest)
    shape = sky_stars.upgrade_shape(scene, root, controller, undo)
    if shape is not None:
        drivers.append(shape)
    world[sky.WORLD_SAMPLERS] = 1
    undo.callback(world.__delitem__, sky.WORLD_SAMPLERS)
    world_contract(world, controller)
    return drivers


def install_world_transitions(scene, root, controller, world, *, fresh=False):
    """Keep the World shader topology stable when a visibility factor reaches zero."""
    from . import sky, sky_contracts, sky_playback, sky_world_idle

    ensure_mutation_allowed()
    if not sky.world_transition_available(root) or root.get(sky.WORLD_REFERENCE) != world:
        raise ValueError("World 版本或归属已更改，保留原工程")
    if sky.WORLD_TRANSITIONS in world:
        sky_contracts._private_world(scene, root, controller, world)
        plan = []
    else:
        plan = sky_contracts.transition_plan(scene, root, controller, world)
    tree = world.node_tree
    with ExitStack() as undo:
        active = tree.nodes.active
        undo.callback(setattr, tree.nodes, "active", active)
        for gate, name, fc in plan:
            # Eevee prunes the zero/one side of an *unlinked* Mix factor.
            # Reuse the very same curve on a linked value, including its exact zeros.
            value = tree.nodes.new("ShaderNodeValue")
            undo.callback(tree.nodes.remove, value)
            value.name = value.label = name
            _position_control(tree, value, gate, fresh=fresh)
            output = value.outputs[0]
            output.default_value = gate.inputs[0].default_value
            undo.callback(setattr, fc, "data_path", fc.data_path)
            fc.data_path = output.path_from_id("default_value")
            tree.links.new(output, gate.inputs[0])
            sky_contracts._shader_link(output, gate.inputs[0])
        if sky.WORLD_SAMPLERS in world:
            world_contract(world, controller)
            drivers = []
        else:
            drivers = _install_samplers(scene, root, controller, world, undo, fresh=fresh)
        drivers.extend(sky_world_idle.install(world, controller, undo))
        tree.nodes.active = active
        tree.update_tag()
        if plan:
            world[sky.WORLD_TRANSITIONS] = 1
            undo.callback(world.__delitem__, sky.WORLD_TRANSITIONS)
        # The append transaction already evaluates once after resource retirement.
        if not fresh:
            sky.resolve_view_layer(scene).update()
            drivers.extend(fc for _, _, fc in plan)
            if any(not fc.is_valid or not fc.driver.is_valid for fc in drivers):
                raise ValueError("World 显隐或采样驱动无法求值，保留原 World")
        palette = sky_playback.install(scene, root, controller, world, fresh=fresh)
        undo.pop_all()
    return "已优化 World 合成和环境光刷新" + ("，保留自定义渐变" if not palette else "")


def _upgrade_world_shader(scene, root, controller, world):
    from . import sky
    from .sky_contracts import world_shader_plan

    try:
        gates, stars, (base, output, add_output), milky_driver, light_color, rotations = world_shader_plan(
            scene, root, controller, world
        )
    except (AttributeError, IndexError, KeyError, TypeError) as error:
        raise ValueError("天空着色器的原插槽或实例登记已改变，保留原 World") from error
    tree = world.node_tree
    group = stars.node_tree
    new_nodes, drivers, links = [], [], []
    added_socket = None
    active = tree.nodes.active

    def node_for(kind, label, destination, offset=0):
        node = tree.nodes.new(kind)
        new_nodes.append(node)
        name = "BlockLoom · " + label + "可见分支"
        node.name = node.label = name
        node.width = 165
        node.parent = destination.node.parent
        node.location = (destination.node.location.x - 175, destination.node.location.y - 200 - offset)
        node.select = False
        return node

    def replace(source, destination):
        links.append((destination.links[0].from_socket, destination))
        tree.links.new(source, destination)

    def drive(socket, binding):
        expression, variables, initial = binding
        socket.default_value = initial
        drivers.append(socket.path_from_id("default_value"))
        sky._driver(socket, "default_value", f"1.0 if ({expression}) != 0.0 else 0.0", variables)

    try:
        for index, (label, destination, visible, hidden, binding) in enumerate(gates):
            gate = node_for("ShaderNodeMixShader", label, destination, index * 115)
            drive(gate.inputs[0], binding)
            if hidden is not None:
                tree.links.new(hidden, gate.inputs[1])
            tree.links.new(visible, gate.inputs[2])
            replace(gate.outputs[0], destination)
        if add_output:
            added_socket = group.interface.new_socket(name="基础星光", in_out="OUTPUT", socket_type="NodeSocketColor")
            group.links.new(base, output.inputs["基础星光"])
        gate = node_for("ShaderNodeMix", "星河", light_color)
        gate.data_type = "VECTOR"
        gate.factor_mode = "UNIFORM"
        sockets = {socket.identifier: socket for socket in gate.inputs}
        drive(sockets["Factor_Float"], milky_driver)
        tree.links.new(stars.outputs["基础星光"], sockets["A_Vector"])
        tree.links.new(stars.outputs["星光"], sockets["B_Vector"])
        replace(next(socket for socket in gate.outputs if socket.identifier == "Result_Vector"), light_color)
        replace(rotations["太阳"][0], rotations["月亮"][1])
        tree.nodes.active = active
        world[sky.WORLD_SHADER_REVISION] = sky.CURRENT_WORLD_SHADER
        sky.resolve_view_layer(scene).update()
    except Exception:
        if sky.WORLD_SHADER_REVISION in world:
            del world[sky.WORLD_SHADER_REVISION]
        for source, destination in reversed(links):
            tree.links.new(source, destination)
        for path in drivers:
            if curve(tree, path) is not None:
                tree.driver_remove(path)
        for node in reversed(new_nodes):
            tree.nodes.remove(node)
        if added_socket is not None:
            group.interface.remove(added_socket)
        tree.nodes.active = active
        raise
    return "已更新天空 World 的星空、星河和日月着色，保留原 World、配色与动画"


def upgrade_to_latest(scene):
    """One-click upgrade any older managed or legacy sky to the current resource."""
    from . import sky, sky_legacy, sky_state

    ensure_mutation_allowed()
    legacy = sky_legacy.active_controls(scene)
    if legacy is not None:
        old_root, old_controller, old_owner = legacy
        if old_controller.get(sky.V6_SOURCE):
            if sky_schema.param_native(old_controller, "cloud_type") in old_controller:
                if not scene.world or scene.world.get(sky.WORLD_SHADER_REVISION) != sky.CURRENT_WORLD_SHADER:
                    return "当前为未托管的原工程天空，保留原 World 着色器"
                return f"当前原工程天空已是 v{sky.RESOURCE_VERSION}"
            raise ValueError("此 v6 原工程没有可验证的插件归属，保留原天空、极光和动画")
        old_flags = (old_root.hide_viewport, old_root.hide_render)
        old_world = scene.world
        saved_inputs = sky_state.capture_inputs(scene)
        try:
            values = getattr(scene, sky_state.VALUES)
            _transfer_legacy_values(old_owner, old_controller, values)
            old_root.hide_viewport = True
            old_root.hide_render = True
            scene.world = None
            sky.SkyTool().load(scene.session_uid, {})
        except Exception:
            old_root.hide_viewport, old_root.hide_render = old_flags
            scene.world = old_world
            sky_state.restore_inputs(scene, saved_inputs)
            raise
        for obj in list(old_root.all_objects):
            if obj.type == "LIGHT" and (obj.get("oxal_cloud_light") or obj.name.split(".")[0] == "云光照"):
                _clear_clipboard_flag(obj)
        return f"已一键升级旧版天空至最新 v{sky.RESOURCE_VERSION}（已保留原参数并隐藏旧合集）"

    root = sky.root_for(scene)
    if root is None:
        sky.SkyTool().load(scene.session_uid, {})
        return f"已加载最新天空 v{sky.RESOURCE_VERSION}"

    controller = sky.controller_for(root)
    with ExitStack() as changes:
        notes = []
        if root.get(VERSION) in {"6", sky.RESOURCE_VERSION} and cloud_angle_needs_upgrade(root):
            _upgrade_cloud_angle(scene, root, controller, changes)
            notes.append("云灯已平滑过渡")
        result = _upgrade_managed(scene, root, controller, notes)
        changes.pop_all()
        return result


def _upgrade_managed(scene, root, controller, notes):
    from . import sky, sky_color, sky_modes, sky_visibility

    world = root.get(sky.WORLD_REFERENCE)
    completed = None
    if root.get(VERSION) == "6":
        completed = _upgrade_managed_v6(scene, root, controller)
    elif root.get(VERSION) != sky.RESOURCE_VERSION:
        settings = sky_modes.normalize_modes(sky_modes.actual_structure(controller))
        completed = apply(scene, root, controller, settings)
    elif sky_schema.param_native(controller, "blocky_lower_opacity") not in controller:
        completed = _upgrade_managed_v7_effects(scene, root, controller)
    elif sky.cloud_materials_need_upgrade(root):
        completed = _upgrade_cloud_view(scene, root, controller)
    elif sky.world_shader_needs_upgrade(root):
        completed = _upgrade_world_shader(scene, root, controller, world)
    elif aurora_view_needs_upgrade(root):
        completed = _upgrade_aurora_view(scene, root)
    elif sky_visibility.REVISION not in root:
        completed = sky_visibility.install(root, controller, scene=scene)
    elif sky_aurora_motion.needs_upgrade(root) or sky_aurora_flow.needs_upgrade(root):
        completed = sky_visibility.install_motion(root, controller, scene=scene)
    elif (controller.get(sky_color.MARKER) and controller.get(sky_color.CELESTIAL_MARKER)
          and sky.world_transition_available(root)):
        completed = install_world_transitions(scene, root, controller, world)
    if completed is not None:
        if (sky.cloud_view_needs_upgrade(root) or not controller.get(sky_color.MARKER)
                or not controller.get(sky_color.CELESTIAL_MARKER)):
            completed += "。此天空还有可用更新，可再次点击升级"
        return "，".join([completed, *notes])
    if not controller.get(sky_color.MARKER):
        sky_color.enable(scene, root, controller, world)
        notes.append("已启用天空色盘")
    if not controller.get(sky_color.CELESTIAL_MARKER):
        sky_color.enable_celestial(scene, root, controller, world)
        notes.append("已启用日月色盘")
    if not notes:
        return f"当前天空已是最新 v{sky.RESOURCE_VERSION}，无需升级"
    return "已一键升级天空：" + "，".join(notes)
