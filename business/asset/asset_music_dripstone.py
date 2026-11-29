"""Playable note blocks and jointed speleothems, built from the pack's block models."""

import math
from array import array

import bpy

from . import asset_catalog as catalog
from .asset_effects import native
from .asset_geometry import _point, driver, elements
from .asset_particle_sprites import textured_card
from .asset_projectile_effects import billboard
from .asset_states import register_control

MUSIC = {"minecraft:jukebox", "minecraft:note_block"}
SPIKES = {"minecraft:icicle", "minecraft:pointed_dripstone"}


def requires_rig(identifier):
    return identifier in MUSIC or identifier in SPIKES


def _attach(obj, collection, root):
    collection.objects.link(obj)
    obj.parent = root
    return obj


def _visible(obj, root, condition, variables):
    for channel in ("hide_viewport", "hide_render"):
        native(obj, channel, f"not ({condition})", root, variables)


def _music(tx, collection, root, short, material_for):
    data = catalog.model("minecraft:block/" + short)
    _attach(
        elements(tx, "唱片机" if short == "jukebox" else "音符盒", data, material_for),
        collection,
        root,
    )
    register_control(root, "notes", "音符开关", "音符开关", 0, 1, 0.0, ("关", "开"))
    register_control(
        root, "pitch", "音高", "音高", 0, 24, 0.0, tuple(map(str, range(25)))
    )
    obj = textured_card(tx, material_for, "particle/note", (1, 1, 1), "演奏音符")
    _attach(obj, collection, root)
    billboard(tx, obj, root=root, plane_rotation=0.0)
    obj.scale = (0.22,) * 3
    # A note lives for six game ticks. The jukebox emits one per second.
    period = 1 if short == "jukebox" else 0.5
    age = f"(frame%{period})"
    native(obj, "location", f"1.18+.58*(1-.66**({age}*20))", root, [], 2)
    _visible(obj, root, f"on>.5 and {age}<.30", [("on", "notes")])
    for slot in obj.material_slots:
        mat = slot.material
        assert mat is not None and mat.node_tree is not None
        tint = mat.node_tree.nodes["OXAL Tint"].inputs[2]
        for axis in range(3):
            expr = f"max(0,sin((floor(p+.5)/24+{axis}/3)*2*pi)*.65+.35)"
            native(tint, "default_value", expr, root, [("p", "pitch")], axis)
            native(mat, "diffuse_color", expr, root, [("p", "pitch")], axis)


LANDING = "控制 · 落点位置"


def add_frame_bones(bones, main):
    for level in range(1, 5):
        ring = bones.new(f"格线 · {level}")
        ring.head, ring.tail = main.head, main.tail
        ring.parent = main
        ring.use_deform = False


def configure_frame(tx, root, exposed, internal):
    # The master bone points up, so local Y is the vertical block axis.
    corners = [(-.5, -.5), (.5, -.5), (.5, .5), (-.5, .5)]
    perimeter = [(i, (i + 1) % 4) for i in range(4)]

    def widget(name, levels):
        mesh = tx.track(bpy.data.meshes.new(name))
        vertices = [(x, height, z) for height in levels for x, z in corners]
        edges = [(a + layer * 4, b + layer * 4) for layer in range(len(levels)) for a, b in perimeter]
        if len(levels) == 2:
            edges.extend((i, i + 4) for i in range(4))
        mesh.from_pydata(vertices, edges, [])
        shape = tx.track(bpy.data.objects.new(name, mesh))
        shape.hide_render = True
        return shape

    main = root.pose.bones["总控制"]
    main.custom_shape = widget("WGT · 尖锥方块框", (0, 1))
    height = "floor(h+.5)"
    native(main, "custom_shape_scale_xyz", height, root, [("h", "height")], 1)
    native(main, "custom_shape_translation", f"0 if up>=.5 else 1-{height}", root,
           [("up", "up"), ("h", "height")], 1)
    outline = widget("WGT · 尖锥格线", (0,))
    for level in range(1, 5):
        ring = root.pose.bones[f"格线 · {level}"]
        internal.unassign(ring.bone)
        exposed.assign(ring.bone)
        ring.bone.hide_select = True
        ring.custom_shape = outline
        ring.use_custom_shape_bone_size = False
        native(ring, "custom_shape_translation", f"{level} if up>=.5 else {1-level}",
               root, [("up", "up")], 1)
        for axis in (0, 2):
            native(ring, "custom_shape_scale_xyz", f"{height}>{level}", root, [("h", "height")], axis)


def _visible_tip(short, material_for):
    """Map the lowest opaque texel edge on the north cross face into block space."""
    data = catalog.model("minecraft:block/" + short + "_down_tip")
    texture, slot = catalog.texture_slot("#cross", data["textures"])
    image = (
        material_for(texture, slot=slot).node_tree.nodes["OXAL Source Texture"].image
    )
    width, height = image.size
    pixels = array("f", [0]) * (width * height * 4)
    image.pixels.foreach_get(pixels)
    # Vanilla tips are square. For a vertical animation atlas, read the first tile.
    tile = min(height, width)
    start = height - tile
    face = next(e for e in data["elements"] if "north" in e["faces"])
    a, b = face["from"], face["to"]
    for y in range(tile):
        line = pixels[4 * (start + y) * width + 3 : 4 * (start + y + 1) * width : 4]
        opaque = [x for x, alpha in enumerate(line) if alpha >= 0.1]
        if opaque:
            # Prefer the centre line if either adjacent pixel touches it.
            u = (
                min(
                    (min(max(width / 2, x), x + 1) for x in opaque),
                    key=lambda x: abs(x - width / 2),
                )
                / width
            )
            point = (b[0] + u * (a[0] - b[0]), a[1] + y / tile * (b[1] - a[1]), b[2])
            return _point(point, face.get("rotation"))
    raise ValueError("尖端贴图没有可见像素：" + texture)


def _landing(tx, collection, root, tip):
    from .asset_environment import _empty, _tracking_widget, _var

    target = _empty(tx, collection, root, LANDING, (0, 0, -6))
    _tracking_widget(tx, root)
    for axis, xyz in enumerate("xyz"):
        key = "落点" + xyz
        root[key] = float(target.location[axis])
        curve = driver(root, f'["{key}"]', f"{target.location[axis]}+offset")
        _var(curve, "offset", target, f"location[{axis}]")
        key = "接触点" + xyz
        root[key] = tip[axis]
        # A hanging spike lands tip first. A floor spike lands base first.
        expr = (
            f"({tip[axis]}"
            + ("+1-floor(h+.5)" if axis == 2 else "")
            + ") if up<.5 else 0"
        )
        native(root, f'["{key}"]', expr, root, [("h", "height"), ("up", "up")])
    root["滴落飞行时间"] = 0.0
    coords = [(k, "落点" + k) for k in "xyz"] + [("s" + k, "接触点" + k) for k in "xyz"]
    native(
        root,
        '["滴落飞行时间"]',
        "sqrt(sqrt((x-sx)**2+(y-sy)**2+(z-sz)**2)/(.65 if mode>=1.5 else 12))",
        root,
        coords + [("mode", "liquid")],
    )
    root["滴落进度"] = 0.0
    native(
        root,
        '["滴落进度"]',
        "min(1,((frame%max(t+.1,1.5 if mode<.5 else 1.9 if mode<1.5 else 3.7))/max(.0001,t))**2)",
        root,
        [("t", "滴落飞行时间"), ("mode", "liquid")],
    )


def post_compile(root, scene, options):
    from .asset_environment import WIDGET

    if root.type != "ARMATURE" or LANDING not in root.pose.bones or WIDGET not in root:
        return
    # The generated part bone has an identity rest basis and shares the mesh parent.
    pose = root.pose.bones[LANDING]
    pose.custom_shape = root[WIDGET]
    del root[WIDGET]
    pose.lock_location = (False, False, False)
    pose.lock_rotation = pose.lock_scale = (True, True, True)


def _water(tx, collection, root, material_for):
    data = catalog.model("minecraft:block/cube_all")
    data = {
        **data,
        "textures": {**data["textures"], "all": "minecraft:block/water_still"},
    }
    water = _attach(elements(tx, "含水 · 水体", data, material_for), collection, root)
    mat = water.material_slots[0].material
    tree = mat.node_tree
    tint = (0.055, 0.27, 0.71, 1)
    tree.nodes["OXAL Tint"].inputs[2].default_value = tint
    shader = next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED")
    alpha = shader.inputs["Alpha"]
    opacity = tree.nodes.new("ShaderNodeMath")
    opacity.operation = "MULTIPLY"
    opacity.inputs[1].default_value = 0.36
    if alpha.is_linked:
        tree.links.new(alpha.links[0].from_socket, opacity.inputs[0])
    else:
        opacity.inputs[0].default_value = alpha.default_value
    tree.links.new(opacity.outputs[0], alpha)
    mat.diffuse_color = (*tint[:3], 0.36)
    water.show_transparent = True
    native(water, "scale", "floor(h+.5)-.125", root, [("h", "height")], 2)
    native(
        water,
        "location",
        "0 if up>=.5 else 1-floor(h+.5)",
        root,
        [("h", "height"), ("up", "up")],
        2,
    )
    _visible(water, root, "wet>=.5", [("wet", "wet")])


def _spike(tx, collection, root, short, material_for, state):
    ice = short == "icicle"
    register_control(
        root,
        "height",
        "高度（格）",
        "高度（格）",
        1,
        5,
        1.0,
        tuple(map(str, range(1, 6))),
    )
    register_control(
        root,
        "up",
        "生长方向",
        "生长方向",
        0,
        1,
        float(state.get("vertical_direction") == "up"),
        ("向下", "向上"),
    )
    register_control(root, "fall", "坠落消耗与碎屑", "坠落消耗与碎屑", 0, 1, 0.0)
    register_control(root, "drips", "尖端滴落", "尖端滴落", 0, 1, 1.0, ("关", "开"))
    register_control(
        root,
        "liquid",
        "滴落类型",
        "滴落类型",
        0,
        2,
        2.0 if ice else 0.0,
        ("水", "熔岩", "雪粉"),
    )
    register_control(
        root,
        "wet",
        "含水",
        "含水",
        0,
        1,
        float(state.get("waterlogged") == "true"),
        ("否", "是"),
    )
    _landing(tx, collection, root, _visible_tip(short, material_for))
    _water(tx, collection, root, material_for)
    variables = [("h", "height"), ("up", "up"), ("fall", "fall")]
    for upward in (0, 1):
        for level in range(5):
            # Group heights which use the same native model at this level.
            variants = {}
            for height in range(level + 1, 6):
                left = height - level
                section = (
                    "tip"
                    if left == 1
                    else "frustum"
                    if left == 2
                    else "base"
                    if level == 0
                    else "middle"
                )
                variants.setdefault(section, []).append(height)
            for section, heights in variants.items():
                direction = "up" if upward and not ice else "down"
                suffix = "_base" if ice and level == 0 else ""
                name = f"{short}_{direction}_{section}{suffix}"
                data = catalog.model("minecraft:block/" + name)
                obj = elements(
                    tx, name, data, material_for, {"z": 180} if ice and upward else {}
                )
                _attach(obj, collection, root)
                z = level if upward else -level
                for axis, xyz in enumerate("xyz"):
                    native(
                        obj,
                        "location",
                        f"{z if axis == 2 else 0}+(land-start)*min(1,fall/.7)**2",
                        root,
                        [
                            ("land", "落点" + xyz),
                            ("start", "接触点" + xyz),
                            ("fall", "fall"),
                        ],
                        axis,
                    )
                _visible(
                    obj,
                    root,
                    f"up{'>=' if upward else '<'}.5 and {min(heights)}<=floor(h+.5)<={max(heights)} and fall<.7",
                    variables,
                )
    for index, (kind, texture, color) in enumerate(
        (
            ("滴水", "drip_fall", (0.033, 0.073, 1.0)),
            ("滴熔岩", "drip_fall", (1.0, 0.066, 0.008)),
            ("落雪粉", "generic_5", (0.91, 0.95, 1.0)),
        )
    ):
        obj = textured_card(tx, material_for, "particle/" + texture, color, kind)
        _attach(obj, collection, root)
        billboard(tx, obj, root=root, plane_rotation=0.0)
        obj.scale = (0.065,) * 3
        for axis, xyz in enumerate("xyz"):
            native(
                obj,
                "location",
                "start+(land-start)*p",
                root,
                [("start", "接触点" + xyz), ("land", "落点" + xyz), ("p", "滴落进度")],
                axis,
            )
        _visible(
            obj,
            root,
            f"drip>.5 and floor(mode+.5)=={index} and up<.5 and wet<.5 and fall<.001 and z<tip and p<1",
            [
                ("drip", "drips"),
                ("mode", "liquid"),
                ("up", "up"),
                ("wet", "wet"),
                ("fall", "fall"),
                ("z", "落点z"),
                ("tip", "接触点z"),
                ("p", "滴落进度"),
            ],
        )
    for i in range(8):
        # Sample small UV patches of the packed ice / dripstone block for break debris.
        data = catalog.model(
            "minecraft:block/" + ("packed_ice" if ice else "dripstone_block")
        )
        fragment = elements(tx, "落地碎屑", data, material_for)
        _attach(fragment, collection, root)
        fragment.scale = (0.045 + 0.012 * (i % 3),) * 3
        angle = i * math.tau / 8
        p = "((fall-.7)/.3)"
        for axis, weight in enumerate((math.cos(angle), math.sin(angle))):
            native(
                fragment,
                "location",
                f"land+{weight}*{p}*.55",
                root,
                [("fall", "fall"), ("land", "落点" + "xy"[axis])],
                axis,
            )
        native(
            fragment,
            "location",
            f"land+1.4*{p}*(1-{p})",
            root,
            [("fall", "fall"), ("land", "落点z")],
            2,
        )
        _visible(fragment, root, ".7<=fall<1", [("fall", "fall")])


def build_entry(
    transaction, scene, collection, root, identifier, options, material_for
):
    if not requires_rig(identifier):
        return False
    root["oxal_mc_studio_master_pivot"] = (0.0, 0.0, 0.0)
    args = transaction, collection, root, identifier.split(":")[1], material_for
    if identifier in MUSIC:
        _music(*args)
    else:
        _spike(*args, options.get("state") or {})
    return True
