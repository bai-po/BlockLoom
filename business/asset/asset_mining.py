"""Keyable crack textures for owned blocks, plus legacy standalone compatibility."""
import json
from typing import cast

import bpy
from mathutils import Vector

from ...util.ownership import require_owned
from . import asset_catalog as catalog
from . import asset_rigs
from .asset_geometry import ORIGINAL_IMAGE, ORIGINAL_PATH, TEXTURE_KEY, driver, elements
from .asset_states import register_control

MARK = "blockloom_block_mining"
BONE = "控制 · 挖掘阶段"
RAIL = "标尺 · 挖掘阶段"
VALUE = "挖掘阶段"
SIDE = "挖掘上半或床头"
BOTH = "两格同时显示"
PART = "oxal_mc_studio_structure_part"
PART_MATERIAL = "blockloom_mining_part"
BOTH_MATERIAL = "blockloom_mining_dual_cell"
CONTROL_RIG = "oxal_mc_studio_control_rig"
MATERIAL = "blockloom_mining_surface"
OVERLAY = "blockloom_mining_transparent_overlay"


def supports(identifier):
    return (identifier in catalog.PORTALS or identifier == catalog.OMINOUS_BANNER
            or (identifier.startswith("minecraft:") and catalog.resource(identifier, "blockstates").is_file()))


def supports_instance(root):
    identifier = root.get("oxal_mc_studio_library_identifier", "")
    return (root.get("oxal_mc_studio_presentation_context", "world") == "world"
            and (identifier in catalog.PORTALS or identifier == catalog.OMINOUS_BANNER
                 or (identifier.startswith("minecraft:") and root.get("oxal_mc_studio_geometry_kind") == "BLOCK")))


def _sources(root):
    from .assets import members

    return [obj for obj in members(root) if obj.type == "MESH"
            and not obj.get("oxal_mc_studio_effect_geometry") and obj.data.polygons and obj.material_slots]


def _parts(root, meshes):
    result = {obj: obj.get(PART, "") for obj in meshes}
    if root.get("oxal_mc_studio_complete_structure") and root.get("oxal_mc_studio_library_identifier", "").endswith("_bed"):
        # A72 did not record the cell on recolored bed alternatives. Each
        # generated color contains the same ordered foot/head pair.
        variants = {}
        for obj in meshes:
            color = obj.get("oxal_mc_studio_bed_color")
            if color is not None:
                variants.setdefault(color, []).append(obj)
        for objects in variants.values():
            if len(objects) == 2 and not any(result[obj] for obj in objects):
                ordered = sorted(objects, key=lambda obj: obj.name)
                for obj, part in zip(ordered, ("foot", "head"), strict=True):
                    result[obj] = part
    names = set(result.values())
    if not ({"upper", "lower"} <= names or {"head", "foot"} <= names):
        return {}
    return {obj: int(part in {"upper", "head"}) for obj, part in result.items()
            if part in {"upper", "lower", "head", "foot"}}


def _rail(transaction, scene, rig):
    if RAIL in rig.data.bones:
        raise ValueError("挖掘轨道名称已被使用")
    with asset_rigs._edit(rig, scene) as bones:
        slider = bones[BONE]
        rail = bones.new(RAIL)
        rail.head, rail.tail, rail.roll = slider.head, slider.tail, slider.roll
        rail.parent = slider.parent
        rail.use_deform = False
    background = rig.pose.bones[RAIL]
    asset_rigs._style(background, asset_rigs._shape(transaction, "rail"))
    controls = rig.data.collections.get("控制器")
    if controls is not None:
        controls.assign(background.bone)
    background.bone.hide_select = True


def _controller(transaction, scene, collection, root, meshes):
    rig = root if root.type == "ARMATURE" else root.get(CONTROL_RIG)
    if rig is None:
        data = transaction.track(bpy.data.armatures.new("挖掘滑动控制器"))
        rig = transaction.track(bpy.data.objects.new(data.name, data))
        rig.parent = root
        rig["oxal_mc_studio_model_part"] = "挖掘控制器"
        rig.show_in_front = True
        collection.objects.link(rig)
        root[CONTROL_RIG] = rig
    existing = rig not in transaction.ids
    if existing:
        require_owned(root, (rig, rig.data))
        if (rig.library or rig.data.library or rig.override_library or rig.data.override_library
                or any(obj != rig and obj.data == rig.data for obj in bpy.data.objects)):
            raise ValueError("方块控制骨架只读或被共用")
    if BONE in rig.data.bones or RAIL in rig.data.bones or VALUE in rig:
        raise ValueError("挖掘控件名称已被使用")
    missing_controls = {key for key in (SIDE, BOTH) if key not in rig}
    if existing and len(missing_controls) < 2 and _parts(root, meshes):
        raise ValueError("已有同名的挖掘分格属性，未接管用户控制")
    path = f'["{VALUE}"]'
    previous_spec = rig.get("骨骼控件")

    def rollback():
        if rig.animation_data and rig.animation_data.drivers.find(path):
            rig.driver_remove(path)
        if VALUE in rig:
            del rig[VALUE]
        if previous_spec is not None:
            rig["骨骼控件"] = previous_spec
        elif "骨骼控件" in rig:
            del rig["骨骼控件"]
        if BONE in rig.data.bones or RAIL in rig.data.bones:
            with asset_rigs._edit(rig, scene) as bones:
                for name in (BONE, RAIL):
                    if name in bones:
                        bones.remove(bones[name])
        for key in missing_controls:
            if key in rig:
                del rig[key]

    if existing:
        transaction.on_rollback(rollback)
    cast(bpy.types.ViewLayer, bpy.context.view_layer).update()
    inv = rig.matrix_world.inverted_safe()
    points = [inv @ obj.matrix_world @ Vector(corner) for obj in meshes for corner in obj.bound_box]
    rails = [bone for bone in rig.data.bones if bone.name.startswith("标尺 · ")]
    if rails:
        lowest = min(rails, key=lambda bone: bone.head_local.z)
        location = lowest.head_local.copy()
        location.z -= .24
    else:
        controls = [bone.head_local.x for bone in rig.data.bones
                    if any(coll.is_visible for coll in bone.collections) and not bone.hide]
        location = Vector((max([p.x for p in points] + controls) + .24, 0, max(p.z for p in points)))
    with asset_rigs._edit(rig, scene) as bones:
        bone = bones.new(BONE)
        bone.head, bone.tail = location, location + Vector((0, .12, 0))
        bone.use_deform = False
        if "总控制" in bones:
            bone.parent = bones["总控制"]
    controls = rig.data.collections.get("控制器")
    if controls is not None:
        controls.assign(rig.data.bones[BONE])
    pose = rig.pose.bones[BONE]
    asset_rigs._style(pose, asset_rigs._shape(transaction, "slider"))
    pose.lock_location = (False, True, True)
    pose.lock_rotation = pose.lock_scale = (True, True, True)
    limit = pose.constraints.new("LIMIT_LOCATION")
    limit.owner_space, limit.use_transform_limit = "LOCAL", True
    for axis in "xyz":
        setattr(limit, "use_min_" + axis, True)
        setattr(limit, "use_max_" + axis, True)
    limit.max_x = .35
    rig[VALUE] = 0.0
    rig.id_properties_ui(VALUE).update(min=0., max=10.)
    asset_rigs._control_driver(rig, f'["{VALUE}"]', "floor(min(1,max(0,v/.35))*10+.5)",
                               pose.path_from_id("location") + "[0]")
    rows = json.loads(rig.get("骨骼控件", "[]"))
    rows.append({"name": VALUE, "bone": BONE, "keys": [VALUE], "min": 0, "max": 10})
    rig["骨骼控件"] = json.dumps(rows, ensure_ascii=False)
    _rail(transaction, scene, rig)
    return rig


def _crack_group(transaction, scene, pack_digest):
    from .assets import _texture

    tree = transaction.track(bpy.data.node_groups.new("BlockLoom · 方块挖掘裂纹", "ShaderNodeTree"))
    tree["blockloom_mining_texture_group"] = 1
    tree.interface.new_socket(name="颜色", in_out="INPUT", socket_type="NodeSocketColor")
    tree.interface.new_socket(name="阶段", in_out="INPUT", socket_type="NodeSocketFloat")
    tree.interface.new_socket(name="颜色", in_out="OUTPUT", socket_type="NodeSocketColor")
    tree.interface.new_socket(name="透明遮罩", in_out="OUTPUT", socket_type="NodeSocketFloat")
    entry = tree.nodes.new("NodeGroupInput")
    output = tree.nodes.new("NodeGroupOutput")
    coords = tree.nodes.new("ShaderNodeTexCoord")
    base = entry.outputs["颜色"]
    opacity = None
    for i in range(10):
        sampler = tree.nodes.new("ShaderNodeTexImage")
        key = f"minecraft:block/destroy_stage_{i}"
        path, original = _texture(scene, key, pack_digest=pack_digest)
        sampler.image = transaction.track(bpy.data.images.load(str(path), check_existing=False))
        sampler.image.pack()
        sampler[TEXTURE_KEY] = key
        sampler[ORIGINAL_PATH] = str(original)
        if path != original:
            baseline = transaction.track(bpy.data.images.load(str(original), check_existing=False))
            baseline.pack()
            sampler[ORIGINAL_IMAGE] = baseline
        else:
            sampler[ORIGINAL_IMAGE] = sampler.image
        sampler.interpolation, sampler.projection, sampler.extension = "Closest", "BOX", "REPEAT"
        tree.links.new(coords.outputs["Object"], sampler.inputs["Vector"])
        check = tree.nodes.new("ShaderNodeMath")
        check.operation = "COMPARE"
        check.inputs[1].default_value = i + 1
        check.inputs[2].default_value = .1
        tree.links.new(entry.outputs["阶段"], check.inputs[0])
        mask = tree.nodes.new("ShaderNodeMath")
        mask.operation = "MULTIPLY"
        tree.links.new(check.outputs[0], mask.inputs[0])
        tree.links.new(sampler.outputs["Alpha"], mask.inputs[1])
        if opacity is None:
            opacity = mask.outputs[0]
        else:
            add = tree.nodes.new("ShaderNodeMath")
            add.operation = "MAXIMUM"
            tree.links.new(opacity, add.inputs[0])
            tree.links.new(mask.outputs[0], add.inputs[1])
            opacity = add.outputs[0]
        mix = tree.nodes.new("ShaderNodeMixRGB")
        mix.blend_type = "MULTIPLY"
        tree.links.new(mask.outputs[0], mix.inputs[0])
        tree.links.new(base, mix.inputs[1])
        tree.links.new(sampler.outputs["Color"], mix.inputs[2])
        base = mix.outputs[0]
    tree.links.new(base, output.inputs["颜色"])
    if opacity is not None:
        tree.links.new(opacity, output.inputs["透明遮罩"])
    return tree


def apply_materials(transaction, scene, root, meshes, rig, *, existing=False):
    from .assets import _private_shader_trees

    group = None
    cache = {}
    changes = []
    parts = _parts(root, meshes)
    if parts:
        for control in (SIDE, BOTH):
            if control not in rig:
                rig[control] = False
    for obj in meshes:
        part = parts.get(obj, -1)
        for index, slot in enumerate(obj.material_slots):
            mat = slot.material
            if mat is None or (mat.get(MATERIAL) and mat.get(PART_MATERIAL) == part
                               and (part < 0 or mat.get(BOTH_MATERIAL))):
                continue
            key = (mat, part)
            if key not in cache:
                if not mat.node_tree:
                    raise ValueError(f"材质 {mat.name} 缺少着色节点，未覆盖")
                copied, trees = _private_shader_trees(transaction, mat, surfaces_only=True)
                targets = []
                for tree in trees.values():
                    for node in tuple(tree.nodes):
                        if node.type != "GROUP" or not node.name.startswith("BlockLoom · 挖掘裂纹") or not node.node_tree.get("blockloom_mining_texture_group"):
                            continue
                        old_input = node.inputs["颜色"]
                        for output_link in tuple(node.outputs["颜色"].links):
                            socket = output_link.to_socket
                            if old_input.is_linked:
                                tree.links.new(old_input.links[0].from_socket, socket)
                            else:
                                cast(bpy.types.NodeSocketColor, socket).default_value = old_input.default_value
                        node.inputs["阶段"].driver_remove("default_value")
                        tree.nodes.remove(node)
                    for node in tree.nodes:
                        if node.type == "BSDF_PRINCIPLED":
                            targets.append((tree, node.inputs["Base Color"]))
                            if node.inputs["Emission Color"].is_linked:
                                targets.append((tree, node.inputs["Emission Color"]))
                        elif node.type in {"BSDF_DIFFUSE", "EMISSION", "BSDF_GLASS", "BSDF_REFRACTION",
                                          "BSDF_GLOSSY", "BSDF_TRANSLUCENT", "BSDF_TOON"}:
                            targets.append((tree, node.inputs["Color"]))
                if not targets:
                    raise ValueError(f"材质 {mat.name} 没有可叠加裂纹的表面颜色")
                if group is None:
                    group = _crack_group(transaction, scene, root.get("oxal_mc_studio_pack_digest", ""))
                for tree, target in targets:
                    node = cast(bpy.types.ShaderNodeGroup, tree.nodes.new("ShaderNodeGroup"))
                    node.name = "BlockLoom · 挖掘裂纹"
                    node.node_tree = group
                    cast(bpy.types.NodeSocketColor, node.inputs["颜色"]).default_value = cast(bpy.types.NodeSocketColor, target).default_value
                    if target.is_linked:
                        tree.links.new(target.links[0].from_socket, node.inputs["颜色"])
                    tree.links.new(node.outputs["颜色"], target)
                    binding = cast(bpy.types.FCurve, driver(
                        node.inputs["阶段"], "default_value", "v" if part < 0 else f"v if both or half=={part} else 0",
                        rig, f'["{VALUE}"]'))
                    if part >= 0:
                        for name, control in (("half", SIDE), ("both", BOTH)):
                            variable = cast(bpy.types.Driver, binding.driver).variables.new()
                            variable.name = name
                            variable.type = "SINGLE_PROP"
                            variable.targets[0].id = rig
                            variable.targets[0].data_path = f'["{control}"]'
                copied[MATERIAL] = 1
                copied[PART_MATERIAL] = part
                if part >= 0:
                    copied[BOTH_MATERIAL] = 1
                cache[key] = copied
            if existing:
                changes.append((obj, index, mat, cache[key]))
            else:
                slot.material = cache[key]
    return changes


def attach(transaction, scene, collection, root, *, materials=True):
    meshes = _sources(root)
    if not meshes:
        raise ValueError("该方块没有可添加挖掘裂纹的网格")
    cast(bpy.types.ViewLayer, bpy.context.view_layer).update()
    rig = _controller(transaction, scene, collection, root, meshes)
    if materials:
        apply_materials(transaction, scene, root, meshes, rig)
    root[MARK] = 1
    return rig


def add(scene, root):
    from . import asset_contracts
    from .asset_geometry import Creation
    from .assets import _assign_materials, _rebuild_target

    asset_contracts.validate(root)
    collection, _ = _rebuild_target(scene, root)
    meshes = _sources(root)
    require_owned(root, meshes)
    contract = asset_contracts.PROPERTY
    keys = (MARK, CONTROL_RIG, contract, "oxal_mc_studio_contract_refs", "oxal_mc_studio_rig_driver_contract")
    before = {key: dict(root[key].items()) if hasattr(root.get(key), "items") else root.get(key) for key in keys}
    with Creation() as transaction:
        transaction.owner = root

        def restore():
            for key, value in before.items():
                if value is not None:
                    root[key] = value
                elif key in root:
                    del root[key]

        transaction.on_rollback(restore)
        if root.get(MARK):
            rig = asset_contracts.control_rig(root)
            if rig is None or rig.type != "ARMATURE" or BONE not in rig.data.bones:
                raise ValueError("缺少原挖掘滑块，未覆盖方块")
            add_rail = RAIL not in rig.data.bones
            add_both = BOTH not in rig and bool(_parts(root, meshes))
            if not (add_rail or add_both):
                return {"message": "此方块已添加挖掘裂纹"}
            require_owned(root, (rig, rig.data))
            if any(obj != rig and obj.data == rig.data for obj in bpy.data.objects):
                raise ValueError("方块控制骨架被共用")
            slider = rig.pose.bones[BONE]
            old_widget_size = slider.use_custom_shape_bone_size

            def restore_controls():
                slider.use_custom_shape_bone_size = old_widget_size
                for control in missing_controls:
                    if control in rig:
                        del rig[control]
                if add_rail and RAIL in rig.data.bones:
                    with asset_rigs._edit(rig, scene) as bones:
                        bones.remove(bones[RAIL])

            missing_controls = {key for key in (SIDE, BOTH) if key not in rig}
            transaction.on_rollback(restore_controls)
            if add_rail:
                _rail(transaction, scene, rig)
                slider.use_custom_shape_bone_size = False
        else:
            rig = attach(transaction, scene, collection, root, materials=False)
        changes = apply_materials(transaction, scene, root, meshes, rig, existing=True)
        _assign_materials(transaction, changes, commit=False)
        asset_contracts.stamp(root, transaction=transaction)
        if root.type == "ARMATURE":
            root["oxal_mc_studio_rig_driver_contract"] = asset_rigs.driver_contract(root)
        transaction.commit()
    return {"message": "已为所选方块添加挖掘裂纹"}


def requires_rig(identifier):
    return identifier == "blockloom:mining_block"


def build_entry(transaction, scene, collection, root, identifier, options, material_for):
    if not requires_rig(identifier):
        return False
    stages = tuple(str(i) for i in range(11))
    register_control(root, "mining_stage", "挖掘阶段", "挖掘阶段", 0, 10, 0, stages)
    if not options.get("_keep_legacy_mining_block"):
        material = transaction.track(bpy.data.materials.new("挖掘裂纹 · 透明叠加"))
        material.use_nodes = True
        tree = material.node_tree
        shader = next(node for node in tree.nodes if node.type == "BSDF_PRINCIPLED")
        shader.inputs["Roughness"].default_value = 1
        shader.inputs["Specular IOR Level"].default_value = 0
        layer = cast(bpy.types.ShaderNodeGroup, tree.nodes.new("ShaderNodeGroup"))
        layer.node_tree = _crack_group(transaction, scene, options.get("pack_digest", scene.get("oxal_mc_studio_future_pack", "")))
        cast(bpy.types.NodeSocketColor, layer.inputs["颜色"]).default_value = (1, 1, 1, 1)
        tree.links.new(layer.outputs["颜色"], shader.inputs["Base Color"])
        tree.links.new(layer.outputs["透明遮罩"], shader.inputs["Alpha"])
        driver(layer.inputs["阶段"], "default_value", "v", root, "mining_stage")
        obj = elements(transaction, "透明挖掘裂纹 · 叠加层", catalog.model("minecraft:block/stone"),
                       lambda *args, **kwargs: material)
        for vertex in obj.data.vertices:
            vertex.co = (vertex.co - Vector((0, 0, .5))) * 1.003 + Vector((0, 0, .5))
        collection.objects.link(obj)
        obj.parent = root
        root[OVERLAY] = 1
        return True
    material = transaction.track(material_for("minecraft:block/stone").copy())
    material.name = "石头 · 挖掘裂纹"
    tree = material.node_tree
    shader = next(node for node in tree.nodes if node.type == "BSDF_PRINCIPLED")
    base = shader.inputs["Base Color"].links[0].from_socket
    for index in range(10):
        path = catalog.resource(f"minecraft:block/destroy_stage_{index}", "textures", ".png")
        image = transaction.track(bpy.data.images.load(str(path), check_existing=False))
        image.pack()
        sampler = tree.nodes.new("ShaderNodeTexImage")
        sampler.image = image
        sampler.interpolation = "Closest"
        mask = tree.nodes.new("ShaderNodeMath")
        mask.operation = "MULTIPLY"
        tree.links.new(sampler.outputs["Alpha"], mask.inputs[0])
        driver(mask.inputs[1], "default_value", f"floor(v+.5)=={index + 1}", root, "mining_stage")
        mix = tree.nodes.new("ShaderNodeMixRGB")
        mix.blend_type = "MULTIPLY"
        tree.links.new(mask.outputs[0], mix.inputs[0])
        tree.links.new(base, mix.inputs[1])
        tree.links.new(sampler.outputs["Color"], mix.inputs[2])
        base = mix.outputs[0]
    tree.links.new(base, shader.inputs["Base Color"])
    cube = catalog.model("minecraft:block/stone")
    obj = elements(transaction, "挖掘裂纹方块", cube, lambda *args, **kwargs: material)
    collection.objects.link(obj)
    obj.parent = root
    return True
