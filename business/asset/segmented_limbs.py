"""Static rigid segmented-block limbs (zero runtime boolean/cap Geometry Nodes)."""

import json
from contextlib import ExitStack
from pathlib import Path
from typing import Any, cast

import bmesh
import bpy
from mathutils import Matrix, Vector

from ...util.geometry_nodes import get_input, set_input
from ...util.ownership import (
    REGISTRY,
    owned_ids,
    prune_owned,
    require_no_external_users,
    require_owned,
    seal_owned,
)
from ...util.resources import AppendTransaction, resolve_view_layer
from .creature_limb_styles import _cage_role, _joint_frame, _role
from .limb_styles import STYLE

_CAP = "分段方块 · 静置切面"
_CUT = "分段方块 · 关节切分"
ARMOR_REST = "分段方块 · 盔甲加厚后归位"
_OLD_CAPTURE = "方块肢体 · 记录静置位置"
_ASSETS = Path(__file__).resolve().parents[2] / "asset/creature"
_CAP_REVISION = "blockloom_cap_revision"
_SOURCE_NORMAL = "blockloom_segment_source_normal"
_JOINT_CAP = "blockloom_joint_cap"
SEG_MARK = "blockloom_segmented_mesh"
SEG_OFFICIAL = "blockloom_segmented_official"
NATIVE_MESH = "blockloom_native_segment_mesh"
NATIVE_KIND = "blockloom_native_segment_kind"
_LEGACY_BACKUP = "blockloom_continuous_backup"
_LEGACY_CAPS = {
    "3dc9ccec792e2a765a6bde2e79ebdbd411543ee53eaaae4c855cc9c607d44e30",
    "984faa83c3da1873b8d2bfaa4423b373c55642ca187affc329649292db50bfba",
    "35c4781f52384746557bc2a472d51069e8749a64814c8dae66f5433608f38678",
}

_STRIP_MOD_PREFIXES = (
    "分段方块 · ",
    "方块肢体 · ",
    "白珀脚腕 · ",
    "白珀 · 原生关节晶格",
    "白珀原生晶格",
    "官方动画腿 · ",
    "肘部 · ",
    "膝部 · ",
    "肘部截面绑定",
    "末影人 · 膝部与脚踝",
    "护腿 · ",
    "靴子 3D · ",
)


def _limb(obj):
    cached = obj.get("blockloom_limb_role")
    if isinstance(cached, str) and ":" in cached:
        side, limb = cached.split(":", 1)
        if side in {"L", "R"} and limb in {"arm", "leg"}:
            return side, limb
    role = _role(obj)
    if role:
        return role
    if obj.type == "MESH" and any(m.type == "ARMATURE" for m in obj.modifiers):
        vgs = {g.name for g in obj.vertex_groups}
        for side in ("L", "R"):
            if vgs and vgs <= {side + ".大臂-IK", side + ".小臂-IK"}:
                return side, "arm"
            if vgs and vgs <= {side + ".大腿IK绑定", side + ".小腿IK", side + ".小腿-官方版IK-绑定"}:
                return side, "leg"
    name = obj.name
    if name.startswith(("盔甲左手", "腿甲左手")):
        return "L", "arm"
    if name.startswith(("盔甲右手", "腿甲右手")):
        return "R", "arm"
    if name.startswith(("盔甲左腿", "盔甲右腿")):
        return ("L" if name.startswith("盔甲左腿") else "R"), "leg"
    if name.startswith(("盔甲左脚", "盔甲右脚")):
        from ..human.segmented_armor import uses_outward_relief

        if uses_outward_relief(obj):
            return ("L" if name.startswith("盔甲左脚") else "R"), "leg"
    if "官方" in name and name[:2] in {"L腿", "R腿"}:
        return name[0], "leg"
    if name.startswith(("L腿", "R腿")):
        return name[0], "leg"
    if name.startswith(("L.细胳膊", "R.细胳膊", "L.粗胳膊", "R.粗胳膊", "L粗", "R粗", "L细", "R细")):
        return name[0], "arm"
    return None


def _is_part_official_leg(obj, limb):
    return limb == "leg" and ("官方" in obj.name or obj.name.startswith("官方腿"))


def _template(root, modifier, file, group, track, *, revision_key=None) -> bpy.types.GeometryNodeTree:
    for obj in root.all_objects:
        mod = obj.modifiers.get(modifier)
        if (mod and mod.type == 'NODES' and mod.node_group
                and (revision_key is None or mod.node_group.get(revision_key) == 1)):
            return cast(bpy.types.GeometryNodeTree, mod.node_group)
    with cast(Any, bpy.data.libraries).load(str(_ASSETS / file), link=False) as (_, data):
        data.node_groups = [group]
    result = cast(bpy.types.GeometryNodeTree, data.node_groups[0])
    result.use_fake_user = False
    track(result)
    return result


def is_legacy_capture(group):
    from ..human.human_layer_resolution import _tree_contract

    return (group is not None and not group.animation_data and _CAP_REVISION not in group
            and _tree_contract(group) in _LEGACY_CAPS)


def armor_atlas(material):
    """Use the finest equipment layer sharing this armor's 2:1 UV layout."""
    trees = [material.node_tree] if material and material.node_tree else []
    visited = set()
    images = []
    while trees:
        tree = trees.pop()
        if tree in visited:
            continue
        visited.add(tree)
        for node in tree.nodes:
            if node.type == 'GROUP' and node.node_tree:
                trees.append(node.node_tree)
            elif node.type == 'TEX_IMAGE' and node.image:
                w, h = node.image.size
                if h > 0 and w == 2 * h:
                    images.append(node.image)
    return max(images, key=lambda im: im.size[0], default=None)


def _creature_image(material):
    from .creature_packs import _samplers

    if material:
        return next((node.image for node in _samplers(material.node_tree, set()) if node.image), None)
    return None


def refresh_creature_images(objects, rollback):
    for obj in objects:
        for name in (_CAP, _CAP + " · 官方腿"):
            mod = obj.modifiers.get(name)
            if not mod or mod.type != 'NODES' or not mod.node_group or not obj.material_slots:
                continue
            port = mod.node_group.interface.items_tree.get("Image")
            image = _creature_image(obj.material_slots[0].material)
            if port and image and (old := get_input(mod, port.identifier)) != image:
                if rollback is not None:
                    rollback(lambda m=mod, key=port.identifier, old=old: set_input(m, key, old))
                set_input(mod, port.identifier, image)


def _pixel_inputs(rig, obj, mod, side, limb):
    from ..human.human_source import is_skin_material, skin_nodes

    ports = cast(Any, mod.node_group.interface).items_tree
    material = obj.material_slots[0].material if obj.material_slots else None
    armor = obj.name.startswith(("盔甲", "腿甲"))
    if material and is_skin_material(material):
        images = [node.image for node in skin_nodes(material) if node.image]
        image = images[0] if images else None
    else:
        image = armor_atlas(material) if armor else _creature_image(material)
    if image:
        set_input(mod, ports["Image"].identifier, image)
    if "bp_model_version" in rig:
        upper = side + (".大臂-IK" if limb == "arm" else ".大腿IK绑定")
        if bone := rig.data.bones.get(upper):
            set_input(mod, ports["原版像素边长"].identifier, bone.length / 6)


def _remove_modifier_with_drivers(obj, mod):
    anim = obj.animation_data
    if anim:
        prefix = mod.path_from_id()
        for fc in [c for c in anim.drivers if c.data_path == prefix or c.data_path.startswith((prefix + ".", prefix + "["))]:
            anim.drivers.remove(fc)
    obj.modifiers.remove(mod)


def _strip_legacy_segmented_mods(obj):
    for mod in list(obj.modifiers):
        if mod.name.startswith("分段方块 · "):
            _remove_modifier_with_drivers(obj, mod)


def _is_deform_or_strip_mod(mod):
    if mod.type in {"LATTICE", "ARMATURE"}:
        return True
    return bool(mod.name.startswith(_STRIP_MOD_PREFIXES))


def _is_pre_armature_mod(mod):
    from .creature_armor_fit import ARMORED_SKIN_FIT

    if mod.type == "BEVEL":
        return True
    if mod.type == "NODES" and mod.node_group:
        if mod.name in {"人模二层 · 64/128像素", "3D二层 · 像素挤出", "GeometryNodes", ARMORED_SKIN_FIT}:
            return True
        if mod.node_group.get("bp_second_layer_geometry"):
            return True
    return False


def _bone_names(rig, side, limb, official):
    if limb == "arm":
        return side + ".大臂-IK", side + ".小臂-IK"
    if official:
        bone = side + ".小腿-官方版IK-绑定"
        return bone, bone
    return side + ".大腿IK绑定", side + ".小腿IK"


def _is_limb_lattice(obj):
    if obj.type != "LATTICE":
        return False
    name = obj.name
    if _cage_role(obj) is not None:
        return True
    return name.startswith(("L腿晶格", "R腿晶格", "L臂", "R臂", "官方腿晶格"))


def _prune_unused_limb_lattices(root):
    if root is None:
        return
    all_objs = tuple(root.all_objects)
    used = set()
    for obj in all_objs:
        if obj.parent and obj.parent.type == "LATTICE":
            used.add(obj.parent)
        for mod in obj.modifiers:
            if mod.type == "LATTICE" and mod.object:
                used.add(mod.object)
    unused = [obj for obj in all_objs if _is_limb_lattice(obj) and obj not in used]
    if not unused:
        return
    table = root.get(REGISTRY)
    retire = []
    for lat in unused:
        data = lat.data
        for coll in tuple(lat.users_collection):
            coll.objects.unlink(lat)
        retire.append(lat)
        if data and data.users <= 1:
            retire.append(data)
    if table is not None:
        retire_set = set(retire)
        for k, v in list(table.items()):
            if v in retire_set:
                del table[k]
    bpy.data.batch_remove(ids=retire)


def _load_temp_capture():
    with cast(Any, bpy.data.libraries).load(str(_ASSETS / "segmented_limbs.blend"), link=False) as (_, data):
        data.node_groups = [_CAP]
    tree = cast(bpy.types.GeometryNodeTree, data.node_groups[0])
    tree.use_fake_user = False
    return tree


def _preserve_skin_winding(tree):
    """Keep the authored skin surface winding while leaving cut caps outward."""
    nodes, links = tree.nodes, tree.links
    entry = next(node for node in nodes if node.type == "GROUP_INPUT")
    output = next(node for node in nodes if node.type == "GROUP_OUTPUT" and node.is_active_output)
    geometry = entry.outputs[0]
    consumers = [link.to_socket for link in geometry.links]
    normal = nodes.new("GeometryNodeInputNormal")
    remember = nodes.new("GeometryNodeStoreNamedAttribute")
    remember.domain = "FACE"
    remember.data_type = "FLOAT_VECTOR"
    remember.inputs["Name"].default_value = _SOURCE_NORMAL
    links.new(geometry, remember.inputs["Geometry"])
    links.new(normal.outputs["Normal"], remember.inputs["Value"])
    for consumer in consumers:
        links.new(remember.outputs["Geometry"], consumer)

    source = nodes.new("GeometryNodeInputNamedAttribute")
    source.data_type = "FLOAT_VECTOR"
    source.inputs["Name"].default_value = _SOURCE_NORMAL
    direction = nodes.new("ShaderNodeVectorMath")
    direction.operation = "DOT_PRODUCT"
    links.new(source.outputs["Attribute"], direction.inputs[0])
    links.new(normal.outputs["Normal"], direction.inputs[1])
    reversed_face = nodes.new("ShaderNodeMath")
    reversed_face.operation = "LESS_THAN"
    reversed_face.inputs[1].default_value = -0.5
    links.new(direction.outputs["Value"], reversed_face.inputs[0])

    cap = nodes.new("GeometryNodeInputNamedAttribute")
    cap.data_type = "BOOLEAN"
    cap.inputs["Name"].default_value = "blockloom_joint_cap"
    surface = nodes.new("GeometryNodeSwitch")
    surface.input_type = "BOOLEAN"
    links.new(cap.outputs["Attribute"], surface.inputs["Switch"])
    links.new(reversed_face.outputs[0], surface.inputs["False"])
    flip = nodes.new("GeometryNodeFlipFaces")
    links.new(surface.outputs[0], flip.inputs["Selection"])
    links.new(output.inputs[0].links[0].from_socket, flip.inputs["Mesh"])
    clear = nodes.new("GeometryNodeRemoveAttribute")
    clear.inputs["Name"].default_value = _SOURCE_NORMAL
    links.new(flip.outputs["Mesh"], clear.inputs["Geometry"])
    links.new(clear.outputs["Geometry"], output.inputs[0])


def _separate_flat_skin_shell(rig, obj, mesh, side, limb):
    """Keep adjacent skin shells at distinct depths without changing the silhouette width."""
    if not mesh.vertices:
        return
    to_rig = rig.matrix_world.inverted_safe() @ obj.matrix_world
    to_mesh = to_rig.inverted_safe()
    points = [to_rig @ vertex.co for vertex in mesh.vertices]
    center = (min(point.y for point in points) + max(point.y for point in points)) * 0.5
    leg_scale = {"L": 0.998, "R": 0.9975}
    scale = 0.999 if limb == "arm" else leg_scale[side]
    for vertex, point in zip(mesh.vertices, points, strict=True):
        point.y = center + scale * (point.y - center)
        vertex.co = to_mesh @ point
    mesh.update()


def _omit_cut_faces(tree):
    nodes = cast(Any, tree.nodes)
    output = next(node for node in nodes if node.type == "GROUP_OUTPUT" and node.is_active_output)
    mark = nodes.new("GeometryNodeInputNamedAttribute")
    mark.data_type = "BOOLEAN"
    mark.inputs["Name"].default_value = "blockloom_joint_cap"
    cut = nodes.new("GeometryNodeDeleteGeometry")
    cut.domain = "FACE"
    tree.links.new(output.inputs[0].links[0].from_socket, cut.inputs["Geometry"])
    tree.links.new(mark.outputs["Attribute"], cut.inputs["Selection"])
    tree.links.new(cut.outputs["Geometry"], output.inputs[0])


_CLOSED_CREATURE_KNEES = {
    "baby_drowned", "drowned", "baby_zombie_villager", "frostbite",
    "baby_frostbite", "parched", "baby_parched", "bogged",
}


_CUTOUT_KNEE_OVERLAYS = {"frostbite", "parched", "baby_parched"}


def _finish_creature_knee_caps(mesh, to_joint, *, resample, cap_spacing):
    """Close the painted shell with UVs from its own side walls."""
    from mathutils.kdtree import KDTree

    cap = mesh.attributes.get("blockloom_joint_cap")
    upper = mesh.attributes.get("blockloom_segment_upper")
    if cap is None or upper is None:
        return
    to_mesh = to_joint.inverted_safe()
    layers = tuple(mesh.uv_layers)
    if not layers:
        return
    for section in (False, True):
        faces = [face for face in mesh.polygons if bool(upper.data[face.vertices[0]].value) == section]
        caps = [face for face in faces if cap.data[face.index].value]
        if not caps:
            continue
        donor_faces = []
        images = {}
        for face in faces:
            if cap.data[face.index].value:
                continue
            uvs = [sum((layer.data[loop].uv for loop in face.loop_indices), Vector((0.0, 0.0)))
                   / len(face.loop_indices) for layer in layers]
            pixel = uvs[0]
            if pixel.length_squared <= 1e-12:
                continue
            slot = face.material_index
            if slot not in images:
                images[slot] = _creature_image(mesh.materials[slot]) if slot < len(mesh.materials) else None
            image = images[slot]
            if image and image.channels == 4 and all(image.size):
                width, height = image.size
                x, y = int(pixel.x % 1 * width), int(pixel.y % 1 * height)
                if image.pixels[(y * width + x) * 4 + 3] < 0.5:
                    continue
            donor_faces.append((face, uvs))
        if not donor_faces:
            continue
        candidates = KDTree(len(donor_faces))
        for i, (face, _) in enumerate(donor_faces):
            candidates.insert(face.center, i)
        candidates.balance()
        for face in caps:
            if not resample and any(layers[0].data[loop].uv.length_squared > 1e-12
                                   for loop in face.loop_indices):
                continue
            _, index, _ = candidates.find(face.center)
            sample, uvs = donor_faces[index]
            face.material_index = sample.material_index
            for layer, uv in zip(layers, uvs, strict=True):
                if not resample and any(layer.data[loop].uv.length_squared > 1e-12 for loop in face.loop_indices):
                    continue
                for loop in face.loop_indices:
                    layer.data[loop].uv = uv
        # Separate the two shell caps along the joint axis so their flat
        # interiors cannot overlap. Move their connected wall rims with them.
        cut = {i for face in caps for i in face.vertices}
        points = [to_joint @ mesh.vertices[i].co for i in cut]
        width = max(p.x for p in points) - min(p.x for p in points)
        lift = width * cap_spacing * (1 if section else -1)
        offset = to_mesh.to_3x3() @ Vector((0.0, 0.0, lift))
        for i in cut:
            mesh.vertices[i].co += offset
    mesh.update()


def _remove_parched_wrap_caps(mesh, to_joint):
    """Leave the hollow wrap open and keep the enclosed bone's pixel caps."""
    edit = bmesh.new()
    try:
        edit.from_mesh(mesh)
        cap = edit.faces.layers.bool.get("blockloom_joint_cap")
        upper = edit.verts.layers.bool.get("blockloom_segment_upper")
        if cap is None or upper is None:
            return
        wrap_caps = []
        for section in (False, True):
            pending = {face for face in edit.faces if face[cap] and bool(face.verts[0][upper]) == section}
            islands = []
            while pending:
                faces = [pending.pop()]
                for face in faces:
                    for vert in face.verts:
                        for neighbor in vert.link_faces:
                            if neighbor in pending:
                                pending.remove(neighbor)
                                faces.append(neighbor)
                points = [to_joint @ vert.co for face in faces for vert in face.verts]
                bounds = (min(p.x for p in points), max(p.x for p in points),
                          min(p.y for p in points), max(p.y for p in points))
                islands.append((faces, bounds))

            # The wrap's generated disc encloses the separate bone cap on
            # the same cut plane. Keep the side walls and the bone's own UVs.
            for faces, (left, right, front, back) in islands:
                if any(left < x_min and right > x_max and front < y_min and back > y_max
                       for _, (x_min, x_max, y_min, y_max) in islands):
                    wrap_caps.extend(faces)
        if wrap_caps:
            bmesh.ops.delete(edit, geom=wrap_caps, context="FACES")
            edit.to_mesh(mesh)
            mesh.update()
    finally:
        edit.free()


def _recess_armor_caps(mesh, to_joint, depth, *, cover_skin=False):
    """Build a single armor collar face on each cut half."""
    if not mesh.attributes.get("blockloom_joint_cap"):
        return
    edit = bmesh.new()
    try:
        edit.from_mesh(mesh)
        cap = edit.faces.layers.bool.get("blockloom_joint_cap")
        upper = edit.verts.layers.bool.get("blockloom_segment_upper")
        if cap is None or upper is None:
            return
        to_mesh = to_joint.inverted_safe()
        layers = tuple(edit.loops.layers.uv.values())
        for section in (False, True):
            faces = [face for face in edit.faces if face[cap] and all(bool(v[upper]) == section for v in face.verts)]
            if not faces:
                continue
            points = [to_joint @ vert.co for face in faces for vert in face.verts]
            low, high = [Vector(tuple(bound(p[i] for p in points) for i in range(3))) for bound in (min, max)]
            center = (low + high) * 0.5
            half = (high - low) * 0.5
            sample = faces[0]
            material = sample.material_index
            normal = sample.normal.copy()
            texture = [sample.loops[0][layer].uv.copy() for layer in layers]
            rim = {vert for face in faces for vert in face.verts
                   if any(not linked[cap] for linked in vert.link_faces)} if cover_skin else ()
            # Replace the generated pixel disc with a single recessed quad.
            # FACES removes the cap's interior vertices and keeps the side rim.
            bmesh.ops.delete(edit, geom=faces, context="FACES")
            offset = (-0.65 if section else 0.65) if cover_skin else (0.40 if section else -0.85)
            z = center.z + depth * offset
            for vert in rim:
                if vert.is_valid:
                    point = to_joint @ vert.co
                    point.z = z
                    vert.co = to_mesh @ point
            verts = [edit.verts.new(to_mesh @ Vector((center.x + x * half.x, center.y + y * half.y, z)))
                     for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
            for vert in verts:
                vert[upper] = section
            face = edit.faces.new(verts)
            face[cap] = True
            face.material_index = material
            face.normal_update()
            if face.normal.dot(normal) < 0:
                face.normal_flip()
            for loop in face.loops:
                for layer, uv in zip(layers, texture, strict=True):
                    loop[layer].uv = uv
        edit.to_mesh(mesh)
        mesh.update()
    finally:
        edit.free()


def needs_knee_seam(rig, obj):
    from .creature_parts import _MEDIAL_CLEARANCE, native_villager_leg

    return (obj.type == "MESH" and not obj.get(SEG_MARK)
            and rig.get("资产ID") == "mob/villager" and native_villager_leg(obj)
            and not obj.data.get(_MEDIAL_CLEARANCE))


def repair_knee_seams(root, rig, transaction):
    from .creature_parts import (
        MESH_SIGNATURE,
        mesh_signature,
        separate_villager_inner_plane,
    )

    knees = [obj for obj in root.all_objects if needs_knee_seam(rig, obj)]
    if not knees:
        return
    require_owned(root, (item for obj in knees for item in (obj, obj.data)))
    for obj in knees:
        mesh = obj.data
        signature = obj.get(MESH_SIGNATURE)
        if signature != mesh_signature(mesh) or mesh.shape_keys:
            raise ValueError("村民腿部网格已编辑：" + obj.name)
        obj.data = transaction.track(mesh.copy())
        transaction.on_rollback(lambda obj=obj, mesh=mesh: setattr(obj, "data", mesh))
        separate_villager_inner_plane(obj)
        transaction.on_rollback(lambda obj=obj, old=signature: obj.__setitem__(MESH_SIGNATURE, old))
        obj[MESH_SIGNATURE] = mesh_signature(obj.data)


def _native_leg_mesh(obj, rig, side):
    from .creature_parts import MESH_SIGNATURE, mesh_signature

    template = obj[NATIVE_MESH]
    kind = {"LEGS": "leggings", "FEET": "boots"}.get(obj.get("oxal_humanoid_armor_slot"), "skin")
    groups = ([side + ".小腿IK"] if kind == "boots" else [side + ".大腿IK绑定", side + ".小腿IK"])
    if (not isinstance(template, bpy.types.Mesh) or template.get(NATIVE_KIND) != kind
            or json.loads(template.get("blockloom_native_segment_groups", "null")) != groups
            or not all(rig.data.bones.get(name) and rig.data.bones[name].use_deform for name in groups)
            or len(template.materials) != len(obj.material_slots)
            or (kind == "leggings" and not template.attributes.get("blockloom_native_joint_face"))):
        raise ValueError("生物原生分段部件不完整：" + obj.name)
    keys = obj.data.shape_keys
    animation = keys.animation_data if keys else None
    if ((keys and len(keys.key_blocks) > 1) or (animation and (animation.action or animation.nla_tracks or animation.drivers))
            or MESH_SIGNATURE in obj and obj[MESH_SIGNATURE] != mesh_signature(obj.data)):
        raise ValueError("生物腿部网格或 UV 已编辑，无法切换原生分段部件：" + obj.name)
    return template


def _bake_one_limb(scene, root, rig, obj, side, limb, official, capture_tree, track, layer_plan, *, skin=False, native=None):
    """Bake one limb object into a static rigid 2-bone (or 1-bone official) ARMATURE mesh."""
    if _is_part_official_leg(obj, limb):
        # Human L腿-官方 / R腿-官方 and 37 part-based creatures' 官方腿 are already single rigid 1-bone blocks.
        for mod in list(obj.modifiers):
            if mod.name.startswith(("分段方块 · ", "方块肢体 · ")):
                _remove_modifier_with_drivers(obj, mod)
        return None

    up_bone, lo_bone = _bone_names(rig, side, limb, official)
    if up_bone not in rig.data.bones or lo_bone not in rig.data.bones:
        return None

    old_mesh = obj.data
    from ..human.human_armor import part_of
    from ..human.human_layer_resolution import (
        append_segment_cells,
        install_segment_adapter,
    )
    from ..human.segmented_armor import uses_outward_relief

    rigid_human_boot = part_of(obj) == "feet" and uses_outward_relief(obj)
    human_armor_cap = bool(root and root.get("oxal_human_controls") and limb == "leg"
                           and part_of(obj) == "legs" and uses_outward_relief(obj))
    new_mesh = None
    up_ids: list[int] = []
    lo_ids: list[int] = []

    if native is not None:
        new_mesh = native.copy()
        # The rest mesh is editable per instance. Mesh copies preserve both deform
        # group names and their indexed weights on every supported Blender version.
        for i, slot in enumerate(obj.material_slots):
            new_mesh.materials[i] = slot.material
        bake_bevel = True
    elif official or rigid_human_boot:
        # 4 native-official creatures (warden, iron_golem, copper_golem, creaking):
        # Single uncut rigid block bound 100% to L/R.小腿-官方版IK-绑定 (no sawtooth cut).
        new_mesh = old_mesh.copy()
        if rigid_human_boot:
            up_bone = lo_bone
            lo_ids = list(range(len(new_mesh.vertices)))
            up_ids = lo_ids
        else:
            up_ids = list(range(len(new_mesh.vertices)))
        lo_ids = []
        bake_bevel = False
    else:
        # Evaluate 分段方块 · 静置切面 ONCE in rest pose to get exact cut + pixel-aligned caps.
        _, _, frame = _joint_frame(rig, side, limb, False)
        ref = bpy.data.objects.new("__bl_seg_ref__", None)
        ref.parent = rig
        ref.matrix_basis = frame
        scene.collection.objects.link(ref)

        bevel_mod = obj.modifiers.get("倒角")
        first_deform = next(
            (i for i, m in enumerate(obj.modifiers) if _is_deform_or_strip_mod(m)),
            len(obj.modifiers),
        )
        bake_bevel = bevel_mod is not None and obj.modifiers.find(bevel_mod.name) < first_deform

        # Snapshot viewport states & temporarily mute everything except optional pre-deform bevel.
        saved_vp = {}
        saved_mute_drv = []
        anim = obj.animation_data
        if anim:
            for fc in anim.drivers:
                if fc.data_path.startswith("modifiers[") and fc.data_path.endswith(".show_viewport"):
                    saved_mute_drv.append((fc, fc.mute))
                    fc.mute = True
        for m in obj.modifiers:
            saved_vp[m.name] = m.show_viewport
            m.show_viewport = bake_bevel and m == bevel_mod

        temp_mod = obj.modifiers.new("__bl_seg_bake__", "NODES")
        temp_mod.node_group = capture_tree
        ports = cast(Any, capture_tree.interface).items_tree
        uv = obj.data.uv_layers.active
        set_input(temp_mod, ports["静置关节"].identifier, ref)
        set_input(temp_mod, ports["UV"].identifier, uv.name if uv else "UVMap")
        if obj.material_slots and obj.material_slots[0].material:
            set_input(temp_mod, ports["材质"].identifier, obj.material_slots[0].material)
        _pixel_inputs(rig, obj, temp_mod, side, limb)
        if obj.modifiers.find(temp_mod.name) != (1 if bake_bevel else 0):
            obj.modifiers.move(obj.modifiers.find(temp_mod.name), 1 if bake_bevel else 0)

        try:
            resolve_view_layer(scene, require_active=True).update()
            depsgraph = bpy.context.evaluated_depsgraph_get()
            eval_obj = obj.evaluated_get(depsgraph)
            new_mesh = bpy.data.meshes.new_from_object(eval_obj)
        finally:
            obj.modifiers.remove(temp_mod)
            for m in obj.modifiers:
                if m.name in saved_vp:
                    m.show_viewport = saved_vp[m.name]
            for fc, was_muted in saved_mute_drv:
                fc.mute = was_muted
            scene.collection.objects.unlink(ref)
            bpy.data.objects.remove(ref)

        to_ref = (rig.matrix_world @ frame).inverted_safe() @ obj.matrix_world
        if (root is not None and root.get("oxal_human_controls") and limb == "leg"
                and obj.name.startswith(("盔甲左腿", "盔甲右腿"))):
            # Set the cut plates behind the visible knee and boot rims before
            # native pixel relief. The lower plate sits inside the boot cuff.
            from ..human.human_state import PARAMETERS

            depth = PARAMETERS["legs_thickness"][1] * (to_ref.to_3x3().transposed() @ Vector((0, 0, 1))).length
            _recess_armor_caps(new_mesh, to_ref, depth, cover_skin=human_armor_cap)
        part = str(obj.get("oxal_humanoid_part", ""))
        if (root is not None and root.get("blockloom_creature_key") in _CLOSED_CREATURE_KNEES
                and part in {"base/left_leg", "base/right_leg", "layer0/left_leg", "layer0/right_leg"}):
            overlay = part.startswith("layer0/")
            cutout = root.get("blockloom_creature_key") in _CUTOUT_KNEE_OVERLAYS
            overlay_part = part.replace("base/", "layer0/")
            has_overlay = not cutout and any(item.get("oxal_humanoid_part") == overlay_part for item in root.all_objects)
            spacing = -0.0008 if overlay else (0.003 if has_overlay else 0.0)
            if not overlay and root.get("blockloom_creature_key") in {"parched", "baby_parched"}:
                _remove_parched_wrap_caps(new_mesh, to_ref)
            else:
                _finish_creature_knee_caps(new_mesh, to_ref, resample=overlay or cutout, cap_spacing=spacing)
        up_attr = new_mesh.attributes.get("blockloom_segment_upper")
        if up_attr is not None and len(up_attr.data) == len(new_mesh.vertices):
            for idx, item in enumerate(up_attr.data):
                if item.value:
                    up_ids.append(idx)
                else:
                    lo_ids.append(idx)
        else:
            # Fallback: classify by height relative to rest joint plane.
            for idx, v in enumerate(new_mesh.vertices):
                if (to_ref @ v.co).z >= 0.0:
                    up_ids.append(idx)
                else:
                    lo_ids.append(idx)
        attributes = ("blockloom_segment_position", "blockloom_segment_upper")
        if not human_armor_cap:
            attributes = (*attributes, _JOINT_CAP)
        for attr_name in attributes:
            if attr := new_mesh.attributes.get(attr_name):
                new_mesh.attributes.remove(attr)
        if layer_plan is not None:
            try:
                if skin:
                    _separate_flat_skin_shell(rig, obj, new_mesh, side, limb)
                up_ids, lo_ids = append_segment_cells(obj, new_mesh, to_ref, up_ids, lo_ids, layer_plan[2])
            except Exception:
                bpy.data.meshes.remove(new_mesh)
                raise

    # Copy ownership metadata onto the newly baked static mesh.
    for meta_key in ("oxal_mc_studio_owner", "oxal_mc_studio_source_name"):
        if meta_key in old_mesh:
            new_mesh[meta_key] = old_mesh[meta_key]
    new_mesh[SEG_MARK] = True
    track(new_mesh)

    # Preserve world transform when reparenting off any limb lattice directly onto rig.
    world_mat = obj.matrix_world.copy()
    obj.data = new_mesh
    if rigid_human_boot and new_mesh.shape_keys:
        obj.shape_key_clear()
    if obj.parent != rig or obj.parent_type != "OBJECT":
        obj.parent = rig
        obj.parent_type = "OBJECT"
        obj.matrix_parent_inverse = rig.matrix_world.inverted_safe()
        obj.matrix_world = world_mat

    # Remove all deformation/lattice/fold/segmented modifiers (keep 3D 2nd layer, UV_WARP, outline, etc.).
    for mod in list(obj.modifiers):
        if _is_deform_or_strip_mod(mod) or (bake_bevel and mod.type == "BEVEL"):
            _remove_modifier_with_drivers(obj, mod)

    # Set clean rigid bone weights (1.0 upper / 1.0 lower).
    if native is None:
        obj.vertex_groups.clear()
        vg_up = obj.vertex_groups.new(name=up_bone)
        if up_ids:
            vg_up.add(up_ids, 1.0, "REPLACE")
        if lo_bone != up_bone:
            vg_lo = obj.vertex_groups.new(name=lo_bone)
            if lo_ids:
                vg_lo.add(lo_ids, 1.0, "REPLACE")

    armor_slot = obj.get("oxal_humanoid_armor_slot")
    if (root is not None and root.get("blockloom_parts_version") and not official
            and armor_slot in {"LEGS", "FEET"}):
        from .creature_armor_fit import bind_segment_relief, fit_segment_clearance

        if armor_slot == "FEET" and native is not None:
            obj.vertex_groups.new(name=up_bone)
        fit_segment_clearance(root, rig, obj)
        bind_segment_relief(obj, track, rig=rig, side=side if armor_slot == "LEGS" else None,
                            creature_key=root.get("blockloom_creature_key"))

    if layer_plan is not None:
        install_segment_adapter(root, obj, layer_plan[0], track, layer_plan[1])

    arm = obj.modifiers.new("骨架", "ARMATURE")
    arm.object = rig
    arm.use_deform_preserve_volume = False
    # Place ARMATURE right after pre-armature rest modifiers (BEVEL / 3D 2nd layer / armor relief).
    from .creature_armor_fit import CLEARANCE

    last_pre = max((i for i, m in enumerate(obj.modifiers) if m != arm and (
        _is_pre_armature_mod(m) or (native is not None and m.name == CLEARANCE)
    )), default=-1)
    obj.modifiers.move(obj.modifiers.find(arm.name), last_pre + 1)

    obj[SEG_MARK] = True
    obj[SEG_OFFICIAL] = bool(official)
    obj["blockloom_limb_role"] = f"{side}:{limb}"

    # Update creature mesh signature so creature_parts._preflight still allows future swaps.
    if "blockloom_mesh_signature" in obj:
        from .creature_parts import mesh_signature
        obj["blockloom_mesh_signature"] = mesh_signature(obj.data)

    # Delete the old continuous mesh datablock if nothing else uses it.
    if old_mesh and old_mesh != new_mesh and old_mesh.users == 0:
        if root is not None and REGISTRY in root:
            table = root[REGISTRY]
            for k, v in list(table.items()):
                if v == old_mesh:
                    del table[k]
        bpy.data.meshes.remove(old_mesh)

    return new_mesh


def _segment_creature_waist(root, obj, rig, track):
    from .creature_armor_fit import bind_segment_relief, fit_segment_clearance
    from .creature_parts import MESH_SIGNATURE, mesh_signature

    # The shared waist shell is above both knees. It must follow the torso
    # as one plate when the two upper legs move independently.
    names = ("身体-绑定", "backbone_binding")
    bone = rig.data.bones.get(names[0])
    if (not bone or not bone.use_deform or obj.vertex_groups.get(names[0]) is None
            or obj.data.shape_keys or obj.get(MESH_SIGNATURE) != mesh_signature(obj.data)):
        raise ValueError("生物裤腰缺少刚性躯干权重：" + obj.name)
    obj.data = obj.data.copy()
    track(obj.data)
    obj.vertex_groups.clear()
    group = obj.vertex_groups.new(name=names[0])
    group.add(list(range(len(obj.data.vertices))), 1.0, "REPLACE")
    obj.vertex_groups.new(name=names[1])
    fit_segment_clearance(root, rig, obj)
    bind_segment_relief(obj, track, rig=rig)
    obj[SEG_MARK] = True
    obj[MESH_SIGNATURE] = mesh_signature(obj.data)


def _remove_creaking_root_follow(root, obj, limb, official):
    if limb != "leg" or official or root is None or root.get("blockloom_creature_key") != "creaking":
        return
    # The source modifier samples fixed foot vertices by index. The knee cut
    # reorders them, so the armature alone must carry the roots with the shin.
    mod = obj.modifiers.get("原皮根须 · 随脚底")
    if mod and mod.type == "NODES":
        _remove_modifier_with_drivers(obj, mod)


def _convert_objects(scene, root, rig, objects, track):
    """Convert all eligible limb objects in `objects` to static rigid segmented meshes."""
    from ..human.human_armor import part_of
    from ..human.human_layer_resolution import segment_source
    from ..human.human_source import is_skin_material
    from ..human.human_state import SOURCE_NAME
    from .creature_parts import (
        _BOOT_SHIN,
        _OFFICIAL_LEG_ARMOR_CONSTRAINT,
        _OFFICIAL_WEIGHTS,
        SOCKET,
        bind_leg_armor,
        component_member_key,
        leg_armor_role,
    )

    targets = []
    human = root and root.get("oxal_human_controls")
    creature_parts = root and root.get("blockloom_parts_version")
    has_native_official = "blockloom_official" in rig and not (root and root.get("blockloom_parts_version"))
    native_official = bool(rig.get("blockloom_official")) if has_native_official else False
    for obj in objects:
        if obj.type != "MESH" or obj.name.startswith("袍摆净空"):
            continue
        # Section proxies are inputs to the curved armor cage. Baking them as
        # visible limbs leaves that cage reading a segmented mesh on return.
        if creature_parts and SOCKET in obj:
            continue
        slot = obj.get("oxal_humanoid_armor_slot")
        if creature_parts:
            if slot == "FEET" and rig.get("blockloom_official"):
                continue
            if slot == "LEGS" and component_member_key(obj) == "盔甲裤子":
                if not rig.get("blockloom_official") and not obj.get(SEG_MARK):
                    _segment_creature_waist(root, obj, rig, track)
                continue
        armor_side = leg_armor_role(obj) if creature_parts else None
        role = (armor_side, "leg") if armor_side else _limb(obj)
        if not role:
            continue
        side, limb = role
        is_off = (_is_part_official_leg(obj, limb) or (limb == "leg" and native_official)
                  or bool(armor_side and rig.get("blockloom_official")))
        if obj.get(SEG_MARK) and bool(obj.get(SEG_OFFICIAL)) == bool(is_off):
            _remove_creaking_root_follow(root, obj, limb, is_off)
            if creature_parts and slot == "FEET" and len(obj.vertex_groups) == 1 and obj.data.get(NATIVE_KIND) == "boots":
                from .creature_armor_fit import bind_segment_relief

                obj.vertex_groups.new(name=side + ".大腿IK绑定")
                bind_segment_relief(obj, track, rig=rig)
            continue
        plan = segment_source(root, obj) if human and not is_off else None
        skin = (human and not is_off and part_of(obj) is None and obj.material_slots
                and all(slot.material and is_skin_material(slot.material) for slot in obj.material_slots))
        native = _native_leg_mesh(obj, rig, side) if creature_parts and not is_off and NATIVE_MESH in obj else None
        targets.append((obj, side, limb, is_off, plan, bool(skin), native))

    if not targets:
        _prune_unused_limb_lattices(root)
        return

    layer = resolve_view_layer(scene, require_active=True)
    capture_trees = {}
    covered_layers = []
    prev_pose = rig.data.pose_position
    rig.data.pose_position = "REST"
    try:
        for obj, *_ in targets:
            if not obj.hide_viewport or not obj.animation_data:
                continue
            curve = obj.animation_data.drivers.find("hide_viewport")
            if curve and not curve.mute and curve.driver.variables.get("boots"):
                covered_layers.append((obj, curve))
                curve.mute = True
                obj.hide_viewport = False
        layer.update()
        for obj, side, limb, is_off, plan, skin, native in targets:
            outer_leg = limb == "leg" and (
                obj.get("oxal_humanoid_part") in {"layer0/left_leg", "layer0/right_leg"}
                or (skin and str(obj.get(SOURCE_NAME, obj.name)).split(".", 1)[0] in {"L腿二层", "R腿二层"})
            )
            # Most cutout overlays need only their authored side faces. The
            # fitted shells have their own spaced and textured joint closures.
            key = root.get("blockloom_creature_key") if creature_parts else None
            fitted_leg = key in _CLOSED_CREATURE_KNEES and key not in _CUTOUT_KNEE_OVERLAYS
            omit_caps = (outer_leg and not fitted_leg) or bool(
                creature_parts and obj.get("oxal_humanoid_armor_slot") == "FEET")
            capture_key = (skin, omit_caps)
            if not is_off and native is None and capture_key not in capture_trees:
                capture_trees[capture_key] = tree = _load_temp_capture()
                if skin:
                    _preserve_skin_winding(tree)
                if omit_caps:
                    _omit_cut_faces(tree)
            baked = _bake_one_limb(scene, root, rig, obj, side, limb, is_off, capture_trees.get(capture_key), track,
                                   plan, skin=skin, native=native)
            if baked:
                _remove_creaking_root_follow(root, obj, limb, is_off)
            if baked and creature_parts and (armor_side := leg_armor_role(obj)):
                obj.pop(_BOOT_SHIN, None)
                obj.pop(_OFFICIAL_WEIGHTS, None)
                # A4/A5 used a whole-object constraint while the lattice was
                # muted. The new weights already reproduce that transform.
                legacy = obj.constraints.get(_OFFICIAL_LEG_ARMOR_CONSTRAINT)
                if legacy:
                    obj.driver_remove(legacy.path_from_id("influence"))
                    obj.constraints.remove(legacy)
                with ExitStack() as rollback:
                    bind_leg_armor(rig, obj, armor_side, rollback, track)
                    rollback.pop_all()
    finally:
        for obj, curve in covered_layers:
            obj.hide_viewport = True
            curve.mute = False
        rig.data.pose_position = prev_pose
        for capture_tree in capture_trees.values():
            bpy.data.node_groups.remove(capture_tree)
        layer.update()

    _prune_unused_limb_lattices(root)


def bind_segments(root, rig, objects, track, *, reference_capture=None):
    """Only bake static segmented meshes when rig is actively in style == 2 (分段方块)."""
    objects = tuple(objects)
    if int(rig.get(STYLE, 0)) != 2:
        # Ensure part-based official legs never retain legacy segmented/fold modifiers.
        for obj in objects:
            if obj.type == "MESH":
                role = _limb(obj)
                if role and _is_part_official_leg(obj, role[1]):
                    for mod in list(obj.modifiers):
                        if mod.name.startswith(("分段方块 · ", "方块肢体 · ")):
                            _remove_modifier_with_drivers(obj, mod)
        return
    scene = bpy.context.scene
    _convert_objects(scene, root, rig, objects, track)


def _restore_human_continuous(scene, root, rig):
    """Restore continuous limbs + limb lattices for a human instance from its library."""
    from ...util.resources import INSTANCE
    from ..human.human import _prepare_controls, parameter_owner
    from ..human.human_armor import (
        capture_materials,
        current_variant,
        initialize_geometry,
        model_uses_leg_plates,
        part_of,
        rebind_incoming,
        restore_features,
        source_identity,
    )
    from ..human.human_layer_resolution import _record as layer_record
    from ..human.human_layer_resolution import image_for, segment_source
    from ..human.human_layer_resolution import prepare as prepare_layer_resolution
    from ..human.human_outline import refresh as refresh_outline
    from ..human.human_parts import (
        _collection,
        _forget,
        _name,
        _restore_materials,
    )
    from ..human.human_source import (
        CURRENT,
        armor_path,
        body_path,
        model_version,
        root_name,
    )
    from ..human.human_state import ARMS, LEGS, OWNER, SOURCE_NAME, key
    from ..human.native_ankle import ANKLE_CAGES
    from ..outline.outline_native import MARK as NATIVE_OUTLINE_MARK
    from .asset_geometry import Creation
    from .creature_armor_fit import _OUTWARD_RELIEF
    from .limb_styles import ensure as ensure_limb_styles

    segmented_objs = [o for o in root.all_objects if o.type == "MESH" and o.get(SEG_MARK)]
    if not segmented_objs:
        return
    require_owned(root, (*segmented_objs, *(obj.data for obj in segmented_objs)))
    require_no_external_users(scene, root, segmented_objs)
    for obj in segmented_objs:
        animation = obj.animation_data
        if ((animation and (animation.action or animation.nla_tracks))
                or obj.data.shape_keys or obj.data.animation_data):
            raise ValueError("分段部件含独立对象或网格动画，未替换：" + obj.name)
        record = layer_record(obj)
        if record and record.get("segment"):
            segment_source(root, obj)

    controller = parameter_owner(root)
    arm_mode = int(controller.get(key("arm_mode"), 0))
    leg_mode = int(controller.get(key("leg_mode"), 0))
    arm_label = tuple(ARMS.values())[arm_mode]
    leg_label = tuple(LEGS.values())[leg_mode]

    # Identify outgoing segmented objects & any limb armor to restore
    outgoing = set(segmented_objs)
    armor_outgoing = [o for o in segmented_objs if part_of(o) in {"chest", "legs", "feet"}]
    armor_names = {_name(o) for o in armor_outgoing}
    armor_materials = {source_identity(o): capture_materials(root, o) for o in armor_outgoing}
    skin = image_for(root)
    is242 = model_version(root) != "2.4.14" and "2.4.2" in str(model_version(root))

    with ExitStack() as stack:
        tx = stack.enter_context(AppendTransaction(body_path(root)))
        staged = tx.append_collection(root_name(root))
        source_rig = next(o for o in staged.all_objects if o.type == "ARMATURE" and o.get("bp_model_version"))

        # Collect incoming body arms, legs, and their lattices
        incoming = set()
        destinations = {}
        outgoing_bases = {_base_name(_name(o)) for o in outgoing}
        arm_src = _collection(staged, arm_label)
        arm_dst = _collection(root, arm_label)
        for obj in arm_src.all_objects:
            if _base_name(_name(obj)) in outgoing_bases:
                obj[SOURCE_NAME] = _base_name(_name(obj))
                incoming.add(obj)
                destinations[obj] = arm_dst
        if leg_mode == 0:
            leg_src = _collection(staged, leg_label)
            leg_dst = _collection(root, leg_label)
            for obj in leg_src.all_objects:
                if _base_name(_name(obj)) in outgoing_bases:
                    obj[SOURCE_NAME] = _base_name(_name(obj))
                    incoming.add(obj)
                    destinations[obj] = leg_dst

        # Pull required limb lattices referenced by incoming meshes
        existing_lattices = {_base_name(_name(o)): o for o in root.all_objects if o.type == "LATTICE"}
        for obj in tuple(incoming):
            for target in (obj.parent, *(getattr(m, "object", None) for m in obj.modifiers)):
                if target is not None and target.type == "LATTICE" and target in tx.owned:
                    base = _base_name(_name(target))
                    if base not in existing_lattices:
                        target[SOURCE_NAME] = base
                        incoming.add(target)
                        destinations[target] = root

        # Pull limb armor if any segmented armor existed
        armor_tx = None
        if armor_outgoing:
            armor_staged = staged
            wanted_parts = {part_of(o) for o in armor_outgoing}
            if not wanted_parts <= {part_of(o) for o in staged.all_objects}:
                armor_tx = stack.enter_context(AppendTransaction(armor_path(root)))
                armor_staged = armor_tx.append_collection("OXAL_ARMOR_ALL")
                for item in tuple(armor_tx.owned):
                    tx.track(item)
            armor_bases = {_base_name(n) for n in armor_names}
            for obj in armor_staged.all_objects:
                if _base_name(_name(obj)) in armor_bases and current_variant(obj, leg_mode):
                    obj[SOURCE_NAME] = _base_name(_name(obj))
                    incoming.add(obj)
                    destinations[obj] = root

        # Build rebind mapping (same contract as human_parts.replace)
        current = {
            (type(i), _name(i)): i
            for i in owned_ids(root)
            if i not in outgoing and not i.get(NATIVE_OUTLINE_MARK) and not i.get(_OUTWARD_RELIEF)
        }

        def identity_name(name):
            prefix, sep, suffix = name.rpartition(".")
            return prefix if sep and suffix.isdigit() else name

        def replacement(item):
            if item == source_rig:
                return rig
            if item in incoming or isinstance(item, (bpy.types.Mesh, bpy.types.Armature, bpy.types.Collection)):
                return None
            if is242 and isinstance(item, bpy.types.Material):
                from ..human.human_source import is_skin_material
                if is_skin_material(item):
                    matches = [v for v in current.values() if isinstance(v, bpy.types.Material) and is_skin_material(v)]
                    if len(matches) == 1:
                        return matches[0]
            exact = current.get((type(item), _name(item)))
            if exact is not None:
                return exact
            matches = [v for (k, n), v in current.items() if k == type(item) and identity_name(n) == identity_name(_name(item))]
            return matches[0] if len(matches) == 1 else None

        mapping = {item: other for item in tuple(tx.owned) if (other := replacement(item)) is not None and other != item}
        rebind_incoming(tx.owned, mapping)

        # Remap any body references inside armor envelopes to the incoming body limbs
        incoming_by_name = {_name(o): o for o in incoming if o.type == "MESH"}
        body_remap = {}
        for item in tuple(tx.owned):
            if isinstance(item, bpy.types.Object) and item.type == "MESH" and item not in incoming:
                target = incoming_by_name.get(_name(item))
                if target is not None:
                    body_remap[item] = target
        if body_remap:
            rebind_incoming(tx.owned, body_remap)

        for obj in incoming:
            if part_of(obj) in {"chest", "legs", "feet"}:
                obj[SOURCE_NAME] = source_identity(obj)
                rec = armor_materials.get(source_identity(obj))
                if rec is not None:
                    _restore_materials(obj, rec)
                initialize_geometry(obj, leg_rig=rig if model_uses_leg_plates(root) else None,
                                    track=tx.track if model_version(root) == CURRENT else None)

        kept = set(incoming)
        refs = bpy.data.user_map(subset=tuple(tx.owned))
        while True:
            linked = {item for item, users in refs.items() if any(u in kept for u in users)}
            if linked <= kept:
                break
            kept.update(linked)
        tx.remove(tx.owned - kept)

        features = stack.enter_context(Creation())
        features.owner = root
        for obj in incoming:
            for coll in tuple(obj.users_collection):
                coll.objects.unlink(obj)
            destinations[obj].objects.link(obj)
            obj[OWNER], obj[SOURCE_NAME] = root[INSTANCE], _name(obj)
            obj.hide_set(obj.type == "LATTICE")
            obj.hide_viewport = False
            obj.hide_render = obj.type == "LATTICE"

        _prepare_controls(root, rig, objects=incoming, material_ids={i for i in tx.owned if isinstance(i, bpy.types.Material)})
        if skin is not None:
            for obj in incoming:
                for mod in obj.modifiers:
                    if mod.type == "NODES" and mod.node_group and mod.node_group.get("bp_second_layer_geometry"):
                        for socket in mod.node_group.interface.items_tree:
                            if getattr(socket, "in_out", "") == "INPUT" and socket.name == "Image":
                                set_input(mod, socket.identifier, skin)
            prepare_layer_resolution(features, root, incoming, skin, fresh_ids=tx.owned)

        # Set up continuous limb lattices (knee & arm rigs) for style 0/1
        # The ankle cages survive segmentation. Reuse the owned cages when
        # rebinding the restored legs so each side retains one native target.
        ankles = {obj for name, obj in existing_lattices.items() if name in ANKLE_CAGES and obj.parent == rig}
        require_owned(root, ankles)
        ensure_limb_styles(rig, objects=incoming | ankles, track=tx.track)
        seal_owned(root, tx.owned, scene=scene)
        refresh_outline(features, root, incoming)
        for obj in incoming:
            if part_of(obj) in {"chest", "legs", "feet"}:
                rec = armor_materials.get(source_identity(obj))
                if rec is not None:
                    restore_features(features, root, obj, rec)
        features.seal(root)

        tx.prepare_commit(image_paths=features.image_paths)
        if armor_tx is not None:
            armor_tx.prepare_commit()
        features.prepare_commit()

        # Retire old segmented meshes
        for obj in outgoing:
            for coll in tuple(obj.users_collection):
                coll.objects.unlink(obj)
        _forget(root, outgoing)
        bpy.data.batch_remove(ids=tuple(outgoing))
        tx.finish_commit()
        if armor_tx is not None:
            armor_tx.finish_commit()
        features.finish_commit()
        features.cleanup()
    prune_owned(root)


def _creature_source_collection(root):
    from . import creatures

    creature_key = str(root.get("blockloom_creature_key", ""))
    is_baby = (
        creature_key.startswith("baby_")
        or creature_key.endswith("_baby")
        or root.name.startswith("幼年")
        or "幼年" in str(root.get("oxal_mc_studio_source_name", ""))
    )
    species = creature_key.removeprefix("baby_").removesuffix("_baby")
    cat = creatures.catalog()
    suffixes = (" · " + species, " · " + creature_key)
    for cname in cat:
        if cname.endswith(suffixes):
            if is_baby and cname.startswith("幼年"):
                return cname
            if not is_baby and not cname.startswith("幼年"):
                return cname
    return next((c for c in cat if c.endswith(suffixes)), None)


def _base_name(name):
    prefix, sep, suffix = name.rpartition(".")
    return prefix if sep and suffix.isdigit() else name


def _restore_missing_creature_lattices(root, rig, staged_col, source_rig_obj):
    from .creature_parts import SOCKET

    existing_sockets = {o[SOCKET]: o for o in root.objects if SOCKET in o}
    existing_names = {_base_name(o.name): o for o in root.all_objects if o.type == "LATTICE"}
    restored = []
    for obj in tuple(staged_col.all_objects):
        if obj.type != "LATTICE" or not _is_limb_lattice(obj):
            continue
        sock = obj.get(SOCKET)
        if sock and sock in existing_sockets:
            continue
        if not sock and _base_name(obj.name) in existing_names:
            continue
        if obj.parent == source_rig_obj:
            mw_local = obj.matrix_parent_inverse @ obj.matrix_basis
            obj.parent = rig
            obj.matrix_parent_inverse = Matrix.Identity(4)
            obj.matrix_basis = mw_local
        for mod in obj.modifiers:
            if getattr(mod, "object", None) == source_rig_obj:
                mod.object = rig
        for owner in (obj, obj.data):
            if owner and owner.animation_data:
                for fc in owner.animation_data.drivers:
                    for var in fc.driver.variables:
                        for t in var.targets:
                            if t.id == source_rig_obj:
                                t.id = rig
        for coll in tuple(obj.users_collection):
            coll.objects.unlink(obj)
        root.objects.link(obj)
        obj.hide_viewport = True
        obj.hide_render = True
        restored.append(obj)
    return restored


def segmented_creature_proxies(root):
    from .creature_parts import SOCKET

    return {obj[SOCKET]: obj for obj in root.objects
            if obj.type == "MESH" and SOCKET in obj and obj.get(SEG_MARK)}


def _prepare_creature_proxy_restores(scene, root, rig, staged):
    from .creature_parts import SOCKET

    proxies = segmented_creature_proxies(root)
    if not proxies:
        return ()
    require_owned(root, (*proxies.values(), *(obj.data for obj in proxies.values())))
    require_no_external_users(scene, root, proxies.values())
    sources = {obj[SOCKET]: obj for obj in staged.all_objects if obj.type == "MESH" and SOCKET in obj}
    cages = {obj[SOCKET]: obj for obj in root.objects if obj.type == "LATTICE" and SOCKET in obj}
    restores = []
    for socket, obj in proxies.items():
        source = sources.get(socket)
        native = source.modifiers[0] if source and len(source.modifiers) == 1 else None
        baked = obj.modifiers.get("骨架")
        animation = obj.animation_data
        if (source is None or not isinstance(native, bpy.types.LatticeModifier) or not native.object or native.vertex_group
                or not isinstance(baked, bpy.types.ArmatureModifier) or baked.object != rig
                or obj.parent != rig or len(obj.modifiers) != 1
                or (animation and (animation.action or animation.nla_tracks or animation.drivers))
                or not obj.data.get(SEG_MARK) or not (cage := cages.get(native.object.get(SOCKET)))):
            raise ValueError("生物截面代理已修改，无法恢复原生晶格：" + obj.name)
        restores.append((obj, source.data, baked, cage, native.name, native.strength))
    return restores


def ensure_creature_sockets(scene, root, rig):
    """Restore the authored deformation inputs before appending creature parts."""
    from . import creatures

    if not root.get("blockloom_parts_version"):
        return
    source_col_name = _creature_source_collection(root)
    if source_col_name is None:
        return
    with AppendTransaction(creatures.LIBRARY) as txn:
        staged = txn.append_collection(source_col_name)
        src_rig = next(o for o in staged.all_objects if o.type == "ARMATURE")
        restored = _restore_missing_creature_lattices(root, rig, staged, src_rig)
        proxies = _prepare_creature_proxy_restores(scene, root, rig, staged)
        if not restored and not proxies:
            return
        keep = {*restored, *(mesh for _, mesh, *_ in proxies)}
        refs = bpy.data.user_map(subset=tuple(txn.owned))
        while True:
            linked = {i for i, u in refs.items() if any(x in keep for x in u)}
            if linked <= keep:
                break
            keep.update(linked)
        txn.remove(txn.owned - keep)
        txn.prepare_commit()
        seal_owned(root, txn.owned, scene=scene)
        for obj, mesh, baked, cage, name, strength in proxies:
            # Keep the proxy object so existing Object Info sockets still address
            # the exact same ID after its authored mesh and lattice are restored.
            lattice = obj.modifiers.new(name, "LATTICE")
            lattice.object, lattice.strength = cage, strength
            obj.modifiers.remove(baked)
            obj.vertex_groups.clear()
            obj.data = mesh
            for prop in (SEG_MARK, SEG_OFFICIAL, "blockloom_limb_role"):
                obj.pop(prop, None)
        txn.finish_commit()
    if proxies:
        prune_owned(root)


def _restore_creature_continuous(scene, root, rig):
    """Restore continuous limbs + limb lattices for a creature instance from creatures.LIBRARY."""
    from . import (
        creature_controls,
        creature_limb_styles,
        creature_packs,
        creatures,
    )
    from .creature_parts import (
        _BOOT_SHIN,
        ARM_SWITCH,
        LEG_ARMOR_MEMBERS,
        _append,
        _components,
        component_member_key,
        fit_leg_armor,
        use_double_sided_materials,
    )

    segmented_objs = [o for o in root.all_objects if o.type == "MESH" and o.get(SEG_MARK)]
    if not segmented_objs:
        return

    creature_key = root.get("blockloom_creature_key", "")
    source_col_name = _creature_source_collection(root)
    if source_col_name is None:
        raise ValueError("找不到生物源合集，无法恢复连续四肢")

    def _restore_missing_lattices(txn, staged_col, source_rig_obj):
        return _restore_missing_creature_lattices(root, rig, staged_col, source_rig_obj)

    if root.get("blockloom_parts_version"):
        # 37 part-based creatures: restore any missing SOCKET lattices, then re-append the affected component groups!
        parts = _components(root)
        affected_tokens = []
        for token, group in parts.items():
            if any(o in segmented_objs or _BOOT_SHIN in o for o in group.objects):
                affected_tokens.append(token)
        if not affected_tokens:
            return
        outgoing_groups = [parts[t] for t in affected_tokens]
        outgoing_objs = {o for g in outgoing_groups for o in g.objects}
        old_mats = {
            key: [s.material for s in o.material_slots]
            for o in outgoing_objs
            if o.type == "MESH" and (key := component_member_key(o)) is not None
        }

        ensure_creature_sockets(scene, root, rig)

        with ExitStack() as stack:
            staged_groups = []
            for token in affected_tokens:
                txn = stack.enter_context(AppendTransaction(creatures.LIBRARY))
                group = _append(txn, root, creature_key, token)
                for obj in group.objects:
                    mats = old_mats.get(component_member_key(obj))
                    if mats and obj.type == "MESH" and len(mats) == len(obj.material_slots):
                        for slot, mat in zip(obj.material_slots, mats):
                            slot.material = mat
                staged_groups.append((txn, group))

            for txn, group in staged_groups:
                root.children.link(group)
                creature_limb_styles.ensure_creature(root, rig, tuple(group.objects), txn.track)
                if group.get("blockloom_component") in LEG_ARMOR_MEMBERS:
                    with ExitStack() as rollback:
                        fit_leg_armor(rig, group, rollback, txn.track)
                        rollback.pop_all()
                txn.prune_unused()
                txn.prepare_commit()
                seal_owned(root, txn.owned, scene=scene)

            retire = set(outgoing_groups) | outgoing_objs
            table = root[REGISTRY]
            for k, v in list(table.items()):
                if v in retire:
                    del table[k]
            bpy.data.batch_remove(ids=tuple(retire))
            for txn, _ in staged_groups:
                txn.finish_commit()
        if rig.get(ARM_SWITCH):
            creature_controls.wire_arm_part_drivers(root, rig)
        prune_owned(root)
        return

    # Native creatures (warden, iron_golem, copper_golem, creaking, allay, snow_golem, vex):
    # Re-append continuous limbs + limb lattices from creatures.LIBRARY source collection.
    outgoing = set(segmented_objs)
    out_by_role = {r: o for o in outgoing if (r := _limb(o)) is not None}
    out_mats = {r: [s.material for s in o.material_slots] for r, o in out_by_role.items()}
    out_colls = {r: tuple(o.users_collection) for r, o in out_by_role.items()}
    if not out_by_role:
        return

    with AppendTransaction(creatures.LIBRARY) as txn:
        staged = txn.append_collection(source_col_name)
        use_double_sided_materials(txn)
        if digest := root.get(creature_packs.PACK):
            creature_packs.replace(staged, digest, txn.track)
        from .creature_skins import inherit
        inherit(root, staged)
        src_rig = next(o for o in staged.all_objects if o.type == "ARMATURE")
        restored_lats = _restore_missing_lattices(txn, staged, src_rig)
        lat_by_base = {_base_name(o.name): o for o in root.all_objects if o.type == "LATTICE"}

        incoming = list(restored_lats)
        matched_roles = set()
        for obj in tuple(staged.all_objects):
            if obj.type != "MESH" or obj.name.startswith("袍摆净空"):
                continue
            role = _limb(obj)
            if role not in out_by_role:
                continue
            matched_roles.add(role)
            # Remap rig & lattice references
            if obj.parent == src_rig:
                mw_local = obj.matrix_parent_inverse @ obj.matrix_basis
                obj.parent = rig
                obj.matrix_parent_inverse = Matrix.Identity(4)
                obj.matrix_basis = mw_local
            elif obj.parent and obj.parent.type == "LATTICE":
                target_lat = lat_by_base.get(_base_name(obj.parent.name))
                if target_lat:
                    mw_local = obj.matrix_parent_inverse @ obj.matrix_basis
                    obj.parent = target_lat
                    obj.matrix_parent_inverse = Matrix.Identity(4)
                    obj.matrix_basis = mw_local
            for mod in obj.modifiers:
                if isinstance(mod, bpy.types.ArmatureModifier) and mod.object == src_rig:
                    mod.object = rig
                elif isinstance(mod, bpy.types.LatticeModifier) and mod.object:
                    target_lat = lat_by_base.get(_base_name(mod.object.name))
                    if target_lat:
                        mod.object = target_lat
            if obj.animation_data:
                for fc in obj.animation_data.drivers:
                    driver = fc.driver
                    if driver is None:
                        continue
                    for var in driver.variables:
                        for t in var.targets:
                            if t.id == src_rig:
                                t.id = rig
            # Preserve materials (including resource pack)
            mats = out_mats.get(role)
            if mats and len(mats) == len(obj.material_slots):
                for slot, mat in zip(obj.material_slots, mats):
                    slot.material = mat
            for coll in tuple(obj.users_collection):
                coll.objects.unlink(obj)
            for dst_c in out_colls.get(role, (root,)):
                dst_c.objects.link(obj)
            incoming.append(obj)

        if matched_roles != set(out_by_role):
            raise ValueError("未能完整匹配生物四肢网格，已取消恢复")

        keep = set(incoming)
        refs = bpy.data.user_map(subset=tuple(txn.owned))
        while True:
            linked = {i for i, u in refs.items() if any(x in keep for x in u)}
            if linked <= keep:
                break
            keep.update(linked)
        txn.remove(txn.owned - keep)

        creature_limb_styles.ensure_creature(root, rig, tuple(incoming), txn.track)
        creature_controls.ensure(root, rig, tuple(root.all_objects), txn.track)
        txn.prune_unused()
        txn.prepare_commit()
        seal_owned(root, txn.owned, scene=scene)

        table = root[REGISTRY]
        for k, v in list(table.items()):
            if v in outgoing:
                del table[k]
        bpy.data.batch_remove(ids=tuple(outgoing))
        txn.finish_commit()
    prune_owned(root)


def apply_human_style(scene, root, rig, style: int):
    """Switch a human instance between curved (0), square (1), and static segmented (2)."""
    from .limb_styles import ensure as ensure_limb_styles

    prev = int(rig.get(STYLE, 0))
    if style == 2:
        if root.get("blockloom_parts_version") and segmented_creature_proxies(root):
            ensure_creature_sockets(scene, root, rig)
        rig[STYLE] = 2
        created = []
        try:
            _convert_objects(scene, root, rig, tuple(root.all_objects), created.append)
        except Exception:
            rig[STYLE] = prev
            rig.update_tag()
            raise
        if created:
            seal_owned(root, created, scene=scene)
        rig.update_tag()
        return

    rig[STYLE] = style
    if prev == 2 or any(o.type == "MESH" and o.get(SEG_MARK) for o in root.all_objects):
        try:
            _restore_human_continuous(scene, root, rig)
        except Exception:
            rig[STYLE] = prev
            rig.update_tag()
            raise
    else:
        created = ensure_limb_styles(rig, objects=root.all_objects)
        if created:
            seal_owned(root, created, scene=scene)
    rig.update_tag()


def apply_creature_style(scene, root, rig, style: int):
    """Switch a creature instance between curved (0), square (1), and static segmented (2)."""
    from .asset_geometry import Creation
    from .creature_limb_styles import ensure_creature
    from .creature_parts import repair_native_boots

    repair_native_boots(scene, root, rig)
    prev = int(rig.get(STYLE, 0))
    with Creation() as repair, ExitStack() as rollback:
        rollback.callback(rig.__setitem__, STYLE, prev)
        rig[STYLE] = style
        if style != 2 and (prev == 2 or any(o.type == "MESH" and o.get(SEG_MARK) for o in root.all_objects)):
            _restore_creature_continuous(scene, root, rig)
        else:
            created = []
            if style == 2:
                if prev == 2:
                    repair_knee_seams(root, rig, repair)
                _convert_objects(scene, root, rig, tuple(root.all_objects), created.append)
            else:
                ensure_creature(root, rig, tuple(root.all_objects), created.append)
            if created:
                seal_owned(root, created, scene=scene)
        if repair.ids:
            repair.commit(root)
        rollback.pop_all()
    rig.update_tag()


def sync_native_official_segmented(scene, root, rig):
    """Update the 4 native creatures' legs when toggling official leg while in style == 2."""
    if int(rig.get(STYLE, 0)) != 2:
        return
    if root.get("blockloom_parts_version"):
        return
    want_official = bool(rig.get("blockloom_official"))
    if want_official:
        # Temporarily mark style=0 while restoring uncut continuous limbs so
        # ensure_creature doesn't re-bake/prune mid-transaction.
        rig[STYLE] = 0
        try:
            _restore_creature_continuous(scene, root, rig)
        finally:
            rig[STYLE] = 2
    created = []
    _convert_objects(scene, root, rig, tuple(root.all_objects), created.append)
    if created:
        seal_owned(root, created, scene=scene)
    rig.update_tag()


def apply_legacy_style(scene, rig, style: int):
    """Switch an unowned external legacy rig (root is None) safely."""
    from .limb_styles import ensure as ensure_limb_styles

    if style == 2:
        rig[STYLE] = 2
        _convert_objects(scene, None, rig, tuple(rig.children_recursive), lambda _x: None)
        rig.update_tag()
        return
    rig[STYLE] = style
    ensure_limb_styles(rig)
    rig.update_tag()
