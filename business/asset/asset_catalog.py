"""Read-only Minecraft model planning; independent of Blender and legacy code."""

import json
import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "asset/library"
VERSION = "26.4-snapshot-5"
# Pinned Java client: https://www.minecraft.net/article/minecraft-26-4-snapshot-5
RESOURCE_PACK_FORMAT = (100, 2)


def resource(identifier: str, folder: str, suffix: str = ".json") -> Path:
    namespace, name = (
        identifier.split(":", 1) if ":" in identifier else ("minecraft", identifier)
    )
    if not namespace or not name or "\\" in identifier:
        raise ValueError("无效资源标识")
    path = ROOT / "assets" / namespace / folder / (name + suffix)
    if not path.resolve().is_relative_to(ROOT.resolve()):
        raise ValueError("资源路径越界")
    return path


@lru_cache(maxsize=8192)
def read(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf8"))
    if not isinstance(data, dict):
        raise TypeError(f"资源必须是对象：{path.name}")
    return data


@dataclass(frozen=True)
class Entry:
    identifier: str
    label: str
    categories: tuple[str, ...]


WALL_ITEMS={"wall_torch":"torch","soul_wall_torch":"soul_torch","copper_wall_torch":"copper_torch","redstone_wall_torch":"redstone_torch"}


# These world models have no items/<block>.json. Use their inventory
# counterpart only for item presentations; keep the block ID in the scene.
BLOCK_ITEMS = {
    "carrots": "carrot",
    "potatoes": "potato",
    "beetroots": "beetroot_seeds",
    "pitcher_crop": "pitcher_pod",
    "torchflower_crop": "torchflower_seeds",
    "cocoa": "cocoa_beans",
    "sweet_berry_bush": "sweet_berries",
    "melon_stem": "melon_seeds",
    "attached_melon_stem": "melon_seeds",
    "pumpkin_stem": "pumpkin_seeds",
    "attached_pumpkin_stem": "pumpkin_seeds",
    "cave_vines": "glow_berries",
    "cave_vines_plant": "glow_berries",
    "bamboo_sapling": "bamboo",
    "big_dripleaf_stem": "big_dripleaf",
    "kelp_plant": "kelp",
    "twisting_vines_plant": "twisting_vines",
    "weeping_vines_plant": "weeping_vines",
    "tall_seagrass": "seagrass",
    "frosted_ice": "ice",
    "water_cauldron": "cauldron",
    "powder_snow_cauldron": "cauldron",
    "lava_cauldron": "cauldron",
}

# Multipart recipes omit the state where only the base mesh is drawn.
BASE_STAGES = {
    "minecraft:bamboo": ("leaves", "none"),
    "minecraft:pink_petals": ("flower_amount", "1"),
    "minecraft:wildflowers": ("flower_amount", "1"),
    "minecraft:composter": ("level", "0"),
}
MULTIPART_STAGES = frozenset(BASE_STAGES) | {"minecraft:leaf_litter", "minecraft:pitcher_crop"}
WALL_SIDES = ("north", "east", "south", "west")


def structure_key(identifier: str) -> str:
    """The two placement halves of beds, doors and tall plants (never slab/stair halves)."""
    if not identifier.startswith("minecraft:"):
        return ""
    fields = schema(identifier)
    if set(fields.get("half", ())) == {"lower", "upper"}:
        return "half"
    return "part" if set(fields.get("part", ())) == {"head", "foot"} else ""


def joined_block(identifier: str) -> bool:
    """These plain variants need a stable mesh as their number of pieces changes."""
    return identifier in MULTIPART_STAGES or identifier.endswith(("_wall", "_fence"))

PLANT_ALIASES = {
    "minecraft:wheat": ("小麦植株",),
    "minecraft:cave_vines": ("发光浆果", "glow_berries"),
    "minecraft:cave_vines_plant": ("发光浆果", "glow_berries"),
    "minecraft:sweet_berry_bush": ("sweet_berries",),
    "minecraft:carrots": ("胡萝卜作物",),
    "minecraft:potatoes": ("马铃薯作物",),
    "minecraft:beetroots": ("甜菜植株", "甜菜作物"),
    "minecraft:cocoa": ("可可豆", "cocoa_beans"),
    "minecraft:bamboo_sapling": ("竹苗", "竹子幼苗"),
    "minecraft:mangrove_propagule": ("红树苗",),
    "minecraft:nether_wart": ("地狱疣",),
    "minecraft:nether_wart_block": ("地狱疣块",),
}


PORTALS = {"blockloom:end_portal_block": "末地传送门方块", "blockloom:end_portal": "末地传送门（完整）",
           "blockloom:nether_portal_block": "下界传送门方块", "blockloom:nether_portal": "下界传送门（黑曜石框架）"}


OMINOUS_BANNER = "blockloom:ominous_banner"
BANNER_PATTERNS = ('border', 'bricks', 'circle', 'creeper', 'cross', 'curly_border', 'diagonal_left', 'diagonal_right', 'diagonal_up_left', 'diagonal_up_right', 'flow', 'flower', 'globe', 'gradient', 'gradient_up', 'guster', 'half_horizontal', 'half_horizontal_bottom', 'half_vertical', 'half_vertical_right', 'mojang', 'piglin', 'rhombus', 'skull', 'small_stripes', 'square_bottom_left', 'square_bottom_right', 'square_top_left', 'square_top_right', 'straight_cross', 'stripe_bottom', 'stripe_center', 'stripe_downleft', 'stripe_downright', 'stripe_left', 'stripe_middle', 'stripe_right', 'stripe_top', 'triangle_bottom', 'triangle_top', 'triangles_bottom', 'triangles_top')
BANNER_DYES = ('white', 'orange', 'magenta', 'light_blue', 'yellow', 'lime', 'pink', 'gray', 'light_gray', 'cyan', 'purple', 'blue', 'brown', 'green', 'red', 'black')


def item_identifier(identifier: str) -> str:
    if identifier == OMINOUS_BANNER:
        return "minecraft:white_banner"
    namespace,short=identifier.split(":",1) if ":" in identifier else ("minecraft",identifier)
    if namespace == "minecraft" and short in BLOCK_ITEMS:
        return "minecraft:" + BLOCK_ITEMS[short]
    return namespace+":"+WALL_ITEMS.get(short,short)


@lru_cache(maxsize=1)
def entries() -> tuple[Entry, ...]:
    categories: dict[str, set[str]] = {}
    for category in read(ROOT / "creative_inventory_categories.json")["categories"]:
        for identifier in category["items"]:
            key = identifier if ":" in identifier else "minecraft:" + identifier
            categories.setdefault(key, set()).add(category["id"])
    categories.setdefault("minecraft:wheat", set()).add("natural_blocks")
    language = read(resource("minecraft:zh_cn", "lang"))
    found = []
    for path in sorted((ROOT / "assets/minecraft/items").glob("*.json")):
        if path.stem == "air":
            continue  # Air is an invisible sentinel, not an importable item.
        identifier = "minecraft:" + path.stem
        label = language.get(
            "item.minecraft." + path.stem,
            language.get("block.minecraft." + path.stem, path.stem),
        )
        found.append(
            Entry(identifier, label, tuple(sorted(categories.get(identifier, ()))))
        )
    for short in ("fire", "soul_fire"):
        found.append(Entry("minecraft:"+short,language.get("block.minecraft."+short,short),("functional_blocks",)))
    for short,item in WALL_ITEMS.items():
        found.append(Entry("minecraft:"+short,language.get("block.minecraft."+item,item)+"（墙面）",("functional_blocks",)))
    found.append(Entry("blockloom:mining_block", "透明挖掘裂纹（叠加层）", ("functional_blocks", "building_blocks")))
    found.append(Entry(OMINOUS_BANNER, "不祥旗帜", ("colored_blocks", "functional_blocks")))
    for kind, label in PORTALS.items():
        found.append(Entry(kind, label, ("functional_blocks",)))
    effect_path = ROOT/"effect_catalog.json"
    if effect_path.is_file():
        for item in read(effect_path).get("entries",[]):
            found.append(Entry(item["identifier"],item["label"],tuple(item.get("categories",("EFFECTS",)))))
    existing = {entry.identifier for entry in found}
    for short, item in BLOCK_ITEMS.items():
        identifier = "minecraft:" + short
        if identifier in existing:
            continue
        label = language["block.minecraft." + short]
        if short in {"carrots", "potatoes", "beetroots"}:
            label += "植株"
        category = "functional_blocks" if item == "cauldron" else "natural_blocks"
        found.append(Entry(identifier, label, (category,)))
    return tuple(found)


def filtered(search: str = "", category: str = "ALL", *, particles=False) -> tuple[Entry, ...]:
    needle = search.casefold().strip()
    alternate = needle.replace("土豆", "马铃薯")
    originals = read(ROOT / "effect_catalog.json").get("original_items", ()) if particles else ()
    return tuple(
        entry
        for entry in entries()
        if (entry.identifier.startswith("oxal:") == particles or entry.identifier.removeprefix("minecraft:") in originals)
        and (needle or category == "ALL" or category in entry.categories
               or (category == "original" and entry.identifier.startswith("minecraft:"))
               or (category == "emitter" and (entry.identifier.startswith(("oxal:v14_", "oxal:java_")) or entry.identifier == "oxal:spores")))
        and (
            not needle or needle in entry.label.casefold() or needle in entry.identifier
            or (alternate != needle and alternate in entry.label)
            or any(alternate in alias for alias in PLANT_ALIASES.get(entry.identifier, ()))
        )
    )


@lru_cache(maxsize=4096)
def model(identifier: str, stack: tuple[str, ...] = ()) -> dict:
    if identifier in stack or len(stack) > 64:
        raise ValueError("模型父级循环")
    if identifier in {
        "builtin/generated",
        "minecraft:builtin/generated",
        "builtin/entity",
        "minecraft:builtin/entity",
    }:
        return {"builtin": identifier.rsplit("/", 1)[-1]}
    data = read(resource(identifier, "models"))
    parent = model(data["parent"], (*stack, identifier)) if "parent" in data else {}
    merged = {**parent, **data}
    merged["textures"] = {**parent.get("textures", {}), **data.get("textures", {})}
    merged["display"] = {**parent.get("display", {}), **data.get("display", {})}
    return merged


def texture(key: str | dict, textures: dict) -> str:
    return texture_slot(key, textures)[0]


def texture_slot(key: str | dict, textures: dict) -> tuple[str, str]:
    if isinstance(key, dict):
        key = key.get("sprite", "")
    if not isinstance(key, str) or not key:
        raise ValueError("贴图缺少 sprite 标识")
    if not key.startswith("#") and key in textures:
        key = "#" + key
    visited = set()
    slot = ""
    while key.startswith("#"):
        if key in visited or key[1:] not in textures:
            raise ValueError("贴图引用无效或循环：" + key)
        visited.add(key)
        slot = key[1:]
        key = textures[slot]
        if isinstance(key, dict):
            key = key.get("sprite", "")
        if not isinstance(key, str) or not key:
            raise ValueError("贴图引用缺少 sprite 标识")
    return (key if ":" in key else "minecraft:" + key), slot


def item_nodes(node: dict, *, context="fixed", selection=0, state=None):
    parts = _item_nodes(node, context=context, selection=selection, state=state)
    if node.get("transformation") and node.get("type", "").split(":")[-1] not in {
        "model",
        "special",
    }:
        return [
            {
                **part,
                "_oxal_transform_chain": [
                    node["transformation"],
                    *part.get("_oxal_transform_chain", []),
                ],
            }
            for part in parts
        ]
    return parts


def _item_nodes(
    node: dict, *, context: str = "fixed", selection: int = 0, state: dict | None = None
) -> list[dict]:
    kind = node.get("type", "").removeprefix("minecraft:")
    if kind in {"model", "special"}:
        return [node]
    if kind == "empty":
        return []
    if kind == "composite":
        return [
            part
            for child in node.get("models", [])
            for part in item_nodes(
                child, context=context, selection=selection, state=state
            )
        ]
    if kind == "condition":
        return item_nodes(
            node.get("on_false", {}), context=context, selection=selection, state=state
        )
    if kind == "select":
        cases = node.get("cases", [])
        selected = node.get("fallback")
        if node.get("property") == "minecraft:display_context":
            selected = next(
                (
                    case["model"]
                    for case in cases
                    if context
                    in (
                        case["when"]
                        if isinstance(case["when"], list)
                        else [case["when"]]
                    )
                ),
                selected,
            )
        elif node.get("block_state_property") and state:
            wanted = state.get(node["block_state_property"])
            selected = next(
                (
                    case["model"]
                    for case in cases
                    if wanted
                    in (
                        case["when"]
                        if isinstance(case["when"], list)
                        else [case["when"]]
                    )
                ),
                selected,
            )
        if selected is None and cases:
            selected = cases[selection % len(cases)]["model"]
        return item_nodes(
            selected or {}, context=context, selection=selection, state=state
        )
    if kind == "range_dispatch":
        choices = node.get("entries", [])
        selected = node.get("fallback") or (choices[0]["model"] if choices else {})
        return item_nodes(selected, context=context, selection=selection, state=state)
    raise ValueError("尚未支持的物品模型类型：" + kind)


@lru_cache(maxsize=4096)
def schema(identifier: str) -> dict[str, tuple[str, ...]]:
    if identifier == OMINOUS_BANNER:
        return schema("minecraft:white_banner")
    path = resource(identifier, "blockstates")
    data = read(path) if path.is_file() else {}
    values: dict[str, set[str]] = {}
    original = read(ROOT / "block_state_properties.json").get("blocks", {}).get(identifier.split(":")[-1], {})

    def add(condition):
        if isinstance(condition, dict):
            for key, value in condition.items():
                if key in {"AND", "OR"}:
                    for child in value:
                        add(child)
                else:
                    values.setdefault(key, set()).update(str(value).split("|"))

    for key in data.get("variants", {}):
        add(dict(pair.split("=", 1) for pair in key.split(",") if "=" in pair))
    for part in data.get("multipart", []):
        add(part.get("when", {}))
    for key, choices in original.get("values", {}).items():
        if key in values:
            values[key].update(str(value) for value in choices)
    # Multipart conditions commonly mention only the enabled branch. The
    # missing branch is still a legal boolean state (notably fire faces).
    for choices in values.values():
        if choices and choices <= {"true", "false"}:
            choices.update(("true", "false"))
    short = identifier.split(":")[-1]
    if short.endswith("_wall"):
        # The disconnected side has no model, hence no multipart condition.
        for direction in WALL_SIDES:
            if values.get(direction) == {"low", "tall"}:
                values[direction].add("none")
    if short == "fire":
        for direction in ("north","east","south","west","up"):
            values[direction] = {"false","true"}
    if short.endswith("chest") and "chestplate" not in short:
        values["facing"] = {"north","east","south","west"}
        if short != "ender_chest":
            values["type"] = {"single","left","right"}
    if short.endswith("shulker_box"):
        values["facing"] = {"up","down","north","east","south","west"}
    if short.endswith("_banner"):
        values["attachment"] = {"floor","wall"}
        values["facing"] = {"north","east","south","west"}

    def item_properties(node):
        if isinstance(node, dict):
            prop=node.get("block_state_property")
            if isinstance(prop,str) and node.get("cases"):
                choices=values.setdefault(prop,set())
                for case in node["cases"]:
                    selected=case["when"] if isinstance(case["when"],list) else [case["when"]]
                    choices.update(str(value) for value in selected)
                fallback=node.get("fallback",{})
                special=fallback.get("model",{}) if isinstance(fallback,dict) else {}
                if prop=="copper_golem_pose" and isinstance(special,dict) and special.get("pose"):
                    choices.add(special["pose"])
                if prop=="level" and isinstance(special,str):
                    suffix=special.rsplit("_",1)[-1]
                    if suffix.isdigit():
                        choices.add(str(int(suffix)))
            for child in node.values():
                item_properties(child)
        elif isinstance(node,list):
            for child in node:
                item_properties(child)

    item_path=resource(identifier,"items")
    if item_path.is_file():
        item_properties(read(item_path))
    base_stage = BASE_STAGES.get(identifier if ":" in identifier else "minecraft:" + short)
    if base_stage and base_stage[0] in values:
        values[base_stage[0]].add(base_stage[1])
    result = {key: tuple(sorted(options)) for key, options in values.items()}
    if short.endswith("_banner"):
        result.update(banner_mode=("custom", "ominous"), banner_base=BANNER_DYES,
                      banner_layers=tuple(str(i) for i in range(7)))
        for i in range(1, 7):
            result[f"banner_pattern_{i}"] = BANNER_PATTERNS
            result[f"banner_dye_{i}"] = BANNER_DYES
    return result


def _matches(condition: dict, state: dict) -> bool:
    for key, value in condition.items():
        if key == "OR":
            if not any(_matches(child, state) for child in value):
                return False
        elif key == "AND":
            if not all(_matches(child, state) for child in value):
                return False
        elif str(state.get(key, "")) not in str(value).split("|"):
            return False
    return True


@lru_cache(maxsize=4096)
def shape_schema(identifier: str) -> dict:
    """Immutable choice labels prepared only by an explicit catalog request."""
    if identifier == OMINOUS_BANNER:
        return shape_schema("minecraft:white_banner")
    path = resource(identifier, "blockstates")
    data = read(path) if path.is_file() else {}
    groups = []
    language = read(resource("minecraft:zh_cn", "lang"))
    def labels(choices):
        result = []
        for choice in choices:
            model_id = choice.get("model", "")
            stem = model_id.split(":")[-1].removeprefix("block/")
            mirrored = stem.endswith("_mirrored")
            base = stem.removesuffix("_mirrored")
            label = language.get("block.minecraft." + base, base.replace("_", " "))
            if mirrored:
                label += " · 镜像"
            rotations = [axis.upper() + "轴 " + str(choice[axis]) + "°" for axis in ("x", "y", "z") if choice.get(axis)]
            if rotations:
                label += " · " + "/".join(rotations)
            result.append({"label": label, "token": {key: value for key, value in choice.items() if key != "weight"}})
        return result
    for key, choices in data.get("variants", {}).items():
        if isinstance(choices, list) and len(choices) > 1:
            groups.append({"when": dict(pair.split("=", 1) for pair in key.split(",") if "=" in pair), "choices": labels(choices)})
    for part in data.get("multipart", ()):
        choices = part["apply"]
        if isinstance(choices, list) and len(choices) > 1:
            groups.append({"when": part.get("when", {}), "choices": labels(choices)})
    return {"groups": groups}


def shape_items(specification: dict, state: dict) -> tuple[tuple[str, str, str, int], ...]:
    """Pure data projection for UI drawing: no resources or Blender access."""
    groups = [row["choices"] for row in specification.get("groups", ()) if _matches(row["when"], state)]
    if not groups:
        return (("0", "默认造型", "", 0),)
    count = math.lcm(*(len(group) for group in groups))
    result, seen = [], set()
    for index in range(count):
        choices = [group[index % len(group)] for group in groups]
        token = json.dumps([choice["token"] for choice in choices], sort_keys=True)
        if token in seen:
            continue
        seen.add(token)
        result.append((str(index), " / ".join(dict.fromkeys(choice["label"] for choice in choices)), "原版模型资源中的有效造型", index))
    return tuple(result)


def is_button(identifier):
    return identifier.startswith("minecraft:") and identifier.endswith("_button")


def default_state(identifier: str, options=None) -> dict:
    options = schema(identifier) if options is None else options
    preferred = {
        "facing": "north",
        "axis": "y",
        "half": "lower",
        "type": "single",
        "shape": "straight",
        "part": "foot",
        "hinge": "left",
        "rotation": "0",
        "age": "0",
        "level": "0",
        "delay": "1",
        "sculk_sensor_phase": "inactive",
        "layers": "1",
        "candles": "1",
        "eggs": "1",
        "pickles": "1",
        "distance": "7",
        "copper_golem_pose": "standing",
    }
    if is_button(identifier):
        preferred["face"] = "floor"
    if "banner_mode" in options:
        preferred["banner_mode"] = "ominous" if identifier == OMINOUS_BANNER else "custom"
        preferred["banner_base"] = item_identifier(identifier).split(":")[-1].removesuffix("_banner")
        preferred["banner_layers"] = "0"
        for i in range(1, 7):
            preferred[f"banner_pattern_{i}"] = "stripe_bottom"
            preferred[f"banner_dye_{i}"] = "black"
    result = {}
    for key, values in options.items():
        requested = preferred.get(key, "false")
        result[key] = requested if requested in values else values[0]
    if identifier.split(":")[-1].endswith("shulker_box") and "facing" in result:
        result["facing"] = "up"
    if identifier == "minecraft:end_rod" and "facing" in result:
        result["facing"] = "up"
    if identifier.split(":")[-1].endswith("chest") and "facing" in result:
        result["facing"] = "south"
    return result


def plan(
    identifier: str,
    *,
    state: dict | None = None,
    shape: int = 0,
    special: bool = False,
    complete: bool = True,
    context: str = "world",
) -> tuple[list[dict], dict]:
    """Return model descriptors and normalized state, with no Blender side effects."""
    if not isinstance(identifier, str) or not identifier:
        raise ValueError("请选择资产")
    if identifier in PORTALS:
        return plan("minecraft:end_portal_frame" if ":end_" in identifier else "minecraft:obsidian", context=context)
    if identifier == "blockloom:mining_block":
        return plan("minecraft:stone", context=context)
    options = schema(identifier)
    normalized = default_state(identifier, options)
    for key, value in (state or {}).items():
        # Older imports stored fire's five face flags on soul fire, whose
        # multipart model has no conditional faces.
        if identifier == "minecraft:soul_fire" and key in {"north","east","south","west","up"} and value in ("false","true"):
            continue
        if key not in options or str(value) not in options[key]:
            raise ValueError(f"方块状态无效：{key}={value}")
        normalized[key] = str(value)
    if context == "world" and identifier in {"minecraft:pitcher_crop", "pitcher_crop"} and int(normalized["age"]) < 3:
        # The upper models for young plants are empty particle definitions.
        # Avoid falling through to the inventory pod in their place.
        normalized["half"] = "lower"
        complete = False
    if context == "world" and complete and set(options.get("half", ())) == {"lower", "upper"}:
        normalized["half"] = "lower"
        lower, _ = plan(
            identifier,
            state={**normalized, "half": "lower"},
            shape=shape,
            special=special,
            complete=False,
        )
        upper, _ = plan(
            identifier,
            state={**normalized, "half": "upper"},
            shape=shape,
            special=special,
            complete=False,
        )
        return (
            [{**part, "_oxal_structure_part": "lower"} for part in lower]
            + [
                {**part, "_oxal_offset": [0, 1, 0], "_oxal_structure_part": "upper"}
                for part in upper
            ]
        ), normalized
    if context == "world" and complete and set(options.get("part", ())) == {"head", "foot"}:
        normalized["part"] = "foot"
        foot, _ = plan(
            identifier,
            state={**normalized, "part": "foot"},
            shape=shape,
            special=special,
            complete=False,
        )
        head, _ = plan(
            identifier,
            state={**normalized, "part": "head"},
            shape=shape,
            special=special,
            complete=False,
        )
        offset = {
            "north": [0, 0, -1],
            "south": [0, 0, 1],
            "east": [1, 0, 0],
            "west": [-1, 0, 0],
        }.get(str(normalized.get("facing", "north")), [0, 0, -1])
        return (
            [{**part, "_oxal_structure_part": "foot"} for part in foot]
            + [
                {**part, "_oxal_offset": offset, "_oxal_structure_part": "head"}
                for part in head
            ]
        ), normalized
    block_path = resource(identifier, "blockstates")
    if context == "world" and block_path.is_file():
        block = read(block_path)
        descriptors = []
        for key, choice in block.get("variants", {}).items():
            condition = dict(
                pair.split("=", 1) for pair in key.split(",") if "=" in pair
            )
            if _matches(condition, normalized):
                descriptors.append(
                    choice[shape % len(choice)] if isinstance(choice, list) else choice
                )
        for part in block.get("multipart", []):
            if _matches(part.get("when", {}), normalized):
                choice = part["apply"]
                descriptors.append(
                    choice[shape % len(choice)] if isinstance(choice, list) else choice
                )
        if not descriptors and identifier.endswith("_wall"):
            # An isolated wall is one post, never the inventory cross-section.
            # Keep its old state index distinct from an explicitly raised post.
            post = next(p for p in block["multipart"] if p["when"] == {"up": "true"})
            descriptors.append({**post["apply"], "_oxal_isolated_post": True})
        if descriptors and any(
            model(desc["model"]).get("elements") for desc in descriptors
        ):
            return descriptors, normalized
    node = read(resource(item_identifier(identifier), "items"))["model"]
    return item_nodes(
        node,
        context=("firstperson_righthand" if special else "fixed") if context == "world" else context,
        selection=shape,
        state=normalized,
    ), normalized


def preview_path(identifier: str) -> Path | None:
    """Resolve a texture for an explicitly requested catalog refresh."""
    if identifier == "minecraft:bell":
        # The baked block preview only shows the support, without the entity.
        return resource("minecraft:item/bell", "textures", ".png")
    for suffix in (".webp", ".png"):
        baked = ROOT / "preview" / (identifier.replace(":", "_") + suffix)
        if baked.is_file():
            return baked
    try:
        descriptors, _ = plan(identifier)
        for desc in descriptors:
            if desc.get("type", "").endswith(":special"):
                continue
            data = model(desc["model"])
            textures = data.get("textures", {})
            for key in ("layer0", "all", "side", "front", "particle", *textures):
                if key in textures:
                    path = resource(
                        texture(textures[key], textures), "textures", ".png"
                    )
                    if path.is_file():
                        return path
    except (OSError, KeyError, ValueError, TypeError):
        return None
    return None
