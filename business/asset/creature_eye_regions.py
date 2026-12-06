"""Identify authored creature pupil faces and the windows onto their backing."""

import json
import re
from array import array
from dataclasses import dataclass
from typing import Any

from .creature_copper_oxidation import MODIFIER as OXIDATION
from .creature_head_squish import _to_rig_matrix

MASK = "BlockLoom_CreatureEyeEmission"
_PART = "oxal_humanoid_part"
_PROFILE = "oxal_humanoid_head_profile"
_INTEGRATED = {"head/eye_control", "head/legacy_bone_control", "head/legacy_flesh_control"}
_SPLIT = re.compile(r"(面部|眼底|眼睑|原皮肤眼区) · ([LR]\.眼睛|第三眼)(?:\.\d+)?")
_PUPIL, _WHITE = 0, 1
_PIXEL_MARGIN = 0.015


@dataclass(frozen=True)
class Role:
    face_code: int
    channel: int
    blink: Any
    window: tuple[float, float, float, float] | None = None
    invert_window: bool = False


def _integrated(obj):
    profile = json.loads(obj.get(_PROFILE, "{}"))
    windows = profile.get("eyes", ())
    keys = obj.data.shape_keys
    if not windows or not keys or not profile.get("projection_affine"):
        return
    x, z = profile["projection_affine"]
    basis = keys.reference_key.data
    projected = [(x[0] * v.co.x + x[1] * v.co.z + x[2],
                  z[0] * v.co.x + z[1] * v.co.z + z[2]) for v in basis]
    gaze = {index for key in keys.key_blocks if "看" in key.name or key.name.startswith("瞳孔行程 · ")
            for index, vertex in enumerate(key.data) if (vertex.co - basis[index].co).length_squared > 1e-12}
    fronts = []
    for face in obj.data.polygons:
        if face.normal.y > -0.99:
            continue
        u, v = zip(*(projected[index] for index in face.vertices), strict=True)
        bounds = min(u), min(v), max(u), max(v)
        depth = sum(basis[index].co.y for index in face.vertices) / len(face.vertices)
        fronts.append((face, bounds, depth))
    for index, (left, top, right, bottom) in enumerate(windows):
        if "pupil_pixels" in profile and profile["pupil_pixels"][index] is None:
            continue
        u = (left + right) / 2
        pupil = [(face, depth) for face, (a, b, c, d), depth in fronts
                 if abs((a + c) / 2 - u) <= .055 and top - _PIXEL_MARGIN <= b < d <= bottom + _PIXEL_MARGIN
                 and 0 < c - a <= 1.05
                 and all(i in gaze for i in face.vertices)]
        if not pupil:
            raise ValueError("无法识别生物眼球面：" + obj.name)
        side = "左" if (u - x[2]) / x[0] > 0 else "右"
        blink = keys.key_blocks.get(f"闭{side}眼") or keys.key_blocks.get(f"闭{side}")
        if blink is None:
            raise ValueError("生物眼睛缺少闭合控制：" + obj.name)
        for face, _depth in pupil:
            yield face, _PUPIL, blink, None, projected, False
        if right - left <= 1:
            # The piglin template uses a single eye pixel and a skin-colored recess.
            continue
        # A backing plane sits just behind the pupil. Some native heads share
        # this plane across the whole face, so its mask must be windowed.
        pupil_depth = min(depth for _face, depth in pupil)
        candidates = [(back, depth) for back, (a, b, c, d), depth in fronts
                      if min(c, right) - max(a, left) > _PIXEL_MARGIN
                      and min(d, bottom) - max(b, top) > _PIXEL_MARGIN
                      and 1e-5 < depth - pupil_depth < .06 / abs(x[0])
                      and not gaze.intersection(back.vertices)
                      and "#眼皮" not in obj.material_slots[back.material_index].material.name]
        if candidates:
            backing_depth = min(depth for _back, depth in candidates)
            for backing, depth in candidates:
                if abs(depth - backing_depth) < 1e-5:
                    yield backing, _WHITE, blink, (left, top, right, bottom), projected, False


def _parts(root):
    for obj in root.all_objects:
        if obj.type != "MESH":
            continue
        if obj.get(_PART) in _INTEGRATED and obj.get(_PROFILE):
            yield obj, None
        elif match := _SPLIT.fullmatch(obj.name):
            yield obj, match.groups()


def available(root):
    return any(part is None or part[0] == "面部" for _obj, part in _parts(root))


def _oxidized_materials(objects, materials):
    groups = {
        modifier.node_group for obj in objects
        if (modifier := obj.modifiers.get(OXIDATION)) is not None and modifier.type == "NODES"
        and modifier.node_group
    }
    for group in groups:
        for node in group.nodes:
            if node.type != "SET_MATERIAL" or not node.inputs["Selection"].is_linked:
                continue
            source = node.inputs["Selection"].links[0].from_node
            if source.type == "MATERIAL_SELECTION" and source.inputs["Material"].default_value in materials:
                yield node.inputs["Material"].default_value


def _original_split(obj, pupil, rig, blink):
    """The intact eye patch uses the rest pupil footprint on the same atlas."""
    transform = _to_rig_matrix(pupil, rig)
    front = {i for face in pupil.data.polygons if face.normal.y < -0.99 for i in face.vertices}
    points = [transform @ pupil.data.vertices[i].co for i in front]
    if not points:
        raise ValueError("原皮肤眼区缺少对应的眼球面：" + obj.name)
    window = (min(p.x for p in points), min(p.z for p in points),
              max(p.x for p in points), max(p.z for p in points))
    transform = _to_rig_matrix(obj, rig)
    projected = [(p.x, p.z) for p in (transform @ v.co for v in obj.data.vertices)]
    for face in obj.data.polygons:
        yield face, _PUPIL, blink, window, projected, False
        yield face, _WHITE, blink, window, projected, True


def eye_regions(root):
    """Return static corner attributes, shader mask roles, and their materials."""
    parts = tuple(_parts(root))
    lids = {part[1]: obj for obj, part in parts if part and part[0] == "眼睑"}
    pupils = {part[1]: obj for obj, part in parts if part and part[0] == "面部"}
    masks, roles, materials = {}, [], set()
    for obj, part in parts:
        if part is None:
            regions = _integrated(obj)
        else:
            kind, side = part
            if kind == "眼睑" or side not in lids:
                continue
            keys = lids[side].data.shape_keys
            blink = keys.key_blocks.get("闭眼") if keys else None
            if blink is None:
                raise ValueError("独立眼睑缺少闭合控制：" + obj.name)
            if kind == "原皮肤眼区":
                pupil = pupils.get(side)
                if pupil is None or (rig := root.get("blockloom_creature_rig")) is None:
                    continue
                regions = _original_split(obj, pupil, rig, blink)
            else:
                channel = _PUPIL if kind == "面部" else _WHITE
                regions = ((face, channel, blink, None, None, False)
                           for face in obj.data.polygons if face.normal.y < -0.99)
        codes = {}
        for face, channel, blink, window, projected, invert in regions:
            if obj not in masks:
                masks[obj] = array("f", [0]) * (len(obj.data.loops) * 3)
            values = masks[obj]
            key = ("window",) if window else (channel, blink)
            if key not in codes:
                codes[key] = len(roles) + 1
            code = codes[key]
            role = Role(code, channel, blink, window, invert)
            if role not in roles:
                roles.append(role)
            for i in face.loop_indices:
                u, v = projected[obj.data.loops[i].vertex_index] if window and projected is not None else (0.0, 0.0)
                values[i * 3:i * 3 + 3] = array("f", (u, v, code))
            material = obj.material_slots[face.material_index].material
            if not material:
                raise ValueError("生物眼部面缺少材质：" + obj.name)
            materials.add(material)
    materials.update(_oxidized_materials(masks, frozenset(materials)))
    return masks, roles, materials
