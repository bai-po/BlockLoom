"""Bind the waist edge of each Bai-Po thigh plate to its upper-leg bone."""

from pathlib import Path
from typing import Any, cast

from ...util.geometry_nodes import get_input, set_input
from ...util.ownership import require_owned
from ..asset.creature_limb_styles import _frames
from ..asset.segmented_limbs import ARMOR_REST, SEG_MARK, _template

ORIGINAL = "护腿 · 加厚前腰口"
CAPTURE = "护腿 · 记录腰口"
FOLLOW = "护腿 · 腰口随大腿"
SEGMENT_BASE = "护腿 · 分段加厚基准"
SEGMENT_CLEARANCE = "护腿 · 分段甲壳留量"
CLEARANCE_FACTOR = "blockloom_human_segment_clearance_factor"
_LIBRARY = Path(__file__).resolve().parents[2] / "asset/human/armor_rim.blend"


def bind_rigid_rim(obj, rig, *, on_rollback=None):
    from ..asset.limb_styles import _drive

    modifier = obj.modifiers.get(FOLLOW)
    if not obj.get(SEG_MARK) or modifier is None:
        return
    if modifier.type != "NODES" or not modifier.node_group or not modifier.node_group.get("blockloom_armor_rim"):
        raise ValueError("护腿腰口节点来源不明，未改写：" + obj.name)
    paths = tuple(modifier.path_from_id(attr) for attr in ("show_viewport", "show_render"))
    if obj.animation_data and any(obj.animation_data.drivers.find(path) for path in paths):
        return
    if on_rollback is not None:
        previous = (modifier.show_viewport, modifier.show_render)
        def restore():
            for path in paths:
                obj.driver_remove(path)
            modifier.show_viewport, modifier.show_render = previous
        on_rollback(restore)
    for path in paths:
        _drive(obj, path, rig, "style != 2")


def bind_segment_clearance(objects, track, *, scale=1.008):
    import bpy

    plates = [obj for obj in objects if obj.get(SEG_MARK)
              and obj.name.startswith(("盔甲左腿", "盔甲右腿"))
              and SEGMENT_CLEARANCE not in obj.modifiers]
    if not plates:
        return
    tree = bpy.data.node_groups.new(SEGMENT_CLEARANCE, "GeometryNodeTree")
    track(tree)
    tree[CLEARANCE_FACTOR] = scale
    interface = cast(Any, tree.interface)
    interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    source = tree.nodes.new("NodeGroupInput")
    transform = tree.nodes.new("GeometryNodeTransform")
    output = tree.nodes.new("NodeGroupOutput")
    # Move the shell out in rest space. The two rigid segment weights then
    # carry the added clearance through the bend without shifting the cap.
    cast(bpy.types.NodeSocketVector, transform.inputs["Scale"]).default_value = (scale, scale, 1.0)
    tree.links.new(source.outputs["Geometry"], transform.inputs["Geometry"])
    tree.links.new(transform.outputs["Geometry"], output.inputs["Geometry"])
    for obj in plates:
        stack = obj.modifiers
        first = next(index for index, mod in enumerate(stack) if mod.type == 'ARMATURE')
        modifier = stack.new(SEGMENT_CLEARANCE, 'NODES')
        modifier.node_group = tree
        stack.move(stack.find(modifier.name), first)


def legacy_official_rim(root, rig, obj):
    """Locate the known pre-2.4.17 waist binding on this instance."""
    from .human import source_name

    side = {"盔甲左腿-官方腿": "L", "盔甲右腿-官方腿": "R"}.get(source_name(obj).split(".")[0])
    modifier = obj.modifiers.get(FOLLOW)
    if not side or not modifier or modifier.type != 'NODES' or not modifier.node_group:
        return None
    tree = modifier.node_group
    if not tree.get("blockloom_armor_rim"):
        return None
    port = tree.interface.items_tree["上段"].identifier
    current = get_input(modifier, port)
    bone = side + ".小腿-官方版IK-绑定"
    if not current or current.parent != rig or current.parent_bone != side + ".大腿-官方版IK" or current.get("blockloom_limb_frame") != bone + "/上段":
        return None
    targets = [o for o in root.objects if o.parent == rig and o.parent_type == 'BONE'
               and o.parent_bone == bone and o.get("blockloom_limb_frame") == bone + "/下段"]
    if len(targets) != 1:
        raise ValueError("官方护腿缺少唯一的同侧腿骨绑定：" + obj.name)
    require_owned(root, (obj, tree, current, targets[0]))
    return modifier, port, current, targets[0]


def bind_rims(root, rig, objects, track, *, segment_base=True):
    plates = [obj for obj in objects if obj.type == 'MESH'
              and obj.name.startswith(("盔甲左腿", "盔甲右腿"))
              and obj.parent_type != 'BONE']
    # The boolean cut rebuilds vertex indices. At this point the segment field
    # still holds the unextruded coordinates of each rebuilt vertex. The restore
    # modifier below it overwrites that field with the extruded coordinates.
    missing = [obj for obj in plates if ARMOR_REST in obj.modifiers and SEGMENT_BASE not in obj.modifiers]
    if segment_base and missing:
        group = _template(root, SEGMENT_BASE, _LIBRARY, SEGMENT_BASE, track)
        for obj in missing:
            mods = obj.modifiers
            restore = mods[ARMOR_REST]
            port = cast(Any, restore.node_group.interface).items_tree["静置关节"].identifier
            baseline = mods.new(SEGMENT_BASE, 'NODES')
            baseline.node_group = group
            set_input(baseline, cast(Any, group.interface).items_tree["静置关节"].identifier, get_input(restore, port))
            mods.move(mods.find(baseline.name), mods.find(restore.name))
    plates = [obj for obj in plates if FOLLOW not in obj.modifiers]
    if not plates:
        return
    original, capture, follow = (_template(root, name, _LIBRARY, name, track)
                                 for name in (ORIGINAL, CAPTURE, FOLLOW))
    for obj in plates:
        side = "L" if obj.name.startswith("盔甲左腿") else "R"
        official = "官方" in obj.name
        ref, upper, lower, *_ = _frames(root, rig, side, "leg", official, track)
        levels = sorted({round(v.co.z, 5) for v in obj.data.vertices}, reverse=True)
        top = levels[0]
        step = top - levels[1]
        # Let the depth of the pixel extrusion fall back to the waist edge.
        # The first full pixel row below the rim retains its authored relief.
        baseline = obj.modifiers.new(ORIGINAL, 'NODES')
        baseline.node_group = original
        extrusion = obj.modifiers.get("GeometryNodes")
        if extrusion:
            first = obj.modifiers.find(extrusion.name)
            if ARMOR_REST in obj.modifiers:
                first = min(first, obj.modifiers.find("分段方块 · 静置切面"))
            obj.modifiers.move(obj.modifiers.find(baseline.name), first)
        else:
            first = next((i for i, m in enumerate(obj.modifiers) if m.type in {'LATTICE', 'ARMATURE'}
                          or m.name.startswith("分段方块 · 静置切面")), obj.modifiers.find(baseline.name))
            obj.modifiers.move(obj.modifiers.find(baseline.name), first)
        before = obj.modifiers.new(CAPTURE, 'NODES')
        before.node_group = capture
        ports = cast(Any, capture.interface).items_tree
        set_input(before, ports["过渡起点"].identifier, top - 2 * step)
        set_input(before, ports["刚性起点"].identifier, top - step)
        set_input(before, ports["腰口高度"].identifier, top)
        start = next((i for i, m in enumerate(obj.modifiers) if m.type in {'LATTICE', 'ARMATURE'}
                      or m.name.startswith("分段方块 · 静置切面")), obj.modifiers.find(before.name))
        if ARMOR_REST in obj.modifiers:
            start = max(i for i, m in enumerate(obj.modifiers) if m.name.startswith(ARMOR_REST)) + 1
        obj.modifiers.move(obj.modifiers.find(before.name), start)
        end = obj.modifiers.new(FOLLOW, 'NODES')
        end.node_group = follow
        ports = cast(Any, follow.interface).items_tree
        set_input(end, ports["静置关节"].identifier, ref)
        # Official leg geometry follows a single bone over its entire height.
        set_input(end, ports["上段"].identifier, lower if official else upper)
        last = max(i for i, m in enumerate(obj.modifiers)
                   if m.type in {'LATTICE', 'ARMATURE'} or m.name.startswith("分段方块 · 关节切分") or m == before)
        obj.modifiers.move(obj.modifiers.find(end.name), last + 1)

