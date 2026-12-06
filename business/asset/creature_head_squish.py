"""Adapted head squash/stretch cage with lattice-aligned pre-cuts for all 44 creatures."""

from math import pi
from typing import cast

import bmesh
import bpy
from mathutils import Euler, Matrix, Vector

from ...util.bone_visibility import assign_hidden_collection, set_bone_hidden
from ..human import head_squish
from ..human.human_parts import _edit_rig
from ..human.human_state import OWNER, SOURCE_NAME
from .creature_parts import MESH_SIGNATURE, mesh_signature

_GRID_MOD = "头部挤压 · 曲面细分"
_EYELID_COORD = "头部挤压 · 眼皮坐标"
_PRECUT_MARK = "blockloom_creature_head_precut"
_PRECUT_VERSION = 3
_SKIP_BOUNDS = ("原生眉", "遮挡", "面部兼容图片")


def _head_descendants(rig):
    head_bone = rig.data.bones.get("头")
    if head_bone is None:
        return set()
    return {head_bone.name} | {
        bone.name for bone in rig.data.bones if head_bone in bone.parent_recursive
    }


def _to_rig_matrix(obj, rig):
    if obj.parent == rig and obj.parent_type == "OBJECT":
        return obj.matrix_parent_inverse @ obj.matrix_basis
    if obj.parent == rig and obj.parent_type == "BONE" and obj.parent_bone in rig.data.bones:
        bone = rig.data.bones[obj.parent_bone]
        return (
            bone.matrix_local
            @ Matrix.Translation((0, bone.length, 0))
            @ obj.matrix_parent_inverse
            @ obj.matrix_basis
        )
    matrix = obj.matrix_parent_inverse @ obj.matrix_basis
    parent = obj.parent
    while parent and parent != rig:
        matrix = parent.matrix_parent_inverse @ parent.matrix_basis @ matrix
        parent = parent.parent
    if parent == rig:
        return matrix
    return rig.matrix_world.inverted_safe() @ obj.matrix_world


def _is_head_mesh(obj, rig, head_desc):
    if obj.type != "MESH" or not obj.data.vertices:
        return False
    if obj.name.startswith("盔甲头盔"):
        return True
    if obj.get("oxal_humanoid_role") == "head":
        return True
    if obj.parent == rig and obj.parent_type == "BONE" and obj.parent_bone in head_desc:
        return True
    if any(m.type == "ARMATURE" and m.object == rig for m in obj.modifiers):
        used = {g.group for v in obj.data.vertices for g in v.groups if g.weight > 1e-4}
        if used:
            vgs = {g.name for g in obj.vertex_groups if g.index in used}
            if vgs and vgs <= head_desc:
                return True
    return False


def _measure_head(rig, meshes):
    head_bone = rig.data.bones["头"]
    hx, hy, hz = head_bone.head_local
    primary = [
        obj for obj in meshes
        if not any(tok in obj.name for tok in _SKIP_BOUNDS)
        and not obj.hide_render
    ] or list(meshes)

    xs, ys, zs = [], [], []
    for obj in primary:
        mat = _to_rig_matrix(obj, rig)
        for v in obj.data.vertices:
            p = mat @ v.co
            xs.append(p.x)
            ys.append(p.y)
            zs.append(p.z)

    if not zs:
        height = max(head_bone.length, 0.25)
        return hx, hy, hz, hz + height, height, height * 1.6, height * 1.6

    high = max(zs)
    raw_low = min(zs)
    span_above = max(high - hz, head_bone.length, 0.15)
    low = max(raw_low, hz - 0.25 * span_above)
    height = max(high - low, head_bone.length, 0.15)
    cx = (min(xs) + max(xs)) * 0.5
    cy = (min(ys) + max(ys)) * 0.5
    width_x = max(height * 1.6, (max(xs) - min(xs)) * 1.45, 0.2)
    width_y = max(height * 1.6, (max(ys) - min(ys)) * 1.45, 0.2)
    return cx, cy, low, high, height, width_x, width_y


def _add_active_driver(obj, rig, mod_name, prop):
    dp = f'modifiers["{mod_name}"].{prop}'
    if obj.animation_data and obj.animation_data.drivers.find(dp) is not None:
        return
    fc = obj.driver_add(dp)
    drv = fc.driver
    drv.type = "SCRIPTED"
    for axis in ("x", "y", "z"):
        var = drv.variables.new()
        var.name = axis
        var.type = "TRANSFORMS"
        t = var.targets[0]
        t.id = rig
        t.bone_target = head_squish.CONTROL
        t.transform_type = "LOC_" + axis.upper()
        t.transform_space = "LOCAL_SPACE"
    drv.expression = "abs(x)+abs(y)+abs(z) > 1e-5"


def _precut_head_mesh(obj, rig, cage, head_height, track):
    """Cut head mesh cleanly along the 11 lattice W planes (zero SUBSURF UV artifacts)."""
    mesh = obj.data
    if mesh.get(_PRECUT_MARK) == _PRECUT_VERSION:
        return
    # The native split-eye eyelids share rest and blink topology. Bisecting
    # their thin open Basis can stretch the affected shape-key faces across
    # the eye aperture. Leave their authored vertices and keys intact.
    if obj.name.startswith(("眼睑 · ", "下眼睑 · ")) and mesh.shape_keys:
        return
    refresh_signature = MESH_SIGNATURE in obj and obj[MESH_SIGNATURE] == mesh_signature(mesh)
    # Never mutate a mesh datablock shared by multiple objects.
    if mesh.users > 1:
        mesh = mesh.copy()
        track(mesh)
        mesh[OWNER] = cage[OWNER]
        mesh[SOURCE_NAME] = obj.data.get(SOURCE_NAME, obj.data.name)
        obj.data = mesh

    # Remove legacy runtime SUBSURF if present from an earlier revision.
    legacy_grid = obj.modifiers.get(_GRID_MOD)
    if legacy_grid is not None:
        obj.modifiers.remove(legacy_grid)

    head_bone = rig.data.bones[cage.parent_bone]
    cage_in_rig = (
        head_bone.matrix_local
        @ Matrix.Translation((0.0, head_bone.length, 0.0))
        @ cage.matrix_parent_inverse
        @ cage.matrix_basis
    )
    mesh_in_rig = _to_rig_matrix(obj, rig)
    cage_to_mesh = mesh_in_rig.inverted_safe() @ cage_in_rig
    row_normal = (cage_to_mesh.to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()

    stride = cage.data.points_u * cage.data.points_v
    planes = sorted(
        row_normal.dot(cage_to_mesh @ cage.data.points[i].co)
        for i in range(0, len(cage.data.points), stride)
    )
    mesh_scale = max(mesh_in_rig.to_scale().length / 1.73205, 1e-5)
    local_height = head_height / mesh_scale
    min_h_span = local_height * 0.22
    min_v_span = local_height * 0.09
    eps = max(local_height * 0.008, 1e-4)

    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)

        # 1. Subdivide wide horizontal edges first (e.g., single-quad face masks,
        # hats, outer layers) so lateral curvature matches 8-column eye meshes.
        bm.edges.ensure_lookup_table()
        wide_edges = []
        for edge in bm.edges:
            delta = edge.verts[0].co - edge.verts[1].co
            v_comp = abs(row_normal.dot(delta))
            h_comp = (delta - row_normal * row_normal.dot(delta)).length
            if h_comp > min_h_span and h_comp > v_comp * 2.0:
                wide_edges.append(edge)
        if wide_edges:
            bmesh.ops.subdivide_edges(
                bm, edges=wide_edges, cuts=3, use_grid_fill=True, use_only_quads=False,
            )

        # 2. Bisect every face straddling each of the 11 horizontal lattice W planes
        # so co-planar layers (eye mesh, dynamic face mask, brows, hat, outer layer)
        # share the exact same piecewise-linear bend segments with zero clipping.
        for offset in planes:
            bm.faces.ensure_lookup_table()
            straddling = []
            for face in bm.faces:
                dots = [row_normal.dot(v.co) for v in face.verts]
                if min(dots) + eps < offset < max(dots) - eps:
                    straddling.append(face)
            if straddling:
                geom = list({elem for f in straddling for elem in (*f.verts, *f.edges, f)})
                bmesh.ops.bisect_plane(
                    bm, geom=geom, dist=1e-6,
                    plane_co=row_normal * offset, plane_no=row_normal,
                    clear_inner=False, clear_outer=False,
                )

        # 3. For any remaining tall vertical edges (e.g., eyelids or pupils driven by
        # shape keys that slide vertically across lattice rows), add 1 extra split.
        if mesh.shape_keys and len(mesh.shape_keys.key_blocks) > 1:
            bm.edges.ensure_lookup_table()
            tall_edges = []
            for edge in bm.edges:
                delta = edge.verts[0].co - edge.verts[1].co
                v_comp = abs(row_normal.dot(delta))
                h_comp = (delta - row_normal * row_normal.dot(delta)).length
                if v_comp > min_v_span and v_comp > h_comp * 1.5:
                    tall_edges.append(edge)
            if tall_edges:
                bmesh.ops.subdivide_edges(
                    bm, edges=tall_edges, cuts=1, use_grid_fill=True, use_only_quads=False,
                )

        bm.to_mesh(mesh)
    finally:
        bm.free()

    mesh[_PRECUT_MARK] = _PRECUT_VERSION
    mesh.update()
    if refresh_signature:
        obj[MESH_SIGNATURE] = mesh_signature(mesh)


def _eyelid_coord_group(root, track):
    for obj in root.all_objects:
        if obj.type != "MESH":
            continue
        mod = obj.modifiers.get(_EYELID_COORD)
        if mod and mod.type == "NODES" and mod.node_group:
            return mod.node_group
    ng = bpy.data.node_groups.new(_EYELID_COORD, "GeometryNodeTree")
    ng.use_fake_user = False
    track(ng)
    interface = ng.interface
    if interface is None:
        raise ValueError("无法创建眼皮坐标几何节点组接口")
    interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    gi = ng.nodes.new("NodeGroupInput")
    go = ng.nodes.new("NodeGroupOutput")
    pos = ng.nodes.new("GeometryNodeInputPosition")
    store = cast(bpy.types.GeometryNodeStoreNamedAttribute, ng.nodes.new("GeometryNodeStoreNamedAttribute"))
    store.data_type = "FLOAT_VECTOR"
    store.domain = "POINT"
    inputs, outputs = store.inputs, store.outputs
    if inputs is None or outputs is None:
        raise ValueError("眼皮坐标属性节点缺少输入或输出")
    cast(bpy.types.NodeSocketString, inputs["Name"]).default_value = _EYELID_COORD
    ng.links.new(gi.outputs[0], inputs["Geometry"])
    ng.links.new(pos.outputs["Position"], inputs["Value"])
    ng.links.new(outputs["Geometry"], go.inputs[0])
    return ng


def _bind_eyelid_rest_coords(obj, root, track):
    """Capture post-shapekey rest-head local coords for #眼皮/head shaders using Object coords."""
    needs_attr = False
    for mat in obj.data.materials:
        if not mat or not mat.use_nodes or not mat.node_tree:
            continue
        nt = mat.node_tree
        tc_links = [
            link
            for node in nt.nodes
            if node.type == "TEX_COORD" and node.object is None
            for link in node.outputs["Object"].links
        ]
        if tc_links:
            needs_attr = True
            attr_node = next(
                (n for n in nt.nodes if n.type == "ATTRIBUTE" and n.attribute_name == _EYELID_COORD),
                None,
            )
            if attr_node is None:
                attr_node = nt.nodes.new("ShaderNodeAttribute")
                attr_node.attribute_name = _EYELID_COORD
            for link in tc_links:
                to_socket = link.to_socket
                nt.links.remove(link)
                nt.links.new(attr_node.outputs["Vector"], to_socket)
        elif any(n.type == "ATTRIBUTE" and n.attribute_name == _EYELID_COORD for n in nt.nodes):
            needs_attr = True
    if not needs_attr:
        return
    mod = obj.modifiers.get(_EYELID_COORD)
    if mod is None:
        mod = obj.modifiers.new(_EYELID_COORD, "NODES")
        mod.node_group = _eyelid_coord_group(root, track)
    idx = obj.modifiers.find(mod.name)
    if idx > 0:
        obj.modifiers.move(idx, 0)


def _bind_mesh(obj, root, rig, cage, head_height, track):
    _precut_head_mesh(obj, rig, cage, head_height, track)
    _bind_eyelid_rest_coords(obj, root, track)
    mod = obj.modifiers.get(head_squish._MODIFIER)
    if mod is None:
        mod = obj.modifiers.new(head_squish._MODIFIER, "LATTICE")
        mod.object = cage
    _add_active_driver(obj, rig, mod.name, "show_viewport")
    _add_active_driver(obj, rig, mod.name, "show_render")


def _straighten_witch_nose(rig, objects, track):
    nose = rig.data.bones.get("鼻子")
    if nose is None:
        return
    pivot = nose.head_local
    centered = pivot.copy()
    centered.x = rig.data.bones["头"].head_local.x
    # The bundled witch mesh has a 2.5-degree roll baked into the nose.
    # Rotate its geometry and mole together before fitting the head cage.
    correction = Matrix.Translation(centered) @ Matrix.Rotation(-pi / 72, 4, "Y") @ Matrix.Translation(-pivot)
    for obj in objects:
        if obj.type != "MESH" or obj.get("oxal_humanoid_part") not in {"base/nose", "base/mole"}:
            continue
        mesh = cast(bpy.types.Mesh, obj.data)
        if mesh.users > 1:
            mesh = mesh.copy()
            track(mesh)
            obj.data = mesh
        to_rig = _to_rig_matrix(obj, rig)
        mesh.transform(to_rig.inverted_safe() @ correction @ to_rig, shape_keys=True)
        mesh.update()


def _restore_piglin_eyelid_widgets(rig):
    # The adult piglin template has malformed display transforms on both
    # upper lids. Its adult brute shares the same eyelid bone basis and
    # provides the intact widget poses. Repair before lattice binding.
    for side, x, width in (("L", -.0876128, .70), ("R", .0876127, .65)):
        bone = rig.pose.bones.get(f"{side}.眼皮")
        if bone is None or bone.custom_shape is None:
            continue
        if max(abs(v) for v in bone.custom_shape_translation) < 10 and min(
                abs(v) for v in bone.custom_shape_scale_xyz) > 1e-6:
            continue
        bone.custom_shape_translation = (x, -.01960285, .30881077)
        bone.custom_shape_rotation_euler = (0, pi / 2, pi / 2)
        bone.custom_shape_scale_xyz = (.1, width, 1.0)


def _bind_face_widgets(rig, cage, track):
    face = rig.pose.bones.get("面部控制器位置")
    if face is None:
        return
    head_bone = rig.data.bones["头"]
    cage_rig = (
        head_bone.matrix_local
        @ Matrix.Translation((0, head_bone.length, 0))
        @ cage.matrix_parent_inverse
        @ cage.matrix_basis
    )
    cage_rig_inv = cage_rig.inverted()
    for bone in rig.pose.bones:
        if bone != face and face not in bone.parent_recursive and bone.name != "嘴巴":
            continue
        original = bone.custom_shape
        if not original or original.type != "MESH":
            continue
        if original.get("原生控件外形"):
            mod = original.modifiers.get("与面部同步")
            if mod is not None:
                _add_active_driver(original, rig, mod.name, "show_viewport")
            continue
        anchor = bone.custom_shape_transform or bone
        unit = anchor.bone.length if bone.use_custom_shape_bone_size else 1.0
        w_rig = (
            anchor.bone.matrix_local
            @ Matrix.Translation(bone.custom_shape_translation * unit)
            @ Euler(bone.custom_shape_rotation_euler).to_matrix().to_4x4()
            @ Matrix.Diagonal((*[v * unit for v in bone.custom_shape_scale_xyz], 1))
        )
        widget = original.copy()
        track(widget)
        widget.name = "头部挤压 · " + bone.name
        widget[OWNER], widget[SOURCE_NAME] = cage[OWNER], widget.name
        widget["原生控件外形"] = original
        widget.parent = cage
        widget.parent_type = "OBJECT"
        widget.matrix_parent_inverse = Matrix.Identity(4)
        widget.matrix_basis = cage_rig_inv @ w_rig
        mod = widget.modifiers.new("与面部同步", "LATTICE")
        mod.object = cage
        _add_active_driver(widget, rig, mod.name, "show_viewport")
        bone.custom_shape = widget


def bind(root, rig, objects, track=None, *, geometry_only=False):
    """Bind newly attached head meshes (e.g., creature helmets) to the head-squish cage."""
    cage = root.get(head_squish._FIELD)
    if cage is None:
        return
    head_desc = _head_descendants(rig)
    follower = rig.data.bones.get(head_squish._FOLLOW)
    head_height = follower.length if follower else max(rig.data.bones["头"].length, 0.25)
    rec = track if track is not None else (lambda _item: None)
    for obj in objects:
        if _is_head_mesh(obj, rig, head_desc):
            if geometry_only:
                _precut_head_mesh(obj, rig, cage, head_height, rec)
            else:
                _bind_mesh(obj, root, rig, cage, head_height, rec)


def ensure(root, rig, objects, track, *, species=None):
    """Install adapted head squash/stretch on one creature instance."""
    if head_squish._FIELD in root:
        head_squish._hide_follower(rig)
        bind(root, rig, objects, track)
        cage = root[head_squish._FIELD]
        _bind_face_widgets(rig, cage, track)
        return
    head_bone = rig.data.bones.get("头")
    if head_bone is None:
        return
    if head_squish.CONTROL in rig.data.bones or head_squish._FOLLOW in rig.data.bones:
        return
    head_desc = _head_descendants(rig)
    head_meshes = [obj for obj in objects if _is_head_mesh(obj, rig, head_desc)]
    if not head_meshes:
        return

    if species == "witch":
        _straighten_witch_nose(rig, head_meshes, track)
    cx, cy, low, high, height, width_x, width_y = _measure_head(rig, head_meshes)
    base = Vector((cx, cy, low))
    crown = Vector((cx, cy, high))
    collections = [c.name for c in head_bone.collections]

    with _edit_rig(rig) as bones:
        for name, start, end in (
            (head_squish.CONTROL, crown, crown + Vector((0, 0, 0.2 * height))),
            (head_squish._FOLLOW, base, crown),
        ):
            bone = bones.new(name)
            bone.head, bone.tail, bone.parent = start, end, bones["头"]
            bone.use_deform = False
            for col in tuple(bone.collections):
                col.unassign(bone)
            if name == head_squish.CONTROL:
                for col_name in collections:
                    rig.data.collections[col_name].assign(bone)
            else:
                assign_hidden_collection(rig, bone)

    control = rig.pose.bones[head_squish.CONTROL]
    control.lock_rotation = control.lock_scale = (True, True, True)
    control.lock_rotation_w = True
    widget_height = height
    arrow_offset = Vector((0, height, 0))
    if species == "witch":
        # The pointed hat extends asymmetrically beyond the head. Keep the
        # fitted deformation cage, but place the display handle on the head
        # axis just above the hat, with the face-sized arrow.
        head_center = rig.data.bones["头"].head_local
        widget_height = max(.15, high - low - (high - head_center.z) * .45)
        delta = Vector((head_center.x - cx, head_center.y - cy, height))
        arrow_offset = rig.data.bones[head_squish._FOLLOW].matrix_local.to_3x3().inverted() @ delta
    control.custom_shape = head_squish._arrow(root, track, widget_height)
    control.use_custom_shape_bone_size = False
    control.bone.color.palette = "THEME03"

    follower = rig.pose.bones[head_squish._FOLLOW]
    set_bone_hidden(follower, True)
    stretch = cast(bpy.types.StretchToConstraint, follower.constraints.new("STRETCH_TO"))
    stretch.target, stretch.subtarget = rig, head_squish.CONTROL
    stretch.rest_length = height
    stretch.bulge = 0.65
    stretch.keep_axis = "SWING_Y"
    control.custom_shape_transform = follower
    control.custom_shape_translation = arrow_offset

    data = bpy.data.lattices.new("头部挤压 · 晶格")
    track(data)
    data.points_w = 11
    data.interpolation_type_w = "KEY_LINEAR"
    data.interpolation_type_u = data.interpolation_type_v = "KEY_LINEAR"
    cage = head_squish._hidden_object(root, "头部挤压 · 晶格", data, track)
    frame = Matrix.Translation((cx, cy, (low + high) * 0.5)) @ Matrix.Diagonal(
        (width_x, width_y, height / 8, 1)
    )
    head_bone = rig.data.bones["头"]
    cage.parent, cage.parent_type, cage.parent_bone = rig, "BONE", "头"
    cage.matrix_parent_inverse = (
        Matrix.Translation((0, -head_bone.length, 0)) @ head_bone.matrix_local.inverted()
    )
    cage.matrix_basis = frame
    root[head_squish._FIELD] = cage

    head_squish._fit_cage(root, rig, cage, track, None, upgrade=False)
    cage[head_squish._REVISION] = 11
    if species == "piglin" and root.get("blockloom_creature_key") == "piglin":
        _restore_piglin_eyelid_widgets(rig)
    _bind_face_widgets(rig, cage, track)
    for obj in head_meshes:
        _bind_mesh(obj, root, rig, cage, height, track)
