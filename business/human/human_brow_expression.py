"""Native shape-key frown/worried eyes, depth alignment, and fast Workbench UV."""

from collections import defaultdict
from typing import Any, cast

import bpy
from mathutils import Vector

from ...util.geometry_nodes import get_input, input_path, set_input

_BROW_MOD = "白珀 · 主眉与副眉"
_VARIANT_MOD = "V3 只输出一型面部 · 共享外壳"
_EYE_MOD = "白珀 · 原生瞳孔表情"
_SHADOW_MOD = "白珀 · 黑脸渐变"
_LEGACY_MODS = ("眼白与瞳孔间距", "眉后皮肤 · 视口 UV")
_LEGACY_KEY_TOKENS = ("眉眼联动", "半闭眉眼接缝", "上眼皮眉缘间距")
_WORKBENCH_UV_MARK = "bp_workbench_brow_uv"
_EARLY_CULL_MARK = "bp_early_variant_cull"
_FAST_PATH_MARK = "bp_gn_fast_path_v1"
_SK_COMPACT_MARK = "bp_shape_keys_compacted_v1"
_FACE_AUTO_ALIGN = "面部控制器位置 · 自动适配"


def _sock_in(node, name):
    return next(s for s in node.inputs if s.name == name and s.enabled)


def _sock_out(node, name=None):
    if name is None:
        return next(s for s in node.outputs if s.enabled)
    return next(s for s in node.outputs if s.name == name and s.enabled)


def _swap_group(mod, new_tree):
    saved = {}
    if mod.node_group:
        for item in mod.node_group.interface.items_tree:
            if getattr(item, "in_out", None) == "INPUT" and hasattr(item, "default_value"):
                saved[item.identifier] = get_input(mod, item.identifier)
    valid_ids = {
        item.identifier
        for item in new_tree.interface.items_tree
        if getattr(item, "in_out", None) == "INPUT" and hasattr(item, "default_value")
    }
    mod.node_group = new_tree
    for key, val in saved.items():
        if key in valid_ids:
            set_input(mod, key, val)


def _make_attr(nodes, name, dtype):
    node = nodes.new("GeometryNodeInputNamedAttribute")
    node.data_type = dtype
    _sock_in(node, "Name").default_value = name
    return _sock_out(node, "Attribute")


def _make_math(nodes, link, op, a, b):
    node = nodes.new("ShaderNodeMath")
    node.operation = op
    link(a, node.inputs[0])
    if isinstance(b, (int, float)):
        node.inputs[1].default_value = b
    else:
        link(b, node.inputs[1])
    return node.outputs[0]


def _remove_legacy_hacks(transaction, head):
    """Remove legacy A60-A62 hack shape keys and heavy eye modifiers on upgrade."""
    keys = head.data.shape_keys
    if keys:
        for kb in list(keys.key_blocks):
            if any(token in kb.name for token in _LEGACY_KEY_TOKENS):
                kb.driver_remove("value")
                head.shape_key_remove(kb)
    for mod_name in _LEGACY_MODS:
        mod = head.modifiers.get(mod_name)
        if mod is not None:
            old_tree = mod.node_group if mod.type == "NODES" else None
            old_index = head.modifiers.find(mod.name)

            def restore(name=mod_name, tree=old_tree, idx=old_index):
                restored = head.modifiers.new(name, "NODES")
                restored.node_group = tree
                head.modifiers.move(len(head.modifiers) - 1, min(idx, len(head.modifiers) - 1))

            transaction.on_rollback(restore)
            head.modifiers.remove(mod)


def _calibrate_depths_and_tilt(transaction, rig, head):
    """Calibrate per-variant X planes and write clean frown/worried tilt keys.

    Depth hierarchy relative to each variant's deployed skin X (SKIN/STATIC/BROW untouched):
      BACK : target_iris - 0.00300
      IRIS : min(orig_iris, x_skin - 0.00110)
      LID  : x_skin - 0.00032  (always behind SKIN & STATIC, always in front of IRIS & BACK)

    Directly writes the four existing native tilt keys per variant (`T{v}::左眉±13°`,
    `T{v}::右眉±13°`) so BROW and LID bottom edge move together with zero seam and zero
    IRIS/BACK deformation, while LID top edge stays anchored behind the forehead.
    """
    mesh = head.data
    keys = mesh.shape_keys
    basis = keys.reference_key.data
    attrs = mesh.attributes

    variant_attr = [d.value for d in attrs["V3_HeadVariant"].data]
    lid_attr = [d.value for d in attrs["Human247_LidCover_Upper"].data]
    brow_attr = [d.value for d in attrs["BP_BrowSurface"].data]
    static_attr = [d.value for d in attrs["Human247_StaticBrow_Region"].data]
    eye_attr = [d.value for d in attrs["BP_EyeSpriteFace"].data]
    half_attr = [d.value for d in attrs["BP_SkinFaceHalf"].data]
    trans_attr = [d.value for d in attrs["V3_TransparentFill"].data]
    rest_offset_attr = attrs["BP_BrowRestOffset"].data

    vert_roles: dict[int, set[str]] = defaultdict(set)
    vert_variants: dict[int, set[int]] = defaultdict(set)
    for poly in mesh.polygons:
        idx = poly.index
        v = variant_attr[idx]
        if v < 0 or v >= 7:
            continue
        if poly.area > 0.055 or half_attr[idx] == 2:
            role = "BACK"
        elif lid_attr[idx] > 0.5:
            role = "LID"
        elif brow_attr[idx] > 0.5:
            role = "BROW"
        elif abs(eye_attr[idx]) in (1, 3):
            role = "IRIS"
        elif static_attr[idx] > 0.5:
            role = "STATIC"
        elif abs(eye_attr[idx]) == 2:
            role = "EYE2"
        elif trans_attr[idx]:
            role = "FILL"
        else:
            role = "SKIN"
        for vi in poly.vertices:
            vert_roles[vi].add(role)
            vert_variants[vi].add(v)

    def deployed_pts(slot):
        kname = f"头型状态 {slot} · 原壳体位置"
        return keys.key_blocks[kname].data if (slot > 0 and kname in keys.key_blocks) else basis

    x_skin: dict[int, float] = {}
    x_iris_orig: dict[int, float] = {}
    for slot in range(7):
        pts_v = deployed_pts(slot)
        vf = [p for p in mesh.polygons if variant_attr[p.index] == slot]
        s_xs = [pts_v[vi].co.x for p in vf if static_attr[p.index] > 0.5 for vi in p.vertices]
        i_xs = [pts_v[vi].co.x for p in vf if abs(eye_attr[p.index]) == 1 for vi in p.vertices]
        if not s_xs or not i_xs:
            raise ValueError(f"头型 T{slot} 缺少原生眼部区域：{head.name}")
        x_skin[slot] = max(s_xs)
        x_iris_orig[slot] = min(i_xs)

    saved_keys: list[tuple[str, list[Vector]]] = []
    saved_verts = [v.co.copy() for v in mesh.vertices]
    front_attr_obj = attrs.get("BP_EyeLidFrontOffset")
    saved_front = (
        [d.vector.copy() for d in front_attr_obj.data]
        if front_attr_obj is not None
        else None
    )

    def restore_keys():
        for i, co in enumerate(saved_verts):
            mesh.vertices[i].co = co
        if front_attr_obj is not None and saved_front is not None:
            for i, vec in enumerate(saved_front):
                front_attr_obj.data[i].vector = vec
        cur_sk = mesh.shape_keys
        if cur_sk is not None:
            for kname, coords in reversed(saved_keys):
                kb = cur_sk.key_blocks.get(kname)
                if kb is not None and len(kb.data) == len(coords):
                    for i, co in enumerate(coords):
                        kb.data[i].co = co
        mesh.update()

    transaction.on_rollback(restore_keys)

    # Snapshot all key blocks that will be touched for exact rollback.
    for kb in keys.key_blocks:
        saved_keys.append((kb.name, [p.co.copy() for p in kb.data]))

    for vi, roles in vert_roles.items():
        vs = list(vert_variants[vi])
        if len(vs) != 1:
            continue
        slot = vs[0]
        xs = x_skin[slot]
        target_iris = min(x_iris_orig[slot], xs - 0.00230)
        if roles == {"BACK"}:
            target = target_iris - 0.00350
        elif roles == {"IRIS"}:
            target = target_iris
            if front_attr_obj is not None:
                # Keep lid-front eye expressions (e.g. spiral/heart with brows off)
                # cleanly ahead of SKIN and BROW after IRIS is recessed.
                front_attr_obj.data[vi].vector = Vector((xs + 0.00220 - target_iris, 0.0, 0.0))
        elif roles == {"LID"}:
            target = xs - 0.00110
        else:
            continue
        # Keep base mesh vertices synchronized with Basis so downstream bmesh
        # pre-cuts preserve the exact calibrated depth planes.
        mesh.vertices[vi].co.x = target
        for kb in keys.key_blocks:
            kb.data[vi].co.x = target

    # Recompute rig-space rest coordinates from the depth-calibrated Basis.
    to_rig = rig.matrix_world.inverted() @ head.matrix_world
    to_rig_rot = to_rig.to_3x3()
    to_mesh_rot = to_rig_rot.inverted()
    rig_basis = [to_rig @ p.co for p in basis]
    rig_brow_x = [rig_basis[i].x + (to_rig_rot @ rest_offset_attr[i].vector).x for i in range(len(basis))]

    # Tuck the bottom lip of LID slightly behind BROW (+3.2mm) so viewing from
    # below never exposes a skin sliver beneath the forward brow strip.
    lid_tuck = 0.0032

    for slot in range(7):
        vf = [p for p in mesh.polygons if variant_attr[p.index] == slot]
        pts_v = deployed_pts(slot)
        rig_shell = {vi: to_rig @ pts_v[vi].co for p in vf for vi in p.vertices}
        for side, side_cn in (("L", "左"), ("R", "右")):
            sign = 1 if side == "L" else -1
            brow_vs = {
                vi for p in vf if brow_attr[p.index] > 0.5
                for vi in p.vertices if sign * rig_basis[vi].x > 0
            }
            lid_vs = {
                vi for p in vf if lid_attr[p.index] > 0.5
                for vi in p.vertices if sign * rig_basis[vi].x > 0
            }
            vis_inner = min(sign * rig_brow_x[i] for i in brow_vs)
            vis_width = max(sign * rig_brow_x[i] for i in brow_vs) - vis_inner
            lid_z_min = min(rig_shell[i].z for i in lid_vs)
            lid_z_max = max(rig_shell[i].z for i in lid_vs)
            brow_z_min = min(rig_shell[i].z for i in brow_vs)
            lid_base_align = brow_z_min - lid_z_min
            eye_width = max(sign * rig_basis[i].x for i in brow_vs) - min(sign * rig_basis[i].x for i in brow_vs)
            drop = 0.48 * eye_width
            lid_span_z = max(lid_z_max - lid_z_min, 1e-5)

            # Apply a gentle upward tuck on LID's bottom edge in rest/blink keys
            # so slight blinks without frown also hide LID cleanly behind BROW.
            tuck_vec = to_mesh_rot @ Vector((0.0, 0.0, lid_tuck))
            blink_key = next(
                (kb for kb in keys.key_blocks if kb.name.startswith(f"T{slot}::闭{side_cn}")),
                None,
            )
            for i in lid_vs:
                w = min(1.0, max(0.0, (lid_z_max - rig_shell[i].z) / lid_span_z))
                if w > 0.001:
                    delta = tuck_vec * w
                    # Keep full-blink closure seal unchanged by offsetting blink_key back.
                    mesh.vertices[i].co += delta
                    basis[i].co += delta
                    for kb in keys.key_blocks:
                        if kb == keys.reference_key or kb == blink_key:
                            continue
                        kb.data[i].co += delta

            for frown, suffix in ((True, "+13°"), (False, "-13°")):
                matches = [
                    kb for kb in keys.key_blocks
                    if kb.name.startswith(f"T{slot}::") and kb.name.endswith(side_cn + "眉" + suffix)
                ]
                if len(matches) != 1:
                    raise ValueError(f"头型 T{slot} 缺少原生旋眉形态键：{side_cn}眉{suffix}")
                kb = matches[0]
                for i in range(len(basis)):
                    kb.data[i].co = basis[i].co.copy()
                for i in brow_vs:
                    u = min(1.0, max(0.0, (sign * rig_brow_x[i] - vis_inner) / vis_width))
                    dz = -drop * ((1.0 - u) if frown else u)
                    kb.data[i].co = basis[i].co + to_mesh_rot @ Vector((0.0, 0.0, dz))
                for i in lid_vs:
                    u = min(1.0, max(0.0, (sign * rig_basis[i].x - vis_inner) / vis_width))
                    dz_bot = -drop * ((1.0 - u) if frown else u) + lid_base_align
                    w = min(1.0, max(0.0, (lid_z_max - rig_shell[i].z) / lid_span_z))
                    kb.data[i].co = basis[i].co + to_mesh_rot @ Vector((0.0, 0.0, dz_bot * w))

    mesh.update()


def _install_early_variant_cull(transaction, head):
    """Cull inactive head variants at the entrance of the first face modifier."""
    b_mod = head.modifiers.get(_BROW_MOD)
    v_mod = head.modifiers.get(_VARIANT_MOD)
    if not b_mod or not v_mod or b_mod.type != "NODES" or v_mod.type != "NODES":
        return
    old_tree = b_mod.node_group
    if not old_tree or old_tree.get(_EARLY_CULL_MARK):
        return
    b_tree = transaction.track(old_tree.copy())
    b_tree.name = "白珀 · 预筛头型与双眉贴片"
    s_head = b_tree.interface.new_socket(name="头型", in_out="INPUT", socket_type="NodeSocketInt")
    s_single = b_tree.interface.new_socket(name="单眼原皮侧", in_out="INPUT", socket_type="NodeSocketInt")

    transaction.on_rollback(lambda: _swap_group(b_mod, old_tree))
    _swap_group(b_mod, b_tree)

    bnodes, blink = b_tree.nodes, b_tree.links.new
    b_in = next(n for n in bnodes if n.bl_idname == "NodeGroupInput")
    geo_out = b_in.outputs[0]
    old_targets = [edge.to_socket for edge in list(geo_out.links)]
    for edge in list(geo_out.links):
        b_tree.links.remove(edge)

    v_attr = _make_attr(bnodes, "V3_HeadVariant", "INT")
    is_nonneg = _make_math(bnodes, blink, "GREATER_THAN", v_attr, -0.5)

    not_active = bnodes.new("FunctionNodeCompare")
    not_active.data_type = "INT"
    not_active.operation = "NOT_EQUAL"
    blink(v_attr, _sock_in(not_active, "A"))
    blink(b_in.outputs[s_head.identifier], _sock_in(not_active, "B"))

    single_nz = bnodes.new("FunctionNodeCompare")
    single_nz.data_type = "INT"
    single_nz.operation = "NOT_EQUAL"
    blink(b_in.outputs[s_single.identifier], _sock_in(single_nz, "A"))
    _sock_in(single_nz, "B").default_value = 0

    is_v7 = bnodes.new("FunctionNodeCompare")
    is_v7.data_type = "INT"
    is_v7.operation = "EQUAL"
    blink(v_attr, _sock_in(is_v7, "A"))
    _sock_in(is_v7, "B").default_value = 7

    keep_v7 = _make_math(bnodes, blink, "MULTIPLY", _sock_out(single_nz), _sock_out(is_v7))
    not_keep_v7 = _make_math(bnodes, blink, "LESS_THAN", keep_v7, 0.5)
    del_sel = _make_math(
        bnodes, blink, "MULTIPLY",
        _make_math(bnodes, blink, "MULTIPLY", is_nonneg, _sock_out(not_active)),
        not_keep_v7,
    )

    del_node = bnodes.new("GeometryNodeDeleteGeometry")
    del_node.domain = "FACE"
    blink(geo_out, _sock_in(del_node, "Geometry"))
    blink(_make_math(bnodes, blink, "GREATER_THAN", del_sel, 0.5), _sock_in(del_node, "Selection"))
    culled_geo = _sock_out(del_node, "Geometry")
    for tgt in old_targets:
        blink(culled_geo, tgt)

    v_items = {
        it.name: it.identifier
        for it in v_mod.node_group.interface.items_tree
        if getattr(it, "in_out", None) == "INPUT"
    }
    for sock_name, new_id in (("头型", s_head.identifier), ("单眼原皮侧", s_single.identifier)):
        orig_id = v_items[sock_name]
        set_input(b_mod, new_id, get_input(v_mod, orig_id))
        orig_dp = input_path(v_mod, orig_id)
        new_dp = input_path(b_mod, new_id)
        if head.animation_data:
            src_fc = head.animation_data.drivers.find(orig_dp)
            if src_fc is not None:
                dst_drv = head.driver_add(new_dp).driver
                transaction.on_rollback(lambda p=new_dp: head.driver_remove(p))
                dst_drv.type = src_fc.driver.type
                dst_drv.expression = src_fc.driver.expression
                for sv in src_fc.driver.variables:
                    dv = dst_drv.variables.new()
                    dv.name = sv.name
                    dv.type = sv.type
                    for st, dt in zip(sv.targets, dv.targets):
                        if dv.type == "SINGLE_PROP":
                            dt.id_type = st.id_type
                        dt.id = st.id
                        if st.bone_target:
                            dt.bone_target = st.bone_target
                        if st.data_path:
                            dt.data_path = st.data_path
                        dt.transform_type = st.transform_type
                        dt.transform_space = st.transform_space
                        dt.rotation_mode = st.rotation_mode
    b_tree[_EARLY_CULL_MARK] = True


def _fuse_workbench_brow_uv(transaction, head):
    """Write calibrated skin UVs for LID and STATIC into active UV for Workbench Texture."""
    s_mod = head.modifiers.get(_SHADOW_MOD)
    if not s_mod or s_mod.type != "NODES" or not s_mod.node_group:
        return
    old_tree = s_mod.node_group
    if old_tree.get(_WORKBENCH_UV_MARK):
        return
    s_tree = transaction.track(old_tree.copy())
    s_tree.name = "白珀 · 黑脸渐变与眉后视口UV"
    transaction.on_rollback(lambda: _swap_group(s_mod, old_tree))
    _swap_group(s_mod, s_tree)

    nodes, link = s_tree.nodes, s_tree.links.new
    s_out = next(n for n in nodes if n.bl_idname == "NodeGroupOutput" and getattr(n, "is_active_output", True))
    cur_geo = s_out.inputs[0].links[0].from_socket
    active_uv = head.data.uv_layers.active.name

    upper_f = _make_attr(nodes, "Human247_LidCover_Upper", "FLOAT")
    static_f = _make_attr(nodes, "Human247_StaticBrow_Region", "FLOAT")
    var_f = _make_attr(nodes, "V3_HeadVariant", "INT")
    sel_f = _make_math(
        nodes, link, "MULTIPLY",
        _make_math(nodes, link, "MAXIMUM", upper_f, static_f),
        _make_math(nodes, link, "LESS_THAN", var_f, 7),
    )

    sw_uv = nodes.new("GeometryNodeSwitch")
    sw_uv.input_type = "VECTOR"
    link(_make_math(nodes, link, "GREATER_THAN", static_f, 0.5), _sock_in(sw_uv, "Switch"))
    link(_make_attr(nodes, "Human247_LidCover_CurrentUV", "FLOAT_VECTOR"), _sock_in(sw_uv, "False"))
    link(_make_attr(nodes, "Human247_StaticBrow_CurrentUV", "FLOAT_VECTOR"), _sock_in(sw_uv, "True"))

    store_uv = nodes.new("GeometryNodeStoreNamedAttribute")
    store_uv.domain = "CORNER"
    store_uv.data_type = "FLOAT2"
    _sock_in(store_uv, "Name").default_value = active_uv
    link(cur_geo, _sock_in(store_uv, "Geometry"))
    link(_make_math(nodes, link, "GREATER_THAN", sel_f, 0.5), _sock_in(store_uv, "Selection"))
    link(_sock_out(sw_uv), _sock_in(store_uv, "Value"))
    link(_sock_out(store_uv, "Geometry"), s_out.inputs[0])
    s_tree[_WORKBENCH_UV_MARK] = True


def _install_variant_face_align(transaction, rig, head):
    """Auto-shift 面部控制器位置 to match the active T0..T6 head eye height."""
    from .human_parts import _edit_rig

    if "面部控制器位置" not in rig.data.bones or "面部兼容" not in rig.data.bones:
        return
    mesh = head.data
    keys = mesh.shape_keys
    if not keys or "头型状态 2 · 原壳体位置" not in keys.key_blocks:
        return
    basis = keys.reference_key.data
    var_a = mesh.attributes["V3_HeadVariant"].data
    role_a = mesh.attributes["BP_EyeSpriteFace"].data
    to_rig = rig.matrix_world.inverted() @ head.matrix_world

    def eye_center_z(slot):
        pts = keys.key_blocks[f"头型状态 {slot} · 原壳体位置"].data if slot > 0 else basis
        zs = [
            (to_rig @ pts[vi].co).z
            for p in mesh.polygons
            if var_a[p.index].value == slot and role_a[p.index].value == 2
            for vi in p.vertices
        ]
        return (min(zs) + max(zs)) * 0.5 if zs else None

    z0, z2 = eye_center_z(0), eye_center_z(2)
    if z0 is None or z2 is None or abs(z2 - z0) < 1e-4:
        return
    pixel_step = (z2 - z0) * 0.5

    face_bone = rig.data.bones["面部控制器位置"]
    local_up = face_bone.matrix_local.to_3x3().inverted() @ Vector((0.0, 0.0, 1.0))
    axis = max(range(3), key=lambda i: abs(local_up[i]))
    signed_step = round(pixel_step * (1.0 if local_up[axis] >= 0 else -1.0), 6)

    if _FACE_AUTO_ALIGN not in rig.data.bones:
        old_parent = face_bone.parent.name if face_bone.parent else None

        def restore_bone(parent_name=old_parent):
            with _edit_rig(rig) as bones:
                if "面部控制器位置" in bones and parent_name and parent_name in bones:
                    bones["面部控制器位置"].parent = bones[parent_name]
                if _FACE_AUTO_ALIGN in bones:
                    bones.remove(bones[_FACE_AUTO_ALIGN])

        transaction.on_rollback(restore_bone)
        with _edit_rig(rig) as bones:
            face = bones["面部控制器位置"]
            helper = bones.new(_FACE_AUTO_ALIGN)
            helper.head = face.head.copy()
            helper.tail = face.tail.copy()
            helper.roll = face.roll
            helper.parent = face.parent
            helper.use_connect = False
            helper.use_deform = False
            face.parent = helper
            face.use_connect = False

    from ...util.bone_visibility import set_bone_hidden

    helper_pb = rig.pose.bones[_FACE_AUTO_ALIGN]
    set_bone_hidden(helper_pb, True)
    helper_pb.lock_rotation = (True, True, True)
    helper_pb.lock_rotation_w = True
    helper_pb.lock_scale = (True, True, True)

    dp = f'pose.bones["{_FACE_AUTO_ALIGN}"].location'
    existing = rig.animation_data.drivers.find(dp, index=axis) if rig.animation_data else None
    if existing is None:
        fc = rig.driver_add(dp, axis)
        transaction.on_rollback(lambda p=dp, idx=axis: rig.driver_remove(p, idx))
        drv = fc.driver
        drv.type = "SCRIPTED"
        var = drv.variables.new()
        var.name = "z"
        var.type = "SINGLE_PROP"
        var.targets[0].id_type = "OBJECT"
        var.targets[0].id = rig
        var.targets[0].data_path = 'pose.bones["面部兼容"].location[2]'
        drv.expression = (
            f"(max(0,floor(-z*25+1e-5)) if floor(-z*25+1e-5)<3 "
            f"else (floor(-z*25+1e-5)-3.5 if floor(-z*25+1e-5)<7 else 0))*{signed_step}"
        )


def _driver_signature(fc):
    d = fc.driver
    vars_sig = tuple(
        (
            v.name,
            v.type,
            tuple(
                (
                    t.id.name if t.id else None,
                    t.id_type,
                    t.bone_target,
                    t.transform_type,
                    t.transform_space,
                    t.rotation_mode,
                    t.data_path,
                )
                for t in v.targets
            ),
        )
        for v in d.variables
    )
    kfs = tuple((kp.co[0], kp.co[1], kp.interpolation) for kp in fc.keyframe_points)
    mods = tuple(m.type for m in fc.modifiers)
    return (d.type, (d.expression or "").strip(), vars_sig, kfs, mods, fc.mute)


def _snapshot_driver(fc):
    d = fc.driver
    return {
        "type": d.type,
        "expression": d.expression,
        "mute": fc.mute,
        "vars": [
            (
                v.name,
                v.type,
                [
                    (
                        t.id,
                        t.id_type,
                        t.bone_target,
                        t.transform_type,
                        t.transform_space,
                        t.rotation_mode,
                        t.data_path,
                    )
                    for t in v.targets
                ],
            )
            for v in d.variables
        ],
    }


def _restore_driver(owner, data_path, snap):
    fc = owner.driver_add(data_path)
    fc.mute = snap["mute"]
    d = fc.driver
    d.type = snap["type"]
    d.expression = snap["expression"]
    for vname, vtype, targets in snap["vars"]:
        v = d.variables.new()
        v.name = vname
        v.type = vtype
        for target_info, dt in zip(targets, v.targets):
            tid, tid_type, bone, ttype, tspace, rmode, dp = target_info
            if vtype == "SINGLE_PROP":
                dt.id_type = tid_type
            dt.id = tid
            if bone:
                dt.bone_target = bone
            if dp:
                dt.data_path = dp
            dt.transform_type = ttype
            dt.transform_space = tspace
            dt.rotation_mode = rmode


def _compact_head_shape_keys(transaction, head):
    """Merge disjoint per-variant facial shape keys sharing identical drivers (196 -> 34)."""
    import numpy as np

    mesh = head.data
    if mesh.get(_SK_COMPACT_MARK):
        return
    sk = mesh.shape_keys
    if not sk or not sk.animation_data or len(sk.key_blocks) <= 40:
        return

    # Skip keys that have custom action/NLA animation on their values.
    animated_paths: set[str] = set()
    ad = sk.animation_data
    if ad.action:
        from ...util.animation import action_fcurves
        slot = getattr(ad, "action_slot", None)
        for fc in action_fcurves(ad.action, slot=slot):
            animated_paths.add(fc.data_path)
    for track in ad.nla_tracks:
        for strip in track.strips:
            if strip.action:
                from ...util.animation import action_fcurves
                for fc in action_fcurves(strip.action):
                    animated_paths.add(fc.data_path)

    basis = sk.reference_key
    nv = len(basis.data)
    bco = np.empty(nv * 3, dtype=np.float32)
    basis.data.foreach_get("co", bco)
    bco = bco.reshape(nv, 3)

    drv_by_path = {fc.data_path: fc for fc in ad.drivers}
    groups: dict[Any, list[Any]] = defaultdict(list)
    for kb in list(sk.key_blocks)[1:]:
        dp = kb.path_from_id("value")
        if dp in animated_paths:
            continue
        fc = drv_by_path.get(dp)
        if fc is None:
            continue
        sig = (_driver_signature(fc), round(kb.slider_min, 4), round(kb.slider_max, 4), kb.vertex_group)
        groups[sig].append(kb)

    rollback_masters: list[tuple[str, Any]] = []
    rollback_removed: list[dict[str, Any]] = []
    merged_any = False

    for kbs in groups.values():
        if len(kbs) <= 1:
            continue
        # Ensure T0:: key is master when present so drivers referencing T0::缩小眼睛 stay valid.
        kbs.sort(key=lambda k: (0 if k.name.startswith("T0::") else 1, k.name))
        coords_list = []
        masks_list = []
        seen_mask = np.zeros(nv, dtype=np.bool_)
        disjoint = True
        for kb in kbs:
            co = np.empty(nv * 3, dtype=np.float32)
            kb.data.foreach_get("co", co)
            co = co.reshape(nv, 3)
            mask = np.abs(co - bco).max(axis=1) > 1e-6
            if np.any(seen_mask & mask):
                disjoint = False
                break
            seen_mask |= mask
            coords_list.append(co)
            masks_list.append(mask)
        if not disjoint:
            continue

        master = kbs[0]
        mco = coords_list[0].copy()
        rollback_masters.append((master.name, coords_list[0].ravel().copy()))
        for other, oco, omask in zip(kbs[1:], coords_list[1:], masks_list[1:]):
            mco[omask] = oco[omask]
            dp = other.path_from_id("value")
            fc = drv_by_path.get(dp)
            rollback_removed.append({
                "name": other.name,
                "co": oco.ravel().copy(),
                "slider_min": other.slider_min,
                "slider_max": other.slider_max,
                "vertex_group": other.vertex_group,
                "driver": _snapshot_driver(fc) if fc is not None else None,
            })
            other.driver_remove("value")
            head.shape_key_remove(other)
            merged_any = True
        master.data.foreach_set("co", mco.ravel())

    if merged_any:
        def undo_compact():
            cur_sk = mesh.shape_keys
            if not cur_sk:
                return
            for mname, old_flat in rollback_masters:
                kb = cur_sk.key_blocks.get(mname)
                if kb is not None:
                    kb.data.foreach_set("co", old_flat)
            for info in rollback_removed:
                kb = head.shape_key_add(name=info["name"], from_mix=False)
                kb.slider_min = info["slider_min"]
                kb.slider_max = info["slider_max"]
                kb.vertex_group = info["vertex_group"]
                kb.data.foreach_set("co", info["co"])
                if info["driver"] is not None:
                    _restore_driver(cur_sk, kb.path_from_id("value"), info["driver"])
            if _SK_COMPACT_MARK in mesh:
                del mesh[_SK_COMPACT_MARK]
            mesh.update()

        transaction.on_rollback(undo_compact)
        mesh[_SK_COMPACT_MARK] = 1
        mesh.update()


def _or_bool(nodes, link, a, b):
    n = nodes.new("FunctionNodeBooleanMath")
    n.operation = "OR"
    link(a, n.inputs[0])
    link(b, n.inputs[1])
    return n.outputs[0]


def _and_bool(nodes, link, a, b):
    n = nodes.new("FunctionNodeBooleanMath")
    n.operation = "AND"
    link(a, n.inputs[0])
    link(b, n.inputs[1])
    return n.outputs[0]


def _install_brow_fast_path(transaction, head):
    """Skip closed-brow strip split/join/14 UV writes on default normal brows."""
    b_mod = head.modifiers.get(_BROW_MOD)
    if not b_mod or b_mod.type != "NODES" or not b_mod.node_group:
        return
    old_tree = b_mod.node_group
    if old_tree.get(_FAST_PATH_MARK) or not old_tree.get(_EARLY_CULL_MARK):
        return
    items = {
        it.name: it.identifier
        for it in old_tree.interface.items_tree
        if getattr(it, "in_out", None) == "INPUT"
    }
    required = ("左眼表情", "右眼表情", "隐藏普通眉毛", "采用内置皮肤眉位", "头型")
    if not all(name in items for name in required):
        return

    b_tree = transaction.track(old_tree.copy())
    b_tree.name = old_tree.name
    transaction.on_rollback(lambda: _swap_group(b_mod, old_tree))
    _swap_group(b_mod, b_tree)

    nodes, link = b_tree.nodes, b_tree.links.new
    g_in = next(n for n in nodes if n.bl_idname == "NodeGroupInput")
    g_out = next(n for n in nodes if n.bl_idname == "NodeGroupOutput" and getattr(n, "is_active_output", True))
    if not g_in.outputs[0].links or not g_out.inputs[0].links:
        return
    cull_node = g_in.outputs[0].links[0].to_node
    if cull_node.bl_idname != "GeometryNodeDeleteGeometry":
        return
    culled_geo = _sock_out(cull_node, "Geometry")
    full_geo = g_out.inputs[0].links[0].from_socket

    # Gate the 14 per-variant UV stores in the active branch to the selected variant only.
    head_sock = g_in.outputs[items["头型"]]
    layout_sock = g_in.outputs[items["采用内置皮肤眉位"]]
    variant_eq: dict[int, Any] = {}
    for n in list(nodes):
        if n.bl_idname != "GeometryNodeStoreNamedAttribute":
            continue
        aname = n.inputs["Name"].default_value
        slot = None
        if aname.startswith("V3_UV_") and aname[6:].isdigit():
            slot = int(aname[6:])
        elif aname.startswith("Human243_HD_UV_") and aname[15:].isdigit():
            slot = int(aname[15:])
        if slot is None or not (0 <= slot < 7):
            continue
        if slot not in variant_eq:
            cmp = nodes.new("FunctionNodeCompare")
            cmp.data_type = "INT"
            cmp.operation = "EQUAL"
            link(head_sock, _sock_in(cmp, "A"))
            _sock_in(cmp, "B").default_value = slot
            variant_eq[slot] = _and_bool(nodes, link, layout_sock, _sock_out(cmp))
        sel_in = _sock_in(n, "Selection")
        for edge in list(sel_in.links):
            b_tree.links.remove(edge)
        link(variant_eq[slot], sel_in)

    # Bypass the entire detached-strip branch when using default normal brows.
    need_brow = _or_bool(
        nodes, link,
        _or_bool(nodes, link, g_in.outputs[items["左眼表情"]], g_in.outputs[items["右眼表情"]]),
        g_in.outputs[items["隐藏普通眉毛"]],
    )
    sw = nodes.new("GeometryNodeSwitch")
    sw.input_type = "GEOMETRY"
    link(need_brow, _sock_in(sw, "Switch"))
    link(culled_geo, _sock_in(sw, "False"))
    link(full_geo, _sock_in(sw, "True"))
    for edge in list(g_out.inputs[0].links):
        b_tree.links.remove(edge)
    link(_sock_out(sw), g_out.inputs[0])
    b_tree[_FAST_PATH_MARK] = True


def _install_eye_fast_path(transaction, head):
    """Skip 6 SeparateGeometry + 2 BoundBox + 2 JoinGeometry on default neutral eyes."""
    e_mod = head.modifiers.get(_EYE_MOD)
    if not e_mod or e_mod.type != "NODES" or not e_mod.node_group:
        return
    old_tree = e_mod.node_group
    if old_tree.get(_FAST_PATH_MARK):
        return
    items = {
        it.name: it.identifier
        for it in old_tree.interface.items_tree
        if getattr(it, "in_out", None) == "INPUT"
    }
    required = ("左眼表情", "右眼表情", "左眼宽度", "右眼宽度", "左眼高度", "右眼高度", "原生缩眼形态", "纯色闭眼眉纹")
    if not all(name in items for name in required):
        return

    e_tree = transaction.track(old_tree.copy())
    e_tree.name = old_tree.name
    transaction.on_rollback(lambda: _swap_group(e_mod, old_tree))
    _swap_group(e_mod, e_tree)

    nodes, link = e_tree.nodes, e_tree.links.new
    g_in = next(n for n in nodes if n.bl_idname == "NodeGroupInput")
    g_out = next(n for n in nodes if n.bl_idname == "NodeGroupOutput" and getattr(n, "is_active_output", True))
    if not g_out.inputs[0].links:
        return
    full_geo = g_out.inputs[0].links[0].from_socket

    # Lightweight fast path: write active UV for Workbench and delete alpha-hole faces (|role| == 2).
    active_uv = next((l.name for l in head.data.uv_layers if l.active_render), head.data.uv_layers.active.name)
    st_uv = nodes.new("GeometryNodeStoreNamedAttribute")
    st_uv.data_type, st_uv.domain = "FLOAT2", "CORNER"
    _sock_in(st_uv, "Name").default_value = active_uv
    link(g_in.outputs[0], _sock_in(st_uv, "Geometry"))
    link(_make_attr(nodes, "V6_CurrentSkinUV", "FLOAT_VECTOR"), _sock_in(st_uv, "Value"))

    role = _make_attr(nodes, "BP_EyeSpriteFace", "INT")
    abs_role = nodes.new("ShaderNodeMath")
    abs_role.operation = "ABSOLUTE"
    link(role, abs_role.inputs[0])
    is_hole = _make_math(nodes, link, "COMPARE", abs_role.outputs[0], 2.0)
    del_hole = nodes.new("GeometryNodeDeleteGeometry")
    del_hole.domain = "FACE"
    link(_sock_out(st_uv, "Geometry"), _sock_in(del_hole, "Geometry"))
    link(is_hole, _sock_in(del_hole, "Selection"))
    fast_geo = _sock_out(del_hole, "Geometry")

    def int_nz(sock):
        c = nodes.new("FunctionNodeCompare")
        c.data_type = "INT"
        c.operation = "NOT_EQUAL"
        link(sock, _sock_in(c, "A"))
        _sock_in(c, "B").default_value = 0
        return _sock_out(c)

    def float_diff(sock, target):
        sub = _make_math(nodes, link, "SUBTRACT", sock, target) if target != 0.0 else sock
        ab = nodes.new("ShaderNodeMath")
        ab.operation = "ABSOLUTE"
        link(sub, ab.inputs[0])
        return _make_math(nodes, link, "GREATER_THAN", ab.outputs[0], 1e-4)

    cond = _or_bool(nodes, link, int_nz(g_in.outputs[items["左眼表情"]]), int_nz(g_in.outputs[items["右眼表情"]]))
    cond = _or_bool(nodes, link, cond, g_in.outputs[items["纯色闭眼眉纹"]])
    for name in ("左眼宽度", "右眼宽度", "左眼高度", "右眼高度"):
        cond = _or_bool(nodes, link, cond, float_diff(g_in.outputs[items[name]], 1.0))
    cond = _or_bool(nodes, link, cond, float_diff(g_in.outputs[items["原生缩眼形态"]], 0.0))

    sw = nodes.new("GeometryNodeSwitch")
    sw.input_type = "GEOMETRY"
    link(cond, _sock_in(sw, "Switch"))
    link(fast_geo, _sock_in(sw, "False"))
    link(full_geo, _sock_in(sw, "True"))
    for edge in list(g_out.inputs[0].links):
        e_tree.links.remove(edge)
    link(_sock_out(sw), g_out.inputs[0])
    e_tree[_FAST_PATH_MARK] = True


def _install_shadow_fast_path(transaction, rig, head):
    """Bypass per-corner BP_FaceShadowCoordinates writes unless black-face expression (4) is active."""
    from .human_eye_selector import mode_expression

    s_mod = head.modifiers.get(_SHADOW_MOD)
    if not s_mod or s_mod.type != "NODES" or not s_mod.node_group:
        return
    old_tree = s_mod.node_group
    if old_tree.get(_FAST_PATH_MARK):
        return
    shadow_stores = [
        n for n in old_tree.nodes
        if n.bl_idname == "GeometryNodeStoreNamedAttribute"
        and n.inputs["Name"].default_value == "BP_FaceShadowCoordinates"
    ]
    if len(shadow_stores) != 1:
        return

    s_tree = transaction.track(old_tree.copy())
    s_tree.name = old_tree.name
    active_sock = s_tree.interface.new_socket(name="黑脸激活", in_out="INPUT", socket_type="NodeSocketBool")
    active_sock.default_value = False
    transaction.on_rollback(lambda: _swap_group(s_mod, old_tree))
    _swap_group(s_mod, s_tree)

    nodes, link = s_tree.nodes, s_tree.links.new
    g_in = next(n for n in nodes if n.bl_idname == "NodeGroupInput")
    sh_store = next(
        n for n in nodes
        if n.bl_idname == "GeometryNodeStoreNamedAttribute"
        and n.inputs["Name"].default_value == "BP_FaceShadowCoordinates"
    )
    in_sock = _sock_in(sh_store, "Geometry").links[0].from_socket
    out_targets = [e.to_socket for e in list(_sock_out(sh_store, "Geometry").links)]
    for e in list(_sock_out(sh_store, "Geometry").links):
        s_tree.links.remove(e)

    sw = nodes.new("GeometryNodeSwitch")
    sw.input_type = "GEOMETRY"
    link(g_in.outputs[active_sock.identifier], _sock_in(sw, "Switch"))
    link(in_sock, _sock_in(sw, "False"))
    link(_sock_out(sh_store, "Geometry"), _sock_in(sw, "True"))
    for tgt in out_targets:
        link(_sock_out(sw), tgt)

    dp = input_path(s_mod, active_sock.identifier)
    fc = head.driver_add(dp)
    transaction.on_rollback(lambda p=dp: head.driver_remove(p))
    fc.driver.type = "SCRIPTED"
    fc.driver.expression = f"({mode_expression(fc.driver, rig)}) == 4"
    s_tree[_FAST_PATH_MARK] = True


def _strip_unused_variant_uvs(transaction, head):
    """Drop unused per-variant UV layers after V3 selects V6_CurrentSkinUV (keep V3_UV_0 for shader)."""
    v_mod = head.modifiers.get(_VARIANT_MOD)
    if not v_mod or v_mod.type != "NODES" or not v_mod.node_group:
        return
    old_tree = v_mod.node_group
    if old_tree.get(_FAST_PATH_MARK):
        return
    v_tree = transaction.track(old_tree.copy())
    v_tree.name = old_tree.name
    transaction.on_rollback(lambda: _swap_group(v_mod, old_tree))
    _swap_group(v_mod, v_tree)

    nodes, link = v_tree.nodes, v_tree.links.new
    g_out = next(n for n in nodes if n.bl_idname == "NodeGroupOutput" and getattr(n, "is_active_output", True))
    if not g_out.inputs[0].links:
        return
    cur = g_out.inputs[0].links[0].from_socket
    v_tree.links.remove(g_out.inputs[0].links[0])

    # Use exact attribute names (no pattern_mode) for full Blender 4.5 - 5.3 compatibility.
    for prefix, start in (("Human243_HD_UV_", 0), ("V3_UV_", 1)):
        for k in range(start, 8):
            rm = nodes.new("GeometryNodeRemoveAttribute")
            _sock_in(rm, "Name").default_value = f"{prefix}{k}"
            link(cur, _sock_in(rm, "Geometry"))
            cur = _sock_out(rm, "Geometry")

    link(cur, g_out.inputs[0])
    v_tree[_FAST_PATH_MARK] = True


def optimize_runtime(transaction, rig, objects):
    """Schema 21 runtime optimization: compact head shape keys and install GN lazy fast paths."""
    head, = [o for o in objects if o.type == "MESH" and "V3_HeadVariant" in o.data.attributes]
    mesh = head.data
    if transaction.owner is not None:
        from ...util.ownership import require_no_external_users, require_owned

        require_owned(transaction.owner, (head, mesh, mesh.shape_keys))
        require_no_external_users(cast(Any, bpy.context.scene), transaction.owner, (mesh, mesh.shape_keys))
    _compact_head_shape_keys(transaction, head)
    _install_brow_fast_path(transaction, head)
    _strip_unused_variant_uvs(transaction, head)
    _install_eye_fast_path(transaction, head)
    _install_shadow_fast_path(transaction, rig, head)


def install(transaction, rig, objects):
    from . import human_closed_lids

    head, = [o for o in objects if o.type == "MESH" and "V3_HeadVariant" in o.data.attributes]
    mesh = head.data
    if transaction.owner is not None:
        from ...util.ownership import require_no_external_users, require_owned

        require_owned(transaction.owner, (head, mesh, mesh.shape_keys))
        require_no_external_users(cast(Any, bpy.context.scene), transaction.owner, (mesh, mesh.shape_keys))
    _remove_legacy_hacks(transaction, head)
    _calibrate_depths_and_tilt(transaction, rig, head)
    human_closed_lids.preserve_middle_brow_uv(transaction, objects)
    _install_early_variant_cull(transaction, head)
    _fuse_workbench_brow_uv(transaction, head)
    _install_variant_face_align(transaction, rig, head)
