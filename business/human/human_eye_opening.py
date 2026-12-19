"""Build the two positive lid keys on the newly appended Baipo head."""

from mathutils import Vector

from ..eye_opening import add_lift, enable_lift, split_border

# One texel in the native head's rig space. Fade through one surrounding
# row so the distant edges of the brow and lower skin stay in place.
_ROW = 0.13503
_SEAM = 0.003


def _layout(mesh, to_rig):
    points = [to_rig @ p.co for p in mesh.shape_keys.reference_key.data]
    up = to_rig.to_3x3().inverted() @ Vector((0, 0, 1))
    variants = mesh.attributes["V3_HeadVariant"].data
    roles = mesh.attributes["BP_EyeSpriteFace"].data
    # T7 is a raw skin. Only T0–T6 have actual eye windows and lids.
    slots = [[] for _ in range(7)]
    owners = {}
    shell = set()
    for face in mesh.polygons:
        slot = variants[face.index].value
        ids = tuple(face.vertices)
        # Some lids end just short of one row from the common chin seam.
        # Never displace vertices that also belong to another head variant.
        shell.update(i for i in ids if owners.setdefault(i, slot) != slot)
        if 0 <= slot < len(slots):
            slots[slot].append((face.index, roles[face.index].value, ids))

    selected = set()
    offsets = {"L": {}, "R": {}}
    for slot, faces in enumerate(slots):
        for side, sign in (("L", 1), ("R", -1)):
            # The sprite masks distinguish window (±2), pupil (±1) and
            # raw-skin expression carriers (±3) even after key consolidation.
            window = [points[i] for _, role, ids in faces if role == 2 * sign for i in ids]
            if not window:
                raise ValueError(f"T{slot} 缺少 {side} 眼孔")
            left = min(p.x for p in window) - _SEAM
            right = max(p.x for p in window) + _SEAM
            depth = max(p.y for p in window)
            bottom = min(p.z for p in window)
            # The backing slightly overlaps the lower lid along the seam.
            low = max(p.z for p in window if p.z < bottom + _SEAM)
            high = max(p.z for p in window)
            for index, role, ids in faces:
                if role not in (0, 2 * sign):
                    continue
                # Include the lid sheets (up to 0.00149 behind the backing)
                # while excluding the separate outer shell and side strips.
                if not all(left <= points[i].x <= right and -0.003 < points[i].y - depth < 0.00175 for i in ids):
                    continue
                selected.add(index)
                for i in ids:
                    if i in shell:
                        continue
                    z = points[i].z
                    if high - _SEAM <= z < high + _ROW - 0.0001:
                        offsets[side][i] = up * (0.085 * min(1, 1 - (z - high) / _ROW))
                    elif low - _ROW + 0.0001 < z <= low + _SEAM:
                        offsets[side][i] = up * (-0.055 * min(1, 1 - (low - z) / _ROW))
    return selected, offsets


def install(objects, rig):
    """Only called inside HumanTool's new-instance transaction, including migration."""
    head, = [o for o in objects if o.type == "MESH" and "V3_HeadVariant" in o.data.attributes]
    to_rig = rig.matrix_world.inverted() @ head.matrix_world
    selected, offsets = _layout(head.data, to_rig)
    split_border(head, selected, offsets["L"].keys() | offsets["R"].keys())
    # Splitting the eye border can renumber every vertex and face.
    _, offsets = _layout(head.data, to_rig)
    enable_lift(rig)
    for side, delta in offsets.items():
        add_lift(head, rig, side, delta)
