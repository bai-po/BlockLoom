"""Translate a wrist drag into the original BaiPo arm control's location.

The rig still evaluates IK first, then forearm FK. Only a translation gesture
needs the inverse mapping. No frame callbacks, auxiliary IK or new key channels.
"""

import math

from mathutils import Matrix, Vector

CTRL = "胳膊控制器"
TIP = "手端IK"


def supports(rig, bone):
    """Recognize a fitted wrist, leaving other rigs and old projects alone."""
    if (
        rig is None
        or rig.type != "ARMATURE"
        or bone is None
        or bone.name not in ("L." + CTRL, "R." + CTRL)
    ):
        return False
    bones = rig.pose.bones
    side = bone.name[:2]
    tip = bones.get(side + TIP)
    wrist = bones.get(side + "手腕")
    if (
        tip is None
        or wrist is None
        or bones.get(bone.name) != bone
        or bone.custom_shape_transform != tip
        or tip.parent != wrist
        or tip.bone.use_deform
    ):
        return False
    if not all(
        side + name in bones
        for name in ("大臂", "小臂", "大臂-IK", "小臂-IK", "胳膊IK-朝向")
    ):
        return False
    lower = bones[side + "小臂-IK"]
    return lower.parent == bones[side + "大臂-IK"] and any(
        c.type == "IK" and c.target == rig and c.subtarget == bone.name
        for c in lower.constraints
    )


class HandMove:
    """One gesture. All geometry is cached at invocation in the upper arm's rest space."""

    def __init__(self, rig, side, context):
        self.rig = rig
        self.context = context
        bones = rig.pose.bones
        self.t = bones[side + CTRL]
        self.tip = bones[side + TIP]
        self.f = bones[side + "小臂"]
        arm = bones[side + "大臂"]
        pole = bones[side + "胳膊IK-朝向"]
        self.original = self.t.location.copy()
        self.start = self.world()
        self.bad = False
        self.evals = 0
        self.projected = False
        arm_to_pose = arm.matrix @ arm.bone.matrix_local.inverted()
        pose_to_arm = arm_to_pose.inverted()
        self.shoulder = pose_to_arm @ arm.head
        self.world_to_arm = pose_to_arm @ rig.matrix_world.inverted()
        self.arm_to_input = self.t.matrix_basis @ self.t.matrix.inverted() @ arm_to_pose
        self.input_to_arm = self.arm_to_input.inverted()
        self.pivot = (pose_to_arm.to_3x3() @ (pole.head - self.t.head)).normalized()
        if side == "R.":
            self.pivot.negate()

        # Use the IK rest triangle, including its pre-bent elbow. The short
        # forearms of some creatures and each side's authored bend can differ.
        upper = bones[side + "大臂-IK"].bone
        lower = bones[side + "小臂-IK"].bone
        self.upper = upper.length
        self.lower = lower.length
        self.span = (lower.tail_local - upper.head_local).length
        self.base = (pose_to_arm @ self.t.head - self.shoulder).length
        # FK adds the rotated forearm minus its rest vector to the IK reach.
        # Measure it in the authored IK triangle, including roll: on snow
        # golems a large part of the FK displacement is outside that plane.
        axis = (lower.tail_local - lower.head_local).normalized()
        normal = axis.cross(upper.tail_local - upper.head_local).normalized()
        transverse = normal.cross(axis)
        forearm = Vector((0, self.f.bone.length, 0))
        offset = self.f.bone.matrix_local.to_3x3() @ (
            self.f.matrix_basis.to_quaternion() @ forearm - forearm
        )
        self.dx = offset.dot(axis)
        self.dy = offset.dot(transverse)
        self.dz = offset.dot(normal)
        self.bend = offset.length
        self.low = abs(self.upper - self.lower) + self.span * 1e-6
        self.high = self.span
        # The FK wrist can have two IK solutions. At a reach extremum the
        # included angle of the IK links equals the rotated link's phase mod pi.
        # Keep the monotonic interval containing the original elbow.
        phase = math.atan2(self.dy, self.lower + self.dx) % math.pi
        limit = math.sqrt(
            max(
                0,
                self.upper**2
                + self.lower**2
                + 2 * self.upper * self.lower * math.cos(phase),
            )
        )
        if self.low < limit < self.high:
            if self.base >= limit:
                self.low = limit
            else:
                self.high = limit
        self.stretch = self.high == self.span and (
            self.base >= self.span - 1e-6
            or math.hypot(*self._profile(self.low))
            <= math.hypot(*self._profile(self.span))
        )
        start_dir = (pose_to_arm @ self.t.head - self.shoulder).normalized()
        radial = start_dir - self.pivot * start_dir.dot(self.pivot)
        self.radial_sign = math.copysign(
            1.0, (self.world_to_arm @ self.start - self.shoulder).dot(radial)
        )

    def world(self):
        return self.rig.matrix_world @ self.tip.head

    def _set_location(self, loc):
        self.t.location = loc
        self.context.view_layer.update()
        self.evals += 1
        return self.world()

    def undo(self):
        self._set_location(self.original)

    def _profile(self, radius):
        """Wrist components along and perpendicular to the raw IK target."""
        cosine = (radius * radius + self.lower**2 - self.upper**2) / (
            2 * radius * self.lower
        )
        cosine = max(-1.0, min(1.0, cosine))
        sine = math.sqrt(max(0.0, 1 - cosine * cosine))
        return (
            radius + self.dx * cosine + self.dy * sine,
            self.dy * cosine - self.dx * sine,
            self.dz,
        )

    def _estimate(self, world):
        self.projected = False
        vec = self.world_to_arm @ world - self.shoulder
        if abs(self.bend) < 1e-6:
            return self.arm_to_input @ (self.shoulder + vec)
        length = vec.length
        pole = self.pivot
        height = vec.dot(pole)
        perp = vec - pole * height
        if perp.length < 1e-7 or pole.length < 1e-7:
            self.projected = True
            return self.t.location.copy()
        perp.normalize()
        left, right = self.low, self.high

        def distance(r):
            return math.hypot(*self._profile(r))

        near, far = distance(left), distance(right)
        if self.stretch and far > 1e-7 and length >= far:
            factor = length / far
            radius = self.span * factor
            along, across, normal = self._profile(self.span)
            along *= factor
            across *= factor
            normal *= factor
        else:
            # Stay on the same side of the extremum even if the requested
            # position is reachable by flipping the elbow to the other side.
            if (near - length) * (far - length) > 0:
                radius = left if abs(near - length) < abs(far - length) else right
                self.projected = True
                height *= distance(radius) / max(length, 1e-7)
            else:
                for _ in range(24):
                    mid = (left + right) * 0.5
                    if (distance(mid) - length) * (near - length) <= 0:
                        right = mid
                    else:
                        left = mid
                radius = (left + right) * 0.5
            along, across, normal = self._profile(radius)
        # h = along * sin(theta) + normal * cos(theta), where theta is
        # the control's tilt towards the pole. Select the starting root.
        tilt_sq = along * along + normal * normal
        if tilt_sq <= height * height + 1e-10 or radius < self.span * 0.02:
            self.projected = True
            return self.t.location.copy()
        radial = self.radial_sign * math.sqrt(tilt_sq - height * height)
        dp = (along * height - normal * radial) / tilt_sq
        c = (normal * height + along * radial) / tilt_sq
        if c < 1e-7:
            self.projected = True
            return self.t.location.copy()
        phi = math.atan2(across, radial)
        direction = pole * dp + c * (
            perp * math.cos(phi) - pole.cross(perp) * math.sin(phi)
        )
        return self.arm_to_input @ (self.shoulder + direction * radius)

    def move(self, target):
        """Return residual distance in world units. Only write the original IK input."""
        self.evals = 0
        self.bad = False
        current = self.t.location.copy()
        here = self.world()
        if (target - self.start).length < 1e-7:
            self.undo()
            return (self.world() - target).length
        if (here - target).length < 1e-6:
            return (here - target).length
        guess = self._estimate(target)
        point = self._set_location(guess)
        err = target - point
        best = (err.length, guess.copy())
        if best[0] > 0.00010 and not self.projected:
            # Refine only when the evaluated rig (e.g. stretch or additional
            # native constraints) differs appreciably from the planar estimate.
            step = self.span / 6000
            for _ in range(3):
                cols = []
                for i in range(3):
                    sample = guess.copy()
                    sample[i] += step
                    cols.append((self._set_location(sample) - point) / step)
                jac = Matrix(cols).transposed()
                if abs(jac.determinant()) < 1e-8:
                    break
                dv = jac.inverted() @ err
                if dv.length > self.span * 0.12:
                    dv *= self.span * 0.12 / dv.length
                guess += dv
                radius = (self.input_to_arm @ guess - self.shoulder).length
                if radius < self.low - 1e-6 or (
                    not self.stretch and radius > self.high + 1e-6
                ):
                    break
                point = self._set_location(guess)
                err = target - point
                if err.length < best[0]:
                    best = (err.length, guess.copy())
                if best[0] < 0.00005:
                    break
        if (target - here).length < best[0]:
            best = ((target - here).length, current)
        if (best[1] - self.t.location).length > 1e-7:
            self._set_location(best[1])
        self.bad = best[0] > 0.0005
        return best[0]
