"""A native, head-local squash target for the 2.4.14 human rig."""

from collections.abc import Iterable
from typing import cast

import bpy
from mathutils import Matrix, Vector

from ...util.bone_visibility import (
    HIDDEN_COLLECTION,
    assign_hidden_collection,
    set_bone_hidden,
)
from ...util.ownership import require_owned
from ...util.resources import INSTANCE
from .human import _matches
from .human_parts import _edit_rig
from .human_state import OWNER, SOURCE_NAME

CONTROL = "头部挤压"
_FOLLOW = "头部挤压 · 拉伸骨"
_FIELD = "blockloom_head_squish_cage"
_MODIFIER = "头部挤压 · 随头变形"
_HELMET_GRID = "头盔 · 弯曲采样"
_HELMET_GRID_UID = "blockloom_helmet_squish_grid_uid"
_HEAD = "头部 · 八型单网格"
_SURFACES = (_HEAD, "头二层", "嘴", "盔甲头盔")
_BEND = "头部挤压 · 分段弯曲"
_REVISION = "blockloom_head_squish_revision"
_SHEAR = "压低时横移"
_FACE_GRID = "头部挤压 · 眼后底面"
_A57_HOOKS = (
    ("下颌到额头", CONTROL, (0, 0, .10, .20, .30, .40, .50, .45, .23, 0, 0)),
    ("额头到头顶", _FOLLOW, (0, 0, 0, 0, 0, 0, 0, .25, .67, 1, 1)),
)


def _hidden_object(root, name, data, track):
    obj = bpy.data.objects.new(name, data)
    track(obj)
    root.objects.link(obj)
    for item in (obj, data):
        item[OWNER], item[SOURCE_NAME] = root[INSTANCE], name
    obj.hide_viewport = True
    obj.hide_render = True
    return obj


def _arrow(root, track, height):
    mesh = bpy.data.meshes.new("头部挤压 · 箭头")
    track(mesh)
    # The bone's local Y axis points up. Two wire outlines remain selectable
    # when the animator views the character in profile.
    outline = ((-.035, .17), (-.035, .31), (-.10, .31), (0, .43),
               (.10, .31), (.035, .31), (.035, .17))
    vertices = [(x * height, y * height, 0) for x, y in outline]
    vertices += [(0, y * height, x * height) for x, y in outline]
    n = len(outline)
    edges = [(i + offset, (i + 1) % n + offset) for offset in (0, n) for i in range(n)]
    mesh.from_pydata(vertices, edges, [])
    mesh.update()
    return _hidden_object(root, "头部挤压 · 箭头", mesh, track)


def _helmet_grid(obj, rig):
    grid = obj.modifiers.get(_HELMET_GRID)
    if grid is None and _HELMET_GRID_UID not in obj:
        return None
    if (not grid or grid.type != "SUBSURF" or grid.persistent_uid != obj.get(_HELMET_GRID_UID)
            or grid.subdivision_type != "SIMPLE" or grid.levels != 2 or grid.render_levels != 2
            or grid.uv_smooth != "NONE" or grid.use_limit_surface or not grid.show_viewport or not grid.show_render):
        raise ValueError("头盔弯曲采样已更改：" + obj.name)
    index = obj.modifiers.find(grid.name)
    modifiers = list(obj.modifiers)
    if (index + 1 >= len(modifiers) or modifiers[index + 1].type != "ARMATURE"
            or modifiers[index + 1].object != rig):
        raise ValueError("头盔弯曲采样顺序已更改：" + obj.name)
    return grid


def helmet_needs_grid(obj):
    return _matches(obj, "盔甲头盔") and _HELMET_GRID_UID not in obj


def _bind_helmet_grid(obj, rig, on_rollback):
    if _helmet_grid(obj, rig):
        return
    armature = next((m for m in obj.modifiers if m.type == "ARMATURE" and m.object == rig), None)
    if not armature:
        raise ValueError("头盔缺少本实例的骨架绑定：" + obj.name)
    # Sample the already extruded pixels before deformation. SIMPLE adds
    # points to the pixel faces without rounding the model or moving its UVs.
    grid = cast(bpy.types.SubsurfModifier, obj.modifiers.new(_HELMET_GRID, "SUBSURF"))
    if on_rollback:
        def undo():
            obj.modifiers.remove(grid)
            if _HELMET_GRID_UID in obj:
                del obj[_HELMET_GRID_UID]
        on_rollback(undo)
    grid.subdivision_type = "SIMPLE"
    grid.levels = grid.render_levels = 2
    grid.uv_smooth = "NONE"
    grid.use_limit_surface = False
    obj.modifiers.move(len(obj.modifiers) - 1, obj.modifiers.find(armature.name))
    obj[_HELMET_GRID_UID] = grid.persistent_uid


def bind(root, objects, on_rollback=None):
    cage = root.get(_FIELD)
    if cage is None:
        return
    for obj in objects:
        if obj.type != "MESH" or not any(_matches(obj, name) for name in _SURFACES):
            continue
        if _matches(obj, "盔甲头盔"):
            _bind_helmet_grid(obj, cage.parent, on_rollback)
        modifier = obj.modifiers.get(_MODIFIER)
        if modifier:
            if modifier.type != "LATTICE" or modifier.object != cage:
                raise ValueError("已有同名头部修改器：" + obj.name)
            continue
        modifier = obj.modifiers.new(_MODIFIER, "LATTICE")
        if on_rollback:
            on_rollback(lambda obj=obj, modifier=modifier: obj.modifiers.remove(modifier))
        modifier.object = cage


def helmet_modifiers(root, obj):
    if not _matches(obj, "盔甲头盔"):
        return ()
    cage = root.get(_FIELD)
    modifier = obj.modifiers.get(_MODIFIER)
    if (cage and modifier and modifier.type == "LATTICE" and modifier.object == cage
            and cage.parent == root.get("oxal_mc_studio_human_main_rig")
            and modifier.strength == 1.0 and not modifier.vertex_group
            and not modifier.invert_vertex_group and modifier.show_render and modifier.show_viewport):
        grid = _helmet_grid(obj, cage.parent)
        return (grid, modifier) if grid else (modifier,)
    return ()


def _restore_a57_hook(cage, rig, group_name, bone_name, weights):
    bone = rig.data.bones[bone_name]
    group = cage.vertex_groups.new(name=group_name)
    for row, weight in enumerate(weights):
        group.add(list(range(row * 4, row * 4 + 4)), weight, "REPLACE")
    hook = cast(bpy.types.HookModifier, cage.modifiers.new(group_name, "HOOK"))
    hook.object, hook.subtarget = rig, bone.name
    hook.vertex_group = group.name
    hook.matrix_inverse = bone.matrix_local.inverted() @ cage.matrix_basis
    if group_name == _A57_HOOKS[0][0]:
        cage.modifiers.move(cage.modifiers.find(hook.name), 0)


def _verify_a57(cage, rig):
    if tuple(m.name for m in cage.modifiers) != tuple(n for n, _, _ in _A57_HOOKS):
        raise ValueError("头部挤压晶格的修改器已更改")
    if set(cage.vertex_groups.keys()) != {n for n, _, _ in _A57_HOOKS} or len(cage.data.points) != 44:
        raise ValueError("头部挤压晶格的分组已更改")
    for name, bone, weights in _A57_HOOKS:
        m = cage.modifiers[name]
        group = cage.vertex_groups[name]
        inverse = rig.data.bones[bone].matrix_local.inverted() @ cage.matrix_basis
        if (m.type != 'HOOK' or m.object != rig or m.subtarget != bone or m.vertex_group != name
                or not m.show_viewport or not m.show_render or m.strength != 1 or m.falloff_radius != 0
                or any(abs(x-y) > 1e-5 for a,b in zip(m.matrix_inverse, inverse) for x,y in zip(a,b))
                or any(abs(group.weight(i) - weights[i//4]) > 1e-5 for i in range(44))):
            raise ValueError("头部挤压晶格含自定义绑定：" + name)


def _lateral_expression(height, *, residual, legacy=False):
    # Keep the expression in Blender's native evaluator. The Python power
    # operator adds a time dependency even though this driver reads only bones.
    base = f"max(.24,1+y/{height:.9g})"
    cube = f"{base}**3" if legacy else f"{base}*{base}*{base}"
    fraction = f"min(1,{cube}/max(1,sqrt(x*x+z*z)/{.64*height:.9g}))"
    return ("1-" if residual else "") + fraction


def _refresh_lateral_drivers(root, rig, cage, on_rollback):
    deformer = cage.get("头部挤压骨架")
    follower = rig.data.bones.get(_FOLLOW)
    if not isinstance(deformer, bpy.types.Object) or not deformer.pose or not deformer.animation_data or not follower:
        return
    drivers = deformer.animation_data.drivers
    for name, residual in (("头顶", False), (_SHEAR, True)):
        bone = deformer.pose.bones.get(name)
        if not bone:
            continue
        legacy = _lateral_expression(follower.length, residual=residual, legacy=True)
        for constraint in cast(Iterable[bpy.types.Constraint], bone.constraints):
            if constraint.type != "COPY_LOCATION":
                continue
            location = cast(bpy.types.CopyLocationConstraint, constraint)
            if location.target != rig or location.subtarget != CONTROL or location.use_y:
                continue
            curve = drivers.find(location.path_from_id("influence"))
            driver = curve.driver if curve else None
            if driver is None or driver.expression != legacy:
                continue
            require_owned(root, (deformer,))
            if on_rollback:
                on_rollback(lambda d=driver, old=legacy: setattr(d, "expression", old))
            driver.expression = _lateral_expression(follower.length, residual=residual)


def _lateral_follow(bone, rig, height, *, residual):
    c = bone.constraints.new("COPY_LOCATION")
    c.target, c.subtarget = rig, CONTROL
    c.target_space = c.owner_space = "LOCAL"
    c.use_y = False
    driver = c.driver_add("influence").driver
    for axis in "xyz":
        var = driver.variables.new()
        var.name, var.type = axis, "TRANSFORMS"
        target = var.targets[0]
        target.id, target.bone_target = rig, CONTROL
        target.transform_type, target.transform_space = "LOC_" + axis.upper(), "LOCAL_SPACE"
    # A wide, flattened head cannot turn through a tight radius without its
    # inside surface folding. Carry excess travel as shear across the rows.
    driver.expression = _lateral_expression(height, residual=residual)


def _fit_cage(root, rig, cage, track, on_rollback, *, upgrade=False):
    if upgrade:
        require_owned(root, (rig, rig.data, cage, cage.data))
        _verify_a57(cage, rig)
    control = rig.pose.bones[CONTROL]
    length_bone = rig.data.bones[_FOLLOW]
    low, high = length_bone.head_local.copy(), length_bone.tail_local.copy()
    height = length_bone.length
    limit = control.constraints.new("LIMIT_LOCATION")
    if on_rollback:
        on_rollback(lambda: control.constraints.remove(limit))
    limit.name = "下压下限"
    limit.owner_space = "LOCAL"
    limit.use_min_y = limit.use_transform_limit = True
    limit.min_y = -.76 * height

    data = bpy.data.armatures.new(_BEND)
    track(data)
    deformer = bpy.data.objects.new(_BEND, data)
    track(deformer)
    for item in (data, deformer):
        item[OWNER], item[SOURCE_NAME] = root[INSTANCE], _BEND
    root.objects.link(deformer)
    deformer.parent, deformer.parent_type, deformer.parent_bone = rig, "BONE", "头"
    deformer.matrix_parent_inverse = cage.matrix_parent_inverse.copy()
    with _edit_rig(deformer) as bones:
        axis = (high-low) * .2
        for name, start, end in ((_BEND, low, high), ("下颌", low-axis, low),
                                 ("头顶", high, high+axis), ("方向", low, high),
                                 ("顶面方向", low, high), (_SHEAR, low, high)):
            bone = bones.new(name)
            bone.head, bone.tail, bone.use_deform = start, end, name == _BEND
        bend = bones[_BEND]
        bend.bbone_segments = 8
        bend.bbone_handle_type_start = bend.bbone_handle_type_end = "TANGENT"
        bend.bbone_custom_handle_start = bones["下颌"]
        bones["顶面方向"].parent = bones["方向"]
        bend.bbone_custom_handle_end = bones["顶面方向"]
    assert deformer.pose is not None
    pose = deformer.pose.bones
    tip = cast(bpy.types.CopyLocationConstraint, pose["头顶"].constraints.new("COPY_LOCATION"))
    tip.target, tip.subtarget = rig, CONTROL
    tip.target_space = tip.owner_space = "LOCAL"
    tip.use_x = tip.use_z = False
    _lateral_follow(pose["头顶"], rig, height, residual=False)
    _lateral_follow(pose[_SHEAR], rig, height, residual=True)
    aim = cast(bpy.types.DampedTrackConstraint, pose["方向"].constraints.new("DAMPED_TRACK"))
    aim.target, aim.subtarget, aim.track_axis = deformer, "头顶", "TRACK_Y"
    # For an arc with an upright tangent at the jaw, the tip tangent turns
    # through twice the chord angle. This distributes the turn along the head.
    turn = cast(bpy.types.CopyRotationConstraint, pose["顶面方向"].constraints.new("COPY_ROTATION"))
    turn.target, turn.subtarget = deformer, "方向"
    turn.owner_space = turn.target_space = "LOCAL"
    stretch = cast(bpy.types.StretchToConstraint, pose[_BEND].constraints.new("STRETCH_TO"))
    stretch.target, stretch.subtarget = deformer, "头顶"
    stretch.rest_length, stretch.keep_axis = height, "SWING_Y"
    stretch.volume = "VOLUME_XZX"
    # One stretch matrix scales every ring equally during a vertical drag.
    # On a sideways drag Blender's segmented bone rotates the sections.
    group = cage.vertex_groups.new(name=_BEND)
    if on_rollback:
        on_rollback(lambda: cage.vertex_groups.remove(group))
    group.add(list(range(len(cage.data.points))), 1, "REPLACE")
    deform = cage.modifiers.new(_BEND, "ARMATURE")
    if on_rollback:
        on_rollback(lambda: cage.modifiers.remove(deform))
    deform.object = deformer
    slide = cage.vertex_groups.new(name=_SHEAR)
    if on_rollback:
        on_rollback(lambda: cage.vertex_groups.remove(slide))
    for row in range(11):
        slide.add(list(range(4*row, 4*row+4)), min(1, max(0, (row-1)/8)), "REPLACE")
    hook = cage.modifiers.new(_SHEAR, "HOOK")
    if on_rollback:
        on_rollback(lambda: cage.modifiers.remove(hook))
    hook.object, hook.subtarget, hook.vertex_group = deformer, _SHEAR, slide.name
    hook.matrix_inverse = data.bones[_SHEAR].matrix_local.inverted() @ cage.matrix_basis
    # Only the character's editable armature belongs in the scene. The cage
    # must hold a counted ID reference. A modifier's object pointer alone
    # does not keep the unlinked solver alive during import's orphan pruning.
    cage["头部挤压骨架"] = deformer
    if on_rollback:
        on_rollback(lambda: cage.__delitem__("头部挤压骨架"))
    root.objects.unlink(deformer)
    if upgrade:
        for name, bone_name, weights in _A57_HOOKS:
            cage.modifiers.remove(cage.modifiers[name])
            cage.vertex_groups.remove(cage.vertex_groups[name])
            if on_rollback:
                on_rollback(lambda n=name, b=bone_name, w=weights: _restore_a57_hook(cage, rig, n, b, w))
    cage[_REVISION] = 2
    if on_rollback:
        on_rollback(lambda: cage.__delitem__(_REVISION))


def _hide_follower(rig, on_rollback=None):
    follower = rig.pose.bones.get(_FOLLOW)
    if follower is None:
        return
    bone = follower.bone
    old_bone_hide = bone.hide
    old_pose_hide = getattr(follower, "hide", None)
    old_colls = [c.name for c in bone.collections]
    had_hidden_coll = rig.data.collections.get(HIDDEN_COLLECTION) is not None
    needs_coll = old_colls != [HIDDEN_COLLECTION] or any(c.is_visible for c in bone.collections)
    needs_hide = not old_bone_hide or (old_pose_hide is not None and not old_pose_hide)
    if not needs_coll and not needs_hide:
        return
    if on_rollback:
        def undo():
            bone.hide = old_bone_hide
            if old_pose_hide is not None and hasattr(follower, "hide"):
                follower.hide = old_pose_hide
            if needs_coll:
                for c in tuple(bone.collections):
                    c.unassign(bone)
                for cname in old_colls:
                    if cname in rig.data.collections:
                        rig.data.collections[cname].assign(bone)
                if not had_hidden_coll and HIDDEN_COLLECTION in rig.data.collections:
                    hc = rig.data.collections[HIDDEN_COLLECTION]
                    if not hc.bones and not hc.children:
                        rig.data.collections.remove(hc)

        on_rollback(undo)
    if needs_coll:
        assign_hidden_collection(rig, bone)
    set_bone_hidden(follower, True)


def _finish(root, rig, cage, track, on_rollback, excluded):
    _hide_follower(rig, on_rollback)
    _refresh_lateral_drivers(root, rig, cage, on_rollback)
    previous = cage.get(_REVISION)
    if previous in (2, 3, 4, 5, 6, 7, 8, 9, 10):
        from . import head_squish_face

        head, = [obj for obj in root.all_objects if _matches(obj, _HEAD)]
        head_squish_face.install(head, rig, cage, _FACE_GRID, track, on_rollback)
        cage[_REVISION] = 11
        if on_rollback:
            on_rollback(lambda: cage.__setitem__(_REVISION, previous))
    bind(root, (obj for obj in root.all_objects if obj not in excluded), on_rollback)


def ensure(root, rig, track, on_rollback=None, *, excluded=()):
    if cage := root.get(_FIELD):
        if cage.get(_REVISION) is None:
            _fit_cage(root, rig, cage, track, on_rollback, upgrade=True)
        _finish(root, rig, cage, track, on_rollback, excluded)
        return
    if CONTROL in rig.data.bones or _FOLLOW in rig.data.bones:
        raise ValueError("骨架已有同名头部挤压骨骼：" + rig.name)
    head, = [obj for obj in root.all_objects if _matches(obj, _HEAD)]
    # The source head is skinned in object space. Measure the undeformed
    # mesh, even when upgrading an instance with a rotated or animated head.
    obj_to_rig = rig.matrix_world.inverted() @ head.matrix_world
    heights = [(obj_to_rig @ point.co).z for point in head.data.vertices]
    low, high = min(heights), max(heights)
    height = high - low
    head_bone = rig.data.bones["头"]
    x, y, _ = head_bone.head_local
    base, crown = Vector((x, y, low)), Vector((x, y, high))
    collections = [c.name for c in head_bone.collections]

    def remove_bones():
        with _edit_rig(rig) as bones:
            for name in (_FOLLOW, CONTROL):
                if name in bones:
                    bones.remove(bones[name])

    if on_rollback:
        on_rollback(remove_bones)
    with _edit_rig(rig) as bones:
        for name, start, end in ((CONTROL, crown, crown + Vector((0, 0, .2 * height))),
                                 (_FOLLOW, base, crown)):
            bone = bones.new(name)
            bone.head, bone.tail, bone.parent = start, end, bones["头"]
            bone.use_deform = False
            for collection in tuple(bone.collections):
                collection.unassign(bone)
            if name == CONTROL:
                for collection_name in collections:
                    rig.data.collections[collection_name].assign(bone)
            else:
                assign_hidden_collection(rig, bone)

    control = rig.pose.bones[CONTROL]
    control.lock_rotation = control.lock_scale = (True, True, True)
    control.lock_rotation_w = True
    control.custom_shape = _arrow(root, track, height)
    control.use_custom_shape_bone_size = False
    control.bone.color.palette = "THEME03"
    follower = rig.pose.bones[_FOLLOW]
    set_bone_hidden(follower, True)
    stretch = follower.constraints.new("STRETCH_TO")
    stretch.target, stretch.subtarget = rig, CONTROL
    stretch.rest_length = height
    stretch.bulge = .65
    stretch.keep_axis = "SWING_Y"
    # Display the arrow along the deformed crown while the selectable
    # target itself stays a simple location channel in head space.
    control.custom_shape_transform = follower
    control.custom_shape_translation = (0, height, 0)

    data = bpy.data.lattices.new("头部挤压 · 晶格")
    track(data)
    data.points_w = 11
    data.interpolation_type_w = "KEY_LINEAR"
    data.interpolation_type_u = data.interpolation_type_v = "KEY_LINEAR"
    cage = _hidden_object(root, "头部挤压 · 晶格", data, track)
    # Rows 1 and 9 coincide with the jaw and crown. The extra rows cover
    # raised skin pixels and helmets, with the same deformation at the seam.
    frame = Matrix.Translation((x, y, (low + high) * .5)) @ Matrix.Diagonal(
        (height * 1.6, height * 1.6, height / 8, 1))
    head_bone = rig.data.bones["头"]
    cage.parent, cage.parent_type, cage.parent_bone = rig, "BONE", head_bone.name
    cage.matrix_parent_inverse = (head_bone.matrix_local @ Matrix.Translation((0, head_bone.length, 0))).inverted()
    cage.matrix_basis = frame
    _fit_cage(root, rig, cage, track, on_rollback)
    root[_FIELD] = cage
    if on_rollback:
        on_rollback(lambda: root.__delitem__(_FIELD))
    _finish(root, rig, cage, track, on_rollback, excluded)
