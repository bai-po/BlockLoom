"""Match authored pieces through a change of shape, independent of display names."""

import json
from collections import Counter

import bpy
from mathutils import Matrix

# Stored on generated meshes. Pose channels, custom object names and material
# overrides remain on the original objects when their meshes are renewed.
ROLE = "blockloom_source_component"
FRAME = "blockloom_static_bind"
_EXTRA = "copper_golem_statue/body_r1"
_STATIC = {"chest", "shulker_box", "copper_golem_statue", "banner", "conduit", "decorated_pot"}


def wall_part(mesh):
    """Identify a generated side by its horizontal bounds, independent of height."""
    if not mesh.vertices:
        return mesh.get(ROLE)
    x, y = (min(v.co[i] for v in mesh.vertices) + max(v.co[i] for v in mesh.vertices) for i in range(2))
    if abs(x) < 1e-5 and abs(y) < 1e-5:
        return "post"
    if abs(x) < 1e-5:
        return "y+" if y > 0 else "y-"
    if abs(y) < 1e-5:
        return "x+" if x > 0 else "x-"
    return None


def wall_pairs(old, new):
    """A hidden side keeps its ID even if it was formerly the mesh root."""
    def index(objects):
        values = {}
        for obj in objects:
            key = wall_part(obj.data) if obj.type == "MESH" and not obj.get("oxal_mc_studio_effect_geometry") else None
            if key not in {"post", "x+", "x-", "y+", "y-"} or key in values:
                raise ValueError("无法确认旧版墙体或栅栏的分段，保留原网格")
            values[key] = obj
        return values

    left, right = index(old), index(new)
    mapping = {right[k]: left[k] for k in left.keys() & right.keys()}
    return mapping, set(old) - set(mapping.values()), set(new) - set(mapping)


def model_role(identifier, index):
    """Only catalogues with a fixed semantic order can use model slots."""
    if identifier == "minecraft:chiseled_bookshelf":
        return ("case", "top_left", "top_mid", "top_right", "bottom_left", "bottom_mid", "bottom_right")[index]
    if identifier.endswith("_shelf"):
        return ("shelf", "power")[index]
    if identifier in {"minecraft:chorus_plant", "minecraft:pink_petals", "minecraft:wildflowers",
                      "minecraft:leaf_litter"}:
        # For each native state: fixed face order or cumulative flower layers.
        return "layer/" + str(index)
    return None


def _part(root, obj):
    kind = root.get("oxal_mc_studio_special_kind")
    if kind not in _STATIC:
        return None
    part = obj.parent.get("oxal_mc_studio_model_part")
    if not part:
        return None
    # Only the seated pose contains *both* body and body_r1.
    if (kind == "copper_golem_statue" and part.endswith("_r1")
            and (part != "body_r1" or root.get("oxal_mc_studio_statue_pose") != "sitting")):
        part = part.removesuffix("_r1")
    return kind + "/" + part


def record_pivot(root, obj, transform):
    """Capture the generated placement before collapsing a non-rigged model."""
    role = _part(root, obj)
    if not role:
        return
    obj.data[ROLE] = role
    obj.data[FRAME] = [v for row in transform for v in row]


def retains_pivots(root):
    # 4.5 imports prior to the Scene membership correction kept every pivot.
    return (root.type == "EMPTY" and root.get("oxal_mc_studio_special_kind") in _STATIC
            and not root.get("oxal_mc_studio_special")
            and root.get("oxal_mc_studio_presentation_context") == "world")


def legacy_frames(scene, root, objects, parameters):
    """Recover old bind frames from the stored recipe, never from live animation."""
    from . import assets
    from .asset_rebuild import _pairs

    nested = retains_pivots(root)
    if not nested and root.get("oxal_mc_studio_special_kind") not in {"chest", "shulker_box", "copper_golem_statue"}:
        return {}
    if all(FRAME in obj.data for obj in objects if obj.type == "MESH"):
        return {}
    state = json.loads(root["oxal_mc_studio_block_state"])
    if not nested and state == parameters["state"]:
        return {}
    # Build an unlinked reference in its own rollback-only transaction. It
    # neither replaces the original mesh nor edits any existing object.
    key = root[assets.IDENTIFIER]
    with assets.geometry.Creation() as scratch:
        group, reference = assets._new_root(scratch, key, root.name, special=False)
        assets._build(scratch, scene, group, reference, key, {**parameters, "state": state})
        if nested:
            from .asset_hinges import model_matrix

            frames = {}
            for obj in reference.children_recursive:
                if obj.type != "MESH":
                    continue
                transform = model_matrix(obj, reference)
                if key == "minecraft:conduit":
                    transform.translation.z -= .5
                frames[_part(reference, obj)] = [v for row in transform for v in row]
            bindings = {}
            for obj in objects:
                if obj.type != "MESH" or FRAME in obj.data:
                    continue
                role = _part(root, obj)
                if not role or role not in frames:
                    raise ValueError("旧版静态部件无法识别，保留原有层级")
                bindings[obj] = {ROLE: role, FRAME: frames[role]}
            return bindings
        body = assets._plain_item_body(scratch, reference)
        if body is None:
            raise ValueError("旧版资产缺少可靠的原始朝向，保留现有变体")
        matched, _, missing = _pairs(set(objects) - {root}, set(reference.children_recursive) - {body})
        if missing:
            raise ValueError("旧版部件无法逐一确认，保留现有变体")
        matched[body] = root
        return {old: {ROLE: obj.data[ROLE], FRAME: list(obj.data[FRAME])}
                for obj, old in matched.items() if obj.type == "MESH" and FRAME in obj.data}


def _structure_index(root, objects, field):
    """Pair by physical half, not display names, mesh order, or current visibility."""
    state = json.loads(root["oxal_mc_studio_block_state"])
    complete = root.get("oxal_mc_studio_complete_structure", True)
    # Some legacy single beds also generated *both* parts for alternate dyes.
    colors = Counter(o.get("oxal_mc_studio_bed_color") for o in objects if "oxal_mc_studio_bed_color" in o)
    sunflower = root["oxal_mc_studio_library_identifier"] == "minecraft:sunflower"
    index = {}
    for obj in objects:
        if obj.type != "MESH" or obj.get("oxal_mc_studio_effect_geometry"):
            continue
        color = obj.get("oxal_mc_studio_bed_color", -1)
        recipe = json.loads(obj.get("oxal_mc_studio_state_recipe", "{}")).get("state", state)
        side = obj.get("oxal_mc_studio_structure_part")
        if not side and color != -1 and (complete or colors[color] == 2):
            # Older alternate colours lack part tags. In the original mesh
            # frame the foot is centred on the origin, the head one unit away.
            points = obj.data.vertices
            if not points:
                raise ValueError("无法判定床头和床尾，已保留原部件")
            # Legs bias the vertex average. Match the centre of the footprint.
            x, y = ((min(p.co[i] for p in points) + max(p.co[i] for p in points)) * .5 for i in (0, 1))
            hx, hy = {"east": (1, 0), "west": (-1, 0), "north": (0, 1), "south": (0, -1)}[state["facing"]]
            if abs(x) < 1e-4 and abs(y) < 1e-4:
                side = "foot"
            elif abs(x - hx) < 1e-4 and abs(y - hy) < 1e-4:
                side = "head"
            else:
                raise ValueError("床部件的中心位置异常，已保留原部件")
        if not side and sunflower and root.type == "ARMATURE":
            # The flower is split from the top stem after state generation.
            side = "lower" if obj.get("oxal_mc_studio_native_state") == 0 else "upper"
        side = side or recipe[field]
        identity = (side, color, recipe.get("age"), obj.parent_bone)
        if identity in index:
            raise ValueError("无法唯一对应双格模型的部件，已保留原实例")
        index[identity] = obj
    return index


def structure_pairs(transaction, collection, field, root, staged, old, new):
    """Leave an omitted half's object, bindings and material slots in place."""
    left = _structure_index(root, old, field)
    right = _structure_index(staged, new, field)
    mapping = {}
    for key, incoming in right.items():
        incoming["oxal_mc_studio_structure_part"] = key[0]
        if key in left:
            mapping[incoming] = left[key]
    for key in left.keys() - right.keys():
        original = left[key]
        if (staged.get("oxal_mc_studio_complete_structure", True)
                or not any(other[1:] == key[1:] and other[0] != key[0] for other in right)):
            raise ValueError("缺少相符的双格部件，已保留原实例")
        if (original.data.shape_keys or original.data.animation_data or
                (original != root and original.parent != root)):
            raise ValueError("双格模型含独立编辑的部件，已保留原实例")
        data = transaction.track(bpy.data.meshes.new(original.data.name))
        for mat in original.data.materials:
            data.materials.append(mat)
        inactive = transaction.track(bpy.data.objects.new(original.name, data))
        collection.objects.link(inactive)
        inactive.parent = staged
        if original.parent_type == "BONE":
            inactive.parent_type = "BONE"
            inactive.parent_bone = original.parent_bone
        inactive.matrix_parent_inverse = original.matrix_parent_inverse.copy()
        inactive["oxal_mc_studio_structure_part"] = key[0]
        mapping[inactive] = original
    return mapping


def _index(objects, legacy):
    result = {}
    for obj in objects:
        if obj.type != "MESH":
            continue
        role = legacy.get(obj, obj.data).get(ROLE)
        if not isinstance(role, str):
            continue
        key = (obj.get("oxal_mc_studio_native_state"), obj.parent_bone, role)
        if key in result:
            raise ValueError("生成部件身份重复，保留原有对象和动画")
        result[key] = obj
    return result


def pairs(old, new, legacy):
    """Pre-match only proven roles. Legacy objects still use geometry checks."""
    left, right = _index(old, legacy), _index(new, {})
    return {right[k]: left[k] for k in left.keys() & right.keys()}


def preserve_extra(transaction, collection, root, staged, retired, mapping, legacy):
    """Only the sitting copper statue needs this extra part. Keep its ID."""
    for obj in tuple(retired):
        data = legacy.get(obj, obj.data)
        if obj.type != "MESH" or data.get(ROLE) != _EXTRA:
            continue
        mesh = transaction.track(bpy.data.meshes.new(obj.data.name))
        mesh[ROLE] = _EXTRA
        mesh[FRAME] = list(data[FRAME])
        for material in obj.data.materials:
            mesh.materials.append(material)
        dormant = transaction.track(bpy.data.objects.new(obj.name, mesh))
        collection.objects.link(dormant)
        dormant.parent = staged
        mapping[dormant] = obj
        retired.remove(obj)


def preserve_pivot(old, new, legacy):
    """Project incoming vertices into the first authored frame, never the live pose."""
    data = legacy.get(old, old.data)
    if FRAME not in data or FRAME not in new.data or not new.data.vertices:
        return
    previous = list(data[FRAME])
    current = list(new.data[FRAME])
    if current == previous:
        return

    def matrix(values):
        return Matrix([values[i:i + 4] for i in range(0, 16, 4)])

    new.data.transform(matrix(previous).inverted() @ matrix(current))
    new.data[FRAME] = previous
