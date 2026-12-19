"""Install the Eevee playback shader on a newly imported or explicitly upgraded sky."""

import hashlib
from array import array
from contextlib import AbstractContextManager, ExitStack
from typing import Any, cast

import bpy

from ...util.ownership import REGISTRY, seal_owned
from ...util.resources import ASSET_ID, INSTANCE, VERSION, AppendTransaction
from . import sky_contracts as contracts
from . import sky_refresh as refresh
from . import sky_repair, sky_schema

STAR_GROUP = "BlockLoom · 星空与星河"
_HUE = "BlockLoom · 天空色相"
_OUTPUT = "BlockLoom · 天空辐亮度"
_RAMPS = (
    "2be2b44418442a4fc914a1233d4b7d315fd5adbfb5dcb9bc558dce4e026fedd2",
    "8ec2d6701a44a91b1f59f9f1651b25c2ae7e783f42367e5729bb417ca8713dcc",
)

# Keep the meaning of each lane independent of RNA iteration order or locale.
# Negative ports denote the first output on a value node.
_PACKS = (
    (
        ("BlockLoom · 太阳显隐", -1),
        ("BlockLoom · 星光显隐", -1),
        ("BlockLoom · 月亮显隐", -1),
    ),
    (("OXAL_MoonAmbient", 1), ("OXAL_StarLight", 1), ("OXAL_太阳仰角正弦", -1)),
    (
        ("OXAL世界太阳·世界画面", 1),
        ("OXAL世界太阳·逆轨道", 3),
        ("OXAL世界月亮·世界画面", 1),
    ),
    (("OXAL世界月亮·逆轨道", 3), ("OXAL天空·昼夜饱和度", 1), ("值", -1)),
    (("BlockLoom · 昼夜天空配色", 2),),
    (("OXAL方向·天体点积", 1),),
    (("OXAL星空·时间偏移", 1),),
)


def _check(condition):
    if not condition:
        raise ValueError("天空 World 有自定义连接、驱动或外部引用，已保留原设置")


def _src(node, index=0):
    dest = node.inputs[index]
    _check(not node.mute and len(dest.links) == 1 and not dest.links[0].from_node.mute)
    link = dest.links[0]
    _check(link.is_valid and not link.is_muted)
    return link.from_socket


def _surface(tree):
    outputs = [
        node
        for node in tree.nodes
        if node.type == "OUTPUT_WORLD" and node.is_active_output
    ]
    _check(len(outputs) == 1 and not outputs[0].inputs[1].is_linked)
    return outputs[0].inputs[0]


def _stock(tree):
    """Never fold a user-added background, blend or visibility mask."""
    nodes = tree.nodes
    contracts._shader_link(
        contracts._shader_node(tree, "OXAL世界最终合成", "ADD_SHADER").outputs[0],
        _surface(tree),
    )
    for name, left, right in (
        ("OXAL世界最终合成", "OXAL_SkyStarsMoonAmbient", "OXAL世界日月合成"),
        ("OXAL世界日月合成", "BlockLoom · 月亮可见分支", "BlockLoom · 太阳可见分支"),
        (
            "OXAL_SkyStarsMoonAmbient",
            "BlockLoom · 星光可见分支",
            "OXAL_MoonAmbientRaySwitch",
        ),
        ("OXAL_SkyPlusStars", "背景", "OXAL_StarLight"),
    ):
        node = contracts._shader_node(tree, name, "ADD_SHADER")
        _check((_src(node).node.name, _src(node, 1).node.name) == (left, right))
    for name, factor, low, high in (
        (
            "OXAL_MoonAmbientRaySwitch",
            "光程",
            "OXAL_MoonAmbient",
            "OXAL_MoonAmbientCameraZero",
        ),
        (
            "BlockLoom · 星光可见分支",
            "BlockLoom · 星光显隐",
            "背景",
            "OXAL_StarMoonOcclusion",
        ),
        ("OXAL_StarMoonOcclusion", "OXAL_MoonOccTight", "OXAL_SkyPlusStars", "背景"),
        (
            "BlockLoom · 太阳可见分支",
            "BlockLoom · 太阳显隐",
            None,
            "OXAL世界太阳·世界画面",
        ),
        (
            "BlockLoom · 月亮可见分支",
            "BlockLoom · 月亮显隐",
            None,
            "OXAL世界月亮·世界画面",
        ),
    ):
        node = contracts._shader_node(tree, name, "MIX_SHADER")
        _check(_src(node).node.name == factor and _src(node, 2).node.name == high)
        _check(_src(node, 1).node.name == low if low else not node.inputs[1].is_linked)
    _check(
        _src(nodes["OXAL_MoonAmbientRaySwitch"])
        == nodes["光程"].outputs["Is Camera Ray"]
    )
    zero = nodes["OXAL_MoonAmbientCameraZero"].inputs[1]
    _check(
        not zero.is_linked
        and zero.default_value == 0
        and nodes["OXAL_MoonOccTight"].clamp
    )
    _check(not sky_repair.curve(tree, zero.path_from_id("default_value")))


class _Graph:
    def __init__(self, tree, undo):
        self.tree = tree
        self.undo = undo
        self.count = 0
        self.left = min(node.location.x for node in tree.nodes if not node.parent)

    def node(self, kind):
        node = self.tree.nodes.new("ShaderNode" + kind)
        self.undo.callback(self.tree.nodes.remove, node)
        node.select = False
        node.location = (
            self.left + 220 * (self.count % 9),
            -3100 - 340 * (self.count // 9),
        )
        self.count += 1
        return node

    def put(self, source, destination):
        if isinstance(source, bpy.types.NodeSocket):
            if destination.is_linked:
                self.undo.callback(
                    self.tree.links.new, destination.links[0].from_socket, destination
                )
            self.tree.links.new(source, destination)
        else:
            destination.default_value = source

    def calc(self, op, *args):
        vector = op in ("SCALE", "ADD")
        n = self.node("VectorMath" if vector else "Math")
        n.operation = op
        for i, value in enumerate(args):
            self.put(value, n.inputs[3 if op == "SCALE" and i == 1 else i])
        return n.outputs[0]

    def mix(self, factor, a, b, *, vector=False):
        n = self.node("Mix")
        n.data_type = "VECTOR" if vector else "RGBA"
        n.clamp_factor = True
        n.clamp_result = False
        k = 4 if vector else 6
        self.put(factor, n.inputs[0])
        self.put(a, n.inputs[k])
        self.put(b, n.inputs[k + 1])
        return n.outputs[1 if vector else 2]


def _path(key):
    # Do not bind attributes to a mutable display name or to an object in another scene.
    return f'world["{refresh.CONTROLLER}"]["{key}"]'


def _channel_curves(tree, ctrl, socket, count):
    path = socket.path_from_id("default_value")
    curves = [fc for fc in tree.animation_data.drivers if fc.data_path == path]
    _check(
        len(curves) == count and {fc.array_index for fc in curves} == set(range(count))
    )
    for fc in curves:
        driver = fc.driver
        _check(
            not fc.mute
            and not fc.lock
            and not fc.group
            and not driver.use_self
            and driver.type == "SCRIPTED"
            and driver.is_simple_expression
            and contracts._identity_mapping(fc)
            and all(
                v.type == "SINGLE_PROP" and v.targets[0].id == ctrl
                for v in driver.variables
            )
        )
    return curves


def _stream(g, scene, ctrl):
    """Evaluate time curves once on the controller. No handler writes their values."""
    tree = g.tree
    transferred = []
    drivers = ctrl.animation_data_create().drivers
    for pack_id, (key, pack) in enumerate(zip(refresh.CHANNELS, _PACKS, strict=True)):
        _check(key not in ctrl)
        path = f'["{key}"]'
        sky_repair._no_animation(ctrl, paths={path})
        _check(not any(f.data_path == path for f in drivers))
        sockets = []
        for name, port in pack:
            node = tree.nodes[name]
            socket = node.outputs[0] if port < 0 else node.inputs[port]
            _check(not node.mute and (socket.is_output or not socket.is_linked))
            sockets.append(socket)
        scalar = len(pack) == 3
        values = (
            [s.default_value for s in sockets]
            if scalar
            else list(sockets[0].default_value)
        )
        ctrl[key] = array("f", values)
        g.undo.callback(ctrl.__delitem__, key)
        attr = g.node("Attribute")
        attr.name = attr.label = f"BlockLoom · 动态光照 {pack_id + 1}"
        attr.attribute_type = "VIEW_LAYER"
        attr.attribute_name = _path(key)
        _check(
            attr.attribute_name == _path(key)
            and tuple(scene.path_resolve(attr.attribute_name)) == tuple(ctrl[key])
        )
        if scalar:
            sep = g.node("SeparateXYZ")
            g.put(attr.outputs["Vector"], sep.inputs[0])
            outputs = sep.outputs
        else:
            outputs = [attr.outputs["Color" if sockets[0].type == "RGBA" else "Vector"]]
        for index, socket in enumerate(sockets):
            src = outputs[index]
            if socket.is_output:
                for dest in [link.to_socket for link in socket.links]:
                    g.put(src, dest)
            else:
                g.put(src, socket)
            for fc in _channel_curves(
                tree, ctrl, socket, 1 if scalar else (2 if pack_id == 6 else 3)
            ):
                new = drivers.from_existing(src_driver=fc)
                g.undo.callback(drivers.remove, new)
                new.data_path = path
                new.array_index = index if scalar else fc.array_index
                transferred.append((fc, new))
    return transferred


def _fold(g, ctrl):
    """One radiance output. The camera sees stars, the probe gets lunar bounce."""
    tree = g.tree
    ns = tree.nodes

    def read(socket):
        if socket.is_linked:
            return _src(socket.node, 0 if socket.type == "RGBA" else 1)
        rgb = socket.type == "RGBA"
        out = g.node("RGB" if rgb else "Value").outputs[0]
        out.default_value = socket.default_value
        for curve in _channel_curves(tree, ctrl, socket, 3 if rgb else 1):
            g.undo.callback(setattr, curve, "data_path", curve.data_path)
            curve.data_path = out.path_from_id("default_value")
        return out

    def color(name, weight=None):
        n = contracts._shader_node(tree, name, "BACKGROUND")
        strength = read(n.inputs[1])
        if weight is not None:
            strength = g.calc("MULTIPLY", strength, weight)
        return g.calc("SCALE", read(n.inputs[0]), strength)

    sky = color("背景")
    ambient = color("OXAL_MoonAmbient")
    moon = color("OXAL世界月亮·世界画面", _src(ns["BlockLoom · 月亮可见分支"]))
    sun = color("OXAL世界太阳·世界画面", _src(ns["BlockLoom · 太阳可见分支"]))
    mask = g.calc("SUBTRACT", 1.0, _src(ns["OXAL_StarMoonOcclusion"]))
    stars = color(
        "OXAL_StarLight", g.calc("MULTIPLY", mask, _src(ns["BlockLoom · 星光可见分支"]))
    )
    indirect = g.mix(ns["光程"].outputs["Is Camera Ray"], ambient, stars, vector=True)
    rgb = g.calc("ADD", g.calc("ADD", sky, indirect), g.calc("ADD", moon, sun))
    final = g.node("Background")
    final.name = final.label = _OUTPUT
    _check(final.name == _OUTPUT)
    g.put(rgb, final.inputs[0])
    final.inputs[1].default_value = 1.0
    g.put(final.outputs[0], _surface(tree))


def _stock_palette(tree):
    a = tree.nodes["OXAL_OKLCH_OXAL方向·晨昏渐变"]
    b = tree.nodes["OXAL_OKLCH_混合 (旧版)"]
    # The baked color table assumes the two original matrices and short hue arcs.
    # Preserve customized conversions or driven ramps on the native live branch.
    if sky_repair._v6_contract(contracts._tree(a.node_tree, {}, set())) != (
        "e7c5d990620e9216b3280221236b6c4f45646459404ce297cc1c23cbdecd9f7e"
    ):
        return False
    sources = [_src(n, i).node for n in (a, b) for i in (4, 5)]
    sources.extend(_src(a, i).node for i in (1, 2))
    prefixes = tuple(n.path_from_id() + "." for n in sources)
    if any(fc.data_path.startswith(prefixes) for fc in tree.animation_data.drivers):
        return False
    if any(
        _src(n, 4).default_value != 0 or abs(_src(n, 5).default_value - 0.12) > 1e-6
        for n in (a, b)
    ):
        return False
    for i, digest in enumerate(_RAMPS, 1):
        node = _src(a, i).node
        if node.type != "VALTORGB":
            return False
        ramp = node.color_ramp
        values = (
            ramp.color_mode,
            ramp.interpolation,
            ramp.hue_interpolation,
            [(e.position, tuple(e.color)) for e in ramp.elements],
        )
        if hashlib.sha256(repr(values).encode()).hexdigest() != digest:
            return False
    return _src(_src(a, 1).node) == _src(_src(a, 2).node)


def _palette(g, table):
    a = g.tree.nodes["OXAL_OKLCH_OXAL方向·晨昏渐变"]
    b = g.tree.nodes["OXAL_OKLCH_混合 (旧版)"]

    def norm(arg, res):
        t = g.calc("MULTIPLY_ADD", arg, 1.0 - 1.0 / res, 0.5 / res)
        t.node.use_clamp = True
        return t

    factor = g.calc("MULTIPLY", _src(a), g.calc("SUBTRACT", 1.0, _src(b)))
    uv = g.node("CombineXYZ")
    g.put(norm(factor, 129), uv.inputs[0])
    g.put(norm(_src(_src(a, 1).node), 1025), uv.inputs[1])
    tex = g.node("TexImage")
    tex.name = tex.label = _HUE
    tex.image = table
    tex.interpolation = "Linear"
    tex.extension = "EXTEND"
    g.put(uv.outputs[0], tex.inputs[0])
    plain = g.mix(factor, _src(a, 1), _src(a, 2))
    # Retain the strength-zero selector, including the exact linear branch.
    gate = _src(g.tree.nodes["OXAL_大气光晕"]).node
    _check(gate.type == "MIX" and _src(gate, 7).node == b)
    g.put(g.mix(_src(a, 3), plain, tex.outputs[0]), gate.inputs[7])


def _library(path):
    return cast(
        AbstractContextManager[tuple[Any, Any]],
        bpy.data.libraries.load(str(path), link=False),
    )


def load_stars(transaction, old):
    """The group carries both packed fields, with no reference to a second World."""
    with _library(transaction.path.with_name("world_playback.blend")) as (_, dst):
        dst.node_groups = [STAR_GROUP]
    group = cast(bpy.types.NodeTree, dst.node_groups[0])
    _check(group is not None)
    transaction.track(group)
    images = set()
    for n in group.nodes:
        if n.type != "TEX_IMAGE":
            continue
        image = cast(bpy.types.ShaderNodeTexImage, n).image
        if image is None:
            raise ValueError("星河采样贴图缺失")
        images.add(image)
        transaction.track(image)
        for key in (ASSET_ID, VERSION, INSTANCE):
            image[key] = old[key]
    _check(
        {tuple(i.size) for i in images} == {(4096, 64), (1152, 768)}
        and len(images) == 2
    )
    return group


def validate(world, ctrl):
    tree = world.node_tree
    _check(world.get(refresh.REVISION) == 1 and world.get(refresh.CONTROLLER) == ctrl)
    out = contracts._shader_node(tree, _OUTPUT, "BACKGROUND")
    contracts._shader_link(out.outputs[0], _surface(tree))
    _check(out.inputs[0].is_linked and ctrl.animation_data)
    for i, key in enumerate(refresh.CHANNELS):
        attr = contracts._shader_node(
            tree, f"BlockLoom · 动态光照 {i + 1}", "ATTRIBUTE"
        )
        _check(
            attr.attribute_type == "VIEW_LAYER" and attr.attribute_name == _path(key)
        )
        _check(key in ctrl and len(ctrl[key]) == (4 if i == 4 else 3))
        for index in range(2 if i == 6 else 3):
            curve = sky_repair.curve(ctrl, f'["{key}"]', index)
            _check(curve and not curve.mute and curve.driver.is_simple_expression)


def install(scene, root, ctrl, world, *, fresh):
    from . import sky, sky_stars

    tree = world.node_tree
    _check(
        refresh.REVISION not in world
        and refresh.CONTROLLER not in world
        and refresh.CLOCK not in world
    )
    sky_repair._no_animation(tree)
    sky_repair._no_animation(world, prefixes=("node_tree.",))
    _stock(tree)
    use_table = _stock_palette(tree)
    path = sky.SkyTool().asset_path.with_name("world_playback.blend")
    with AppendTransaction(path) as assets, ExitStack() as rollback:
        graph = _Graph(tree, rollback)
        active = tree.nodes.active
        rollback.callback(setattr, tree.nodes, "active", active)
        if use_table:
            with _library(path) as (_, dst):
                dst.images = [_HUE]
            table = cast(bpy.types.Image, dst.images[0])
            _check(table is not None)
            assets.track(table)
            _check(table.packed_file and tuple(table.size) == (129, 1025))
            for key in (ASSET_ID, VERSION, INSTANCE):
                table[key] = world[key]
            _palette(graph, table)
            rollback.callback(root.__setitem__, REGISTRY, dict(root[REGISTRY].items()))
            seal_owned(root, (table,), scene=scene)
        world[refresh.CONTROLLER] = ctrl
        rollback.callback(world.__delitem__, refresh.CONTROLLER)
        transfers = _stream(graph, scene, ctrl)
        _fold(graph, ctrl)
        tree.nodes.active = active
        if world.probe_resolution == "1024":
            rollback.callback(
                setattr, world, "probe_resolution", world.probe_resolution
            )
            world.probe_resolution = "128"
        for key, value in (
            (refresh.REVISION, 1),
            (refresh.CLOCK, sky_schema.native_name(ctrl, "计算时间")),
        ):
            world[key] = value
            rollback.callback(world.__delitem__, key)
        ctrl.update_tag()
        tree.update_tag()
        sky_repair.world_contract(world, ctrl)
        assets.prepare_commit()
        if not fresh:
            sky.resolve_view_layer(scene).update()
            _check(all(c.is_valid and c.driver.is_valid for _, c in transfers))
            if sky_stars.adaptive(root) and sky_stars.mode(root) == "FULL":
                sky_stars.sync(
                    scene, root, ctrl, enabled=True, milky=True, optimize=True
                )
        # Old curves are retained until every reversible operation has succeeded.
        for original, _ in transfers:
            tree.animation_data.drivers.remove(original)
        tree.update_tag()
        assets.finish_commit()
        rollback.pop_all()
    return use_table
