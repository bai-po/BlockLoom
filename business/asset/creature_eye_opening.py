"""Expand the existing eye windows without moving the pupil or the back of the head."""

import json

import bmesh
from mathutils import Vector

from ..eye_opening import add_lift, enable_lift, split_border
from . import creature_head_squish, creature_native_eyes
from .creature_controls import _RED_EYE_PROP
from .creature_eye_regions import _INTEGRATED, _PART, _PROFILE
from .creature_parts import MESH_SIGNATURE, mesh_signature

# Amounts from the approved humanoid and villager heads, in texture pixels.
_ROW = 0.12708333
_SEAM = 0.024
SKELETON_EYES = frozenset(
    prefix + species
    for prefix in ("", "baby_")
    for species in ("skeleton", "wither_skeleton", "stray", "bogged", "parched")
)


def _layout(face, rig, profile, independent):
    mesh = face.data
    keys = mesh.shape_keys
    basis = keys.reference_key.data
    x, z = profile["projection_affine"]
    pixel = 1 / abs(z[1])
    projected = [(x[0] * p.co.x + x[1] * p.co.z + x[2],
                  z[0] * p.co.x + z[1] * p.co.z + z[2]) for p in basis]
    # Legacy pigmen use two mirrored atlases; the witch has an offset origin.
    # Side is defined in rig space, not by the order of windows in the atlas.
    to_rig = creature_head_squish._to_rig_matrix(face, rig)
    pupils = {i for k in keys.key_blocks if k.name == "缩小眼睛" or k.name.startswith("瞳孔行程 · ")
              for i, p in enumerate(k.data) if (p.co - basis[i].co).length_squared > 1e-12}
    blink = {i for k in keys.key_blocks if k.name.startswith(("闭左", "闭右"))
             for i, p in enumerate(k.data) if (p.co - basis[i].co).length_squared > 1e-12}
    front = min(basis[i].co.y for i in blink)
    # Blender can truncate "#眼皮" when appending another baby zombie villager.
    # The moving lid and its stationary border share a material slot.
    lid_slots = {p.material_index for p in mesh.polygons if not blink.isdisjoint(p.vertices)} if independent else set()
    # Only the front skin, lids, and short recess walls can move. A full-width
    # backing shared with the rest of the face must remain stationary.
    faces = []
    for poly in mesh.polygons:
        ids = tuple(poly.vertices)
        if pupils.intersection(ids) or any(abs(basis[i].co.y - front) > pixel * .05 for i in ids):
            continue
        # Illagers have a separate white cut to exactly the neutral window.
        # A full skin backing on villagers extends well beyond the window.
        if independent and poly.material_index not in lid_slots and not all(
            any(left - _SEAM <= u <= right + _SEAM and top - _SEAM <= v <= bottom + _SEAM
                for left, top, right, bottom in profile["eyes"])
            for u, v in (projected[i] for i in ids)
        ):
            continue
        faces.append((poly.index, ids))
    selected, offsets = set(), {}
    for j, (left, top, right, bottom) in enumerate(profile["eyes"]):
        if "pupil_pixels" in profile and profile["pupil_pixels"][j] is None:
            continue
        center = (left + right) * .5
        x_local = (center - x[2]) / x[0]
        side = "L" if (to_rig @ Vector((x_local, 0, 0))).x > 0 else "R"
        move = offsets[side] = {}
        for index, ids in faces:
            if not all(left - _SEAM <= projected[i][0] <= right + _SEAM for i in ids):
                continue
            selected.add(index)
            for i in ids:
                v = projected[i][1]
                if top - .999 < v <= top + _SEAM:
                    rise = (.079 if independent else .078) * min(1, 1 + v - top)
                elif bottom - _SEAM <= v < bottom + .999:
                    rise = -.024 * min(1, 1 + bottom - v)
                else:
                    continue
                move[i] = Vector((0, 0, pixel * rise / _ROW))
    return selected, offsets, front, pixel


def _open_face(face, rig, independent, *, socket_lids):
    profile = json.loads(face[_PROFILE])
    refresh = MESH_SIGNATURE in face and face[MESH_SIGNATURE] == mesh_signature(face.data)
    selected, offsets, front, pixel = _layout(face, rig, profile, independent)
    if split_border(face, selected, set().union(*offsets.values())):
        _, offsets, front, pixel = _layout(face, rig, profile, independent)
    if all(right - left == 1 for left, _, right, _ in profile["eyes"]):
        _single_pixel_edges(face.data, offsets, pixel)
    for side, delta in offsets.items():
        # The two original pigman layers have no native-skin switch.
        add_lift(face, rig, side, delta, controlled=_RED_EYE_PROP in rig)
    if socket_lids and profile.get("native_eye_cavity"):
        _fit_socket_lids(face.data, pixel)
    if refresh:
        face[MESH_SIGNATURE] = mesh_signature(face.data)
    return front, pixel


def _cover_point(anchor, center, basis, shape, pixel, upper):
    # Sit behind the rotating brow but in front of the recessed eye.
    depth = .004 * pixel
    if upper:
        # The top stays level across the entire blink / open range.
        dz = center[shape].z - center[basis].z
        return anchor[basis] + Vector((0, depth, 1.65 * pixel + dz))
    # At +/-30 degrees of brow tilt plus the native 13-degree lid tilt,
    # continue the *same* line under the side walls. Clamping X makes a notch.
    return center[shape].lerp(anchor[shape], 1.68) + Vector((0, depth, 0))


def _fit_socket_lids(mesh, pixel):
    """Bridge the rotating brow and the independent lid without moving the eye corners."""
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        surfaces = bm.faces.layers.float.get("BP_BrowSurface")
        shapes = bm.verts.layers.shape
        basis = shapes.get(mesh.shape_keys.reference_key.name)
        if surfaces is None or basis is None:
            raise ValueError("骷髅缺少眉片标记或基础形态：" + mesh.name)
        for side in ("L", "R"):
            height = shapes.get(side + "·眉高微调")
            if height is None:
                raise ValueError("骷髅缺少眉高形态：" + mesh.name)
            brow = [f for f in bm.faces if f[surfaces] and
                    all(abs(v[height].z - v[basis].z) > 1e-6 for v in f.verts)]
            points = {v for f in brow for v in f.verts}
            if not points:
                raise ValueError("骷髅缺少原生眉片：" + mesh.name)
            low = min(v[basis].z for v in points)
            bottom = [v for v in points if v[basis].z < low + .01 * pixel]
            strip = [f for f in brow if not set(f.verts).isdisjoint(bottom)]
            if len(bottom) != 3 or len(strip) != 2:
                raise ValueError("骷髅上眼皮列不完整：" + mesh.name)
            # Reuse the native lid UV, vertex groups and blink. A narrow sheet
            # behind the brow overlaps the stationary lid even at full lift.
            copies = {}
            center = sorted(bottom, key=lambda p: p.co.x)[1]
            for v in sorted({v for f in strip for v in f.verts}, key=lambda p: p.index):
                anchor = min(bottom, key=lambda p: abs(p[basis].x - v[basis].x))
                upper = v not in bottom
                rest = _cover_point(anchor, center, basis, basis, pixel, upper)
                new = copies[v] = bm.verts.new(rest, v)
                for shape in shapes.values():
                    new[shape] = _cover_point(anchor, center, basis, shape, pixel, upper)
            for f in strip:
                lid = bm.faces.new([copies[v] for v in f.verts], f)
                lid[surfaces] = 0
                for dst, src in zip(lid.loops, f.loops, strict=True):
                    dst.copy_from(src)
        bm.to_mesh(mesh)
        mesh.update()
    finally:
        bm.free()


def _single_pixel_edges(mesh, offsets, pixel):
    """Piglins have a skin-coloured socket and a single bright pixel, with no white behind it.

    Unfold two narrow bands from that pixel's top and bottom edges. The old
    gaze geometry stays intact. Copy its UV, emission mask, weights and gaze
    keys so the bands cannot detach when the animator looks to the side.
    """
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        small = bm.verts.layers.shape.get("缩小眼睛")
        if small is None:
            raise ValueError("单像素眼缺少瞳孔控制：" + mesh.name)
        eyes = {v for v in bm.verts if (v[small] - v.co).length_squared > 1e-12}
        borders = [loop for face in bm.faces if all(v in eyes for v in face.verts)
                   for loop in face.loops if loop.edge.is_boundary
                   and abs(loop.vert.co.z - loop.link_loop_next.vert.co.z) < pixel * .001]
        if len(borders) != 2 * len(offsets):
            raise ValueError("单像素眼的上下边缘不完整：" + mesh.name)
        additions = []
        for loop in borders:
            a, b = loop.vert, loop.link_loop_next.vert
            side = "L" if a.co.x + b.co.x > 0 else "R"
            top = a.co.z > loop.face.calc_center_median().z
            delta = Vector((0, 0, pixel * (.078 if top else -.024) / _ROW))
            outer_a, outer_b = (bm.verts.new(v.co, v) for v in (a, b))
            # The original lids also fold flat at rest. This keeps the
            # unanimated asset and the native-skin view pixel-identical.
            rim = bm.faces.new((b, a, outer_a, outer_b), loop.face)
            for target, source in zip(rim.loops, (loop.link_loop_next, loop, loop, loop.link_loop_next), strict=True):
                target.copy_from(source)
            additions.extend(((side, outer_a, delta), (side, outer_b, delta)))
        bm.verts.index_update()
        for side, vertex, delta in additions:
            offsets[side][vertex.index] = delta
        bm.to_mesh(mesh)
        mesh.update()
    finally:
        bm.free()


def _bind_lids(root, rig, lids, face, front, pixel, track):
    # The independent patches used to have an Armature modifier but no vertex
    # weights. Their material also read post-deformation Object coordinates.
    # Match the socket at the side seam and keep a tiny overlap depth bias.
    for obj in lids:
        mesh = obj.data
        if len(mesh.vertices) != 4 or not any(m.type == "ARMATURE" and m.object == rig for m in obj.modifiers):
            raise ValueError("眼睑覆盖网格与当前骨架不匹配：" + obj.name)
        weight = obj.vertex_groups.get("头") or obj.vertex_groups.new(name="头")
        weight.add([v.index for v in mesh.vertices], 1, "REPLACE")
        to_lid = (creature_head_squish._to_rig_matrix(obj, rig).inverted() @
                  creature_head_squish._to_rig_matrix(face, rig))
        depth = (to_lid @ Vector((0, front - pixel / 2048, 0))).y
        for points in (mesh.vertices, *(k.data for k in mesh.shape_keys.key_blocks)):
            for p in points:
                p.co.y = depth
        mesh.update()
        creature_native_eyes._freeze_eyes(obj, rig)
    creature_head_squish.bind(root, rig, lids, track)


def _separate_overlay(obj, face, rig, front, pixel):
    # Both zombie villager overlays sit just 0.0001 pixels above the face.
    # At equal depth EEVEE can draw the black RGB of a fully transparent
    # layer over the skin. Keep the layer, its UVs and its clothing drivers.
    to_face = (creature_head_squish._to_rig_matrix(face, rig).inverted() @
               creature_head_squish._to_rig_matrix(obj, rig))
    depths = [(to_face @ v.co).y for v in obj.data.vertices]
    if depths and max(abs(y - front) for y in depths) < pixel / 512:
        delta = Vector((0, front - pixel / 256 - max(depths), 0))
        obj.location += obj.matrix_basis.to_3x3() @ (to_face.to_3x3().inverted() @ delta)


def _brow(obj, rig):
    keys = obj.data.shape_keys
    base = keys.reference_key.data
    creature_native_eyes._freeze_eyes(obj, rig)
    for side, name in (("L", "闭左"), ("R", "闭右")):
        close = keys.key_blocks[name].data
        # Retain each brow's own falloff, including the split angled brows.
        offsets = {i: Vector((0, 0, (p.co.z - close[i].co.z) * (.083 / _ROW)))
                   for i, p in enumerate(base) if p.co.z - close[i].co.z > 1e-6}
        if offsets:
            add_lift(obj, rig, side, offsets, controlled=True)


def ensure(root, rig, track):
    """Only run on private, newly appended meshes inside the import transaction."""
    meshes = [o for o in root.all_objects if o.type == "MESH"]
    faces = [o for o in meshes if o.get(_PART) in _INTEGRATED]
    if not faces:
        return
    lids = [o for o in meshes if o.get(_PART, "").startswith("head/independent_lid/")]
    enable_lift(rig)
    socket_lids = root.get("blockloom_creature_key") in SKELETON_EYES
    for face in faces:
        front, pixel = _open_face(face, rig, bool(lids), socket_lids=socket_lids)
        if lids:
            _bind_lids(root, rig, lids, face, front, pixel, track)
            for obj in meshes:
                if obj.get(_PART) == "head/overlay_occlusion":
                    _separate_overlay(obj, face, rig, front, pixel)
    for obj in meshes:
        if obj.get(_PART, "").startswith("head/native_brow/"):
            _brow(obj, rig)
