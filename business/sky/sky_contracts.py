"""Read-only contracts for the owned celestial helpers and World shader."""

import ast
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, NamedTuple

from ...util.node_layout import is_layout_frame
from ...util.ownership import DATA_UID, REGISTRY, require_owned


def mirrored_registration(root, item):
    system = getattr(root, "bl_system_properties_get", lambda: None)()
    return system is not None and system.get(REGISTRY, {}).get(item[DATA_UID]) == item


def only_registry_uses(root, item):
    """Count only exact registry links, including 4.x files read by Blender 5.x."""
    uid = item.get(DATA_UID)
    if not isinstance(uid, str) or root.get(REGISTRY, {}).get(uid) != item:
        return False
    return root.user_of_id(item) == 1 + int(mirrored_registration(root, item))


def _shader_node(tree, name, kind) -> Any:
    node = tree.nodes.get(name)
    if node is None or node.type != kind or node.mute:
        raise ValueError("天空节点已被替换或禁用，保留原 World：" + name)
    return node


def _shader_link(source, destination):
    links = destination.links
    if len(links) != 1 or links[0].from_socket != source or links[0].is_muted or not links[0].is_valid:
        raise ValueError("天空节点连接已更改，保留原 World：" + destination.node.name)


def _identity_mapping(fcurve):
    points = tuple(fcurve.keyframe_points)
    if fcurve.sampled_points or (fcurve.group and fcurve.group.mute):
        return False
    return not points or (
        len(points) == 2 and fcurve.extrapolation == "LINEAR" and all(
            tuple(point.co) == (index, index) and point.interpolation in {"BEZIER", "LINEAR"}
            and all(abs(handle.x - handle.y) < 1e-7 for handle in (point.handle_left, point.handle_right))
            for index, point in enumerate(points)
        )
    )


def _star_base_output(group, stars):
    """At zero gain, the verified group computes base + color * (gain * fade)."""
    if group.animation_data and (group.animation_data.drivers or group.animation_data.action
                                 or group.animation_data.nla_tracks):
        raise ValueError("星空组包含动画或驱动，保留原 World")
    entry = _shader_node(group, "组输入", "GROUP_INPUT")
    output = _shader_node(group, "组输出", "GROUP_OUTPUT")
    add = _shader_node(group, "Stars_Plus_MW", "VECT_MATH")
    scale = _shader_node(group, "MW_Final", "VECT_MATH")
    gain = _shader_node(group, "MW_Gain", "MATH")
    base = _shader_node(group, "混合 (旧版).002", "MIX_RGB").outputs[0]
    if (not output.is_active_output or add.operation != "ADD" or scale.operation != "SCALE"
            or gain.operation != "MULTIPLY"):
        raise ValueError("星河合成算法已更改，保留原 World")
    _shader_link(entry.outputs["星河强度"], gain.inputs[0])
    _shader_link(gain.outputs[0], scale.inputs["Scale"])
    _shader_link(base, add.inputs[0])
    _shader_link(scale.outputs[0], add.inputs[1])
    _shader_link(add.outputs[0], output.inputs["星光"])
    existing = stars.outputs.get("基础星光")
    if existing is not None:
        if existing.type != "RGBA":
            raise ValueError("星空组已有同名自定义接口，保留原 World")
        _shader_link(base, output.inputs["基础星光"])
    elif any(item.name == "基础星光" for item in group.interface.items_tree):
        raise ValueError("星空组已有同名自定义接口，保留原 World")
    return base, output, existing is None


def _private_world(scene, root, controller, world):
    import bpy

    from . import sky
    from .sky_repair import ROLES

    if not isinstance(world, bpy.types.World) or not world.node_tree or scene.world != world:
        raise ValueError("请先激活此天空的原 World")
    tree = world.node_tree
    stars = _shader_node(tree, "OXAL_Stars", "GROUP")
    group = stars.node_tree
    if not group:
        raise ValueError("原星空组已替换或删除，保留原 World")
    require_owned(root, (root, controller, world, group))
    if any(item.library or item.override_library for item in (root, controller, world, group)):
        raise ValueError("天空包含链接或覆盖，保留原 World")
    users = bpy.data.user_map(subset=(world, group))
    # Opening older files on 5.3 may retain a second copy of these exact
    # property references in Blender's separate system-property storage.
    stores = [root]
    system = getattr(root, "bl_system_properties_get", lambda: None)()
    if system is not None:
        stores.append(system)
    world_refs = group_refs = 0
    for store in stores:
        world_refs += int(store.get(sky.WORLD_REFERENCE) == world)
        world_refs += int(store.get(ROLES, {}).get("world") == world)
        registry = store.get(REGISTRY, {})
        world_refs += int(registry.get(world[DATA_UID]) == world)
        group_refs += int(registry.get(group[DATA_UID]) == group)
    if (users.get(world, set()) - {scene, root} or scene.user_of_id(world) != 1
            or root.user_of_id(world) != world_refs or users.get(group, set()) - {world, root}
            or world.user_of_id(group) != 1 or root.user_of_id(group) != group_refs):
        raise ValueError("World 或星空组另有显式引用，保留所有使用者")
    return tree, stars, group


def _check_world_channels(world, reserved, drivers):
    """Protect both existing channels and paths that would become valid on upgrade."""
    from .sky_repair import _no_animation

    tree = world.node_tree
    paths = tuple(reserved)
    _no_animation(tree, prefixes=paths)
    nested = tuple("node_tree." + path for path in paths)
    _no_animation(world, prefixes=nested)
    for owner, prefixes in ((tree, paths), (world, nested)):
        for fc in owner.animation_data.drivers if owner.animation_data else ():
            if fc.driver is None or (fc.data_path.startswith(prefixes) and (owner != tree or fc.data_path not in drivers)):
                raise ValueError("World 节点有其他绑定，保留原 World")
            for variable in fc.driver.variables:
                for target in variable.targets:
                    if ((target.id == tree and target.data_path.startswith(paths))
                            or (target.id == world and target.data_path.startswith(nested))):
                        raise ValueError("World 节点被自定义驱动引用，保留原 World")


def _sampler_driver(controller):
    from .sky_schema import param_path

    return "use3d", [("use3d", controller, param_path(controller, "celestial_3d"))]


def texture_selectors(world, controller, switch, *, installed):
    """Check both legacy image sources and the actual paths to the rendered sky."""
    from .sky_repair import curve, matches

    tree = world.node_tree
    signal = switch.outputs[0]
    drivers = {signal.path_from_id("default_value")}
    guarded = [switch.path_from_id()]
    selectors = []
    if len(signal.links) != 4:
        raise ValueError("日月贴图选择已有额外连接，保留原 World")
    for body in ("太阳", "月亮"):
        prefix = f"OXAL世界{body}·"
        flat = _shader_node(tree, prefix + "贴图", "TEX_IMAGE")
        cube = _shader_node(tree, prefix + "3D贴图", "TEX_IMAGE")
        for alpha in (False, True):
            label = "透明度" if alpha else "贴图"
            name = f"BlockLoom · {body}{label}采样"
            legacy = _shader_node(tree, prefix + "日月" + label + "切换", "MIX_RGB")
            if legacy.blend_type != "MIX" or legacy.use_clamp or legacy.use_alpha:
                raise ValueError("日月贴图混合模式已自定义，保留原 World")
            _shader_link(signal, legacy.inputs[0])
            source = flat.outputs[int(alpha)]
            if body == "月亮" and not alpha:
                crop = _shader_node(tree, prefix + "2D防串边遮罩", "VECT_MATH")
                if crop.operation != "SCALE":
                    raise ValueError("月相防串边已自定义，保留原 World")
                _shader_link(source, crop.inputs[0])
                source = crop.outputs[0]
            sources = (source, cube.outputs[int(alpha)])
            for port, origin in enumerate(sources, 1):
                _shader_link(origin, legacy.inputs[port])
            if alpha:
                destinations = [_shader_node(tree, prefix + "日月透明度值", "RGBTOBW").inputs[0]]
            else:
                destinations = [_shader_node(tree, prefix + "画面遮罩", "MIX_RGB").inputs[1]]
                if body == "太阳":
                    destinations.append(_shader_node(tree, prefix + "贴图亮度", "RGBTOBW").inputs[0])
            guarded.extend((legacy.path_from_id(), f'nodes["{name}"]'))
            if installed:
                node = _shader_node(tree, name, "MIX")
                if (node.data_type != ("FLOAT" if alpha else "VECTOR") or node.factor_mode != "UNIFORM"
                        or not node.clamp_factor or node.clamp_result or node.inputs[0].is_linked
                        or legacy.outputs[0].is_linked):
                    raise ValueError("日月采样模式已修改，保留原 World")
                drivers.add(node.inputs[0].path_from_id("default_value"))
                for port, origin in enumerate(sources, 2 if alpha else 4):
                    _shader_link(origin, node.inputs[port])
                output = node.outputs[0 if alpha else 1]
            else:
                if name in tree.nodes:
                    raise ValueError("日月采样名称已被占用，保留原 World")
                output = legacy.outputs[0]
            if len(output.links) != len(destinations):
                raise ValueError("日月采样已有自定义输出，保留原 World")
            for dest in destinations:
                _shader_link(output, dest)
            selectors.append((name, legacy, alpha, sources, destinations))

    _check_world_channels(world, guarded, drivers)
    for path in drivers:
        fc = curve(tree, path)
        if (not fc or fc.lock or fc.group or fc.array_index != 0 or not _identity_mapping(fc)
                or not matches(tree, path, *_sampler_driver(controller))
                or fc.driver.variables[0].targets[0].use_fallback_value):
            raise ValueError("日月贴图选择驱动已自定义，保留原 World")
    return selectors


def transition_plan(scene, root, controller, world):
    """Only retarget the three original binary visibility curves of a private World."""
    from . import sky, sky_schema
    from .sky_repair import curve, matches

    tree, _, _ = _private_world(scene, root, controller, world)
    if (world.get(sky.WORLD_SHADER_REVISION) != sky.CURRENT_WORLD_SHADER
            or sky.WORLD_TRANSITIONS in world):
        raise ValueError("World 版本或节点已更改，保留原工程")
    plan = []
    reserved = []
    for label in ("星光", "太阳", "月亮"):
        gate = _shader_node(tree, f"BlockLoom · {label}可见分支", "MIX_SHADER")
        name = f"BlockLoom · {label}显隐"
        if label == "星光":
            _shader_link(_shader_node(tree, "背景", "BACKGROUND").outputs[0], gate.inputs[1])
            visible = _shader_node(tree, "OXAL_StarMoonOcclusion", "MIX_SHADER")
            destination = _shader_node(tree, "OXAL_SkyStarsMoonAmbient", "ADD_SHADER").inputs[0]
            formula = "visibility*brightness"
            fields = (("visibility", "星空当前可见度"), ("brightness", "星空亮度"))
        else:
            if gate.inputs[1].is_linked:
                raise ValueError("天体显隐分支已自定义，保留原 World")
            visible = _shader_node(tree, f"OXAL世界{label}·世界画面", "BACKGROUND")
            destination = _shader_node(tree, "OXAL世界日月合成", "ADD_SHADER").inputs[1 if label == "太阳" else 0]
            formula = "b*v*(1-ov)*(1-rn)"
            fields = (("b", "太阳画面亮度" if label == "太阳" else "月亮亮度"),
                      ("v", label + "当前可见度"), ("ov", "阴天系数"), ("rn", "雨天系数"))
        _shader_link(visible.outputs[0], gate.inputs[2])
        _shader_link(gate.outputs[0], destination)
        path = gate.inputs[0].path_from_id("default_value")
        fc = curve(tree, path)
        variables = [(var, controller, sky_schema.native_path(controller, field)) for var, field in fields]
        if (name in tree.nodes or gate.inputs[0].is_linked or len(gate.outputs[0].links) != 1
                or not fc or fc.driver is None or fc.lock or fc.group or fc.array_index != 0 or not _identity_mapping(fc)
                or not matches(tree, path, f"1.0 if ({formula}) != 0.0 else 0.0", variables)
                or any(v.targets[0].use_fallback_value for v in fc.driver.variables)):
            raise ValueError(f"{label}显隐驱动或插槽已自定义，保留原 World")
        reserved.extend((gate.path_from_id(), f'nodes["{name}"]'))
        plan.append((gate, name, fc))
    _check_world_channels(world, reserved, {fc.data_path for _, _, fc in plan})
    return plan


def world_shader_plan(scene, root, controller, world):
    """Prove only the paths where rendering changes. Keep user colors, images and other nodes."""
    from . import sky, sky_schema
    from .sky_repair import _no_animation, curve, matches

    tree, stars, group = _private_world(scene, root, controller, world)
    if sky.WORLD_SHADER_REVISION in world:
        raise ValueError("未知 World 着色器修订，保留原工程")

    composite = _shader_node(tree, "OXAL世界日月合成", "ADD_SHADER")
    ambient = _shader_node(tree, "OXAL_SkyStarsMoonAmbient", "ADD_SHADER")
    occult = _shader_node(tree, "OXAL_StarMoonOcclusion", "MIX_SHADER")
    combined = _shader_node(tree, "OXAL_SkyPlusStars", "ADD_SHADER")
    base_sky = _shader_node(tree, "背景", "BACKGROUND")
    light = _shader_node(tree, "OXAL_StarLight", "BACKGROUND")
    _shader_link(base_sky.outputs[0], combined.inputs[0])
    _shader_link(light.outputs[0], combined.inputs[1])
    _shader_link(combined.outputs[0], occult.inputs[1])
    _shader_link(base_sky.outputs[0], occult.inputs[2])
    _shader_link(occult.outputs[0], ambient.inputs[0])
    _shader_link(stars.outputs["星光"], light.inputs["Color"])

    guarded: set[str] = {node.path_from_id("mute") for node in (stars, composite, ambient, occult, combined, base_sky, light)}
    native_drivers = set()

    def binding(socket, expression: str, *variables):
        paths = [(name, controller, sky_schema.native_path(controller, field)) for name, field in variables]
        path = socket.path_from_id("default_value")
        fcurve = curve(tree, path)
        if (socket.is_linked or any(sky_schema.native_name(controller, field) not in controller for _, field in variables)
                or not matches(tree, path, expression, paths) or fcurve is None or fcurve.driver is None
                or not _identity_mapping(fcurve)
                or any(v.targets[0].use_fallback_value for v in fcurve.driver.variables)):
            raise ValueError("天空强度或轨道绑定已更改，保留原 World：" + socket.node.name)
        native_drivers.add(path)
        guarded.add(path)
        return expression, paths, float(socket.default_value != 0)

    star_driver = binding(light.inputs["Strength"], "visibility*brightness",
                          ("visibility", "星空当前可见度"), ("brightness", "星空亮度"))
    gates: list[tuple[str, Any, Any, Any, tuple[str, list, float]]] = [
        ("星光", ambient.inputs[0], occult.outputs[0], base_sky.outputs[0], star_driver)
    ]
    for label, field, index in (("太阳", "太阳画面亮度", 1), ("月亮", "月亮亮度", 0)):
        body = _shader_node(tree, "OXAL世界" + label + "·世界画面", "BACKGROUND")
        guarded.add(body.path_from_id("mute"))
        value = binding(body.inputs["Strength"], "b*v*(1-ov)*(1-rn)", ("b", field),
                        ("v", label + "当前可见度"), ("ov", "阴天系数"), ("rn", "雨天系数"))
        _shader_link(body.outputs[0], composite.inputs[index])
        gates.append((label, composite.inputs[index], body.outputs[0], None, value))
    milky_driver = binding(stars.inputs["星河强度"], "strength if enabled else 0",
                           ("strength", "星河强度"), ("enabled", "星河开关"))
    star_output = _star_base_output(group, stars)

    normal = _shader_node(tree, "纹理坐标", "TEX_COORD").outputs["Normal"]
    rotations = {}
    for body in ("太阳", "月亮"):
        prefix = "OXAL世界" + body + "·"
        current = normal
        for suffix, mode, variable, field in (("逆方位", "AXIS_ANGLE", "az", "天体方位"),
                                               ("逆斜角", "Y_AXIS", "tilt", "轨道斜角")):
            node = _shader_node(tree, prefix + suffix, "VECTOR_ROTATE")
            guarded.update(node.path_from_id(field_name) for field_name in ("mute", "rotation_type", "invert"))
            if node.rotation_type != mode or node.invert:
                raise ValueError("日月旋转模式已更改，保留原 World")
            _shader_link(current, node.inputs[0])
            for index, expected in ((1, (0., 0., 0.)), (2, (0., 0., 1.))):
                socket = node.inputs[index]
                guarded.add(socket.path_from_id("default_value"))
                if socket.is_linked or tuple(socket.default_value) != expected:
                    raise ValueError("日月旋转基准已更改，保留原 World")
            binding(node.inputs["Angle"], "-" + variable + "*pi/180", (variable, field))
            current = node.outputs[0]
        orbit = _shader_node(tree, prefix + "逆轨道", "VECTOR_ROTATE").inputs[0]
        _shader_link(current, orbit)
        rotations[body] = (current, orbit)

    names = ["BlockLoom · " + label + "可见分支" for label in ("星光", "太阳", "月亮", "星河")]
    if any(name in tree.nodes for name in names):
        raise ValueError("World 已有同名用户节点，保留原工程")
    reserved = tuple('nodes["' + name + '"]' for name in names)
    _no_animation(tree, guarded, prefixes=reserved)
    forbidden = guarded - native_drivers
    if tree.animation_data and any(item.data_path in forbidden or item.data_path.startswith(reserved)
                                   for item in tree.animation_data.drivers):
        raise ValueError("待更新的天空节点已有自定义驱动，保留原 World")
    return gates, stars, star_output, milky_driver, light.inputs["Color"], rotations


def _value(value):
    if isinstance(value, (str, bool, int)) or value is None:
        return value
    if isinstance(value, float):
        return round(value, 7)
    return [_value(part) for part in value]


def _animation(owner):
    animation = owner.animation_data
    if animation and (animation.action or any(track.strips for track in animation.nla_tracks)):
        raise ValueError("旧日月辅助对象或材质包含用户 Action/NLA，未隐藏其动画")


def _drivers(owner, roles, *, helper=False, dump_expression=ast.dump):
    from .sky import _native_expression

    _animation(owner)
    animation = owner.animation_data
    curves = tuple(animation.drivers) if animation else ()
    result = []
    for curve in curves:
        if helper and curve.data_path in {"hide_render", "hide_viewport"}:
            continue
        variables = []
        for variable in curve.driver.variables:
            targets = []
            for target in variable.targets:
                if variable.type == "CONTEXT_PROP" and target.id is None:
                    targets.append((target.context_property, target.data_path, target.use_fallback_value,
                                    _value(target.fallback_value)))
                    continue
                role = "SELF" if target.id == owner else roles.get(target.id)
                if role is None:
                    raise ValueError("旧日月辅助对象含无法证明来源的驱动目标，未隐藏")
                targets.append((role, target.data_path, target.bone_target, target.transform_type,
                                target.transform_space, target.rotation_mode))
            variables.append((variable.name, variable.type, targets))
        expression = dump_expression(ast.parse(_native_expression(curve.driver.expression), mode="eval"))
        modifiers = []
        for modifier in curve.modifiers:
            if modifier.type != "GENERATOR":
                raise ValueError("旧日月辅助对象含自定义曲线修改器，未隐藏")
            modifiers.append((modifier.type, modifier.mode, modifier.poly_order,
                              _value(modifier.coefficients), modifier.mute, modifier.influence,
                              modifier.use_additive, modifier.use_restricted_range))
        result.append((curve.data_path, curve.array_index, curve.driver.type, expression,
                       curve.driver.use_self, curve.mute, variables, modifiers))
    return sorted(result)


class ShaderEncoding(NamedTuple):
    """Read prior checksums without rewriting the user's native node data."""

    vector_only: bool = False
    explicit_calls: bool = False
    migrated_probe: bool = False

    def expression(self, tree):
        if self.explicit_calls and sys.version_info >= (3, 13):
            return ast.dump(tree, show_empty=True)
        return ast.dump(tree)


NATIVE_ENCODING = ShaderEncoding()


def _tree(tree, roles, members, seen=None, *, compact=None, encoding=NATIVE_ENCODING):
    seen = set() if seen is None else seen
    if tree in seen:
        raise ValueError("旧日月材质节点组递归，未隐藏")
    seen = {*seen, tree}
    members.add(tree)
    drivers = _drivers(tree, roles, dump_expression=encoding.expression)
    animated = {(entry[0], entry[1]) for entry in drivers}
    records = []
    for node in sorted(tree.nodes, key=lambda node: node.name):
        if is_layout_frame(node):
            continue
        values = []
        for direction in ("inputs", "outputs"):
            sockets = getattr(node, direction)
            # Newer Vector Transform nodes prepend an unused LightIndex. Never
            # discard an active, driven, edited or connected light input.
            if (encoding.vector_only and direction == "inputs" and node.type == "VECT_TRANSFORM"
                    and len(sockets) == 2 and sockets[0].identifier == "LightIndex"
                    and sockets[0].is_unavailable and not sockets[0].is_linked and not sockets[1].is_linked
                    and sockets[0].default_value == 0 and (sockets[0].path_from_id("default_value"), 0) not in animated):
                sockets = sockets[1:]
            for index, socket in enumerate(sockets):
                if hasattr(socket, "default_value"):
                    path = socket.path_from_id("default_value")
                    value = _value(socket.default_value)
                    if isinstance(value, list):
                        value = [(axis, part) for axis, part in enumerate(value) if (path, axis) not in animated]
                    elif (path, 0) in animated:
                        continue
                    values.append((direction, index, socket.identifier, value))
        options: list[tuple[str, object]] = [(key, _value(getattr(node, key))) for key in (
            "operation", "blend_type", "data_type", "vector_type", "interpolation",
            "projection", "projection_blend", "extension", "use_clamp", "uv_map",
        ) if hasattr(node, key)]
        if getattr(node, "color_ramp", None) is not None:
            ramp = node.color_ramp
            options.append(("ramp", (ramp.color_mode, ramp.interpolation, ramp.hue_interpolation,
                                     [(point.position, _value(point.color)) for point in ramp.elements])))
        image = getattr(node, "image", None)
        if image is not None:
            members.add(image)
            if image.packed_file is None or image.is_dirty:
                raise ValueError("旧日月辅助材质的纹理已被替换或解除打包，未隐藏")
            options.append(("image", (tuple(image.size), image.colorspace_settings.name,
                                      hashlib.sha256(image.packed_file.data).hexdigest())))
        group = getattr(node, "node_tree", None)
        child = None
        if group and compact is None:
            child = _tree(group, roles, members, seen, encoding=encoding)
        elif group and compact is not None:
            # A repeated march group has the same shader and target roles at all
            # call sites. Share only within this read, never across scene edits.
            if group not in compact:
                nested = set()
                content = _tree(group, roles, nested, seen, compact=compact, encoding=encoding)
                digest = hashlib.sha256(json.dumps(content, ensure_ascii=False).encode()).hexdigest()
                compact[group] = digest, nested
            child, nested = compact[group]
            members.update(nested)
        records.append((node.name, node.bl_idname, values, options, child))
    links = sorted((link.from_node.name, list(link.from_node.outputs).index(link.from_socket),
                    link.to_node.name, list(link.to_node.inputs).index(link.to_socket)) for link in tree.links)
    return records, links, drivers


def fingerprint(obj, controller, *, root=None, encoding=NATIVE_ENCODING):
    """Source names identify no scene data here: all target roles use exact IDs."""
    members = {obj, obj.data, controller}
    roles = {controller: "CONTROLLER"}
    chain, parent = [], obj
    while parent is not None:
        if parent in chain:
            raise ValueError("旧日月辅助对象父级循环，未隐藏")
        chain.append(parent)
        roles[parent] = "CHAIN_" + str(len(chain) - 1)
        members.add(parent)
        parent = parent.parent
    transforms = []
    for index, member in enumerate(chain):
        if member.constraints:
            raise ValueError("旧日月辅助对象或父级含约束，无法证明源契约，未隐藏")
        if member.modifiers:
            raise ValueError("旧日月辅助对象或父级含修改器，未隐藏用户模型")
        drivers = _drivers(member, roles, helper=index == 0, dump_expression=encoding.expression)
        paths = {(entry[0], entry[1]) for entry in drivers}
        values = []
        for name in ("location", "rotation_euler", "rotation_quaternion", "scale",
                     "delta_location", "delta_rotation_euler", "delta_rotation_quaternion", "delta_scale"):
            if name in {"rotation_euler", "delta_rotation_euler"} and member.rotation_mode == "QUATERNION":
                continue
            if name in {"rotation_quaternion", "delta_rotation_quaternion"} and member.rotation_mode != "QUATERNION":
                continue
            values.append((name, [(axis, _value(value)) for axis, value in enumerate(getattr(member, name))
                                  if (name, axis) not in paths]))
        transforms.append((member.type, member.rotation_mode, member.parent_type, member.parent_bone,
                           _value(member.matrix_parent_inverse), values, drivers))
    mesh = obj.data
    if mesh.shape_keys is not None:
        raise ValueError("旧日月辅助对象含形态键，未隐藏用户模型")
    _animation(mesh)
    geometry = ([_value(vertex.co) for vertex in mesh.vertices],
                [(tuple(polygon.vertices), polygon.material_index, polygon.use_smooth) for polygon in mesh.polygons],
                [(layer.name, layer.active_render, [_value(item.uv) for item in layer.data]) for layer in mesh.uv_layers])
    materials = []
    for material in mesh.materials:
        if material is None or not material.use_nodes or material.node_tree is None:
            raise ValueError("旧日月辅助对象的材质已被替换，未隐藏")
        members.add(material)
        _animation(material)
        flags = [(key, getattr(material, key)) for key in (
            "use_backface_culling", "use_backface_culling_shadow", "use_backface_culling_lightprobe_volume",
        ) if hasattr(material, key)]
        # Blender 5 converts this flag on the stock 4.5 curtain and both volume
        # materials. Only reconstruct the old value for a complete digest match.
        if (encoding.migrated_probe and hasattr(material, "bl_system_properties_get")
                and len(flags) == 3 and not flags[-1][1]):
            outputs = [n for n in material.node_tree.nodes if n.type == "OUTPUT_MATERIAL"]
            volume_only = len(outputs) == 2 and all(
                n.inputs["Volume"].is_linked and not n.inputs["Surface"].is_linked for n in outputs)
            if flags[0][1] == flags[1][1] and (flags[0][1] or volume_only):
                flags[-1] = (flags[-1][0], True)
        materials.append((material.surface_render_method, material.use_transparency_overlap, flags,
                          _tree(material.node_tree, roles, members, encoding=encoding)))
    if root is not None:
        # Embedded shader trees are owned by their material, not the ID registry.
        require_owned(root, (item for item in members if not getattr(item, "is_embedded_data", False)))
    record = (transforms, geometry, materials)
    return hashlib.sha256(json.dumps(record, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def validate(root, controller, roles):
    source = Path(__file__).resolve().parents[2] / "asset/sky/SOURCE.json"
    expected = json.loads(source.read_text(encoding="utf8")).get("celestial_helper_contracts", {})
    for key in ("sun_mesh", "moon_mesh"):
        try:
            actual = fingerprint(roles[key], controller, root=root)
        except (SyntaxError, TypeError, ReferenceError) as error:
            raise ValueError("无法证明旧日月辅助对象的源契约，保持场景不变") from error
        if actual not in expected.get(key, ()):
            raise ValueError("旧日月辅助模型、材质或原生绑定已修改，未隐藏用户内容：" + key)
