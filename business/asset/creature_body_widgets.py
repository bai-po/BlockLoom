"""Fit the standard Bai-Po creature widgets in armature space on import."""

import bpy
from mathutils import Matrix, Vector

from .creature_head_squish import _to_rig_matrix

# Bai-Po 2.4.18 widget bounds relative to the unarmored torso. X and Y
# centers are relative to the torso center, Z starts at the bottom edge.
# Sizes are fractions of the corresponding torso dimension.
_TORSO_LAYOUT = {
    "上身": ((0, -.358713, .201692), (.351862, .072133, .127176)),
    "肚": ((0, 0, .500881), (1.045093, 1.055650, .024945)),
    "胸口": ((0, 0, .914811), (1.145639, 1.114977, .105121)),
    "下半身": ((0, 0, .059261), (1.005702, 1.022780, .088557)),
    "l.下盘": ((.252719, 0, -.001992), (.476539, 1.163498, .020629)),
    "r.下盘": ((-.252719, 0, -.001992), (.476539, 1.163498, .020629)),
}
_HEAD_RING_DROP = .0045  # Fraction of head width below the face's bottom edge.
_FOOT_RING_LIFT = .029  # Fraction of torso width above the base of the leg.


def _bounds(points):
    coordinates = tuple(zip(*points))
    return Vector(tuple(map(min, coordinates))), Vector(tuple(map(max, coordinates)))


def _fit_widget(pose, *, center=None, size=None, height=0.0):
    if pose is None or pose.custom_shape is None:
        return
    mesh = pose.custom_shape.data
    if not isinstance(mesh, bpy.types.Mesh) or not mesh.vertices:
        return
    owner = pose.custom_shape_transform or pose
    unit = pose.bone.length if pose.use_custom_shape_bone_size else 1.0
    frame = (owner.matrix @ Matrix.Translation(pose.custom_shape_translation)
             @ pose.custom_shape_rotation_euler.to_matrix().to_4x4())

    def widget_bounds():
        transform = frame @ Matrix.Diagonal((*[unit * s for s in pose.custom_shape_scale_xyz], 1))
        return _bounds(transform @ vertex.co for vertex in mesh.vertices)

    lo, hi = widget_bounds()
    if size is not None:
        extent = hi - lo
        # These widgets have armature-aligned display axes, even though the
        # torso, hip and upper-body bones map local axes differently.
        scale = pose.custom_shape_scale_xyz.copy()
        for local, direction in enumerate(frame.to_3x3().col):
            axis = max(range(3), key=lambda index: abs(direction[index]))
            if extent[axis] > 1e-6:
                scale[local] *= size[axis] / extent[axis]
        pose.custom_shape_scale_xyz = scale
        lo, hi = widget_bounds()

    current = (lo + hi) / 2
    offset = center - current if center is not None else Vector((0, 0, height - current.z))
    pose.custom_shape_translation += owner.matrix.to_3x3().inverted() @ offset


def align(rig, objects):
    """Keep the creature's native pose and adapt its widgets to its proportions."""
    if rig.get("oxal_humanoid_rig_fit1") != "baipo-2.4.0-native-part-bounds":
        return
    parts = {obj.get("oxal_humanoid_part"): obj for obj in objects if obj.type == "MESH"}
    body = parts.get("base/body")
    if body is None:
        return

    def part_bounds(obj):
        transform = _to_rig_matrix(obj, rig)
        return _bounds(transform @ Vector(point) for point in obj.bound_box)

    low, high = part_bounds(body)
    size = high - low
    if min(size.x, size.y, size.z) <= 1e-6:
        return
    origin = Vector(((low.x + high.x) / 2, (low.y + high.y) / 2, low.z))
    poses = rig.pose.bones
    for name, (center, extent) in _TORSO_LAYOUT.items():
        _fit_widget(poses.get(name), center=origin + Vector(center) * size, size=Vector(extent) * size)

    # The face and arm widgets are already fitted to the creature's eyes
    # and arm segments. Match the vertical clearances at the head and feet.
    if head := parts.get("base/head"):
        low, high = part_bounds(head)
        _fit_widget(poses.get("头"), height=low.z - (high.x - low.x) * _HEAD_RING_DROP)
    for side, part in (("L", "base/left_leg"), ("R", "base/right_leg")):
        if leg := parts.get(part):
            low, _ = part_bounds(leg)
            _fit_widget(poses.get(f"{side}.脚控制器"), height=low.z + size.x * _FOOT_RING_LIFT)
