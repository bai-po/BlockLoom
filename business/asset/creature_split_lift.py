"""Open the inset eye sockets of newly imported native creatures."""

import re

from mathutils import Vector

from ..eye_opening import add_lift, enable_lift, split_border
from .creature_head_squish import _to_rig_matrix
from .creature_parts import MESH_SIGNATURE, mesh_signature

# Authored socket widths in skin pixels. Snow golem pixels are smaller.
_COLUMNS = {"iron_golem": 2, "snow_golem": 1, "copper_golem": 2,
            "creaking": 3, "allay": 1, "vex": 2}


def has_split_sockets(root):
    return root.get("blockloom_creature_key") in _COLUMNS


def _points(obj, rig):
    matrix = _to_rig_matrix(obj, rig)
    return [matrix @ v.co for v in obj.data.vertices]


def _span(socket, rig, species):
    points = _points(socket, rig)
    left, right = min(p.x for p in points), max(p.x for p in points)
    pixel = (right - left) / _COLUMNS[species]
    return left, right, max(p.z for p in points), min(p.y for p in points), pixel


def _forehead(head, rig, spans):
    """Detach only the moving edges of the texel row above each socket."""
    mesh = head.data

    def strips():
        points = _points(head, rig)
        faces, weights = set(), {}
        for side, (left, right, top, front, pixel) in spans.items():
            eps = pixel * .001
            row = {i for i, p in enumerate(points)
                   if left - eps <= p.x <= right + eps and abs(p.y - front) < eps
                   and top - eps <= p.z <= top + pixel + eps}
            above = [f for f in mesh.polygons if row.issuperset(f.vertices)]
            faces.update(f.index for f in above)
            # Keep the lattice cuts in order. The stationary side of the
            # corner has the same coordinates, but belongs to a different face.
            weights[side] = {i: 1 - max(0, points[i].z - top) / pixel
                             for f in above for i in f.vertices if points[i].z < top + pixel - eps}
        return faces, weights

    faces, weights = strips()
    refresh = MESH_SIGNATURE in head and head[MESH_SIGNATURE] == mesh_signature(mesh)
    if split_border(head, faces, set().union(*weights.values())):
        _, weights = strips()
        if refresh:
            head[MESH_SIGNATURE] = mesh_signature(mesh)
    return weights


def _link_third_lid(rig, control, limit):
    # Match the native additive blink before clamping the independent adjustment.
    paired = next(c for c in rig.pose.bones["L.眼皮"].constraints
                  if c.type == "TRANSFORM" and c.target == rig and c.subtarget == "双眼 · 眨眼")
    limit.max_z = -limit.min_z
    constraints = control.constraints
    link = constraints.copy(paired)
    link.to_min_z, link.to_max_z = limit.min_z, limit.max_z
    constraints.move(constraints.find(link.name), constraints.find(limit.name))


def _open_socket(objects, head, rig, species, side, span, weights, track):
    third = side == "第三眼"
    eye = side if third else f"{side}.眼睛"
    channel = "第三眼皮" if third else f"{side}.眼皮"
    control = rig.pose.bones[channel]
    limit = next(c for c in control.constraints if c.type == "LIMIT_LOCATION")
    if third:
        _link_third_lid(rig, control, limit)
    socket = objects["眼窝 · " + eye]
    floor = objects["眼底 · " + eye]
    lid = objects["眼睑 · " + eye]
    _, _, top, _, pixel = span
    margin = pixel * 0.001
    lift = pixel * 0.56

    def move(obj, factors):
        mesh = obj.data
        if mesh.users > 1 and any(o != obj and o.data == mesh for o in objects.values()):
            raise ValueError("分体眼网格不是独立实例：" + obj.name)
        refresh = MESH_SIGNATURE in obj and obj[MESH_SIGNATURE] == mesh_signature(mesh)
        new_keys = mesh.shape_keys is None
        delta = _to_rig_matrix(obj, rig).to_3x3().inverted() @ Vector((0, 0, lift))
        offsets = {i: delta * w for i, w in enumerate(factors) if w > 0}
        add_lift(obj, rig, side, offsets, controlled=True, channel=channel, travel=limit.max_z)
        if new_keys:
            track(mesh.shape_keys)
        if refresh:
            obj[MESH_SIGNATURE] = mesh_signature(mesh)

    move(head, (weights.get(v.index, 0) for v in head.data.vertices))
    for obj in (socket, floor):
        move(obj, (float(abs(p.z - top) < margin) for p in _points(obj, rig)))
    move(lid, (1 for _ in lid.data.vertices))
    if species in {"iron_golem", "copper_golem", "vex"}:
        brow = objects[f"面部 · {side}.眉毛"]
        move(brow, (1 for _ in brow.data.vertices))


def ensure(root, rig, track):
    """Extend only the split rigs from the native creature collection."""
    species = root.get("blockloom_creature_key")
    if not has_split_sockets(root):
        return
    objects = {re.sub(r"\.\d+$", "", o.name): o for o in root.all_objects if o.type == "MESH"}
    suffix = " · look_at" if species == "allay" else " · head"
    head, = (obj for name, obj in objects.items() if name.endswith(suffix))
    if any(o != head and o.data == head.data for o in objects.values()):
        raise ValueError("分体眼网格不是独立实例：" + head.name)
    enable_lift(rig)
    sockets = {side: objects[f"眼窝 · {side}.眼睛"] for side in ("L", "R")}
    if species == "creaking":
        sockets["第三眼"] = objects["眼窝 · 第三眼"]
    spans = {side: _span(socket, rig, species) for side, socket in sockets.items()}
    for side, weights in _forehead(head, rig, spans).items():
        _open_socket(objects, head, rig, species, side, spans[side], weights, track)
