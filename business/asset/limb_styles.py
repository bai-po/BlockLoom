"""Limb silhouettes shared by the character controls and the asset library."""

from typing import Any, cast

from mathutils import Matrix

STYLE = "blockloom_limb_style"
STYLE_LABELS = ("弯曲", "直角", "分段方块")
STYLE_IDS = ("CURVED", "SQUARE", "STRAIGHT")
_MITER = "关节 · 直角接缝"


def _drive(owner, prop, rig, expression, bend=None):
    curve = owner.driver_add(prop)
    driver = curve.driver
    driver.type = 'SCRIPTED'
    mode = driver.variables.new()
    mode.name = "style"
    mode.targets[0].id = rig
    mode.targets[0].data_path = f'["{STYLE}"]'
    if bend:
        var = driver.variables.new()
        var.name = "bend"
        var.type = 'TRANSFORMS'
        target = var.targets[0]
        target.id = rig
        target.bone_target = bend.name
        target.transform_space = 'LOCAL_SPACE'
        target.transform_type = 'ROT_X'
    driver.expression = expression


def _rig_space(cage, rig):
    # An excluded collection can keep identity matrix_world until it becomes visible.
    if cage.parent == rig and cage.parent_type == 'OBJECT':
        return cage.matrix_parent_inverse @ cage.matrix_basis
    return rig.matrix_world.inverted() @ cage.matrix_world


def ensure_style(rig):
    if STYLE not in rig:
        rig[STYLE] = 0
    rig.id_properties_ui(STYLE).update(min=0, max=2, soft_min=0, soft_max=2,
                                       description="0 弯曲，1 直角，2 分段方块")
    # A52 forced the IK chain straight. Retire its two owned constraints
    # and their influence drivers before evaluating the original IK again.
    for bone in rig.pose.bones:
        for name in ("直肢 · 控制器方向", "直肢 · 对齐关节"):
            constraint = bone.constraints.get(name)
            if constraint and constraint.type in {'DAMPED_TRACK', 'COPY_ROTATION'} and constraint.target == rig:
                constraint.driver_remove("influence")
                bone.constraints.remove(constraint)
    rig.update_tag()


def _relative_frame(cage, rig, bones, frame, record):
    import bpy
    def marker(label):
        obj = bpy.data.objects.new(cage.name + " · " + label, None)
        record(obj)
        cage.users_collection[0].objects.link(obj)
        obj.hide_render = obj.hide_select = True
        obj.empty_display_size = 0.001
        if obj.name in cast(Any, bpy.context.view_layer).objects:
            obj.hide_set(True)
        return obj

    lower, upper = bones
    markers = []
    for bone in (upper, lower):
        obj = marker(bone.name)
        obj.parent = rig
        obj.parent_type = 'BONE'
        obj.parent_bone = bone.name
        obj.matrix_parent_inverse = Matrix.Translation((0, -bone.length, 0)) @ bone.matrix_local.inverted() @ frame
        markers.append(obj)
    relative = marker("折面夹角")
    relative.parent = markers[0]
    cast(Any, relative.constraints.new('COPY_TRANSFORMS')).target = markers[1]
    return relative


def _seam_driver(key, rig, relative, expression, limit):
    key.slider_min, key.slider_max = -10, 10
    _drive(key, "value", rig, f"max(-{limit},min({limit},{expression})) if style and abs(m12)>0.08 else 0")
    driver = key.id_data.animation_data.drivers.find(key.path_from_id("value")).driver
    for row in range(1,3):
        for col in range(4):
            name = f"m{row}{col}"
            if name not in driver.expression:
                continue
            variable = driver.variables.new()
            variable.name = name
            target = variable.targets[0]
            target.id = relative
            # RNA matrix data paths use column, row order.
            target.data_path = f"matrix_local[{col}][{row}]"


def _set_elbow_interpolation(lattice, rig):
    # The W rows run along the arm. Interpolating them with a spline rounds
    # the outside of the posed elbow while retaining the authored inside crease.
    prop = "interpolation_type_w"
    enum = lattice.bl_rna.properties[prop].enum_items
    rounded = enum['KEY_BSPLINE'].value
    square = enum['KEY_LINEAR'].value
    expression = f"{rounded} if style < 0.5 else {square}"
    animation = lattice.animation_data
    existing = animation.drivers.find(prop) if animation else None
    if existing is None:
        _drive(lattice, prop, rig, expression)
    else:
        driver = existing.driver
        mode = driver.variables.get("style")
        if (mode and mode.targets[0].id == rig and mode.targets[0].data_path == f'["{STYLE}"]'
                and driver.expression != expression):
            driver.expression = expression


def _align_sleeve_rows(cage, rig, side):
    """Keep the cuff transverse while leaving the elbow tip and palm free."""
    if cage.get("blockloom_sleeve_aligned"):
        return
    keys = cage.data.shape_keys
    upper = rig.data.bones[side + ".大臂-IK"]
    lower = rig.data.bones[side + ".小臂-IK"]
    transform = _rig_space(cage, rig)
    up = (upper.head_local - lower.head_local).normalized()
    local_up = transform.to_3x3().inverted() @ up
    basis = keys.reference_key.data
    slab = cage.data.points_u * cage.data.points_v
    rings = range(0, len(basis), slab)
    heights = [sum((transform @ basis[i].co - lower.head_local).dot(up)
                   for i in range(start, start + slab)) / slab for start in rings]
    seam = min(heights, key=abs)
    # At the hinge the two surfaces must meet. Past the hinge the texture's
    # sleeve edge should stay transverse to the forearm when it bends.
    for axis, fraction in (("纵深", .30), ("横向", .50)):
        key = keys.key_blocks[_MITER + "下" + axis]
        for start, height in zip(rings, heights):
            weight = min(1., (seam - height) / (upper.length / 4))
            if weight <= 0:
                continue
            row = range(start, start + slab)
            deltas = [key.data[i].co - basis[i].co for i in row]
            low = min(deltas, key=local_up.dot)
            high = max(deltas, key=local_up.dot)
            shift = low.lerp(high, fraction)
            for i, delta in zip(row, deltas):
                key.data[i].co = basis[i].co + delta.lerp(shift, weight)
    # The original spline also shears the cuff slightly when the elbow bends.
    # Limit its correction to the forearm, tapering to zero before the wrist.
    cuff = cage.shape_key_add(name="袖口 · 弯肘对齐", from_mix=False)
    cuff.slider_min = -1.
    depth = up.cross(lower.matrix_local.to_3x3().col[0]).normalized()
    unit = upper.length / 6
    for i, point in enumerate(basis):
        offset = transform @ point.co - lower.head_local
        distance = (offset.dot(up) - seam) / unit
        influence = max(0., 1 - abs(distance + 2.65) / 2.15)
        cuff.data[i].co = point.co + local_up * (offset.dot(depth) * influence)
    _drive(cuff, "value", rig, "0.075*sin(bend) if style < 0.5 else 0",
           rig.data.bones[side + ".小臂-IK角度提取"])
    cage["blockloom_sleeve_aligned"] = True


def _setup_arm(cage, rig, skin, side, record):
    upper = rig.data.bones[side + ".大臂-IK"]
    lower = rig.data.bones[side + ".小臂-IK"]
    joint = lower.head_local
    up = (upper.head_local - joint).normalized()
    depth = up.cross(lower.matrix_local.to_3x3().col[0]).normalized()
    length = (upper.head_local - joint).length
    unit = length / 6
    transform = _rig_space(cage, rig)
    local_up = transform.to_3x3().inverted() @ up
    keys = cage.data.shape_keys
    if keys is None:
        cage.shape_key_add(name="基型", from_mix=False)
        keys = cage.data.shape_keys
    # Native keys may have been animated by the user. Their existing value curves
    # remain the source of the soft shape, while the rigid path uses its own seam.
    for key in list(keys.key_blocks)[1:]:
        if not key.mute and not (keys.animation_data and keys.animation_data.drivers.find(key.path_from_id("mute"))):
            _drive(key, "mute", rig, "style >= 0.5")
    links = (rig.data.bones[side + ".小臂-绑定"], rig.data.bones[side + ".大臂-IK绑定"])
    points = [transform @ v.co - joint for v in keys.reference_key.data]
    heights = [point.dot(up) for point in points]
    slab = cage.data.points_u * cage.data.points_v
    row_heights = [sum(heights[i:i+slab])/slab for i in range(0, len(points), slab)]
    seam = min(row_heights, key=abs)
    # The two posed deform segments can stretch independently. Intersect their
    # side planes at the cage hinge; an IK angle alone cannot recover this seam.
    right = depth.cross(up)
    frame = Matrix((right, depth, up)).transposed().to_4x4()
    frame.translation = joint + up * seam
    relative = _relative_frame(cage, rig, links, frame, record)
    functions = (("-m13/m12","-m10/m12","(1-m11)/m12"),
                 ("m23-m22*m13/m12","m20-m22*m10/m12","m21+m22*(1-m11)/m12"))
    seam_keys = [[], []]
    for top, expressions in enumerate(functions):
        for axis, expr in zip(("轴心","横向","纵深"), expressions):
            key = cage.shape_key_add(name=_MITER + ("上" if top else "下") + axis, from_mix=False)
            _seam_driver(key, rig, relative, expr, round(length*.7,7) if axis=="轴心" else 2.0)
            seam_keys[top].append(key)
    groups = ([], [])
    ends = []
    for index, (point, h) in enumerate(zip(points, heights)):
        basis = keys.reference_key.data[index].co
        top = row_heights[index//slab] >= seam
        # Preserve the existing segmented B-Bone binding at the sole and palm.
        # A rigid hook on the bone misses its terminal B-Bone segment in a twist.
        if h <= -lower.length + 2*unit or h >= length - 2*unit:
            ends.append(index)
        else:
            groups[int(top)].append(index)
        # Extend the two rigid surfaces to their common miter. Tangential
        # displacement fades towards the extremities so the hand/sole stays put.
        reach = max(unit, (length if top else lower.length) - 2 * unit)
        taper = max(0, 1-abs(h-seam)/reach)
        for key, component in zip(seam_keys[top], (1.0, point.dot(right), point.dot(depth))):
            key.data[index].co = basis + local_up * (component*taper)
    for prop in ("show_viewport", "show_render"):
        if getattr(skin, prop):
            _drive(skin, prop, rig, "style < 0.5")
    if ends:
        mask = cage.vertex_groups.new(name="直角 · 手脚端面")
        mask.add(ends, 1.0, 'REPLACE')
        cap = cage.modifiers.new("直角 · 保持端面", 'ARMATURE')
        cap.object = rig
        cap.vertex_group = mask.name
        cap.use_deform_preserve_volume = skin.use_deform_preserve_volume
        _drive(cap, 'show_viewport', rig, 'style >= 0.5')
        _drive(cap, 'show_render', rig, 'style >= 0.5')
    _set_elbow_interpolation(cage.data, rig)
    for bone, source, indices in zip((lower, upper), links, groups):
        hook = cage.modifiers.new("直角 · " + bone.name, 'HOOK')
        hook.object = rig
        hook.subtarget = source.name
        hook.falloff_type = 'NONE'
        hook.vertex_indices_set(indices)
        hook.matrix_inverse = source.matrix_local.inverted() @ transform
        _drive(hook, "strength", rig, "style >= 0.5")


def ensure(rig, *, objects=None, track=None):
    """Bind a single imported rig, returning new datablocks for its ownership registry."""
    import bpy

    created = []
    def record(item):
        created.append(item)
        if track is not None:
            track(item)

    scope = tuple(objects) if objects is not None else None
    candidates = tuple(rig.children_recursive) if scope is None else scope
    for cage in candidates:
        if (cage.type == 'LATTICE' and cage.name.startswith(('L腿晶格', 'R腿晶格'))
                and cage.modifiers.get("直角 · " + cage.name[0] + ".小腿IK")):
            raise ValueError("此试验人模使用旧膝部晶格，请重新导入白珀人模")
    first = STYLE not in rig
    ensure_style(rig)
    if first:
        # Publish the new ID property before Blender resolves any driver targets.
        rig.update_tag()
        view_layer = cast(Any, bpy.context.view_layer)
        if rig.name in view_layer.objects:
            view_layer.update()
    for cage in candidates:
        if cage.type != 'LATTICE' or cage.name[:1] not in {'L','R'}:
            continue
        limb = cage.name[1:]
        leg = limb.startswith('腿晶格')
        if not (leg or limb.startswith('臂')):
            continue
        skin = next((m for m in cage.modifiers if m.type == 'ARMATURE' and m.object == rig), None)
        side = cage.name[0]
        if skin is None:
            continue
        if leg:
            from ..human.leg_curve import REVISION, SCHEMA, refine_knee, setup_knee
            if not cage.get(SCHEMA):
                setup_knee(cage, rig, skin, _drive, record, _rig_space(cage, rig))
            elif cage.get(SCHEMA) < REVISION:
                refine_knee(cage, rig, _drive)
            continue
        if not leg and cage.modifiers.get("直角 · " + side + ".小臂-IK"):
            _set_elbow_interpolation(cage.data, rig)
            _align_sleeve_rows(cage, rig, side)
            continue
        data = cage.data
        if data.users > 1 and any(o != cage and o.data == data for o in bpy.data.objects if o.type == 'LATTICE'):
            cage.data = data.copy()
            record(cage.data)
            if cage.data.shape_keys:
                record(cage.data.shape_keys)
        had_keys = cage.data.shape_keys is not None
        _setup_arm(cage, rig, skin, side, record)
        _align_sleeve_rows(cage, rig, side)
        if not had_keys:
            record(cage.data.shape_keys)
    from ..human.armor_rim import bind_rims
    from ..human.native_ankle import bind_native_ankles
    from .segmented_limbs import bind_segments

    bind_native_ankles(rig, candidates, record)
    bind_segments(rig.users_collection[0], rig, candidates, record)
    bind_rims(rig.users_collection[0], rig, candidates, record)
    return created
