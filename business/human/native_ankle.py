"""Join each knee style to the authored 2.4.14 ankle in mesh rest space."""

from pathlib import Path
from typing import Any, cast

import bpy
from mathutils import Matrix, Vector

from ...util.geometry_nodes import set_input
from .human_state import SOURCE_NAME

_TEMPLATE = Path(__file__).resolve().parents[2] / "asset/human/baipo_native_ankles.blend"
_GROUPS = ("白珀脚腕 · 保留静置坐标", "白珀脚腕 · 保留膝形并还原坐标", "白珀脚腕 · 原版脚腕与膝部衔接")
_ANKLE_MODIFIER = "脚腕 · 2.4.14 原版晶格"
ANKLE_MODIFIERS = frozenset((*_GROUPS, _ANKLE_MODIFIER))
ANKLE_CAGES = {"R脚腕原版晶格", "L脚腕原版晶格"}


def bind_native_ankles(rig, objects, record):
    from .human import _matches

    knees = {o for o in objects if o.type == 'LATTICE' and o.get("blockloom_ice_cube_knee")}
    # A posed inner crease can exceed the bevel angle and produce a new face
    # that samples across the skin's UV seam. Bevel the authored corners first.
    for mesh in objects:
        if mesh.type != 'MESH' or not any(_matches(mesh, side + "腿") for side in ("L", "R")):
            continue
        knee = next((m for m in mesh.modifiers if m.type == 'LATTICE' and m.object in knees), None)
        if knee is None:
            continue
        start = mesh.modifiers.get(_GROUPS[0]) or knee
        bevel = mesh.modifiers.get("倒角")
        if bevel and bevel.type == 'BEVEL' and mesh.modifiers.find(bevel.name) > mesh.modifiers.find(start.name):
            mesh.modifiers.move(mesh.modifiers.find(bevel.name), mesh.modifiers.find(start.name))
    parts = [(o, m) for o in objects if o.type == 'MESH' for m in o.modifiers
             if m.type == 'LATTICE' and m.object in knees and _GROUPS[-1] not in o.modifiers
             and any(_matches(o, m.object.name[0] + suffix) for suffix in ("腿", "腿二层"))]
    if not parts:
        return
    sides = {mod.object.name[0] for _, mod in parts}
    helpers = {o.get("blockloom_native_ankle_side"): o for o in objects
               if o.type == 'LATTICE' and o.parent == rig and o.get("blockloom_native_ankle_side")}
    existing = next((o for o in objects if o.type == 'MESH' and _GROUPS[-1] in o.modifiers), None)
    # Blender resolves the list of names into datablocks on context exit.
    with cast(Any, bpy.data.libraries).load(str(_TEMPLATE), link=False) as (_, dst):
        dst.objects = [s + "脚腕原版晶格" for s in sorted(sides - helpers.keys())]
        dst.node_groups = [] if existing else list(_GROUPS)
    trees = ([existing.modifiers[k].node_group for k in _GROUPS] if existing
             else cast(list[bpy.types.GeometryNodeTree], dst.node_groups))
    for tree in dst.node_groups:
        record(tree)
    for obj in dst.objects:
        side = obj.name[0]
        helpers[side] = obj
        for item in (obj, obj.data, obj.data.shape_keys):
            record(item)
        obj[SOURCE_NAME] = side + "脚腕原版晶格"
        obj["blockloom_native_ankle_side"] = side
        obj.parent = rig
        obj.matrix_parent_inverse = Matrix.Identity(4)
        obj.modifiers[0].object = rig
        for curve in obj.data.shape_keys.animation_data.drivers:
            for variable in curve.driver.variables:
                for target in variable.targets:
                    target.id = rig
        cage = next(c for c in knees if c.name.startswith(side))
        cage.users_collection[0].objects.link(obj)
        obj.hide_viewport = True

    for mesh, knee in parts:
        side = knee.object.name[0]
        shin = rig.data.bones[side + ".小腿IK"]
        add_ankle_stack(mesh, knee, shin, trees, helpers[side])


def add_ankle_stack(mesh, knee, shin, trees, helper):
    # Use the source bind frame, also when preparing a collection that
    # hasn't been linked to the scene or a rig already posed by its owner.
    frame = mesh.matrix_parent_inverse @ mesh.matrix_basis
    if mesh.parent == knee.object:
        frame = knee.object.matrix_parent_inverse @ knee.object.matrix_basis @ frame
    length = shin.head_local.z - shin.tail_local.z
    low = shin.tail_local.z + .56 * length
    span = .25 * length
    # End the connection lower on the folded side so it cannot cross
    # the back of the thigh. Each shin column stays straight between cages.
    slope = .27
    front_depth = .31 * length
    # These sockets are compared against the source when exchanging parts.
    # Re-appending an unlinked, unposed cage can differ by one float ULP.
    axis = tuple(round((frame[2][i] + slope * frame[1][i]) / span, 5) for i in range(3))
    offset = round((frame[2][3] + slope * (frame[1][3] + front_depth) - low) / span, 5)
    direction = frame.to_3x3().inverted() @ Vector((0, 0, span))
    slots = []
    for label, tree in zip(_GROUPS, trees, strict=True):
        modifier = mesh.modifiers.new(label, 'NODES')
        modifier.node_group = tree
        ports = cast(Any, tree.interface).items_tree
        set_input(modifier, ports["高度轴"].identifier, axis)
        set_input(modifier, ports["高度原点"].identifier, offset)
        if "衔接方向" in ports:
            set_input(modifier, ports["衔接方向"].identifier, tuple(round(x, 6) for x in direction))
        slots.append(modifier)
    finish = slots[-1]
    ankle = mesh.modifiers.new(_ANKLE_MODIFIER, 'LATTICE')
    ankle.object = helper
    index = mesh.modifiers.find(knee.name)
    for offset, mod in enumerate((slots[0], knee, slots[1], ankle, finish)):
        mesh.modifiers.move(mesh.modifiers.find(mod.name), index + offset)
