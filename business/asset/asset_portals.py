"""Native portal structures, using resource-pack-aware Minecraft surfaces."""
import math

from . import asset_catalog as catalog
from .asset_geometry import driver, elements, mesh_object
from .asset_states import register_control


def requires_rig(identifier):
    return identifier in catalog.PORTALS


def build_entry(transaction, scene, collection, root, identifier, options, material_for):
    if not requires_rig(identifier):
        return False
    end = ":end_" in identifier
    full = not identifier.endswith("_block")
    root["oxal_mc_studio_master_pivot"] = (0., 0., 0.)

    def attach(obj, location, switch=None):
        collection.objects.link(obj)
        obj.parent = root
        obj.location = location
        if switch:
            for channel in ("hide_render", "hide_viewport"):
                driver(obj, channel, "v<.5", root, switch)
        return obj

    def block(model, location, label, subset=None, switch=None):
        data = catalog.model("minecraft:block/" + model)
        if subset is not None:
            data = {**data, "elements": data["elements"][subset:subset+1]}
        return attach(elements(transaction, label, data, material_for), location, switch)

    if full:
        register_control(root, "portal_on", "传送门开启", "传送门开启", 0, 1, 1., ("关", "开"))
    gate = "portal_on" if full else None
    if end:
        material = material_for("minecraft:entity/end_portal/end_portal")
        tree = material.node_tree
        image = tree.nodes["OXAL Source Texture"]
        image.extension = "REPEAT"
        coords = tree.nodes.new("ShaderNodeTexCoord")
        offset = tree.nodes.new("ShaderNodeVectorMath")
        offset.operation = "SCALE"
        offset.inputs[3].default_value = .35
        tree.links.new(coords.outputs["Reflection"], offset.inputs[0])
        uv = tree.nodes.new("ShaderNodeVectorMath")
        uv.operation = "ADD"
        tree.links.new(coords.outputs["UV"], uv.inputs[0])
        tree.links.new(offset.outputs[0], uv.inputs[1])
        scroll = tree.nodes.new("ShaderNodeVectorMath")
        scroll.operation = "ADD"
        tree.links.new(uv.outputs[0], scroll.inputs[0])
        driver(scroll.inputs[1], "default_value", "frame*.0009", index=1)
        tree.links.new(scroll.outputs[0], image.inputs["Vector"])
        shader = next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED")
        tree.links.new(image.outputs["Color"], shader.inputs["Emission Color"])
        shader.inputs["Emission Strength"].default_value = .65
        mesh = catalog.read(catalog.ROOT/"native_effect/end_portal_mesh.json")
        points = [(x*.5, y*.5, (z+1)*.5) for x,y,z in mesh["vertices"]]
        obj = mesh_object(transaction,"末地传送门方块",points,mesh["faces"],mesh["uv"],[material],[0]*len(mesh["faces"]))
        attach(obj,(0,0,0),gate)
        if full:
            obj.scale = (3,3,.75)
            positions = {}
            for side in range(4):
                for index in range(3):
                    x,y = ((index-1,2),(2,1-index),(1-index,-2),(-2,index-1))[side]
                    name = f"末影之眼 {side*3+index+1:02d}"
                    key = f"portal_eye_{side}_{index}"
                    register_control(root,key,name,name,0,1,1.,("关","开"))
                    positions[key] = (x-.175,y,1.14)
                    frame = block("end_portal_frame",(x,y,0),"末地框架")
                    eye = block("end_portal_frame_filled",(x,y,0),name,1,key)
                    frame.rotation_euler.z = eye.rotation_euler.z = -side*math.pi/2
            root["portal_switch_positions"] = positions
    else:
        if full:
            for x in range(4):
                for z in range(5):
                    pos=(x-1.5,0,z)
                    if x in (0,3) or z in (0,4):
                        block("obsidian",pos,"黑曜石框架")
                    else:
                        block("nether_portal_ns",pos,"下界传送门面",switch=gate)
        else:
            block("nether_portal_ns",(0,0,0),"下界传送门方块")
    return True
