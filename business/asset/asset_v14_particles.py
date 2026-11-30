"""Import one authored emitter ensemble from the OXAL V1.4 particle library."""

import json
import math

import bpy
from mathutils import Matrix, Vector

from ...util.resources import AppendTransaction
from . import asset_catalog as catalog
from .asset_geometry import driver
from .asset_states import register_control


def requires_rig(identifier):
    return identifier.startswith(("oxal:v14_", "oxal:java_")) or identifier == "oxal:spores"


def _center_emitter(obj):
    coords = [v.co for v in obj.data.vertices]
    center = Vector([(max(v[i] for v in coords) + min(v[i] for v in coords)) * .5 for i in range(3)])
    obj.data.transform(Matrix.Translation(-center))
    obj.display_type = "TEXTURED"
    obj.show_instancer_for_render = obj.show_instancer_for_viewport = False


def _spore_count(scene, settings, radius, density):
    seconds = (settings.frame_end - settings.frame_start + 1) * scene.render.fps_base / scene.render.fps
    # Upper estimate for one nearby flower, scaled by sampled volume.
    attempts = 20 * 667 * (16 ** -3 + 32 ** -3) * 14
    return max(1, round(seconds * attempts * (2 * radius) ** 3 / (21 * 21 * 10) * density))


def _source_transform(obj, active):
    if obj.parent in active:
        return _source_transform(obj.parent, active) @ obj.matrix_parent_inverse @ obj.matrix_basis
    return obj.matrix_basis.copy()


def switch_leaf(root, variant):
    if root.get("oxal_mc_studio_library_identifier") != "oxal:v14_leaves" or variant not in {"normal", "pale"}:
        raise ValueError("请选择普通树叶或苍白树叶")
    group = root.get("blockloom_leaf_" + variant)
    if group is None:
        raise ValueError("该落叶实例缺少叶片模板，请重新导入")
    for obj in root.children_recursive:
        for system in obj.particle_systems:
            system.settings.instance_collection = group
    return {"message": "已更换落叶"}


def _sprite(transaction, material_for, texture, color, label):
    from .asset_particle_sprites import textured_card

    card = textured_card(transaction, material_for, texture, color, label)
    group = transaction.track(bpy.data.collections.new(label+" · 图形"))
    group.objects.link(card)
    return group


def build_entry(transaction, scene, collection, root, identifier, options, material_for):
    if not requires_rig(identifier):
        return False
    short = identifier.removeprefix("oxal:v14_")
    path = catalog.ROOT / "native_effect/v14_particles.blend"
    existing_settings = set(bpy.data.particles)
    with AppendTransaction(path) as append:
        source = append.append_collection("V14.sparkle" if identifier == "oxal:spores" or identifier.startswith("oxal:java_") else "V14." + short)
        active = [obj for obj in source.all_objects if obj.get("blockloom_v14_active")]
        settings = {system.settings for obj in active for system in obj.particle_systems}
        if not settings or settings & existing_settings:
            raise ValueError("粒子发射参数缺失或被其他实例共用")
        for item in settings:
            append.track(item)
        for item in append.owned:
            transaction.track(item)
        append.commit(image_paths=transaction.image_paths)

    fields = (("粒子大小", 0, 4), ("寿命倍率", .1, 4))
    for key, low, high in fields:
        register_control(root, key, "粒子控制_" + key, key, low, high, 1.0)
    labels = [key for key, _, _ in fields]
    if identifier == "oxal:spores":
        for key, low, high, initial in (("范围半径", .5, 8, 3), ("密度倍率", .25, 3, 1)):
            root[key] = float(initial)
            root.id_properties_ui(key).update(min=low, max=high)
    root["oxal_mc_studio_effect_fields"] = json.dumps(labels, ensure_ascii=False)
    anchor = next(obj for obj in active if obj.particle_systems)
    assert isinstance(anchor.data, bpy.types.Mesh)
    origin = _source_transform(anchor, active).translation
    groups = {item.instance_collection for item in settings}
    if short == "leaves":
        root["blockloom_leaf_normal"] = anchor.particle_systems[0].settings.instance_collection
        pale = next(child for child in source.children if child.name.startswith("苍白树叶"))
        root["blockloom_leaf_pale"] = pale
        groups.add(pale)
    if identifier == "oxal:spores":
        # Normalize the authored emitter mesh before driving its radius in scene units.
        _center_emitter(anchor)
        xs = [vertex.co.x for vertex in anchor.data.vertices]
        radius = (max(xs) - min(xs)) / 2
        root["blockloom_spore_mesh_radius"] = radius
        root["blockloom_spore_applied_radius"] = 3.0
        anchor.scale = (3 / radius,) * 3
        group = _sprite(transaction, material_for, "particle/drip_fall", (.32,.5,.22), "孢子花")
        groups = {group}
        for item in settings:
            item.instance_collection = group
            item.normal_factor = 0
            item.object_align_factor = (0, 0, -.22)
            item.factor_random = .12
            assert item.effector_weights is not None
            item.effector_weights.gravity = .015
            from .asset_effects import native
            item.emit_from = "VOLUME"
            item.lifetime = 65

            native(item, "particle_size", ".18*(r/3)**.333333*m", root,
                   [("r", "blockloom_spore_applied_radius"), ("m", "粒子大小")])
            item.frame_start, item.frame_end = scene.frame_start, scene.frame_end
            item.count = _spore_count(scene, item, 3, 1)
    if identifier.startswith("oxal:java_"):
        preset = next(e for e in catalog.read(catalog.ROOT/"effect_catalog.json")["entries"] if e["identifier"] == identifier)
        rgb = tuple((int(preset["color"][i:i+2],16)/255)**2.2 for i in (0,2,4))
        group = _sprite(transaction, material_for, preset["preview"], rgb, preset["label"])
        from .asset_particle_sprites import textured_card

        # The game chooses the colour of each note by pitch and a glow / scrape
        # particle from its family palette. A native collection samples each birth.
        kind = identifier.removeprefix("oxal:java_")
        swatches = {"glow": [(.08,.4,.4)], "scrape": [(.29,.58,.51)]}.get(kind, [])
        if kind == "note":
            swatches = [tuple(max(0, math.sin((pitch / 24 + channel / 3) * math.tau) * .65 + .35)
                              for channel in range(3)) for pitch in range(3, 24, 3)]
        for index, swatch in enumerate(swatches):
            linear = tuple(channel**2.2 for channel in swatch)
            group.objects.link(textured_card(transaction,material_for,preset["preview"],linear,
                                             f"{preset['label']} · {index+2}"))
        _center_emitter(anchor)
        groups = {group}
        anchor.name = preset["label"] + " · 发生器"
        # Particle children inherit WIRE from their emitter in solid view.
        anchor.display_type = "TEXTURED"
        extent = anchor.data.vertices
        for axis in range(3):
            width = max(v.co[axis] for v in extent) - min(v.co[axis] for v in extent)
            for v in extent:
                v.co[axis] *= preset["spread"] / width
        anchor.scale = (1, 1, 1)
        fps = scene.render.fps / scene.render.fps_base
        for item in settings:
            item.name = preset["label"]
            item.instance_collection = group
            item.display_method = "RENDER"
            item.object_factor = item.normal_factor = item.brownian_factor = 0
            item.damping = .22 if identifier.endswith("_note") else .02
            item.object_align_factor = (0, 0, preset["speed_z"])
            item.factor_random = preset["scatter"]
            if kind == "nautilus":
                item.emit_from = "FACE"
                item.normal_factor = -.9
            if kind == "firefly":
                item.brownian_factor = .22
            assert item.effector_weights is not None
            item.effector_weights.gravity = preset["acceleration"] / 9.81
            item.use_die_on_collision = identifier.startswith("oxal:java_falling_")
            item.timestep = 1 / fps
            item.lifetime = fps * preset["life_ticks"] / 20
            item.lifetime_random = .0 if identifier.endswith("_note") else .18
            item.particle_size, item.size_random = preset["diameter"], .12
            item.frame_start = 1
            item.frame_end = max(2, scene.frame_end - scene.frame_current + 1)
            item.count = max(1, round(item.frame_end / fps * preset["rate"]))
    from .asset_authored_particle_cards import prepare
    from .asset_projectile_effects import billboard
    card_meshes = {}
    for sprite in {obj for group in groups if group is not None for obj in group.all_objects if obj.type == "MESH"}:
        if identifier.startswith("oxal:v14_"):
            prepare(transaction,sprite,card_meshes)
        if isinstance(sprite.data, bpy.types.Mesh) and sprite.data.polygons:
            normal = next((face.normal.copy() for face in sprite.data.polygons if face.area > 0), Vector((0,0,1)))
            rotation = normal.rotation_difference(Vector((0,0,1))).to_euler()
            billboard(transaction, sprite, root=root, plane_rotation=(rotation.x,rotation.y,rotation.z))
    for obj in active:
        collection.objects.link(obj)
        if obj.parent not in active:
            obj.parent = root
            obj.matrix_parent_inverse = Matrix.Translation(-origin)
        obj["oxal_mc_studio_effect_geometry"] = True
    first_frame = min(item.frame_start for item in settings)
    offset = scene.frame_current - first_frame
    for item in settings:
        start, end = item.frame_start + offset, item.frame_end + offset
        if offset > 0:
            item.frame_end = end
        item.frame_start, item.frame_end = start, end
        item.use_rotations = False
        item.use_rotation_instance = True
        assert item.effector_weights is not None
        # The display category is shared by instances. The appended source
        # holds this instance's emitters and their authored force fields.
        item.effector_weights.collection = source
        if identifier != "oxal:spores":
            driver(item, "particle_size", f"v*{item.particle_size!r}", root, "粒子大小")
        driver(item, "lifetime", f"v*{item.lifetime!r}", root, "寿命倍率")
    return True

def apply_spore_range(root, radius, density):
    if root.get("oxal_mc_studio_library_identifier") != "oxal:spores" or "blockloom_spore_mesh_radius" not in root:
        raise ValueError("请选择新版孢子粒子实例")
    if not (.5 <= radius <= 8 and .25 <= density <= 3):
        raise ValueError("孢子范围或密度超出可用范围")
    emitter = next(obj for obj in root.children_recursive if obj.particle_systems)
    system = emitter.particle_systems[0]
    if system.point_cache.is_baked:
        raise ValueError("请先释放孢子粒子的烘焙缓存")
    _center_emitter(emitter)
    system.settings.count = _spore_count(root.users_scene[0], system.settings, radius, density)
    emitter.scale = (radius / root["blockloom_spore_mesh_radius"],) * 3
    root["blockloom_spore_applied_radius"] = radius
    root.update_tag()
    return {"message": "已更新孢子范围、粒径和发射数量"}
