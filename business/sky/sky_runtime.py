"""On-demand sky resources. Only explicit sky commands may change the graph."""

from contextlib import ExitStack, contextmanager, suppress

from ...core.runtime import ensure_mutation_allowed
from ...util.ownership import require_owned
from ...util.resources import INSTANCE, VERSION, resolve_view_layer
from . import (
    sky_beams,
    sky_cloud_styles,
    sky_fog_switch,
    sky_idle,
    sky_inputs,
    sky_repair,
    sky_schema,
    sky_stars,
    sky_state,
)

_POLICY = "oxal_sky_resource_policy"
_LIVE = "NATIVE"
_MANAGED = "ON_DEMAND"
SWITCHES = (
    "auto_time", "cloud_moving", "aurora_motion", "aurora_enabled", "aurora_beams",
    "stars_enabled", "milky_way_enabled", "fog_enabled", "tyndall_enabled",
)
_ENUMS = {"aurora_motion": {"0", "1", "2"}, "aurora_pattern": {"0", "1", "2", "3"}}
_VARIANTS = {"policy", "preset_keyframes", "aurora_flow_enabled", *_ENUMS, *SWITCHES}


def managed(root):
    return root is not None and root.get(_POLICY) == _MANAGED


def available(root, controller):
    """Old scenes keep their native graph until the user explicitly opts in."""
    from . import sky

    return (root is not None and root.get(VERSION) == sky.RESOURCE_VERSION
            and controller is not None and sky_schema.is_grouped_controller(controller)
            and sky_schema.param_native(controller, "aurora_beams") in controller)


def _animated(scene):
    paths = sky_inputs.animated_flow_paths(scene)
    if not paths:
        return False
    keys = (*SWITCHES, "preset_keyframes", "preset_slot", "filled", "aurora_pattern", "aurora_flow_enabled")
    return any(sky_inputs.path(k, i) in paths for k in keys for i in (None, *range(sky_state.SLOT_COUNT)))


def _restore_field(root, name, value):
    if value is None:
        if name in root:
            del root[name]
    else:
        root[name] = value


def _adopt(scene, root, controller, stack):
    """Compare old data with the isolated library only on explicit opt-in."""
    from . import sky

    if sky.cloud_view_needs_upgrade(root):
        raise ValueError("请先升级旧版天空再使用按需加载")
    clip = sky_repair._cloud_clip_group(root)
    require_owned(root, (clip,))
    with sky.AppendTransaction(sky.SkyTool().asset_path) as tx:
        source, worlds, _ = tx.append_bundle(sky.COLLECTION_NAME, worlds=(sky.WORLD_NAME,))
        # Use the same layout pass as the original append before comparing positions.
        tx.prepare_commit()
        world = worlds[sky.WORLD_NAME]
        source[sky.WORLD_REFERENCE] = world
        original = sky.controller_for(source)
        sun, _, moon = sky_repair._orbit_lights(source, sky_repair.initial_roles(source, original))
        sky_cloud_styles.adopt(scene, root, controller, source, (original, sun, moon), stack)
        # Keep unverifiable legacy components on their complete native graphs.
        with suppress(KeyError, TypeError, ValueError, AttributeError):
            sky_beams.adopt_curtain(scene, root, controller, source, original, stack)
        with suppress(KeyError, TypeError, ValueError, AttributeError):
            sky_stars.adopt(scene, root, controller, world, stack)
    for name, value in ((sky_repair.CLIP_REFERENCE, clip), (sky_repair.CLIP_UID, clip[sky_repair.DATA_UID])):
        stack.callback(_restore_field, root, name, root.get(name))
        root[name] = value


def _transition(scene, root, controller, stack, *, fresh=None):
    """Retire only proven private IDs. Reverse completed steps on any later failure."""
    v = getattr(scene, sky_state.VALUES)
    live = not managed(root) or v.preset_keyframes
    if not live and _animated(scene):
        root[_POLICY] = _LIVE
        live = True
    if not live and fresh is None:
        sky_idle.require_switch_sources(scene, controller, (*SWITCHES, "aurora_pattern", "aurora_flow_enabled"))
    sky_idle.sync(scene, root, controller, stack, dynamic=live)
    curtain = live or v.aurora_enabled
    beams = live or (curtain and (v.aurora_flow_enabled if v.aurora_pattern == 4 else v.aurora_beams))
    refs = scene, root, controller

    def switch(op, present, target, *args):
        if present != target:
            op(*refs, *args, enabled=target, fresh=fresh)
            if fresh is None:
                stack.callback(op, *refs, *args, enabled=present)

    # The two surfaces share a clip group and a driver target on the main shader.
    if curtain:
        switch(sky_beams.sync_curtain, sky_beams.curtain_present(root), True)
    # Restore before retirement so rollback can reapply the bypass to the reloaded IDs.
    if sky_beams.curtain_present(root):
        warp = not curtain or live or v.aurora_pattern not in (0, 1)
        switch(sky_beams.sync_warp, sky_beams.warp_enabled(root), warp)
    switch(sky_beams.sync, sky_beams.present(root), beams)
    if not curtain:
        switch(sky_beams.sync_curtain, sky_beams.curtain_present(root), False)
    for key in ("fog_enabled", "tyndall_enabled"):
        switch(sky_fog_switch.sync, sky_fog_switch.present(root, key), live or getattr(v, key), key)
    previous = sky_stars.mode(root)
    adaptive = sky_stars.adaptive(root)
    if sky_stars.sync(*refs, enabled=live or v.stars_enabled, milky=live or v.milky_way_enabled,
                      optimize=not live) and fresh is None:
        stack.callback(sky_stars.sync, *refs, enabled=previous != "OFF", milky=previous == "FULL",
                       optimize=adaptive)
    controller.update_tag()


@contextmanager
def reconcile(scene, *, native=None, fresh=None):
    """Join an explicit load, preset, slot or switch operation to its rollback."""
    from . import sky

    ensure_mutation_allowed()
    root = sky.root_for(scene)
    if root is None or (native is None and _POLICY not in root and fresh is None):
        yield
        return
    controller = sky.controller_for(root)
    if not available(root, controller):
        raise ValueError("请先升级旧版天空")
    require_owned(root, (root, controller))
    if fresh is not None:
        clip = sky_repair._cloud_clip_group(root)
        root[sky_repair.CLIP_REFERENCE] = clip
        root[sky_repair.CLIP_UID] = clip[sky_repair.DATA_UID]
        sky_beams.stamp(root, controller)
        sky_fog_switch.stamp(root, controller)
        sky_stars.stamp(root, controller)
        from . import sky_material_stream

        # The append transaction owns these new IDs. A switch below may retire
        # entire branches, so never retain callbacks to their sockets past here.
        with ExitStack() as changes:
            sky_material_stream.install(root, controller, changes)
            changes.pop_all()
        native = False
    with ExitStack() as stack:
        stack.callback(_restore_field, root, _POLICY, root.get(_POLICY))
        if native is False and fresh is None and sky_repair.CLIP_UID not in root:
            _adopt(scene, root, controller, stack)
        if native is not None:
            root[_POLICY] = _LIVE if native else _MANAGED
        _transition(scene, root, controller, stack, fresh=fresh)
        finish_styles = sky_cloud_styles.sync(scene, root, controller, stack, fresh=fresh)
        yield
        finish_styles()
        if fresh is not None:
            fresh.owned = {root, *sky.owned_ids(root)}
        stack.pop_all()


def request(scene, intent):
    """Freeze identity, switch state and desired value before the command enters Undo."""
    from . import sky

    root = sky.root_for(scene)
    if root is None or not available(root, sky.controller_for(root)):
        raise ValueError("请先加载或升级天空")
    key, _, setting = intent.partition("/")
    if key not in _VARIANTS or setting not in _ENUMS.get(key, {"", "0", "1"} if key == "policy" else {""}):
        raise ValueError("未知天空资源开关")
    v = getattr(scene, sky_state.VALUES)
    if key not in {"policy", "preset_keyframes"} and (not managed(root) or v.preset_keyframes):
        raise ValueError("当前已保留完整资源，请直接在天空面板中切换特效或为开关插帧。")
    before = managed(root) if key == "policy" else getattr(v, key)
    if key == "policy" and setting:
        value = setting == "1"
    else:
        value = int(setting) if key in _ENUMS else not before
    return {"intent": intent, "key": key, "instance": root[INSTANCE], "before": before, "value": value}


def execute(scene, options):
    ensure_mutation_allowed()
    plan = options.get("snapshot")
    if not isinstance(plan, dict) or not isinstance(plan.get("intent"), str) or plan != request(scene, plan["intent"]):
        raise ValueError("天空或开关已改变，请重新操作")
    key, value = plan["key"], plan["value"]
    v = getattr(scene, sky_state.VALUES)
    if key == "policy" and value and _animated(scene):
        raise ValueError("已有天空开关动画，保留完整资源。请先移除相应动画再切换")
    saved = sky_state.capture_inputs(scene)
    try:
        if key != "policy":
            setattr(v, key, value)
        with reconcile(scene, native=not value if key == "policy" else None):
            resolve_view_layer(scene).update()
    except Exception:
        sky_state.restore_inputs(scene, saved)
        raise
    if key == "policy":
        return "已启用按需加载" if value else "已恢复完整资源，可为开关设置关键帧"
    if key in _ENUMS:
        return "极光运动已切换"
    label = sky_schema.PARAMETERS[key][0] if key in sky_schema.PARAMETERS else "保存值自动切换"
    return ("已启用" if value else "已关闭") + label.removeprefix("启用").removesuffix("开关")
