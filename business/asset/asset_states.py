"""Declarative native presentation states compiled once by explicit commands."""

import itertools
import json
import math
from functools import lru_cache

from . import asset_catalog as catalog

_STAGE_LABELS = {
    "berries": "结果", "leaves": "竹叶", "hanging": "悬挂", "waterlogged": "含水",
    "flower_amount": "花朵数量", "segment_amount": "铺设数量", "pickles": "海泡菜数量",
    "bites": "已吃口数", "moisture": "湿度", "hatch": "孵化阶段", "eggs": "蛋的数量",
    "dusted": "刷扫进度", "layers": "积雪层数", "honey_level": "蜂蜜量",
    "hydration": "水合阶段", "charges": "充能次数", "candles": "蜡烛数量",
    "tilt": "叶片倾斜", "bloom": "绽放", "snowy": "覆雪", "tip": "末端",
    "creaking_heart_state": "嘎枝之心状态",
}
_AGE_LABELS = {
    "bamboo": "竹秆粗细", "brittle_ice": "破裂阶段", "frosted_ice": "融化阶段",
    "chorus_flower": "花龄", "mangrove_propagule": "悬挂生长阶段",
}


def stage_label(identifier: str, key: str) -> str | None:
    """Labels shared by the catalog and native rails. No file IO during draw."""
    short = identifier.split(":")[-1]
    if key == "age":
        return _AGE_LABELS.get(short, "生长阶段")
    if key == "level":
        if short == "light":
            return "亮度等级"
        if short == "composter":
            return "堆肥进度"
        if short.endswith("_cauldron"):
            return "填充量"
    return _STAGE_LABELS.get(key)


def stage_caption(identifier: str, key: str, value: str, options) -> str | None:
    """Keep the Java state value visible, including ages sharing a texture."""
    short = identifier.split(":")[-1]
    if key == "berries":
        return "有浆果" if value == "true" else "无浆果"
    if key == "leaves":
        return {"large": "大叶", "small": "小叶", "none": "无叶"}.get(value)
    if key == "creaking_heart_state":
        return {"awake": "活跃", "dormant": "休眠", "uprooted": "未连接"}.get(value)
    if key == "tilt":
        return {"full": "完全倾斜", "partial": "部分倾斜", "none": "水平", "unstable": "晃动"}.get(value)
    if key == "level" and short == "composter":
        return {"0": "0 · 空桶", "7": "7 · 已装满", "8": "8 · 可收取"}.get(value)
    if key != "age":
        return None
    if short == "bamboo":
        return "0 · 细" if value == "0" else "1 · 粗"
    if short in {"brittle_ice", "frosted_ice"}:
        return "0 · 完整" if value == "0" else value + " · 裂纹"
    if short == "chorus_flower":
        return value + (" · 枯萎" if value == "5" else " · 生长中")
    if short == "torchflower_crop":
        return "0 · 幼苗" if value == "0" else "1 · 生长中"
    if short == "sweet_berry_bush" and value == "2":
        return "2 · 初结果"
    if value == options[0]:
        return value + " · " + {"cocoa": "幼果", "shelf_mushroom": "幼菇"}.get(short, "幼苗")
    return value + (" · 成熟" if value == options[-1] else " · 生长中")


def contracts():
    return catalog.read(catalog.ROOT / "native_state_contracts.json")


def _label(key):
    return contracts()["LABELS"].get(key, key)


def _control(key, values, initial=0, *, label=None, maximum=None, selector=None):
    return {"property": "状态 · " + key, "label": label or _label(key),
            "values": list(values), "min": 0, "max": len(values)-1 if maximum is None else maximum,
            "initial": initial, "selector": selector or "floor(v+.5)"}


_FACES = ("north", "east", "south", "west", "up")
_MASK_FIELDS = {
    "药水瓶组合": tuple(f"has_bottle_{i}" for i in range(3)),
    "附着面组合": (*_FACES, "down"),
    "火焰附着组合": _FACES,
}


def _unpack_mask(fields, index):
    return {name: "true" if index & (1 << i) else "false" for i, name in enumerate(fields)}


def plain_half(root):
    """Read the animatable property used by older plants without a rig."""
    if root.type != "EMPTY" or "状态 · half" not in root or root.get("oxal_mc_studio_complete_structure", True):
        return None
    for spec in json.loads(root.get("oxal_mc_studio_state_controls", "[]")):
        if spec["property"] == "状态 · half" and set(spec["values"]) == {"upper", "lower"}:
            return spec["values"][int(float(root["状态 · half"]) >= .5)]
    return None


def variant_controls(rig, *, include_dormant=False):
    """Read the same detents for variant editing and explicit rebuilds."""
    from .asset_rigs import control_bone_name

    if not rig.pose:
        return
    for key, field, values in (
        ("open", "open", ("false", "true")),
        ("progress", "extended", ("false", "true")),
        ("banner_wall", "attachment", ("floor", "wall")),
    ):
        pose = rig.pose.bones.get(control_bone_name(key))
        if pose is not None:
            yield pose, {field: values[int(pose.location.x >= .175)]}
    for spec in json.loads(rig.get("oxal_mc_studio_state_controls", "[]")):
        if spec.get("dormant") and not include_dormant:
            continue
        prop = spec["property"]
        pose = rig.pose.bones.get(spec.get("bone", "控制 · " + spec["label"]))
        if pose is None:
            continue
        if spec["key"] == "up" and spec["property"] == "生长方向":
            yield pose, {"vertical_direction": "up" if pose.location.x >= .175 else "down"}
            continue
        values = spec.get("values", ())
        if not prop.startswith("状态 · ") or not values:
            continue
        key = prop.removeprefix("状态 · ")
        last = len(values) - 1
        index = min(last, max(0, math.floor(pose.location.x / .35 * last + .5)))
        if key in _MASK_FIELDS:
            yield pose, _unpack_mask(_MASK_FIELDS[key], index)
        elif isinstance(values[index], str):
            yield pose, {key: values[index]}


@lru_cache(maxsize=1)
def copper_families():
    identifiers = {entry.identifier for entry in catalog.entries()}
    found = {}
    for identifier in sorted(identifiers):
        short = identifier.split(":")[-1]
        if not short.startswith("exposed_"):
            continue
        stem = short.removeprefix("exposed_")
        base = "copper_block" if stem == "copper" else stem
        names = tuple("minecraft:" + n for n in (base, "exposed_"+stem, "weathered_"+stem, "oxidized_"+stem))
        if all(name in identifiers for name in names):
            for name in names:
                found[name] = names
                if "minecraft:waxed_" + name.split(":")[-1] in identifiers:
                    found["minecraft:waxed_" + name.split(":")[-1]] = names
    return found


def _ranges(node):
    if not isinstance(node, dict):
        return []
    if node.get("type", "").endswith(":range_dispatch") and node.get("entries"):
        return node["entries"]
    for value in node.values():
        for child in value if isinstance(value, list) else [value]:
            if isinstance(child, dict) and (result := _ranges(child)):
                return result
    return []


def layout(identifier, state, *, complete=True, legacy_stage=None, shape=0, wall_rails=0):
    """Return controls and resource recipes; never allocate Blender data."""
    short = identifier.split(":")[-1]
    if short == "painting":
        names = tuple(path.stem for path in sorted((catalog.ROOT/"assets/minecraft/textures/painting").glob("*.png")) if path.stem != "back")
        return [_control("画作",names,names.index("kebab"))], [{"case":(i,),"state":state,"descriptors":[{"_oxal_painting":name}]} for i,name in enumerate(names)]
    if short in {"bow", "crossbow"}:
        names = ["待机", "拉动一", "拉动二", "拉满"]
        models = ["item/"+short, *(f"item/{short}_pulling_{i}" for i in range(3))]
        if short == "crossbow":
            names += ["装填箭", "装填烟花"]
            models += ["item/crossbow_arrow", "item/crossbow_firework"]
        return [_control("使用形态", names)], [
            {"case": (i,), "state": state, "descriptors": [{"type":"minecraft:model", "model":"minecraft:"+model}]}
            for i, model in enumerate(models)]
    if short in {"clock", "compass", "recovery_compass"}:
        entries = _ranges(catalog.read(catalog.resource(identifier,"items"))["model"])
        if not entries:
            raise ValueError("缺少原版状态贴图："+identifier)
        count, clock = len(entries), short == "clock"
        control = _control("时间" if clock else "指向角度", range(count),
                           12 if clock else 0, label="时间 · 0–24时" if clock else "指南针朝向",
                           maximum=24 if clock else 360,
                           # The final entry repeats the first; the resource
                           # switches at .5, 1.5, ... rather than whole ticks.
                           selector=f"min({count-1},floor(fmod(v/{24 if clock else 360}+{.75 if clock else 0},1)*{count-1}+.5))")
        control["property"] = "时间" if clock else "指向角度"
        return [control], [{"case":(i,),"state":state,"descriptors":catalog.item_nodes(entry["model"])} for i,entry in enumerate(entries)]
    # Mechanical families have continuous native joints, not competing boolean
    # alternatives. Their placement/type variants still rebuild explicitly.
    if short.endswith(("_bed","chest","_boat","_raft","minecart","_door","_trapdoor","_fence_gate","shulker_box","_banner")) or short in {
        "piston","sticky_piston","armor_stand","bell","dragon_head","end_crystal","enchanting_table","beacon",
        "jukebox","note_block","icicle","pointed_dripstone",
    }:
        return [], []
    schema = catalog.schema(identifier)
    placement = set(contracts()["PLACEMENT"])
    if complete:
        placement.update({"half","part"})
    options = {key:values for key,values in schema.items() if key not in placement and len(values)>1}
    if wall_rails == 2:
        for side in catalog.WALL_SIDES:
            options[side] = ("low", "tall")
    if legacy_stage is not None:
        key, previous = legacy_stage
        missing = catalog.BASE_STAGES[identifier][1]
        if previous != tuple(v for v in options[key] if v != missing):
            raise ValueError("已有形态控件的档位与原版不一致，已保留原实例")
        options[key] = previous
    if short == "brewing_stand":
        options = {"药水瓶组合":("无","左","中","左中","右","左右","中右","全部")}
    elif short == "sculk_vein":
        options = {"附着面组合":tuple(range(64))}
    elif short == "fire":
        options = {"火焰附着组合":tuple(range(32))}
    if not options:
        return [], []
    if math.prod(len(values) for values in options.values()) > 2048:
        raise ValueError("原生形态组合超过2048安全预算："+identifier)
    controls = [_control(key, values, values.index(state.get(key, values[0])),
                         label=stage_label(identifier, key)) for key, values in options.items()]
    mask = _MASK_FIELDS.get(next(iter(options)))
    if mask:
        controls[0]["initial"] = sum((state.get(key) == "true") << i for i, key in enumerate(mask))
    variants = []
    for case in itertools.product(*(range(len(values)) for values in options.values())):
        selected = {**state, **{key:values[index] for (key,values),index in zip(options.items(),case,strict=True)}}
        if mask:
            selected = {**state, **_unpack_mask(mask, case[0])}
        descriptors,_ = catalog.plan(identifier,state=selected,special=True,complete=complete,shape=shape)
        variants.append({"case":case,"state":selected,"descriptors":descriptors})
    if len({json.dumps(v["descriptors"],sort_keys=True) for v in variants}) < 2:
        return [], []
    return controls, variants


@lru_cache(maxsize=4096)
def has_states(identifier):
    short = identifier.split(":")[-1]
    if short in {"bow","crossbow","clock","compass","recovery_compass","painting"} or identifier in copper_families():
        return True
    controls,_ = layout(identifier,catalog.default_state(identifier),complete=True)
    return bool(controls)


def aliases(root):
    return [(item["key"],(item["property"],item["min"],item["max"],item["label"]))
            for item in json.loads(root.get("oxal_mc_studio_state_controls","[]"))]


def register_control(root,key,property_name,label,minimum,maximum,initial,values=()):
    """Declare one native rail before rig compilation, without UI callbacks."""
    if minimum>=maximum:
        raise ValueError("原生控件范围无效")
    specs = json.loads(root.get("oxal_mc_studio_state_controls","[]"))
    if key in {spec["key"] for spec in specs} or any(spec["label"] == label for spec in specs):
        raise ValueError("原生控件标识或骨名重复："+label)
    if isinstance(initial,bool):
        initial = float(initial)
    root[key],root[property_name] = initial,initial
    root.id_properties_ui(property_name).update(min=minimum,max=maximum)
    specs.append({"key":key,"property":property_name,"label":label,"min":minimum,"max":maximum,"initial":initial,"values":list(values)})
    root["oxal_mc_studio_state_controls"] = json.dumps(specs,ensure_ascii=False)


def painting_geometry(transaction, collection, root, name, material_for):
    from .asset_geometry import mesh_object
    front = material_for("minecraft:painting/"+name)
    width,height = front.node_tree.nodes["OXAL Source Texture"].image.size
    w,h = width/16,height/16
    vertices = [(-w/2,-1/32,0),(w/2,-1/32,0),(w/2,-1/32,h),(-w/2,-1/32,h),
                (-w/2,1/32,0),(w/2,1/32,0),(w/2,1/32,h),(-w/2,1/32,h)]
    faces = [(0,1,2,3),(5,4,7,6),(4,0,3,7),(1,5,6,2),(3,2,6,7),(4,5,1,0)]
    obj = mesh_object(transaction,"画作 · "+name,vertices,faces,[[(0,0),(1,0),(1,1),(0,1)]]*6,
                      [front,material_for("minecraft:painting/back")],[0,1,1,1,1,1])
    collection.objects.link(obj)
    obj.parent = root
    return obj


def compile_copper(transaction, root, identifier, material_for):
    """Four source texture stages, preserving geometry, alpha and native UVs."""
    from .asset_effects import native
    family = copper_families().get(identifier)
    if family is None:
        return
    initial = family.index(identifier.replace("minecraft:waxed_","minecraft:"))
    specs = json.loads(root.get("oxal_mc_studio_state_controls","[]"))
    key = "oxal_mc_studio_copper_stage"
    root[key],root["氧化程度"] = float(initial),float(initial)
    specs.append({"key":key,"property":"氧化程度","label":"铜氧化程度","min":0,"max":3,"initial":initial,"values":["未氧化","斑驳","锈蚀","氧化"]})
    root["oxal_mc_studio_state_controls"] = json.dumps(specs,ensure_ascii=False)
    seen = set()
    for obj in tuple(root.children_recursive):
        if obj.type != "MESH" or obj.get("oxal_mc_studio_effect_geometry"):
            continue
        for mat in obj.data.materials:
            if mat is None or mat in seen or not mat.use_nodes:
                continue
            seen.add(mat)
            texture_key = mat.get("oxal_mc_studio_texture_key","")
            if not texture_key.startswith("minecraft:"):
                continue
            tree = mat.node_tree
            original = tree.nodes.get("OXAL Source Texture")
            if original is None:
                continue
            links = [(link.to_socket,link.from_socket.name) for link in tuple(tree.links) if link.from_node == original]
            folder,stem = texture_key.rsplit("/",1)
            for prefix in ("exposed_","weathered_","oxidized_"):
                stem = stem.removeprefix(prefix)
            if stem == "copper":
                stem = "copper_block"
            samplers = []
            for stage,prefix in enumerate(("","exposed_","weathered_","oxidized_")):
                candidate = folder+"/"+prefix+("copper" if prefix and stem == "copper_block" else stem)
                if folder == "minecraft:entity/chest":
                    suffix = "_left" if stem.endswith("_left") else "_right" if stem.endswith("_right") else ""
                    definition = catalog.read(catalog.resource(family[stage],"items"))["model"]
                    descriptor = catalog.item_nodes(definition)[0]
                    candidate = "minecraft:entity/chest/"+descriptor["model"]["texture"].split(":")[-1]+suffix
                elif folder == "minecraft:entity/copper_golem":
                    definition = catalog.read(catalog.resource(family[stage],"items"))["model"]
                    texture = catalog.item_nodes(definition)[0]["model"]["texture"]
                    candidate = texture.replace(":textures/", ":").removesuffix(".png")
                if not catalog.resource(candidate,"textures",".png").is_file():
                    candidate = texture_key
                source = material_for(candidate)
                node = tree.nodes.new("ShaderNodeTexImage")
                node.name = "OXAL Copper Texture "+str(stage)
                node["oxal_mc_studio_texture_key"] = candidate
                node["oxal_mc_studio_original_texture"] = str(catalog.resource(candidate,"textures",".png"))
                node.image = source.node_tree.nodes["OXAL Source Texture"].image
                node.interpolation,node.extension = "Closest",original.extension
                if original.inputs["Vector"].is_linked:
                    tree.links.new(original.inputs["Vector"].links[0].from_socket,node.inputs["Vector"])
                samplers.append(node)
            for output_name in ("Color","Alpha"):
                previous = samplers[0].outputs[output_name]
                for stage in range(1,4):
                    mix = tree.nodes.new("ShaderNodeMixRGB")
                    native(mix.inputs[0],"default_value",f"floor(v+.5)=={stage}",root,[("v","氧化程度")])
                    tree.links.new(previous,mix.inputs[1])
                    tree.links.new(samplers[stage].outputs[output_name],mix.inputs[2])
                    previous = mix.outputs[0]
                for destination,source_name in links:
                    if source_name == output_name:
                        tree.links.new(previous,destination)


def repair_copper(transaction, root, material, staged):
    """Replace only verified, repeated vanilla images in old oxidation selectors."""
    texture = "oxal_mc_studio_texture_key"
    original = "oxal_mc_studio_original_texture"
    key = staged.get(texture, "")
    if not (key.startswith("minecraft:entity/copper_golem/") or key in {
        "minecraft:block/exposed_copper", "minecraft:block/weathered_copper", "minecraft:block/oxidized_copper",
    }):
        return
    if material.get(texture) != key or material.node_tree is None or staged.node_tree is None:
        return
    import bpy

    from ...util.ownership import owns
    from ..enchantment import enchantment

    if not owns(root, material):
        return
    changes = []
    for index in range(4):
        name = "OXAL Copper Texture " + str(index)
        old, new = (m.node_tree.nodes.get(name) for m in (material, staged))
        if (not old or not new or old.type != "TEX_IMAGE" or new.type != "TEX_IMAGE"
                or old.get(texture) != key or new.get(texture) == key or original not in old):
            continue
        image = old.image
        if (image is None or not owns(root, image) or not image.packed_file or image.is_dirty
                or image.packed_file.data != catalog.resource(key, "textures", ".png").read_bytes()):
            continue
        changes.append((old, image, old[original], new))
    if not changes:
        return
    users = bpy.data.user_map(subset=(material,))[material]
    if any(user not in transaction.ids and not owns(root, user) for user in users):
        raise ValueError("氧化材质已被外部数据引用，保留原有贴图")
    glint = enchantment.inspect(material)

    def restore():
        for old, image, path, _ in changes:
            old.image, old[texture], old[original] = image, key, path
        if glint:
            enchantment.stamp(material)

    transaction.on_rollback(restore)
    for old, _, _, new in changes:
        old.image, old[texture], old[original] = new.image, new[texture], new[original]
    if glint:
        enchantment.stamp(material)


def _wall_parts(root, identifier, specs):
    """A post and each height of each side are independently visible."""
    from .asset_effects import native

    entries = catalog.read(catalog.resource(identifier, "blockstates"))["multipart"]
    channels = {s["property"].removeprefix("状态 · "): s for s in specs}
    meshes = {o["oxal_mc_studio_native_state"]: o for o in root.children_recursive
              if o.type == "MESH" and "oxal_mc_studio_native_state" in o}
    if len(meshes) != len(entries):
        raise ValueError("墙体部件与原版资源不一致")
    for index, entry in enumerate(entries):
        ((side, mode),) = entry["when"].items()
        spec = channels[side]
        inputs = [("v", spec["property"])]
        hidden = "floor(v+.5)!=" + str(spec["values"].index(mode))
        if side == "up":
            # Keep the post when the last side is disconnected.
            tests = []
            for direction in catalog.WALL_SIDES:
                channel = channels[direction]
                inputs.append((direction, channel["property"]))
                tests.append(f"floor({direction}+.5)!={channel['values'].index('none')}")
            hidden += " and (" + " or ".join(tests) + ")"
        obj = meshes[index]
        obj["oxal_mc_studio_state_recipe"] = json.dumps({"state": entry["when"], "descriptors": [entry["apply"]]})
        for path in ("hide_render", "hide_viewport"):
            native(obj, path, hidden, root, inputs)
    root["oxal_mc_studio_wall_parts"] = True
    root["形态骨骼"] = True


def compile_states(transaction, scene, collection, root, identifier, options, build_variant):
    """Prepare unique alternatives and bounded native predicate trees."""
    from .asset_effects import native
    state = json.loads(root["oxal_mc_studio_block_state"])
    shape = int(options.get("shape", 0))
    # An existing plain mesh must keep its identity and animation. A plant
    # imported with a native half selector retains that selector throughout.
    if root.type == "EMPTY" and options.get("_single_part_mesh"):
        return
    controls,variants = layout(identifier,state,complete=options.get("complete_structure",True),
                              legacy_stage=options.get("_legacy_stage"),shape=shape,wall_rails=options.get("_wall_rails", 0))
    # When rebuilding a whole plant, retain the old half rail's exact Action
    # path and limits. Only the single-half representation uses its selector.
    dormant = (options.get("complete_structure", True) and
               "状态 · half" in options.get("_existing_state_labels", {}) and
               catalog.structure_key(identifier) == "half")
    if dormant:
        sides = catalog.schema(identifier)["half"]
        half = _control("half", sides, sides.index(state["half"]))
        controls = [*controls, {**half, "dormant": True}]
    if not controls:
        return
    specs = []
    for i,control in enumerate(controls):
        spec = {**control,"key":f"oxal_mc_studio_state_{i}"}
        # Rebuild an existing asset with its original RNA paths. New instances
        # receive the descriptive names; old rails are relabelled only in UI.
        if spec["property"] in options.get("_existing_state_labels", {}):
            spec["label"] = options["_existing_state_labels"][spec["property"]]
        root[spec["key"]] = float(spec["initial"])
        root[spec["property"]] = float(spec["initial"])
        root["选项 · "+spec["property"].removeprefix("状态 · ")] = " / ".join(str(v) for v in spec["values"])
        specs.append(spec)
    root["oxal_mc_studio_state_controls"] = json.dumps(specs,ensure_ascii=False)
    if dormant:
        specs.pop()
        if not specs:
            return
    if identifier.endswith("_wall") and not options.get("_wall_rails"):
        _wall_parts(root, identifier, specs)
        return
    original_metadata = {key:root.get(key) for key in ("oxal_mc_studio_block_state","oxal_mc_studio_shape")}
    original_objects = set(root.children_recursive)
    current,_ = catalog.plan(identifier,state=state,special=True,complete=options.get("complete_structure",True),shape=shape)
    current_key = json.dumps(current,sort_keys=True)
    groups = {}
    for variant in variants:
        signature = json.dumps(variant["descriptors"],sort_keys=True)
        group = groups.setdefault(signature,{"recipe":variant,"cases":[]})
        group["cases"].append(variant["case"])
    # Allocate the additional geometry after the original alternatives. The
    # per-object state number is a persistent part of the repair identity.
    if identifier in catalog.BASE_STAGES:
        key, base = catalog.BASE_STAGES[identifier]
        groups = dict(sorted(groups.items(), key=lambda item: item[1]["recipe"]["state"][key] == base))
    if options.get("_wall_rails") == 3 and identifier != "minecraft:packed_ice_brick_wall":
        # Existing walls used two detents. Keep those 32 IDs at the front.
        groups = dict(sorted(groups.items(), key=lambda item: "none" in item[1]["recipe"]["state"].values()))
    used_original = False
    for number,(signature,group) in enumerate(groups.items()):
        if signature == current_key and not used_original:
            objects = original_objects
            used_original = True
        else:
            before = set(root.children_recursive)
            recipe = group["recipe"]
            build_variant({**options,"state":recipe["state"],"_descriptors":recipe["descriptors"],"_native_variant":True})
            objects = set(root.children_recursive)-before
        terms = []
        for case_index,case in enumerate(group["cases"]):
            key = f"oxal_mc_studio_state_case_{number}_{case_index}"
            expression = " and ".join(f"({spec['selector'].replace('v','v'+str(i))})=={value}" for i,(spec,value) in enumerate(zip(specs,case,strict=True)))
            root[key] = 0.
            native(root,'["'+key+'"]',expression,root,[("v"+str(i),spec["property"]) for i,spec in enumerate(specs)])
            terms.append(key)
        while len(terms)>1:
            merged = []
            for start in range(0,len(terms),8):
                keys = terms[start:start+8]
                key = f"oxal_mc_studio_state_union_{number}_{len(terms)}_{start}"
                root[key] = 0.
                native(root,'["'+key+'"]',"max("+",".join("x"+str(i) for i in range(len(keys)))+")" if len(keys)>1 else "x0",root,[("x"+str(i),key) for i,key in enumerate(keys)])
                merged.append(key)
            terms = merged
        for obj in objects:
            if obj.type != "MESH":
                continue
            obj["oxal_mc_studio_native_state"] = number
            obj["oxal_mc_studio_state_recipe"] = json.dumps(group["recipe"],ensure_ascii=False)
            for path in ("hide_render","hide_viewport"):
                native(obj,path,"not visible",root,[("visible",terms[0])])
    if not used_original:
        import bpy
        for obj in tuple(original_objects):
            data = obj.data
            transaction.forget(obj)
            bpy.data.objects.remove(obj,do_unlink=True)
            if data is not None and data.users == 0 and data in transaction.ids:
                transaction.forget(data)
                bpy.data.batch_remove(ids=(data,))
    for key,value in original_metadata.items():
        root[key] = value
    root["形态骨骼"] = True
