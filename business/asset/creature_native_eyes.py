"""Restore the original skin pixels over the legacy integrated eye meshes."""

import json
from collections import Counter
from typing import cast

import bpy
from mathutils import Matrix, Vector

from ..human import head_squish
from .creature_controls import (
    _EYE_SLIDER,
    _RED_EYE_PROP,
    _add_vertical_toggle,
    _ensure_single_prop_driver,
)
from .creature_head_squish import _add_active_driver, _to_rig_matrix

PATCH = "原皮肤眼区 · 旧生物"
_PROFILE = "oxal_humanoid_head_profile"


def _front(source, profile):
    mesh = source.data
    uv = mesh.uv_layers[0].uv
    width, height = profile["atlas"]
    left, top, right, bottom = profile["native_front"]
    coefficients = profile["projection_affine"]
    inverse = Matrix([row[:2] for row in coefficients]).inverted()
    offset = Vector([row[2] for row in coefficients])
    pixel = (inverse @ Vector((1, 0))).length
    samples = []
    for face in mesh.polygons:
        if face.normal.y > -.99:
            continue
        points = [mesh.vertices[i].co for i in face.vertices]
        texels = [Vector((uv[i].vector.x * width, (1 - uv[i].vector.y) * height)) for i in face.loop_indices]
        if not all(left - .002 <= x <= right + .002 and top - .002 <= y <= bottom + .002
                   for x, y in texels):
            continue
        # Skin surfaces have native atlas coordinates. Pupil geometry and the
        # reshaped eyelid patches use different samples even at their rest pose.
        u, v = texels[1] - texels[0], texels[-1] - texels[0]
        if abs(u.x * v.y - u.y * v.x) < .001:
            continue
        if any((inverse @ (texel - offset) - Vector((point.x, point.z))).length > pixel * .45
               for texel, point in zip(texels, points)):
            continue
        samples.append(face)
    if not samples:
        raise ValueError(f"缺少原版眼区的前脸 UV：{source.name}")
    depths = Counter(round(face.center.y, 5) for face in samples)
    skin_y = depths.most_common(1)[0][0]
    return samples, inverse, offset, skin_y, pixel


def _patch_geometry(source, profile, front):
    faces, inverse, offset, skin_y, pixel = front
    mesh = source.data
    width, height = profile["atlas"]
    uv = mesh.uv_layers[0].uv
    reference = max(faces, key=lambda f: (round(f.center.y, 5) == skin_y, f.area))
    first, second, *_, last = reference.loop_indices
    a, b, d = (uv[i].vector for i in (first, second, last))
    uv_inverse = Matrix(((b.x - a.x, d.x - a.x), (b.y - a.y, d.y - a.y))).inverted()
    verts, uv_points, quads = [], [], []
    # A thin offset covers the animated surface without moving the eye plane
    # appreciably. The patch stops at the original eye window boundaries.
    y = skin_y - pixel * .025
    for left, top, right, bottom in profile["eyes"]:
        start = len(verts)
        for u, v in ((left, top), (left, bottom), (right, bottom), (right, top)):
            x, z = inverse @ (Vector((u, v)) - offset)
            verts.append((x, y, z))
            uv_points.append(Vector((u / width, 1 - v / height)))
        quad = tuple(range(start, start + 4))
        p, q, r = (Vector(verts[i]) for i in quad[:3])
        normal = cast(Vector, (q - p).cross(r - p))
        quads.append(quad if normal.y < 0 else quad[::-1])
    layers = {}
    for layer in mesh.uv_layers:
        layer_origin, layer_u, layer_v = (layer.uv[i].vector for i in (first, second, last))
        layers[layer.name] = []
        for coord in uv_points:
            s, t = uv_inverse @ (coord - a)
            layers[layer.name].append(layer_origin + s * (layer_u - layer_origin) + t * (layer_v - layer_origin))
    return verts, quads, layers


def _native_material(source, profile):
    if profile.get("eye_overlay"):
        # Enderman's underlying skin has white placeholders. The native
        # glowing eye pixels live in the separate eye atlas.
        for material in source.data.materials:
            if any(node.type == "TEX_IMAGE" and node.image and node.image.name.startswith("enderman_eyes.png")
                   and node.outputs["Color"].is_linked and not node.inputs["Vector"].is_linked
                   for node in material.node_tree.nodes):
                return material
    return source.material_slots[0].material


def _eye_geometry(root, rig, source, profile, front, track):
    verts, quads, layers = _patch_geometry(source, profile, front)
    mesh = bpy.data.meshes.new(PATCH)
    track(mesh)
    mesh.from_pydata(verts, [], quads)
    mesh.update()
    for name, coords in layers.items():
        uv = mesh.uv_layers.new(name=name).uv
        for loop in mesh.loops:
            uv[loop.index].vector = coords[loop.vertex_index]
    mesh.uv_layers.active_index = source.data.uv_layers.active_index
    mesh.materials.append(_native_material(source, profile))
    patch = bpy.data.objects.new(PATCH, mesh)
    track(patch)
    root.objects.link(patch)
    # Enderman's original eye plane moves with the upper head when its mouth opens.
    bone = next(iter(source.vertex_groups)).name if len(source.vertex_groups) == 1 else "头"
    head = rig.data.bones[bone]
    patch.parent, patch.parent_type, patch.parent_bone = rig, "BONE", bone
    patch.matrix_parent_inverse = (head.matrix_local @ Matrix.Translation((0, head.length, 0))).inverted()
    patch.matrix_basis = _to_rig_matrix(source, rig)
    for modifier in source.modifiers:
        if modifier.type == "UV_WARP":
            warp = patch.modifiers.new(modifier.name, "UV_WARP")
            for key in ("axis_u", "axis_v", "center", "object_from", "bone_from", "object_to",
                        "bone_to", "uv_layer", "offset", "scale", "rotation"):
                setattr(warp, key, getattr(modifier, key))
    cage = root.get(head_squish._FIELD)
    if cage:
        modifier = cast(bpy.types.LatticeModifier, patch.modifiers.new(head_squish._MODIFIER, "LATTICE"))
        modifier.object = cage
        for channel in ("show_render", "show_viewport"):
            _add_active_driver(patch, rig, modifier.name, channel)
    for channel in ("hide_render", "hide_viewport"):
        _ensure_single_prop_driver(patch, channel, rig, f'["{_RED_EYE_PROP}"]', "controlled", "controlled")
    return patch


def _freeze_eyes(source, rig):
    keys = source.data.shape_keys
    if not keys or not keys.animation_data:
        return
    for curve in keys.animation_data.drivers:
        if "眉" in curve.data_path or not curve.data_path.endswith('"].value'):
            continue
        driver = curve.driver
        if driver.type != "SCRIPTED":
            continue
        variable = driver.variables.new()
        variable.name = "controlled_eye_mode"
        variable.type = "SINGLE_PROP"
        variable.targets[0].id = rig
        variable.targets[0].data_path = f'["{_RED_EYE_PROP}"]'
        driver.expression = f"({driver.expression}) if {variable.name} else 0"


def install(root, rig, objects, track):
    if _EYE_SLIDER in rig.data.bones:
        return False
    source = next((o for o in objects if o.get("oxal_humanoid_part") == "head/eye_control"), None)
    if source is None:
        return False
    profile = json.loads(source.get(_PROFILE, "{}"))
    if not profile.get("eyes") or not profile.get("projection_affine"):
        return False
    front = _front(source, profile)
    matrix = _to_rig_matrix(source, rig)
    _, inverse, offset, skin_y, pixel = front
    left = profile["native_front"][0]
    mid = sum(eye[1] + eye[3] for eye in profile["eyes"]) / (2 * len(profile["eyes"]))
    x, z = inverse @ (Vector((left, mid)) - offset)
    span = max(pixel * 2.8, .15)
    rest = matrix @ Vector((x - span * .85, skin_y - span * .12, z + span * .5))
    rig[_RED_EYE_PROP] = True
    _add_vertical_toggle(root, rig, _EYE_SLIDER, _RED_EYE_PROP, rest, span, track)
    _eye_geometry(root, rig, source, profile, front, track)
    _freeze_eyes(source, rig)
    return True
