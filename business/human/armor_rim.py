"""Bind the waist edge of each Bai-Po thigh plate to its upper-leg bone."""

from pathlib import Path
from typing import Any, cast

from ...util.geometry_nodes import get_input, set_input
from ..asset.creature_limb_styles import _frames
from ..asset.segmented_limbs import ARMOR_REST, _template

ORIGINAL = "护腿 · 加厚前腰口"
CAPTURE = "护腿 · 记录腰口"
FOLLOW = "护腿 · 腰口随大腿"
SEGMENT_BASE = "护腿 · 分段加厚基准"
_LIBRARY = Path(__file__).resolve().parents[2] / "asset/human/armor_rim.blend"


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
        ref, upper, *_ = _frames(root, rig, side, "leg", "官方" in obj.name, track)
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
        set_input(end, ports["上段"].identifier, upper)
        last = max(i for i, m in enumerate(obj.modifiers)
                   if m.type in {'LATTICE', 'ARMATURE'} or m.name.startswith("分段方块 · 关节切分") or m == before)
        obj.modifiers.move(obj.modifiers.find(end.name), last + 1)

