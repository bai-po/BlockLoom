"""Asset capability registration and explicit presentation publication."""

import json
from functools import partial
from typing import Any, cast

import bpy
import bpy.utils.previews
from bpy.types import Scene

from ..business.asset import assets as tool
from ..core.commands import CommandEndpoint
from ..core.runtime import ensure_mutation_allowed, get_bus, mutation_allowed
from ..util.resources import prepare_creation_options, resolve_scene

_previews = None
_PREVIEW_TOPIC = "assets.restore_thumbnail"
_preview_requests: dict[str, str] = {}
_unavailable_previews: set[str] = set()


def execute(scene_uid, options):
    """Prepare finite named choices at the explicit Tool boundary, never draw."""
    ensure_mutation_allowed()
    from ..business.asset import asset_catalog as catalog
    default_shape = 0
    identifier = options.get("identifier", "")
    if options.get("action") == "REBUILD":
        root = tool.find_root(resolve_scene(scene_uid), options.get("instance", ""))
        identifier = root[tool.IDENTIFIER]
        default_shape = root.get("oxal_mc_studio_shape", 0)
    if options.get("action") in {"IMPORT", "REBUILD"} and identifier and not identifier.startswith("image:"):
        shape = options.get("shape", default_shape)
        values = options.get("state") or catalog.default_state(identifier)
        choices = catalog.shape_items(catalog.shape_schema(identifier), values)
        if isinstance(shape, bool) or not isinstance(shape, int) or str(shape) not in {choice[0] for choice in choices}:
            raise ValueError("造型不是当前方块状态的有效选项，请重新选择")
    result: Any = tool.execute(scene_uid, options)
    if isinstance(result, dict) and "catalog" in result:
        for row in result["catalog"]:
            row["shape_schema"] = catalog.shape_schema(row["identifier"])
        if "catalog_query" in options:
            result["catalog_query"] = options["catalog_query"]
            result["selected_identifier"] = options.get("selected_identifier", "")
    if isinstance(result, dict) and options.get("action") in {"READ_VARIANT", "IMPORT", "REBUILD", "REPAIR"}:
        instance = result.get("instance_id") or options.get("instance", "")
        root = tool.find_root(resolve_scene(scene_uid), instance)
        identifier = root[tool.IDENTIFIER]
        if identifier.startswith("minecraft:") or identifier == catalog.OMINOUS_BANNER:
            if "variants" not in result:
                result.update(tool.read_variant(root))
            result["shape_schema"] = catalog.shape_schema(identifier)
    return result


class AssetEndpoint(CommandEndpoint):
    def submit(self,scene_uid,options):
        ensure_mutation_allowed()
        if options.get("action") in {"IMPORT","IMAGE","LIGHTNING","CREATURE_IMPORT"}:
            options = prepare_creation_options(options)
        if options.get("action") == "IMPORT" and "particles_window" not in options and options.get("identifier") in {
            "minecraft:"+name for name in ("torch","wall_torch","soul_torch","soul_wall_torch","copper_torch","copper_wall_torch","brewing_stand","spore_blossom","spawner","trial_spawner","sculk_shrieker","sculk_sensor","calibrated_sculk_sensor","redstone_torch","redstone_wall_torch","end_rod","enchanting_table")
        }:
            scene=resolve_scene(scene_uid)
            options={**options,"particles_window":{"start":int(scene.frame_start),"end":int(scene.frame_end),"fps":int(scene.render.fps),"fps_base":float(scene.render.fps_base),
                                                    "seed":195,"rate":1.0,"rate_signature":"","smoke_enabled":1.0,"smoke_signature":""}}
        return super().submit(scene_uid,options)

    def after_apply(self,result):
        ensure_mutation_allowed()
        if not isinstance(result,dict):
            return
        for manager in bpy.data.window_managers:
            state = getattr(manager,"oxal_mc_studio_assets_ui",None)
            if state is None:
                continue
            if "variants" in result:
                from ..ui.assets import publish_variant_editor

                publish_variant_editor(state, result)
            elif "instance_id" in result:
                state.variant_instance = ""
            if "removed" in result:
                state.variant_instance = ""
    def after_execute(self, result):
        ensure_mutation_allowed()
        if not isinstance(result, dict):
            return
        for manager in bpy.data.window_managers:
            state = getattr(manager, "oxal_mc_studio_assets_ui", None)
            if state is None:
                continue
            if "catalog" in result:
                query = result.get("catalog_query")
                if query is not None:
                    scene = cast(Scene | None, bpy.context.scene)
                    if (scene is None or scene.session_uid != query["scene_uid"]
                            or manager.session_uid != query["manager_uid"]
                            or state.catalog_requested != json.dumps(query, sort_keys=True)
                            or state.search != query["search"] or state.category != query["category"]):
                        continue
                from ..ui.assets import publish_potion_items, publish_spawner_items
                publish_potion_items(result.get("potion_presets",()))
                publish_spawner_items(result.get("spawner_entities",()))
                selected = result.get("selected_identifier", "")
                if not selected and 0 <= state.index < len(state.rows):
                    selected = state.rows[state.index].identifier
                with_preview = {item["identifier"] for item in result.get("previews", ())}
                state.rows.clear()
                for item in result["catalog"]:
                    row = state.rows.add()
                    row.identifier = item["identifier"]
                    row.label = item["label"]
                    row.schema_json = json.dumps(item.get("schema", {}))
                    row.defaults_json = json.dumps(item.get("defaults", {}))
                    row.shape_schema_json = json.dumps(item.get("shape_schema", {}))
                    row.mining_supported = item.get("mining_supported", False)
                    row.has_preview = row.identifier in with_preview
                state.index = next((index for index, row in enumerate(state.rows) if row.identifier == selected), 0)
                state.page = int(result.get("page", 0))
                state.pages = int(result.get("pages", 1))
                state.total = int(result.get("total", len(state.rows)))
                state.catalog_loaded = json.dumps([state.search, state.category, state.page], ensure_ascii=False)
                from ..ui.assets import selected_changed

                selected_changed(state, None)
            previews = result.get("previews", [])
            if "preview" in result:
                previews = [*previews, result["preview"]]
            for item in previews:
                _load_preview(item["identifier"], item["path"])
            if "variants" in result:
                from ..ui.assets import publish_variant_editor

                publish_variant_editor(state, result)
            if "skin_owner" in result:
                slots = state.mob_skin_slots
                previous = slots[state.mob_skin_slot].identifier if (
                    state.mob_skin_owner == result["skin_owner"] and 0 <= state.mob_skin_slot < len(slots)
                ) else ""
                state.mob_skin_owner = result["skin_owner"]
                state.mob_skin_recent = result["skin_recent"]
                for target, source, index, selected in (
                    (slots, "skin_slots", "mob_skin_slot", previous),
                    (state.mob_skin_rows, "skin_rows", "mob_skin_index", result["skin_selected"]),
                ):
                    target.clear()
                    setattr(state, index, 0)
                    for i, entry in enumerate(result[source]):
                        row = target.add()
                        row.identifier, row.label = entry["identifier"], entry["label"]
                        row.name = row.label
                        if row.identifier == selected:
                            setattr(state, index, i)
            if "packs" in result:
                state.packs.clear()
                for item in result["packs"]:
                    row = state.packs.add()
                    row.identifier = item["digest"]
                    row.label = item["label"]
                state.pack_index = min(state.pack_index,max(0,len(state.packs)-1))


endpoint = AssetEndpoint("assets.execute", execute, allowed_modes=("OBJECT","POSE"))


def submit(scene_uid, options):
    ensure_mutation_allowed()
    return endpoint.submit(scene_uid, options)


def cached_icon(key):
    """Resolve the session-local ID without loading files in draw code."""
    preview = _previews.get(key) if _previews is not None else None
    return preview.icon_id if preview is not None else 0


def display_icon(key, catalog_kind):
    """Read the icon and queue presentation-only recovery on a cache miss."""
    icon = cached_icon(key)
    if icon or not key or _previews is None or key in _unavailable_previews or not mutation_allowed():
        return icon
    try:
        bus = get_bus()
        request = _preview_requests.get(key)
        if request is None or not bus.is_pending(request):
            _preview_requests[key] = bus.send(
                _PREVIEW_TOPIC, payload={"key": key, "catalog": catalog_kind},
                on_result=partial(_preview_reply, key))
    except RuntimeError:
        # A later draw can retry if the shared queue was full or shutting down.
        pass
    return 0


def _preview_reply(key, reply):
    if _preview_requests.get(key) == reply.request_id:
        _preview_requests.pop(key, None)


def _restore_thumbnail(message):
    ensure_mutation_allowed()
    key = message.payload["key"]
    if _previews is None or key in _previews:
        return
    try:
        match message.payload["catalog"]:
            case "creatures":
                load_creature_icon(key)
            case "particles":
                load_particle_icon(key)
            case _:
                from ..business.asset.asset_catalog import preview_path

                path = preview_path(key)
                if path is not None:
                    _load_preview(key, path)
    finally:
        if key not in _previews:
            _unavailable_previews.add(key)


def _load_preview(key, path):
    if _previews is None or key in _previews:
        return
    try:
        preview = _previews.load(key, str(path), "IMAGE")
        if not all(preview.icon_size):
            del _previews[key]
    except (OSError, RuntimeError, ValueError, KeyError):
        if key in _previews:
            del _previews[key]
    if key in _previews:
        _unavailable_previews.discard(key)
    else:
        _unavailable_previews.add(key)


def load_particle_icon(identifier):
    from ..business.asset import asset_catalog as catalog

    if _previews is None:
        return 0
    if identifier not in _previews:
        if identifier.startswith("minecraft:"):
            path = catalog.preview_path(identifier)
        else:
            record = next(e for e in catalog.read(catalog.ROOT / "effect_catalog.json")["entries"]
                          if e["identifier"] == identifier)
            path = (catalog.ROOT / record["icon"] if "icon" in record else
                    catalog.resource("minecraft:" + record["preview"], "textures", ".png"))
        if path and path.is_file():
            _load_preview(identifier, path)


def load_creature_icon(name):
    from ..business.asset.creatures import icon_path

    if _previews is not None and name not in _previews:
        _load_preview(name, icon_path(name))


def register():
    global _previews
    _previews = bpy.utils.previews.new()
    try:
        bus = get_bus()
        bus.register(_PREVIEW_TOPIC, _restore_thumbnail)
        try:
            endpoint.register()
        except Exception:
            bus.unregister(_PREVIEW_TOPIC)
            raise
    except Exception:
        bpy.utils.previews.remove(_previews)
        _previews = None
        raise


def unregister():
    global _previews
    endpoint.unregister()
    get_bus().unregister(_PREVIEW_TOPIC)
    _preview_requests.clear()
    _unavailable_previews.clear()
    if _previews is not None:
        bpy.utils.previews.remove(_previews)
        _previews = None
