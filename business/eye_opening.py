"""Extend the existing blink controls on a newly appended character."""

import bmesh


def enable_lift(rig):
    """Mirror each rig's authored negative travel without changing its closing range."""
    bones = rig.pose.bones
    master = bones["双眼 · 眨眼"]
    for pb in (master, bones["L.眼皮"], bones["R.眼皮"]):
        for limit in pb.constraints:
            if limit.type == "LIMIT_LOCATION" and limit.use_max_z:
                limit.max_z = max(limit.max_z, -limit.min_z)
        if pb != master:
            link = next(c for c in pb.constraints
                        if c.type == "TRANSFORM" and c.target == rig and c.subtarget == master.name)
            link.from_max_z = -link.from_min_z
            link.to_max_z = -link.to_min_z
    rig.update_tag()


def add_lift(obj, rig, side, offsets, *, controlled=False, channel=None, travel=0.1):
    """Store local displacements once. The normal Blender pose evaluation drives the key."""
    if not offsets or travel <= 0.00001:
        raise ValueError(f"{obj.name} 缺少 {side} 眼皮开合范围")
    if obj.data.shape_keys is None:
        obj.shape_key_add(name="Basis", from_mix=False)
    keys = obj.data.shape_keys
    if keys is None:
        raise ValueError(f"{obj.name} 无法创建眼皮形态键")
    name = f"{side} · 睁大眼睛"
    if name in keys.key_blocks:
        raise ValueError(f"{obj.name} 已有形态键 {name}")
    key = obj.shape_key_add(name=name, from_mix=False)
    basis = keys.reference_key.data
    for i, delta in offsets.items():
        key.data[i].co = basis[i].co + delta
    driver = key.driver_add("value").driver
    driver.type = "SCRIPTED"
    var = driver.variables.new()
    var.name, var.type = "lid", "TRANSFORMS"
    target = var.targets[0]
    target.id, target.bone_target = rig, channel or f"{side}.眼皮"
    target.transform_type, target.transform_space = "LOC_Z", "LOCAL_SPACE"
    # Small transform noise around zero must not move the neutral pose.
    expr = f"min(1,max(0,(lid-0.00001)/{travel - 0.00001:.10g}))"
    if controlled:
        var = driver.variables.new()
        var.name, var.type = "enabled", "SINGLE_PROP"
        var.targets[0].id = rig
        var.targets[0].data_path = '["oxal_humanoid_controlled_eyes"]'
        expr = "enabled*" + expr
    driver.expression = expr
    return key


def split_border(obj, selected_faces, moving_vertices):
    """Isolate only the moving edge of the aperture from stationary skin faces."""
    mesh = obj.data
    still = {i for p in mesh.polygons if p.index not in selected_faces for i in p.vertices}
    overlap = still.intersection(moving_vertices)
    if not overlap:
        return False
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.faces.ensure_lookup_table()
        bm.verts.ensure_lookup_table()
        moving = {bm.verts[i] for i in overlap}
        window = {bm.faces[i] for i in selected_faces}
        edges = {e for v in moving for e in v.link_edges
                 if any(f in window for f in e.link_faces) and any(f not in window for f in e.link_faces)}
        if edges:
            bmesh.ops.split_edges(bm, edges=list(edges))
        # Some corners share a point, without sharing an edge.
        isolated = {v for v in moving if v.is_valid and any(f in window for f in v.link_faces)
                    and any(f not in window for f in v.link_faces)}
        if isolated:
            border = {e for v in isolated for e in v.link_edges if any(f in window for f in e.link_faces)}
            bmesh.ops.split_edges(bm, edges=list(border))
        bm.to_mesh(mesh)
        mesh.update()
        return True
    finally:
        bm.free()
