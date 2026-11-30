"""Scene-local presentation parent for newly created library instances.

asset_id: oxal.library.collection; asset_version: 1;
policy: ACTIVATE_EXISTING; scope: one exact Scene-owned organizational parent.
Source: a newly authored Collection, never a collection found by display name.
The parent owns no instances and never enters an individual asset registry.
"""

from collections.abc import Iterable

import bpy

from ...core.runtime import ensure_mutation_allowed

REFERENCE = "oxal_mc_studio_asset_library_collection"
MARK = "oxal_mc_studio_asset_library_collection_schema"
SCENE = "oxal_mc_studio_asset_library_scene"
_GROUP = "blockloom_library_group"
_GROUP_REVISION = "blockloom_library_group_revision"


def current(scene):
    """Resolve only an exact scene reference, not a copied marker or name."""
    collection = scene.get(REFERENCE)
    if collection is None:
        return None
    if (not isinstance(collection, bpy.types.Collection) or collection.get(MARK) != 1
            or collection.get(SCENE) != scene or collection.library or collection.override_library
            or collection not in tuple(scene.collection.children_recursive)):
        raise ValueError("资产库组织合集引用或位置已变化，未接管其它合集")
    if any(collection in tuple(other.collection.children_recursive)
           for other in bpy.data.scenes if other != scene):
        raise ValueError("资产库组织合集被其它场景共享，未修改")
    return collection


def publish(transaction, scene, collection):
    """Link this creation's instance below the verified shared parent."""
    ensure_mutation_allowed()
    if collection not in transaction.ids:
        raise ValueError("资产库归类仅适用于本次明确创建的实例合集")
    parent = library_parent(scene, transaction.on_rollback)
    parent.children.link(collection)
    transaction.on_rollback(lambda: parent.children.unlink(collection)
                            if parent.children.get(collection.name) == collection else None)
    return parent


def library_parent(scene, on_rollback):
    parent = current(scene)
    if parent is None:
        parent = bpy.data.collections.new("资产库")
        parent[MARK], parent[SCENE] = 1, scene
        existed, previous = REFERENCE in scene, scene.get(REFERENCE)

        def restore_created_parent():
            # Only this actual new ID is eligible for rollback deletion. It
            # never belongs to the asset root and survives normal removals.
            if scene.get(REFERENCE) == parent:
                if existed and previous is not None:
                    scene[REFERENCE] = previous
                else:
                    del scene[REFERENCE]
            bpy.data.collections.remove(parent)

        on_rollback(restore_created_parent)
        scene.collection.children.link(parent)
        scene[REFERENCE] = parent
    return parent


_PARTICLE_CATEGORY_LABELS = (
    ("weather", "天气"),
    ("equipment", "装备效果"),
    ("basic", "基础"),
    ("water", "水体"),
    ("magic", "魔法与药水"),
    ("combat", "战斗"),
    ("physics", "物理"),
    ("environment", "环境"),
)
_PARTICLE_GROUPS = {"原生粒子发生器", "粒子特效", *(label for _, label in _PARTICLE_CATEGORY_LABELS)}


def _legacy_particle_references(collection):
    from ...util.ownership import owns
    from .asset_v14_particles import requires_rig
    from .assets import IDENTIFIER, root_of

    local_users = {}
    for emitter in collection.objects:
        if not emitter.particle_systems:
            continue
        root = root_of(emitter)
        if (root is None or collection.objects.get(root.name) != root
                or not owns(root, emitter) or emitter.users_scene != root.users_scene):
            continue
        identifier = root.get(IDENTIFIER)
        if not isinstance(identifier, str) or not requires_rig(identifier):
            continue
        for system in emitter.particle_systems:
            item = system.settings
            if item is None:
                continue
            weights = item.effector_weights
            if weights is not None and weights.collection == collection and owns(root, item):
                local_users.setdefault(item, set()).update((root, emitter))
    if not local_users:
        return 0
    # Versions can store multiple references on the owning root. Check the
    # actual IDs using each setting before allowing its effector reference.
    users = bpy.data.user_map(subset=tuple(local_users))
    return sum(users[item] == expected for item, expected in local_users.items())


def _is_local_group(collection):
    if collection.library or collection.override_library:
        return False
    # A fake user keeps the data-block on disk. It is not a second live use.
    expected = 1 + int(collection.use_fake_user)
    if collection.users == expected:
        return True
    # A96 also counted its own emitters' effector references as Collection users.
    # Account for those exact links without changing the saved particle settings.
    label = collection.get(_GROUP)
    return (isinstance(label, str) and label in _PARTICLE_GROUPS
            and collection.users == expected + _legacy_particle_references(collection))


def _group_revision(collection):
    revision = collection.get(_GROUP_REVISION, 0)
    return revision if isinstance(revision, int) else 0


def subgroup(parent, label, color, on_rollback):
    matches = [child for child in parent.children if child.get(_GROUP) == label]
    local = [child for child in matches if _is_local_group(child)]
    if local:
        newest = max(map(_group_revision, local))
        destinations = [child for child in local if _group_revision(child) == newest]
        if len(destinations) == 1:
            return destinations[0]

    # A copied or externally used category keeps its links and contents.
    # Give the safe destination priority on the next import, even after rename.
    collection = bpy.data.collections.new(label)
    on_rollback(lambda: bpy.data.collections.remove(collection))
    collection[_GROUP] = label
    if matches:
        collection[_GROUP_REVISION] = max(map(_group_revision, matches)) + 1
    collection.color_tag = color
    parent.children.link(collection)
    return collection


def category_collection(scene, *, identifier="", categories=(), image_kind=None, on_rollback):
    """Resolve the library destination for a block, particle, or image asset."""
    ensure_mutation_allowed()
    library = library_parent(scene, on_rollback)
    if image_kind is not None:
        group = subgroup(library, "图片资产", "COLOR_03", on_rollback)
        label = "图片方块" if image_kind == "BLOCK" else "图片物品"
        return subgroup(group, label, "COLOR_03", on_rollback)
    if identifier.startswith("oxal:"):
        group = subgroup(library, "粒子资产", "COLOR_06", on_rollback)
        cat_set = set(categories)
        label = next((title for cid, title in _PARTICLE_CATEGORY_LABELS if cid in cat_set), None)
        if label is None:
            label = (
                "原生粒子发生器"
                if identifier.startswith(("oxal:v14_", "oxal:java_")) or identifier == "oxal:spores"
                else "粒子特效"
            )
        return subgroup(group, label, "COLOR_06", on_rollback)
    return subgroup(library, "方块物品", "COLOR_04", on_rollback)


def is_library_group(scene, collection):
    """Return True if `collection` is a verified shared category folder under `资产库`."""
    if not isinstance(collection, bpy.types.Collection):
        return False
    if not collection.get(_GROUP) or not _is_local_group(collection):
        return False
    library = current(scene)
    if library is None:
        return False
    return collection in tuple(library.children_recursive)


def _references(value, target):
    if isinstance(value, bpy.types.ID):
        return value == target
    if hasattr(value, "items"):
        return any(_references(part, target) for part in value.values())
    if isinstance(value, Iterable) and not isinstance(value, (str, bytes)):
        return any(_references(part, target) for part in value)
    return False


def creature_parent(scene, root):
    library = current(scene)
    if library:
        for group in library.children:
            if group.get(_GROUP) != "生物" or not _is_local_group(group):
                continue
            if group.children.get(root.name) == root and not any(_references(v, root) for v in group.values()):
                return group
            for folder in group.children:
                if (folder.get(_GROUP) and _is_local_group(folder)
                        and folder.children.get(root.name) == root
                        and not any(_references(v, root) for v in folder.values())):
                    return folder
    return None


def is_native_parent(scene, parent, child):
    """A narrow deletion exemption for this exact native membership edge.

    Callers must first prove the child is their own instance Collection or Object. A
    custom property referencing it is not native membership and is refused.
    """
    if isinstance(child, bpy.types.Collection):
        if parent == current(scene) and parent.children.get(child.name) == child:
            return not any(_references(value, child) for value in parent.values())
        if is_library_group(scene, parent) and parent.children.get(child.name) == child:
            return not any(_references(value, child) for value in parent.values())
        return False
    if (
        isinstance(child, bpy.types.Object)
        and is_library_group(scene, parent)
        and parent.objects.get(child.name) == child
    ):
        return not any(_references(value, child) for value in parent.values())
    return False
