"""End the lifetime of native face-generator inputs before dense subdivision."""

from ...util.geometry_nodes import _value_socket

# These attributes are scratch inputs to the authored 2.4.14 brow, glyph,
# variant and skin generators. Their consuming modifiers precede the eye
# grid. Public UV layers and all unrecognized attributes pass through.
_SCRATCH = (
    "BP_BrowMainOffset", "BP_BrowSecondOffset", "BP_BrowParkOffset",
    "BP_BrowRestOffset", "BP_BrowLeft", "BP_BrowDetached",
    "BP_EyeSpriteCenterOffset", "BP_EyeSpriteRadius", "BP_EyePupilRadius",
    "BP_RawBrowMain", "BP_RawBrowSecond", "BP_RawBrowCarrierRadius",
    "BP_EyeLegacyShrinkCorrection", "BP_EyeLidFrontOffset",
    "BP_RawBrowUV", "BP_EyeSpriteUV", "BP_ClosedBrowUV64", "BP_ClosedBrowUV128",
    "Human247_LidCover_UV64", "Human247_LidCover_UV128",
    "Human247_StaticBrow_UV64", "Human247_StaticBrow_UV128",
    "Human243_EyeDepth_L", "Human243_EyeDepth_R", "BP_SingleEyeSample",
    "BP_MiddleEyeNativeUV", "BP_AlternateLidRegion", "Human247_LidCover_Long",
    "V3_TransparentFill",
    *(f"Human243_HD_UV_{slot}" for slot in range(8)),
)


def _required_names(head, modifier):
    names = {uv.name for uv in head.data.uv_layers}
    modifiers = list(head.modifiers)[head.modifiers.find(modifier.name):]
    trees = [slot.material.node_tree for slot in head.material_slots if slot.material]
    for mod in modifiers:
        if mod.type == "NODES" and mod.node_group:
            trees.append(mod.node_group)
            for item in mod.node_group.interface.items_tree:
                if (getattr(item, "in_out", None) != "INPUT"
                        or item.bl_rna.properties.get("default_value") is None):
                    continue
                field = _value_socket(mod, item.identifier)
                name = (getattr(field, "attribute_name", "") if field is not None
                        else mod.get(item.identifier + "_attribute_name"))
                if name:
                    names.add(name)
        elif mod.type not in {"ARMATURE", "LATTICE"}:
            return set(_SCRATCH)
    seen = set()
    while trees:
        tree = trees.pop()
        if not tree or tree in seen:
            continue
        seen.add(tree)
        for n in tree.nodes:
            if n.type == "GROUP":
                trees.append(n.node_tree)
            elif n.bl_idname in {"GeometryNodeInputNamedAttribute", "GeometryNodeStoreNamedAttribute"}:
                field = n.inputs["Name"]
                if field.is_linked:
                    return set(_SCRATCH)
                names.add(field.default_value)
            elif n.bl_idname in {"ShaderNodeAttribute", "ShaderNodeUVMap", "ShaderNodeVertexColor"}:
                names.add(getattr(n, "attribute_name", "") or getattr(n, "uv_map", "") or getattr(n, "layer_name", ""))
    return names


def compact(tree, source, head, modifier):
    """Leave original data and externally sampled fields intact."""
    targets = [link.to_socket for link in source.links]
    needed = _required_names(head, modifier)
    current = source
    for index, name in enumerate(_SCRATCH):
        if name in needed:
            continue
        n = tree.nodes.new("GeometryNodeRemoveAttribute")
        n.location = (-1000 + 200 * (index % 5), 1500 + 200 * (index // 5))
        n.inputs["Name"].default_value = name
        tree.links.new(current, n.inputs["Geometry"])
        current = n.outputs["Geometry"]
    if current != source:
        for target in targets:
            tree.links.new(current, target)
