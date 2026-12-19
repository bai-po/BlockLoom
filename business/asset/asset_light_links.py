"""Narrow handling of old shared-category shadow links during explicit asset operations."""

import bpy

from ...util.ownership import DATA_UID, REGISTRY, owns
from ...util.resources import INSTANCE
from .asset_collections import is_library_group
from .asset_geometry import OWNER

SCOPE = "blockloom_emitter_scope"


def _only_blocker_links(root: bpy.types.ID, lamp: bpy.types.ID, group: bpy.types.Collection):
    # 5.x can mirror the 4.x ID registry into Blender's system properties.
    # Accept only that exact extra pointer, never a second user reference.
    system = getattr(root, "bl_system_properties_get", lambda: None)()
    mirror = system is not None and system.get(REGISTRY, {}).get(group[DATA_UID]) == group
    return (root.user_of_id(group) == 1 + int(mirror) and lamp.user_of_id(group) == 1
            and group.users == 2 + int(mirror))


def legacy_exclusions(scene, collections):
    """Prove exact pre-fix blocker links. Never trust a collection's name.

    In shared category folders the old emitter collected every mesh imported
    before it. A normal user collection, a hand-edited blocker or an item
    from another scene must still prevent a destructive operation.
    """
    from .assets import OWNER_INSTANCE, root_of

    candidates = {
        group
        for group in collections
        if group.users in (2, 3)
        and not group.library
        and not group.override_library
        and not group.use_fake_user
        and not group.children
        and set(group.keys()) == {OWNER, OWNER_INSTANCE, DATA_UID}
    }
    result = set()
    if not candidates:
        return result
    for group, users in bpy.data.user_map(subset=tuple(candidates)).items():
        if not isinstance(group, bpy.types.Collection):
            continue
        lamp = next(
            (obj for obj in users if isinstance(obj, bpy.types.Object)
             and obj.type == "LIGHT" and obj.light_linking.blocker_collection == group),
            None,
        )
        if lamp is None:
            continue
        root = root_of(lamp)
        if (root is None or users != {root, lamp} or root.users_scene != (scene,)
                or not owns(root, lamp) or not owns(root, group)
                or group[OWNER_INSTANCE] != root.get(INSTANCE) or group[OWNER] != lamp.get(OWNER)):
            continue
        if not _only_blocker_links(root, lamp, group):
            continue
        categories = [folder for folder in lamp.users_collection if is_library_group(scene, folder)]
        if len(categories) != 1:
            continue
        category = categories[0]
        for obj, entry in zip(group.objects, group.collection_objects, strict=True):
            owner = root_of(obj)
            if (entry.light_linking.link_state != "EXCLUDE" or obj.type != "MESH"
                    or obj.get("oxal_mc_studio_effect_geometry") or owner is None
                    or category.objects.get(obj.name) != obj or not owns(owner, obj)):
                break
        else:
            result.add(group)
    return result


def _exclude(group, obj):
    group.objects.link(obj)
    group.collection_objects[-1].light_linking.link_state = "EXCLUDE"


def publish(transaction, scene, root, mapping, old, new):
    """Preserve the real lamp, rebound energy driver and private shadow group."""
    from . import asset_rigs as rigs
    from .asset_rebuild import _animated_channels, _mapped_records
    from .assets import root_of

    # The contract already checked the old data drivers. An action channel
    # or a shared Light ID must not acquire a new provider incidentally.
    before = rigs.driver_records(old.data)
    after = _mapped_records(new.data, mapping)
    if before != after:
        if (not owns(root, old.data) or bpy.data.user_map(subset=(old.data,))[old.data] - {root, old}
                or {(path, axis) for path, axis, *_ in after} & _animated_channels(old.data)):
            raise ValueError("灯光有其它用户或冲突动画，未替换驱动")
        transaction.on_rollback(lambda: rigs.install_drivers(old.data, before))
        rigs.install_drivers(old.data, after)

    staged = new.light_linking.blocker_collection
    if staged is None or staged not in transaction.ids or staged.get(SCOPE) != 1:
        return
    current = old.light_linking.blocker_collection
    if current is not None and current in legacy_exclusions(scene, (current,)):
        foreign = [obj for obj in current.objects if root_of(obj) != root]
        if foreign:
            def restore():
                for obj in foreign:
                    if current.objects.get(obj.name) is None:
                        _exclude(current, obj)
                if SCOPE in current:
                    del current[SCOPE]

            transaction.on_rollback(restore)
            for obj in foreign:
                current.objects.unlink(obj)
            current[SCOPE] = 1
    # The staged lamp is subsequently discarded. Its collection must not
    # accumulate as an unlinked, registry-owned helper on repeated repairs.
    new.light_linking.blocker_collection = None
    transaction.forget(staged)
    bpy.data.collections.remove(staged)
