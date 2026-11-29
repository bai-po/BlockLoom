"""Instance-local Minecraft fireworks, sharing the authored rocket explosion batches."""

import json
from typing import cast

import bpy
from mathutils import Matrix

from . import asset_projectile_effects, asset_rigs
from .asset_geometry import driver, mesh_object
from .asset_lightning import _variables
from .asset_states import register_control

IDENTIFIER = "oxal:fireworks"
DIRECTION = "发射拖尾方向"
SHAPES = ("小球", "大球", "星形", "苦力怕", "爆裂")
LAUNCH_GATE = "floor(stage+.5)!=4 or not enabled"
ALPHA_GATE = "OXAL · 烟花发射可见"
TAIL_VISIBILITY = "enabled and (floor(stage+.5)==4 or floor(stage+.5)==2)"
NATIVE_TAIL_VISIBILITY = "enabled and floor(stage+.5)==4"
LAUNCH_SCHEMA = 5
DEFAULT_LAUNCH_SPEED = 8.5
TAIL_MODIFIER = "OXAL · 可重播火星"


def requires_rig(identifier):
    return identifier == IDENTIFIER


def _color(root, name, value):
    root[name] = value
    root.id_properties_ui(name).update(subtype="COLOR", min=0, max=1)


def _value(root, name, value, low, high):
    root[name] = value
    root.id_properties_ui(name).update(min=low, max=high)


def _drive(owner, path, expression, root, properties, index=-1):
    curve = driver(owner, path, expression, index=index)
    _variables(curve, [(var, root, '["' + key + '"]') for var, key in properties])
    return curve


def _append_fields(root, fields):
    previous = json.loads(root.get("oxal_mc_studio_effect_fields", "[]"))
    root["oxal_mc_studio_effect_fields"] = json.dumps(list(dict.fromkeys(previous + fields)), ensure_ascii=False)


def _alpha_gate(tree, shader, root, item):
    alpha = shader.inputs["Alpha"]
    if len(alpha.links) != 1:
        raise ValueError("烟花火星缺少唯一的透明度输入")
    original = alpha.links[0].from_socket
    gate = tree.nodes.new("ShaderNodeMath")
    gate.name = ALPHA_GATE
    gate.operation = "MULTIPLY"
    tree.links.new(original, gate.inputs[0])
    if item:
        _drive(gate.inputs[1], "default_value", NATIVE_TAIL_VISIBILITY, root,
               [("stage", "阶段"), ("enabled", "发射粒子")])
    else:
        driver(gate.inputs[1], "default_value", "v", root, "发射粒子")
    tree.links.new(gate.outputs[0], alpha)


def bridge_material(transaction, root, material, staged):
    staged_tree = staged.node_tree
    if staged_tree is None or staged_tree.nodes.get(ALPHA_GATE) is None:
        return material
    tree = material.node_tree
    gate = tree.nodes.get(ALPHA_GATE) if tree else None
    if gate is not None:
        curve = tree.animation_data.drivers.find(gate.inputs[1].path_from_id("default_value")) if tree.animation_data else None
        if curve is None:
            raise ValueError("烟花拖尾透明度驱动已改变，未覆盖")
        if curve.driver.expression in {NATIVE_TAIL_VISIBILITY, "v"}:
            return material
        from .assets import _private_material

        path = gate.inputs[1].path_from_id("default_value")
        bindings = {v.name: (v.type, v.targets[0].id, v.targets[0].data_path) for v in curve.driver.variables}
        if (curve.driver.expression not in {f"not ({LAUNCH_GATE})", TAIL_VISIBILITY}
                or curve.mute or curve.driver.use_self or bindings != {
                "stage": ("SINGLE_PROP", root, '["阶段"]'),
                "enabled": ("SINGLE_PROP", root, '["发射粒子"]')}):
            raise ValueError("烟花拖尾透明度驱动已改变，未覆盖")
        result = _private_material(transaction, material)
        result.node_tree.animation_data.drivers.find(path).driver.expression = NATIVE_TAIL_VISIBILITY
        return result
    shader = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None) if tree else None
    if (shader is None or len(shader.inputs["Alpha"].links) != 1
            or shader.inputs["Alpha"].links[0].from_node.name != staged_tree.nodes[ALPHA_GATE].inputs[0].links[0].from_node.name):
        raise ValueError("烟花火星透明度已有自定义连接，未覆盖")
    from .assets import _private_material

    result = _private_material(transaction, material)
    _alpha_gate(result.node_tree, result.node_tree.nodes[shader.name], root,
                root.get("oxal_mc_studio_library_identifier") != IDENTIFIER)
    return result


def _spark(tx, collection, root, material_for, item):
    from .asset_particle_sprites import textured_card
    sprite = textured_card(tx, material_for, "particle/spark_5", (1., 1., 1.), "烟花发射火星")
    collection.objects.link(sprite)
    sprite.parent = root
    sprite.location.z = -10000
    sprite.hide_select = True
    sprite["oxal_mc_studio_effect_geometry"] = True
    sprite["oxal_mc_studio_model_part"] = "烟花发射原型"
    # The material factory owns the texture and replacement metadata. Tint and
    # emission share the sampled sprite RGB so resource-pack art stays editable.
    for mat in cast(bpy.types.Mesh, sprite.data).materials:
        if mat is None or mat.node_tree is None:
            raise ValueError("烟花火星缺少实例材质节点")
        tree = mat.node_tree
        tint = tree.nodes.get("OXAL Tint")
        if tint is None:
            continue
        for i in range(3):
            driver(tint.inputs[2], "default_value", "v", root, f'["发射拖尾颜色"][{i}]', index=i)
            factor = mat.diffuse_color[i]
            driver(mat, "diffuse_color", f"{factor!r}*v", root, f'["发射拖尾颜色"][{i}]', index=i)
        shader = next((node for node in tree.nodes if node.type == "BSDF_PRINCIPLED"), None)
        if shader is not None:
            tree.links.new(tint.outputs[0], shader.inputs["Emission Color"])
            cast(bpy.types.NodeSocketFloat, shader.inputs["Emission Strength"]).default_value = 1
            # Keep the native emitter evaluated throughout playback. Hiding
            # its object outside launch dropped the particle-cache history.
            _alpha_gate(tree, shader, root, item)
    asset_projectile_effects.billboard(tx, sprite, root=root, plane_rotation=0)
    return sprite


def restore_native_emitter(transaction, old, staged, root):
    """Restore native particles and retire the generated stage-to-density gate."""
    generated = old.modifiers.get(TAIL_MODIFIER)
    if (root.get("oxal_mc_studio_library_identifier") != "minecraft:firework_rocket"
            or root.get("blockloom_firework_launch_schema") == LAUNCH_SCHEMA):
        return None
    from ...util.ownership import require_owned

    if generated is not None:
        if root.get("blockloom_firework_launch_schema") != 4 or not isinstance(generated, bpy.types.NodesModifier):
            raise ValueError("烟花拖尾修改器不是已知的 A70 结构，未移除")
        tree = generated.node_group
        if tree is None or tree.bl_idname != "GeometryNodeTree":
            raise ValueError("缺少可识别的 A70 烟花拖尾节点")
        require_owned(root, (tree,))
    (native,) = [mod for mod in old.modifiers if mod.type == "PARTICLE_SYSTEM"]
    (particle,) = old.particle_systems
    settings = particle.settings
    require_owned(root, (old, settings))
    if particle.point_cache.is_baked:
        raise ValueError("请先清除旧发射粒子烘焙，再恢复原生发射")
    slots = [slot for slot in settings.texture_slots if slot is not None and slot.use_map_density]
    for slot in slots:
        path = slot.path_from_id("density_factor")
        curve = settings.animation_data.drivers.find(path) if settings.animation_data else None
        if (curve is None or curve.driver is None or curve.mute or curve.driver.expression != LAUNCH_GATE
                or {v.name: (v.type, v.targets[0].id, v.targets[0].data_path) for v in curve.driver.variables}
                != {"stage": ("SINGLE_PROP", root, '["阶段"]'), "enabled": ("SINGLE_PROP", root, '["发射粒子"]')}):
            raise ValueError("发射密度包含自定义纹理或驱动，未覆盖")
    fields = (native.show_viewport, native.show_render, old.show_instancer_for_viewport,
              old.show_instancer_for_render)
    generated_visibility = (generated.show_viewport, generated.show_render) if generated else None

    def rollback():
        (native.show_viewport, native.show_render, old.show_instancer_for_viewport,
         old.show_instancer_for_render) = fields
        if generated is not None and generated_visibility is not None:
            generated.show_viewport, generated.show_render = generated_visibility
        for slot in slots:
            slot.use_map_density = True

    transaction.on_rollback(rollback)
    native.show_viewport = native.show_render = True
    old.show_instancer_for_viewport = staged.show_instancer_for_viewport
    old.show_instancer_for_render = staged.show_instancer_for_render
    if generated is not None:
        generated.show_viewport = generated.show_render = False
    for slot in slots:
        slot.use_map_density = False
    return generated


def _native_emitter(tx, scene, collection, root, material_for, item):
    from .asset_rebuild import object_mode
    sprite = _spark(tx, collection, root, material_for, item)
    # Winding faces local -Z. The emitter follows the aim bone on all three axes.
    e = .018
    vertices = [(-e,-e,0),(-e,e,0),(e,e,0),(e,-e,0)]
    emitter = mesh_object(tx, "烟花 · 发射尾焰", vertices, [(0,1,2,3)],
                          [[(0,0),(0,1),(1,1),(1,0)]], [], [0])
    collection.objects.link(emitter)
    emitter.parent = root
    emitter["oxal_mc_studio_effect_geometry"] = True
    emitter["oxal_mc_studio_model_part"] = "烟花发射器"
    emitter.show_instancer_for_render = False
    emitter.show_instancer_for_viewport = False
    temporary = emitter.name not in scene.objects
    if temporary:
        scene.collection.objects.link(emitter)
    try:
        with object_mode(), bpy.context.temp_override(object=emitter, active_object=emitter,
                selected_objects=[emitter], selected_editable_objects=[emitter]):
            if bpy.ops.object.particle_system_add() != {"FINISHED"}:
                raise RuntimeError("无法创建烟花发射粒子系统")
        particle = emitter.particle_systems[-1]
    finally:
        if temporary:
            scene.collection.objects.unlink(emitter)
    settings = tx.track(particle.settings)
    settings.name = "烟花 · 升空火星"
    settings.render_type = "OBJECT"
    settings.instance_object = sprite
    settings.display_method = "RENDER"
    settings.emit_from = "FACE"
    settings.frame_start = scene.frame_start if item else scene.frame_current
    settings.frame_end = max(scene.frame_start + 1, scene.frame_end) if item else scene.frame_current + 20
    settings.count = max(1, round((settings.frame_end-settings.frame_start)*20*scene.render.fps_base/scene.render.fps))
    settings.object_factor = 0
    settings.factor_random = .10
    settings.damping = .1
    settings.effector_weights.gravity = .025
    settings.use_rotations = False
    settings.use_rotation_instance = True
    settings.use_scale_instance = True
    settings.size_random = .3
    settings.lifetime_random = .25
    particle.point_cache.frame_start = scene.frame_start
    particle.point_cache.frame_end = max(scene.frame_end, scene.frame_start + 1)
    _drive(settings, "particle_size", "size", root, [("size","发射粒子大小")])
    _drive(settings, "normal_factor", "speed", root, [("speed","发射粒子速度")])
    _drive(settings, "lifetime", "life", root, [("life","发射粒子寿命")])
    # Rocket detents affect visibility only: changing the emission density
    # left a starved particle cache when returning from a completed explosion.
    if not item:
        mask = tx.track(bpy.data.textures.new("烟花 · 发射密度门控", type="BLEND"))
        mask.use_color_ramp = True
        for stop in mask.color_ramp.elements:
            stop.color = (0.,0.,0.,1.)
        slot = settings.texture_slots.add()
        slot.texture = mask
        slot.texture_coords = "GLOBAL"
        slot.blend_type = "MULTIPLY"
        slot.use_map_time = False
        slot.use_map_density = True
        driver(slot,"density_factor","not v",root,"发射粒子")
        _variables(driver(root, '["发射起始帧"]', "first"), [("first",settings,"frame_start")])
        _variables(driver(root, '["升空帧数"]', "max(1,end-first)"),
                   [("end",settings,"frame_end"),("first",settings,"frame_start")])
    root["blockloom_firework_emitter"] = emitter
    return emitter


def _rocket_outlet(root):
    """Find the bottom of the upright item body along its axis, excluding the fuse."""
    bottoms = []
    for obj in root.children_recursive:
        if obj.type != "MESH" or obj.get("oxal_mc_studio_effect_geometry"):
            continue
        mesh = cast(bpy.types.Mesh,obj.data)
        matrix = Matrix.Identity(4)
        ancestor = obj
        while ancestor is not None and ancestor != root:
            matrix = ancestor.matrix_parent_inverse @ ancestor.matrix_basis @ matrix
            ancestor = ancestor.parent
        coords = [matrix @ vertex.co for vertex in mesh.vertices]
        for poly in mesh.polygons:
            corners = [coords[i] for i in poly.vertices]
            if min(v.x for v in corners) <= 0 <= max(v.x for v in corners):
                bottoms.append(min(v.z for v in corners))
    return min(bottoms, default=0.)


def attach_launch(tx, scene, collection, root, material_for, *, item=True):
    root["blockloom_firework_schema"] = 1
    root["blockloom_firework_launch_schema"] = LAUNCH_SCHEMA
    root["blockloom_firework_outlet_z"] = _rocket_outlet(root) if item else 0.
    mesh = tx.track(bpy.data.meshes.new("烟花 · 拖尾目标线框"))
    d = .075
    vertices = [(d,0,0),(-d,0,0),(0,d,0),(0,-d,0),(0,0,d),(0,0,-d)]
    edges = [(i,j) for i in range(6) for j in range(i+1,6) if i//2 != j//2]
    mesh.from_pydata(vertices,edges,[])
    mesh.update()
    root["blockloom_firework_aim_shape"] = tx.track(bpy.data.objects.new("烟花 · 拖尾瞄准柄",mesh))
    root["发射粒子"] = True
    _color(root, "发射拖尾颜色", (1., .92, .75))
    _value(root, "发射粒子大小", .10, .005, 1.)

    _value(root, "发射粒子速度", DEFAULT_LAUNCH_SPEED, 0., 20.)
    _value(root, "发射粒子寿命", 10., 1., 120.)
    _append_fields(root, ["发射粒子","发射拖尾颜色","发射粒子大小","发射粒子速度","发射粒子寿命"])
    return _native_emitter(tx, scene, collection, root, material_for, item)


def build_entry(tx, scene, collection, root, identifier, options, material_for):
    if not requires_rig(identifier):
        return False
    root["oxal_mc_studio_master_pivot"] = (0.,0.,0.)
    controls = (("shape","烟花形状",0,4,0.,SHAPES), ("duration","粒子时长",.1,10.,2.95,()),
                ("radius","范围半径",.1,12.,3.,()), ("size","粒子大小",.1,4.,1.,()))
    for key, name, low, high, default, values in controls:
        register_control(root,"blockloom_fireworks_"+key,name,name,low,high,default,values)
    _value(root,"随机种子",0,0,100000)
    _value(root,"发射起始帧",scene.frame_current,-1048574,1048574)
    _value(root,"升空帧数",20,1,10000)
    _value(root,"升空高度",3.,0.,1000.)
    _color(root,"烟花颜色",(1.,.10,.025))
    _color(root,"烟花渐变色",(1.,.68,.08))
    root["烟花使用渐变"] = False
    root["烟花闪烁"] = False
    root["烟花拖尾"] = False
    _append_fields(root,["升空高度","随机种子","烟花颜色","烟花渐变色","烟花使用渐变","烟花闪烁","烟花拖尾"])
    root["命中帧"] = float(scene.frame_current + 20)
    root["阶段"] = 1.
    timing = [("first","发射起始帧"),("rise","升空帧数")]
    _drive(root,'["命中帧"]',"first+rise",root,timing)
    _drive(root,'["阶段"]',"2 if frame>=first+rise else 1",root,timing)
    asset_projectile_effects.build(tx, scene, collection, root, "minecraft:firework_rocket", options)
    for obj in tuple(root.children):
        if obj.get("oxal_mc_studio_effect_geometry"):
            driver(obj,"location","v",root,"升空高度",index=2)
    attach_launch(tx, scene, collection, root, material_for, item=False)
    return True


def post_compile(root, scene):
    if not root.get("blockloom_firework_schema") or root.type != "ARMATURE":
        return
    emitter = root["blockloom_firework_emitter"]
    standalone = root.get("oxal_mc_studio_library_identifier") == IDENTIFIER
    z = float(root["blockloom_firework_outlet_z"])
    # An intermediate bone carries the optional ascent. Its two children are
    # the fixed nozzle and its independently animated aim target.
    with asset_rigs._edit(root,scene) as bones:
        anchor = bones.new("烟花 · 发射原点")
        anchor.head = (0,0,z)
        anchor.tail = (0,.1,z)
        anchor.parent = bones["根控制"]
        anchor.use_deform = False
        nozzle = bones.new("烟花 · 尾焰朝向")
        nozzle.head = (0,0,z)
        nozzle.tail = (0,0,z-.2)
        nozzle.parent = anchor
        nozzle.use_deform = False
        aim = bones.new(DIRECTION)
        aim.head = (0,0,z-.55)
        aim.tail = (0,.12,z-.55)
        aim.parent = anchor
        aim.use_deform = False
    for name, collection_name in (("烟花 · 发射原点","内部机构（隐藏）"),("烟花 · 尾焰朝向","内部机构（隐藏）"),(DIRECTION,"控制器")):
        bone = root.data.bones[name]
        dest = root.data.collections[collection_name]
        for coll in tuple(bone.collections):
            coll.unassign(bone)
        dest.assign(bone)
    aim = root.pose.bones[DIRECTION]
    aim.rotation_mode = "XYZ"
    aim.custom_shape = root["blockloom_firework_aim_shape"]
    aim.use_custom_shape_bone_size = False
    aim.lock_rotation = aim.lock_scale = (True,True,True)
    nozzle = root.pose.bones["烟花 · 尾焰朝向"]
    track = nozzle.constraints.new("DAMPED_TRACK")
    track.name = "追踪烟花拖尾目标"
    track.target = root
    track.subtarget = DIRECTION
    track.track_axis = "TRACK_Y"
    aim.color.palette = "THEME03"
    aim.bone.show_wire = True
    if standalone:
        anchor = root.pose.bones["烟花 · 发射原点"]
        _drive(anchor,"location","h*min(1,max(0,(frame-first)/max(1,rise)))",root,
               [("h","升空高度"),("first","发射起始帧"),("rise","升空帧数")],index=2)
    # Blender bone parenting is relative to the tail. A resting face normal of
    # -Z therefore coincides exactly with the controller's head → tail axis.
    bone = nozzle.bone
    emitter.parent = root
    emitter.parent_type = "BONE"
    emitter.parent_bone = nozzle.name
    emitter.matrix_parent_inverse = (Matrix.Translation((0,-bone.length,0)) @ bone.matrix_local.inverted()
                                     @ Matrix.Translation((0,0,z)))
    root["oxal_mc_studio_rig_driver_contract"] = asset_rigs.driver_contract(root)
    root.update_tag()

compile_launch = post_compile
