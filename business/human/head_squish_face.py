"""Keep the authored face controls and eye layers usable on the moving head."""

from typing import Any

import bmesh
import bpy
from mathutils import Euler, Matrix, Vector

from .human_parts import _edit_rig
from .human_state import OWNER, SOURCE_NAME

_PANEL_PARENTS = {
    "嘴巴控制器": "脖子",
    "嘴巴线性切换·轨道": "根",
    "嘴巴线性切换": "根",
    "嘴巴表情切换·三档轨道": "根",
    "表情切换": "根",
}
_IRIS_PLANE = "bp_native_iris_plane"
_SCLERA_PLANE = "bp_native_sclera_plane"
_COMPACT_EYES = "bp_native_eye_grid_compact"
_PARTITION_FIRST = "bp_native_eye_grid_partition_first"
_PRECUT_MARK = "bp_head_squish_precut"
_PRECUT_VERSION = 4
_LID_V_CUTS = 7
_LID_H_CUTS = 2
_EYE_V_CUTS = 7
_EYE_H_CUTS = 3
_BROW_V_CUTS = 5
_BROW_H_CUTS = 2
_LOWER_LID_CUTS = 5


def _panel(rig, on_rollback):
    # The picture, its frame and the eye selectors already follow the head.
    # Retain the authored rest positions and all slider-local animation.
    parent = rig.data.bones["面部切换框"].parent
    if parent is None or parent.name != "头":
        raise ValueError("表情预览框的父骨骼已修改")
    parents = {}
    for name, original in _PANEL_PARENTS.items():
        bone = rig.data.bones[name]
        if bone.parent == parent:
            continue
        if not bone.parent or bone.parent.name != original or bone.use_connect:
            raise ValueError("嘴巴／表情控件的父骨骼已修改：" + name)
        parents[name] = original
    if not parents:
        return

    def reparent(mapping):
        with _edit_rig(rig) as bones:
            for name, target in mapping.items():
                bones[name].parent = bones[target]

    if on_rollback:
        on_rollback(lambda: reparent(parents))
    reparent(dict.fromkeys(parents, parent.name))
    # These two stationary rails had world-space rotation locks at the root.
    # Lock their local rotation so they turn with the picture and the handles.
    for name in ("嘴巴线性切换·轨道", "嘴巴表情切换·三档轨道"):
        for constraint in rig.pose.bones[name].constraints:
            if constraint.type == "LIMIT_ROTATION" and constraint.owner_space == "WORLD":
                if on_rollback:
                    on_rollback(lambda c=constraint: setattr(c, "owner_space", "WORLD"))
                constraint.owner_space = "LOCAL"


def _face_widgets(rig, cage, track, on_rollback):
    face = rig.pose.bones["面部控制器位置"]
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
        anchor = bone.custom_shape_transform or bone
        unit = anchor.bone.length if bone.use_custom_shape_bone_size else 1.0
        w_rig = (
            anchor.bone.matrix_local
            @ Matrix.Translation(bone.custom_shape_translation * unit)
            @ Euler(bone.custom_shape_rotation_euler).to_matrix().to_4x4()
            @ Matrix.Diagonal((*[v * unit for v in bone.custom_shape_scale_xyz], 1))
        )
        if original.get("原生控件外形"):
            if original.parent == cage and original.parent_type == "OBJECT":
                continue
            prev_parent = (
                original.parent,
                original.parent_type,
                original.parent_bone,
                original.matrix_parent_inverse.copy(),
                original.matrix_basis.copy(),
            )
            if on_rollback:
                def restore_widget(w=original, prev=prev_parent):
                    w.parent, w.parent_type, w.parent_bone = prev[0], prev[1], prev[2]
                    w.matrix_parent_inverse, w.matrix_basis = prev[3], prev[4]
                on_rollback(restore_widget)
            original.parent = cage
            original.parent_type = "OBJECT"
            original.matrix_parent_inverse = Matrix.Identity(4)
            original.matrix_basis = cage_rig_inv @ w_rig
            continue
        widget = original.copy()
        track(widget)
        widget.name = "头部挤压 · " + bone.name
        widget[OWNER], widget[SOURCE_NAME] = cage[OWNER], widget.name
        widget["原生控件外形"] = original
        # Parent to the head-squish cage as an OBJECT child rather than to the
        # bone itself so Blender never hits a rig <-> custom_shape dependency
        # cycle that leaves widgets at world Z=0 outside the lattice bounds.
        widget.parent = cage
        widget.parent_type = "OBJECT"
        widget.matrix_parent_inverse = Matrix.Identity(4)
        widget.matrix_basis = cage_rig_inv @ w_rig
        widget.modifiers.new("与面部同步", "LATTICE").object = cage
        if on_rollback:
            on_rollback(lambda b=bone, old=original: setattr(b, "custom_shape", old))
        bone.custom_shape = widget


def _eye_surface(head, name, track, on_rollback):
    from .human_eye_seam import MODIFIER as EYE_SEAM_MODIFIER

    mod = head.modifiers.get(name)
    if mod:
        old = mod.node_group if mod.type == "NODES" else None
        if not old or sorted(n.bl_idname for n in old.nodes) != sorted((
                "NodeGroupInput", "GeometryNodeInputMeshFaceArea", "ShaderNodeMath",
                "GeometryNodeSeparateGeometry", "GeometryNodeSubdivideMesh",
                "GeometryNodeJoinGeometry", "NodeGroupOutput")):
            raise ValueError("眼后底面节点组已修改")
        if on_rollback:
            on_rollback(lambda: setattr(mod, "node_group", old))
    else:
        mod = head.modifiers.new(name, "NODES")
        if on_rollback:
            on_rollback(lambda: head.modifiers.remove(mod))
        index = next(i for i, m in enumerate(head.modifiers)
                     if m.type == "ARMATURE" or m.name == EYE_SEAM_MODIFIER)
        head.modifiers.move(head.modifiers.find(mod.name), index)

    tree: Any = bpy.data.node_groups.new("头部挤压 · 表情面", "GeometryNodeTree")
    track(tree)
    for direction in ("INPUT", "OUTPUT"):
        tree.interface.new_socket(name="几何", in_out=direction, socket_type="NodeSocketGeometry")
    mod.node_group = tree
    link = tree.links.new

    def node(kind, x, y):
        n = tree.nodes.new(kind)
        n.location = (x, y)
        return n

    def compare(op, field, threshold, x, y):
        n = node("ShaderNodeMath", x, y)
        n.operation = op
        link(field, n.inputs[0])
        n.inputs[1].default_value = threshold
        return n.outputs[0]

    def separate(geometry, selection, x, y):
        n = node("GeometryNodeSeparateGeometry", x, y)
        n.domain = "FACE"
        link(geometry, n.inputs[0])
        link(selection, n.inputs["Selection"])
        return n.outputs

    def subdivide(geometry, level, x, y):
        n = node("GeometryNodeSubdivideMesh", x, y)
        n.inputs["Level"].default_value = level
        link(geometry, n.inputs[0])
        return n.outputs[0]

    def attribute(name, data_type, x, y):
        n = node("GeometryNodeInputNamedAttribute", x, y)
        n.data_type = data_type
        n.inputs["Name"].default_value = name
        return n.outputs["Attribute"]

    # Sample the authored layers before the armature and the curved lattice.
    # Local +X points out of the 2.4.14 face. Wide backing quads need more
    # samples than the small eyelid sheets to follow the same curve.
    source = node("NodeGroupInput", 0, 300).outputs[0]
    area = node("GeometryNodeInputMeshFaceArea", 0, 80).outputs[0]
    big = separate(source, compare("GREATER_THAN", area, .055, 200, 80), 400, 300)
    position = node("GeometryNodeInputPosition", 0, -150).outputs[0]
    xyz = node("ShaderNodeSeparateXYZ", 200, -150)
    link(position, xyz.inputs[0])
    faces_front = compare("GREATER_THAN", xyz.outputs["X"], .43, 400, -100)
    front = separate(big["Inverted"], faces_front, 600, 40)
    fine = subdivide(front["Selection"], 2, 800, 40)
    role = attribute("BP_EyeSpriteFace", "INT", 400, -350)
    magnitude = node("ShaderNodeMath", 600, -280)
    magnitude.operation = "ABSOLUTE"
    link(role, magnitude.inputs[0])
    eyes = separate(fine, compare("COMPARE", magnitude.outputs[0], 1, 800, -240), 1000, 40)
    pixels = subdivide(eyes["Selection"], 2, 1200, 40)

    # Identify iris cells completely covered by the authored lid before
    # bending. Cells crossing its edge retain the original iris plane.
    origin = node("ShaderNodeVectorMath", 800, -490)
    origin.operation = "ADD"
    link(position, origin.inputs[0])
    origin.inputs[1].default_value = (.025, 0, 0)
    ray = node("GeometryNodeRaycast", 1030, -320)
    link(source, ray.inputs["Target Geometry"])
    link(origin.outputs[0], ray.inputs["Source Position"])
    ray.inputs["Ray Direction"].default_value = (-1, 0, 0)
    ray.inputs["Ray Length"].default_value = .025 - .000015
    covered_points = node("GeometryNodeFieldOnDomain", 1270, -280)
    covered_points.data_type, covered_points.domain = "BOOLEAN", "POINT"
    link(ray.outputs["Is Hit"], covered_points.inputs["Value"])
    # On the face domain a boolean point field selects a face only when all
    # its corners are covered. Keep border cells for partial blinks.
    hidden = node("GeometryNodeDeleteGeometry", 1490, 10)
    hidden.domain = "FACE"
    link(pixels, hidden.inputs[0])
    link(covered_points.outputs["Value"], hidden.inputs["Selection"])

    # The eye-depth modifier places the entire broad sclera sheet. Preserve
    # its authored plane here while tessellating it for later head bending.
    backing = subdivide(big["Selection"], 5, 1210, 420)

    # The upper lid crosses the brow at half-closure. Sample both sides of
    # this seam at the same higher density so it stays continuous on a bend.
    near_brow = node("FunctionNodeBooleanMath", 1050, -760)
    near_brow.operation = "OR"
    link(attribute("BP_BrowSurface", "FLOAT", 820, -700), near_brow.inputs[0])
    link(attribute("Human247_LidCover_Upper", "FLOAT", 820, -915), near_brow.inputs[1])
    lids = separate(eyes["Inverted"], near_brow.outputs[0], 1290, -610)
    seam = subdivide(lids["Selection"], 2, 1530, -430)

    join = node("GeometryNodeJoinGeometry", 1900, 320)
    for branch in (backing, front["Inverted"], lids["Inverted"], seam, hidden.outputs[0]):
        link(branch, join.inputs[0])
    link(join.outputs[0], node("NodeGroupOutput", 2100, 320).inputs[0])
    tree[_IRIS_PLANE] = True
    tree[_SCLERA_PLANE] = True
    _compact_grid(head, mod, tree)
    if stages := _subdivision_stages(head, tree):
        _partition_first(tree, stages)


def _compact_grid(head, mod, tree):
    from .human_eye_payload import compact

    sources = [n for n in tree.nodes if n.type == "GROUP_INPUT"]
    if len(sources) != 1 or sources[0].outputs[0].type != "GEOMETRY":
        raise ValueError("眼后底面的几何输入已修改")
    source = sources[0]
    compact(tree, source.outputs[0], head, mod)
    tree[_COMPACT_EYES] = True


def _subdivision_stages(head, tree):
    # Subdivision preserves these face-domain labels. Splitting on them
    # before refinement therefore selects the same descendants.
    for name in ("BP_EyeSpriteFace", "BP_BrowSurface", "Human247_LidCover_Upper"):
        attribute = head.data.attributes.get(name)
        if attribute is None or attribute.domain != "FACE":
            return None

    for first in tree.nodes:
        if not _is_eye_subdivision(first) or not first.inputs["Mesh"].is_linked:
            continue
        eye_split = _sole_destination(first.outputs[0], "GeometryNodeSeparateGeometry", "Geometry")
        if eye_split is None or eye_split.domain != "FACE":
            continue
        iris = _sole_destination(eye_split.outputs["Selection"], "GeometryNodeSubdivideMesh", "Mesh")
        lid_split = _sole_destination(eye_split.outputs["Inverted"], "GeometryNodeSeparateGeometry", "Geometry")
        if iris is None or not _is_eye_subdivision(iris) or lid_split is None or lid_split.domain != "FACE":
            continue
        if not _matches_eye_fields(eye_split, lid_split):
            continue
        lid = _sole_destination(lid_split.outputs["Selection"], "GeometryNodeSubdivideMesh", "Mesh")
        if (lid is not None and _is_eye_subdivision(lid)
                and _sole_destination(lid_split.outputs["Inverted"], "GeometryNodeJoinGeometry", "Geometry")):
            return first.name, eye_split.name, iris.name, lid_split.name, lid.name
    return None


def _matches_eye_fields(eye_split, lid_split):
    def source(pin, kind, operation=None):
        if len(pin.links) != 1:
            return None
        node = pin.links[0].from_node
        if node.bl_idname == kind and (operation is None or node.operation == operation):
            return node
        return None

    def field_name(pin):
        node = source(pin, "GeometryNodeInputNamedAttribute")
        if node is not None and not node.inputs["Name"].is_linked:
            return node.inputs["Name"].default_value
        return None

    iris = source(eye_split.inputs["Selection"], "ShaderNodeMath", "COMPARE")
    magnitude = source(iris.inputs[0], "ShaderNodeMath", "ABSOLUTE") if iris is not None else None
    lids = source(lid_split.inputs["Selection"], "FunctionNodeBooleanMath", "OR")
    return (magnitude is not None
            and field_name(magnitude.inputs[0]) == "BP_EyeSpriteFace"
            and lids is not None
            and {field_name(lids.inputs[i]) for i in (0, 1)} == {"BP_BrowSurface", "Human247_LidCover_Upper"})


def _is_eye_subdivision(node):
    if node is None or node.bl_idname != "GeometryNodeSubdivideMesh":
        return False
    level = node.inputs["Level"]
    return not level.is_linked and level.default_value == 2


def _sole_destination(output, kind, socket_name):
    if len(output.links) == 1:
        link = output.links[0]
        if link.to_node.bl_idname == kind and link.to_socket.name == socket_name:
            return link.to_node
    return None


def _partition_first(tree, stages):
    first, eye_split, iris, lid_split, lid = (tree.nodes[name] for name in stages)
    source = first.inputs["Mesh"].links[0].from_socket
    remaining = lid_split.outputs["Inverted"]
    old_join = remaining.links[0]
    # Reuse the original two-level subdivision for ordinary front faces.
    # The eye and lid branches go straight to their original final density.
    tree.links.new(source, eye_split.inputs["Geometry"])
    tree.links.new(remaining, first.inputs["Mesh"])
    replacement = tree.links.new(first.outputs[0], old_join.to_socket)
    replacement.swap_multi_input_sort_id(old_join)
    tree.links.remove(old_join)
    iris.inputs["Level"].default_value = lid.inputs["Level"].default_value = 4
    tree[_PARTITION_FIRST] = True


def optimize_eye_surface(head, grid_name, track, on_rollback):
    """Keep the native tessellation while avoiding repeated intermediate meshes."""
    mod = head.modifiers[grid_name]
    old = mod.node_group
    compact = old.get(_COMPACT_EYES)
    stages = None if old.get(_PARTITION_FIRST) else _subdivision_stages(head, old)
    if compact and stages is None:
        return
    if not old.get(_IRIS_PLANE) or not old.get(_SCLERA_PLANE):
        raise ValueError("眼后底面不是已校准的眼白与瞳孔版本")
    tree = old.copy()
    track(tree)
    if not compact:
        _compact_grid(head, mod, tree)
    if stages is not None:
        _partition_first(tree, stages)
    if on_rollback:
        on_rollback(lambda: setattr(mod, "node_group", old))
    mod.node_group = tree


def preserve_iris_plane(head, grid_name, track, on_rollback):
    """Upgrade the revision-three eye grid without changing shared node groups."""
    mod = head.modifiers[grid_name]
    old = mod.node_group
    if old.get(_IRIS_PLANE):
        return
    # Identify the old operation by what it does and its actual connections.
    # Preserve the second Set Position that keeps the skin backing behind it.
    matches = []
    for node in old.nodes:
        if node.bl_idname != "GeometryNodeSetPosition":
            continue
        geometry, mask, offset = (node.inputs[k] for k in ("Geometry", "Selection", "Offset"))
        if not (geometry.is_linked and mask.is_linked and not offset.is_linked):
            continue
        if (geometry.links[0].from_node.bl_idname == "GeometryNodeDeleteGeometry"
                and mask.links[0].from_node.bl_idname == "GeometryNodeRaycast"
                and mask.links[0].from_socket.name == "Is Hit"
                and all(abs(a-b) < 1e-7 for a, b in zip(offset.default_value, (-.003, 0, 0)))
                and len(node.outputs[0].links) == 1
                and node.outputs[0].links[0].to_node.bl_idname == "GeometryNodeJoinGeometry"):
            matches.append(node.name)
    if len(matches) != 1:
        raise ValueError("瞳孔边缘的原生深度节点已修改")
    group = old.copy()
    track(group)
    if on_rollback:
        on_rollback(lambda: setattr(mod, "node_group", old))
    node = group.nodes[matches[0]]
    source = node.inputs["Geometry"].links[0].from_socket
    output = node.outputs[0].links[0].to_socket
    group.nodes.remove(node)
    group.links.new(source, output)
    group[_IRIS_PLANE] = True
    mod.node_group = group


def preserve_sclera_plane(head, grid_name, track, on_rollback):
    """Remove the native ray-dependent offset before the eye-depth modifier."""
    mod = head.modifiers[grid_name]
    old = mod.node_group
    if old.get(_SCLERA_PLANE):
        return
    for n in old.nodes:
        if n.bl_idname != "GeometryNodeSetPosition":
            continue
        geom, selection, offset = (n.inputs[k] for k in ("Geometry", "Selection", "Offset"))
        if not geom.is_linked or not selection.is_linked or offset.is_linked:
            continue
        source = geom.links[0].from_node
        last = selection.links[0].from_node
        if (source.bl_idname == "GeometryNodeSubdivideMesh" and source.inputs["Level"].default_value == 5
                and last.bl_idname == "FunctionNodeBooleanMath" and last.operation == "AND"
                and last.inputs[1].is_linked and last.inputs[1].links[0].from_node.bl_idname == "GeometryNodeRaycast"
                and last.inputs[1].links[0].from_socket.name == "Is Hit"
                and all(abs(a-b) < 1e-7 for a, b in zip(offset.default_value, (-.003, 0, 0)))
                and len(n.outputs[0].links) == 1
                and n.outputs[0].links[0].to_node.bl_idname == "GeometryNodeJoinGeometry"):
            break
    else:
        raise ValueError("原生眼白底面的深度节点已修改")
    group = old.copy()
    track(group)
    if on_rollback:
        on_rollback(lambda: setattr(mod, "node_group", old))
    node = group.nodes[n.name]
    geometry = node.inputs["Geometry"].links[0].from_socket
    output = node.outputs[0].links[0].to_socket
    group.nodes.remove(node)
    group.links.new(geometry, output)
    group[_SCLERA_PLANE] = True
    mod.node_group = group


def _rest_cage_to_head(head, rig, cage):
    """Compute undeformed lattice-to-head transform regardless of active pose."""
    head_bone = rig.data.bones[cage.parent_bone]
    bone_tail_rest = head_bone.matrix_local @ Matrix.Translation((0.0, head_bone.length, 0.0))
    cage_in_rig_rest = bone_tail_rest @ cage.matrix_parent_inverse @ cage.matrix_basis
    if head.parent == rig and head.parent_type == "OBJECT":
        head_in_rig_rest = head.matrix_parent_inverse @ head.matrix_basis
    else:
        head_in_rig_rest = rig.matrix_world.inverted() @ head.matrix_world
    return head_in_rig_rest.inverted() @ cage_in_rig_rest


def install_precut(head, rig, cage, grid_name, on_rollback):
    """Replace heavy runtime eye tessellation with static lattice-aligned pre-cuts."""
    legacy = head.modifiers.get(grid_name)
    if legacy is not None:
        old_tree = legacy.node_group if legacy.type == "NODES" else None
        old_index = head.modifiers.find(legacy.name)
        if on_rollback:
            def restore(name=grid_name, tree=old_tree, idx=old_index):
                restored = head.modifiers.new(name, "NODES")
                restored.node_group = tree
                head.modifiers.move(len(head.modifiers) - 1, min(idx, len(head.modifiers) - 1))
            on_rollback(restore)
        head.modifiers.remove(legacy)

    mesh = head.data
    prev_precut = mesh.get(_PRECUT_MARK)
    if prev_precut in (3, _PRECUT_VERSION):
        if prev_precut != _PRECUT_VERSION:
            mesh[_PRECUT_MARK] = _PRECUT_VERSION
            if on_rollback:
                on_rollback(lambda prev=prev_precut: mesh.__setitem__(_PRECUT_MARK, prev))
        return

    cage_to_head = _rest_cage_to_head(head, rig, cage)
    row_normal = (cage_to_head.to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()
    stride = cage.data.points_u * cage.data.points_v
    planes = sorted(
        row_normal.dot(cage_to_head @ cage.data.points[i].co)
        for i in range(0, len(cage.data.points), stride)
    )

    keys = mesh.shape_keys
    basis = keys.reference_key.data
    orig_vert_count = len(mesh.vertices)
    moving_y_verts: set[int] = set()
    for kb in keys.key_blocks:
        if kb == keys.reference_key or "原壳体位置" in kb.name:
            continue
        for vi in range(orig_vert_count):
            if abs(kb.data[vi].co.y - basis[vi].co.y) > 0.015:
                moving_y_verts.add(vi)

    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        lid_layer = bm.faces.layers.float.get("Human247_LidCover_Upper")
        brow_layer = bm.faces.layers.float.get("BP_BrowSurface")
        eye_layer = bm.faces.layers.int.get("BP_EyeSpriteFace")
        half_layer = bm.faces.layers.int.get("BP_SkinFaceHalf")
        if lid_layer is None or brow_layer is None or eye_layer is None or half_layer is None:
            raise ValueError("头部缺少原生面部属性层：" + head.name)

        def edges_by_axis(face_pred, *, vertical: bool, min_span: float):
            edges = set()
            for face in bm.faces:
                if face_pred(face):
                    for edge in face.edges:
                        dy = abs(edge.verts[0].co.y - edge.verts[1].co.y)
                        dz = abs(edge.verts[0].co.z - edge.verts[1].co.z)
                        primary, other = (dy, dz) if vertical else (dz, dy)
                        if primary > min_span and primary > other * 2.0:
                            edges.add(edge)
            return list(edges)

        # Subdivide moving facial layers into a fine 2D grid (both vertical Y
        # and horizontal Z) so tilted frown/worried brows and eyelids follow
        # extreme 60°+ head bends with sub-0.1mm chord error.
        eye_h_cuts = 2 if prev_precut == 2 else _EYE_H_CUTS
        for pred, min_v, v_cuts, min_h, h_cuts in (
            (lambda f: f[lid_layer] > 0.5, 0.08, _LID_V_CUTS, 0.04, _LID_H_CUTS),
            (lambda f: abs(f[eye_layer]) == 1, 0.05, _EYE_V_CUTS, 0.04, eye_h_cuts),
            (lambda f: f[brow_layer] > 0.5, 0.05, _BROW_V_CUTS, 0.04, _BROW_H_CUTS),
        ):
            bm.faces.ensure_lookup_table()
            bm.edges.ensure_lookup_table()
            v_edges = edges_by_axis(pred, vertical=True, min_span=min_v)
            if v_edges and v_cuts > 0:
                bmesh.ops.subdivide_edges(bm, edges=v_edges, cuts=v_cuts, use_grid_fill=True, use_only_quads=False)
            bm.faces.ensure_lookup_table()
            bm.edges.ensure_lookup_table()
            h_edges = edges_by_axis(pred, vertical=False, min_span=min_h)
            if h_edges and h_cuts > 0:
                bmesh.ops.subdivide_edges(bm, edges=h_edges, cuts=h_cuts, use_grid_fill=True, use_only_quads=False)

        bm.verts.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        other_moving = set()
        for face in bm.faces:
            if face[lid_layer] > 0.5 or abs(face[eye_layer]) == 1 or face[brow_layer] > 0.5:
                continue
            if (face.calc_center_median().x > 0.43
                    and any(v.index < orig_vert_count and v.index in moving_y_verts for v in face.verts)):
                for edge in face.edges:
                    dy = abs(edge.verts[0].co.y - edge.verts[1].co.y)
                    dz = abs(edge.verts[0].co.z - edge.verts[1].co.z)
                    if dy > 0.05 and dy > dz * 2.0:
                        other_moving.add(edge)
        if other_moving and _LOWER_LID_CUTS > 0:
            bmesh.ops.subdivide_edges(
                bm, edges=list(other_moving), cuts=_LOWER_LID_CUTS, use_grid_fill=True, use_only_quads=False,
            )

        for offset in planes:
            bm.faces.ensure_lookup_table()
            straddling = []
            for face in bm.faces:
                if face[lid_layer] > 0.5 or abs(face[eye_layer]) == 1 or face[brow_layer] > 0.5:
                    continue
                is_back = face.calc_area() > 0.055 or face[half_layer] == 2
                is_front = face.calc_center_median().x > 0.43
                if not (is_back or is_front):
                    continue
                dots = [row_normal.dot(v.co) for v in face.verts]
                if min(dots) + 0.006 < offset < max(dots) - 0.006:
                    straddling.append(face)
            if straddling:
                geom = list({elem for f in straddling for elem in (*f.verts, *f.edges, f)})
                bmesh.ops.bisect_plane(
                    bm, geom=geom, dist=1e-6,
                    plane_co=row_normal * offset, plane_no=row_normal,
                    clear_inner=False, clear_outer=False,
                )

        bm.to_mesh(mesh)
    finally:
        bm.free()

    mesh[_PRECUT_MARK] = _PRECUT_VERSION
    if on_rollback:
        def restore_mark():
            if prev_precut is None:
                if _PRECUT_MARK in mesh:
                    del mesh[_PRECUT_MARK]
            else:
                mesh[_PRECUT_MARK] = prev_precut
        on_rollback(restore_mark)
    mesh.update()


def install(head, rig, cage, grid_name, track, on_rollback):
    _panel(rig, on_rollback)
    _face_widgets(rig, cage, track, on_rollback)
    install_precut(head, rig, cage, grid_name, on_rollback)
