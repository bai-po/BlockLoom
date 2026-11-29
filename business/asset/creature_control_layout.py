"""Arrange the supplied creatures' discrete side controls after their rig is wired."""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import cast

import bpy
from mathutils import Matrix, Vector

from ...util.bone_visibility import assign_hidden_collection
from ..human.human_parts import _edit_rig
from .creature_controls import _make_slider_widget
from .creature_head_squish import _head_descendants, _is_head_mesh

_APPEARANCE = "外观 · "
_EYES = _APPEARANCE + "eyes"
_HAND = _APPEARANCE + "hand"
_ROBE = "袍摆跟腿 · 内开外关"
_LONG_VILLAGER = (_APPEARANCE + "type", _APPEARANCE + "profession")
_WITCH_GRID = (_APPEARANCE + "hat", _APPEARANCE + "帽子拉伸", _HAND, _EYES)
_TRADER_GRID = (_APPEARANCE + "hat", _EYES, _HAND, _ROBE)
_WARDEN_PAIR = ("胸口脉动", "声波")
_OXIDATION = _APPEARANCE + "氧化"
_SIDE_SWITCHES = {"张嘴", "南瓜头", "声波", "胸口脉动", _ROBE}


@dataclass
class Selector:
    handle: bpy.types.PoseBone
    rail: bpy.types.PoseBone
    axis: int
    limits: tuple[float, float]
    direction: Vector
    center: Vector
    stops: int
    horizontal: bool
    turn: bool = False

    @property
    def travel(self):
        return abs(self.direction.x if self.horizontal else self.direction.z) * (self.limits[1] - self.limits[0])


def _frame(pose):
    owner = pose.custom_shape_transform or pose
    length = pose.length if pose.use_custom_shape_bone_size else 1.0
    return (owner.matrix @ Matrix.Translation(pose.custom_shape_translation)
            @ pose.custom_shape_rotation_euler.to_matrix().to_4x4()
            @ Matrix.Diagonal(tuple(length * x for x in pose.custom_shape_scale_xyz) + (1.0,)))


def _visible_mesh(pose):
    return (
        pose is not None and not getattr(pose, "hide", pose.bone.hide)
        and (not pose.bone.collections or any(c.is_visible_effectively for c in pose.bone.collections))
        and pose.custom_shape is not None
        and isinstance(pose.custom_shape.data, bpy.types.Mesh)
        and bool(pose.custom_shape.data.vertices)
    )


def _limits(pose):
    for constraint in pose.constraints:
        if constraint.type != "LIMIT_LOCATION" or constraint.owner_space != "LOCAL" or constraint.mute:
            continue
        for axis, channel in enumerate("xyz"):
            if pose.lock_location[axis]:
                continue
            enabled = getattr(constraint, f"use_min_{channel}") and getattr(constraint, f"use_max_{channel}")
            low, high = getattr(constraint, f"min_{channel}"), getattr(constraint, f"max_{channel}")
            if enabled and high > low:
                yield axis, (low, high)


def _selectors(rig):
    for handle in rig.pose.bones:
        name = handle.name
        if not name.startswith(_APPEARANCE) and name not in _SIDE_SWITCHES:
            continue
        if not _visible_mesh(handle):
            continue
        names = ("袍摆跟腿 · 滑轨",) if name == _ROBE else tuple(
            name + suffix for suffix in (" · 轨道", " · 滑轨", "轨道", "滑轨"))
        rail = next((rig.pose.bones[entry] for entry in names if entry in rig.pose.bones), None)
        if rail is None or not _visible_mesh(rail):
            continue
        limits = tuple(_limits(handle))
        if len(limits) != 1:
            continue
        axis, interval = limits[0]
        direction = handle.matrix.to_3x3().col[axis].copy()
        horizontal = abs(direction.x) > abs(direction.z)
        long, cross = (0, 2) if horizontal else (2, 0)
        frame, mesh = _frame(rail), cast(bpy.types.Mesh, rail.custom_shape.data)
        points = [frame @ v.co for v in mesh.vertices]
        low = Vector(tuple(min(p[i] for p in points) for i in range(3)))
        high = Vector(tuple(max(p[i] for p in points) for i in range(3)))
        # Track dividers span the width and sit between the two cap edges.
        tolerance = (high[long] - low[long]) * .015
        dividers = set()
        for edge in mesh.edges:
            a, b = (points[i] for i in edge.vertices)
            if (abs(a[long] - b[long]) <= tolerance and low[long] + tolerance < a[long] < high[long] - tolerance
                    and abs(a[cross] - b[cross]) > .65 * (high[cross] - low[cross])):
                dividers.add(round((a[long] - low[long]) / max(tolerance, 1e-6)))
        yield Selector(handle, rail, axis, interval, direction, (low + high) / 2,
                       max(2, len(dividers) + 1), horizontal)


def _xz_bounds(points):
    return (min(p.x for p in points), max(p.x for p in points),
            min(p.z for p in points), max(p.z for p in points))


def _creaking_head_profile(mesh, matrix):
    material = mesh.materials[0] if mesh.materials else None
    uv = mesh.uv_layers.active
    if material is None or material.node_tree is None or uv is None:
        return None
    image = next((node.image for node in material.node_tree.nodes
                  if isinstance(node, bpy.types.ShaderNodeTexImage)
                  and node.outputs is not None and node.outputs["Alpha"].is_linked), None)
    if image is None or image.channels != 4 or not all(image.size):
        return None

    # The authored branches are pixel quads in the Y=0 plane. The solid
    # head sets the scale. Only opaque branch texels constrain placement.
    points = [matrix @ vertex.co for vertex in mesh.vertices]
    solid = [point for point in points if abs(point.y) > 1e-5]
    if not solid:
        return None
    width, height = image.size
    pixel_buffer = cast(Sequence[float], image.pixels)
    pixels = pixel_buffer[:]
    if len(pixels) != width * height * 4:
        return None
    branches = []
    for face in mesh.polygons:
        vertices = [points[i] for i in face.vertices]
        if any(abs(point.y) > 1e-5 for point in vertices):
            continue
        coords = [uv.data[i].uv for i in face.loop_indices]
        u, v = (sum(coord[axis] for coord in coords) / len(coords) for axis in (0, 1))
        offset = (int(v * height) % height * width + int(u * width) % width) * 4
        if pixels[offset + 3] > 0:
            branches.append(_xz_bounds(vertices))
    return _xz_bounds(solid), branches


def _silhouette(rig, objects, species):
    graph = bpy.context.evaluated_depsgraph_get()
    to_rig = rig.matrix_world.inverted_safe()
    descendants = _head_descendants(rig)
    primary = []
    head = []
    meshes = []
    for obj in objects:
        if obj.type != "MESH" or obj.hide_render or not obj.visible_get():
            continue
        evaluated = obj.evaluated_get(graph)
        matrix = to_rig @ evaluated.matrix_world
        part = obj.get("oxal_humanoid_part")
        authored_name = obj.name.rpartition(" · ")[2].split(".")[0]
        if (species == "creaking" and authored_name == "head"
                and (profile := _creaking_head_profile(cast(bpy.types.Mesh, evaluated.data), matrix))):
            box, branches = profile
            primary.append(box)
            meshes.extend((box, *branches))
            continue
        box = _xz_bounds([matrix @ Vector(point) for point in evaluated.bound_box])
        meshes.append(box)
        if part in {"base/head", "head/eye_control"} or authored_name in {"head", "look_at"}:
            primary.append(box)
        elif _is_head_mesh(obj, rig, descendants):
            head.append(box)
    bounds = primary or head
    if not bounds:
        bone = rig.pose.bones.get("头")
        if bone is None:
            return (-.5, .5, 0, 1), meshes
        x, _, z = bone.head
        half = max(bone.length * .6, .1)
        return (x - half, x + half, z - half, z + half), meshes
    return (min(b[0] for b in bounds), max(b[1] for b in bounds),
            min(b[2] for b in bounds), max(b[3] for b in bounds)), meshes


def _rows(selectors, species):
    if all(name in selectors for name in _LONG_VILLAGER):
        rows = [tuple(selectors[n] for n in _LONG_VILLAGER)]
        rows.extend((selectors[n],) for n in (_ROBE, _EYES, _HAND) if n in selectors)
    elif species == "witch" and all(name in selectors for name in _WITCH_GRID):
        grid = tuple(selectors[name] for name in _WITCH_GRID)
        rows = [grid[:2], grid[2:]]
    elif species == "wandering_trader" and all(name in selectors for name in _TRADER_GRID):
        grid = tuple(selectors[name] for name in _TRADER_GRID)
        rows = [grid[:2], grid[2:]]
    elif species == "copper_golem" and _OXIDATION in selectors:
        rows = [(selectors[_OXIDATION],)]
        if _EYES in selectors:
            rows.append((selectors[_EYES],))
    elif species == "warden" and all(name in selectors for name in _WARDEN_PAIR):
        rows = [tuple(selectors[name] for name in _WARDEN_PAIR)]
    else:
        rows = []
    placed = {item.handle.name for row in rows for item in row}
    extra = sorted((s for key, s in selectors.items() if key not in placed),
                   key=lambda item: (item.handle.name == _ROBE, -item.center.z))
    rows.extend((item,) for item in extra)
    return rows


def _placements(selectors, species, head, silhouette):
    villager_rows = all(name in selectors for name in _LONG_VILLAGER)
    if villager_rows and (eye := selectors.get(_EYES)) and not eye.horizontal:
        eye.turn = eye.horizontal = True
        eye.direction = Matrix.Rotation(math.pi / 2, 3, "Y") @ eye.direction
    if species == "wandering_trader" and all(name in selectors for name in _TRADER_GRID):
        for name in _TRADER_GRID:
            selector = selectors[name]
            if selector.horizontal:
                selector.turn, selector.horizontal = True, False
                selector.direction = Matrix.Rotation(math.pi / 2, 3, "Y") @ selector.direction
    rows = _rows(selectors, species)
    head_left, head_right, head_bottom, head_top = head
    width = max((head_right - head_left) * (.30 if species == "creaking" else .20), .048)
    gap = width * .35
    double_column = any(len(row) == 2 for row in rows)
    group_width = 2 * width + gap if double_column else (
        2 * width if any(item.horizontal for item in selectors.values()) else width)
    panel = []
    top = (head_bottom + head_top) / 2 + width if species == "creaking" else head_top - width * .15
    if species == "wandering_trader":
        top -= .65 * width
    for i, row in enumerate(rows):
        if i and row[0].handle.name == _ROBE and species != "villager" and not villager_rows:
            top -= gap
        height = max(.85 if s.horizontal else 2.0 if s.stops == 2 else 5.2 for s in row) * width
        for col, s in enumerate(row):
            rail_width = group_width if s.horizontal else width
            x = col * (width + gap) + rail_width / 2 - group_width
            panel.append((s, x, top - height / 2, rail_width, height))
        top -= height + gap

    # The leftmost obstacle is relevant only over a rail's own height.
    # A small vertical adjustment can clear an ear or wing without making
    # the entire group sit far away from the head.
    def anchor(shift):
        right = head_left - gap
        for _, x, z, w, h in panel:
            bottom, top = z + shift - h / 2, z + shift + h / 2
            for left, _, lower, upper in silhouette:
                if lower < top + gap * .3 and upper > bottom - gap * .3:
                    right = min(right, left - gap - (x + w / 2))
        return right

    head_height = max(head_top - head_bottom, width)
    max_shift = .5 * head_height
    shifts = {0.0, -max_shift, max_shift}
    for _, _, z, _, height in panel:
        for _, _, lower, upper in silhouette:
            padding = gap * .31
            for dz in (lower - padding - (z + height / 2), upper + padding - (z - height / 2)):
                if abs(dz) <= max_shift:
                    shifts.add(dz)
    right, shift = max(((anchor(dz), dz) for dz in shifts), key=lambda sample: sample[0] - abs(sample[1]) * .7)
    for s, x, z, w, h in panel:
        yield s, Vector((x + right, 0, z + shift)), w, h


def _move(rig, placements, layer):
    transforms = {}
    slide_gains = {}
    for s, center, width, height in placements:
        rotate = Matrix.Rotation(math.pi / 2, 4, "Y") if s.turn else Matrix.Identity(4)
        shift = Matrix.Translation(center) @ rotate @ Matrix.Translation(-s.center)
        for bone in (s.handle, s.rail):
            neutral = bone.matrix @ Matrix.Translation(-bone.location)
            rest_to_pose = neutral @ bone.bone.matrix_local.inverted_safe()
            transforms[bone.name] = rest_to_pose.inverted_safe() @ shift @ rest_to_pose
        longitudinal = width if s.horizontal else height
        needed = longitudinal * (s.stops - 1) / s.stops
        if s.travel > 1e-6 and abs(s.travel - needed) > needed * .002:
            slide_gains[s.handle.name] = (s.axis, needed / s.travel)
    display_parents = {}
    with _edit_rig(rig) as bones:
        for name, transform in transforms.items():
            bone = bones[name]
            if bone.use_connect or bone.use_deform:
                raise ValueError(f"侧边控件骨骼不能连接或参与变形：{name}")
            length = bone.length
            frame = transform @ bone.matrix
            bone.head = frame.translation
            bone.tail = bone.head + frame.to_3x3().col[1].normalized() * length
            bone.align_roll(frame.to_3x3().col[2])
        for name, (axis, gain) in slide_gains.items():
            bone = bones[name]
            # Parent scaling fits the display travel while the slider
            # keeps its original local channel, limits and drivers.
            helper = bones.new(f"侧边行程 · {name}")
            helper.parent = bone.parent
            helper.head = bone.head
            helper.tail = bone.tail
            helper.align_roll(bone.matrix.to_3x3().col[2])
            helper.use_deform = False
            bone.parent = helper
            display_parents[helper.name] = (axis, gain)
    for name, (axis, gain) in display_parents.items():
        helper = rig.pose.bones[name]
        helper.scale[axis] = gain
        assign_hidden_collection(rig, helper.bone)
    layer.update()


def _widget(root, pose, track, center, width, height, *, stops=1, pitch=0.0, horizontal=False):
    points = [(-width / 2, -height / 2), (width / 2, -height / 2), (width / 2, height / 2), (-width / 2, height / 2)]
    edges = [(0, 1), (1, 2), (2, 3), (3, 0)]
    for i in range(1, stops):
        divider = (i - stops / 2) * pitch
        line = ((divider, -height / 2), (divider, height / 2)) if horizontal else (
            (-width / 2, divider), (width / 2, divider))
        edges.append((len(points), len(points) + 1))
        points.extend(line)
    pose.custom_shape_translation = (0, 0, 0)
    pose.custom_shape_rotation_euler = (0, 0, 0)
    pose.custom_shape_scale_xyz = (1, 1, 1)
    pose.use_custom_shape_bone_size = False
    pose.custom_shape_wire_width = 1.5
    inverse = _frame(pose).inverted_safe()
    vertices = [inverse @ (center + Vector((x, 0, z))) for x, z in points]
    pose.custom_shape = _make_slider_widget(root, f"侧边控形 · {pose.name}", track, vertices, edges)


def _selector_color(pose, *, rail):
    pose.color.palette = "CUSTOM"
    if rail:
        pose.color.custom.normal = (.64, .55, .74)
        pose.color.custom.select = (.71, .63, .81)
        pose.color.custom.active = (.75, .67, .85)
    else:
        pose.color.custom.normal = (.98, .73, 1.0)
        pose.color.custom.select = (1.0, .78, .34)
        pose.color.custom.active = (1.0, .9, .44)


def arrange(root, rig, objects, track, species):
    layer = cast(bpy.types.ViewLayer, bpy.context.view_layer)
    layer.update()
    selectors = {s.handle.name: s for s in _selectors(rig)}
    if not selectors:
        return
    head, silhouette = _silhouette(rig, objects, species)
    placements = tuple(_placements(selectors, species, head, silhouette))
    _move(rig, placements, layer)
    if species == "wandering_trader":
        # The former horizontal controls inherit a different scale after
        # rotation. Fit their travel using the evaluated vertical axis.
        for s, _, _, height in placements:
            if s.turn and (parent := s.handle.parent) and parent.name.startswith("侧边行程 · "):
                direction = s.handle.matrix.to_3x3().col[s.axis]
                travel = abs(direction.z) * (s.limits[1] - s.limits[0])
                parent.scale[s.axis] *= height * (s.stops - 1) / (s.stops * travel)
        layer.update()
    for s, center, w, h in placements:
        actual_direction = s.handle.matrix.to_3x3().col[s.axis]
        rest_offset = s.handle.location[s.axis] - sum(s.limits) / 2
        handle_center = center + actual_direction * rest_offset
        # Share exact depth even if an old authored control was ahead of its rail.
        handle_center.y = 0
        longitudinal = w if s.horizontal else h
        travel = abs(actual_direction.x if s.horizontal else actual_direction.z) * (s.limits[1] - s.limits[0])
        pitch = travel / (s.stops - 1)
        _widget(root, s.rail, track, center, w, h, stops=s.stops, pitch=pitch, horizontal=s.horizontal)
        grip = min(pitch * .72, longitudinal * .72 / s.stops, (longitudinal - travel) * .88)
        dimensions = (grip, h * .72) if s.horizontal else (w * .72, grip)
        _widget(root, s.handle, track, handle_center, *dimensions)
        _selector_color(s.rail, rail=True)
        _selector_color(s.handle, rail=False)
