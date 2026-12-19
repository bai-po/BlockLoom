"""Specialize managed sky clocks only inside explicit, undoable sky commands."""

from contextlib import ExitStack

from ...core.runtime import ensure_mutation_allowed
from ...util.ownership import require_no_external_users, require_owned
from ...util.resources import VERSION
from . import sky_contracts, sky_inputs, sky_repair, sky_schema, sky_state
from .sky_schema import native_path, param_path

_SLOT = '["oxal_mc_studio_selected_slot"]'
_KEYS = ("auto_time", "cloud_moving", "aurora_motion")
_CLOCKS = {
    "auto_time": (
        "计算时间",
        "(start+(frame-first)/max(rate,1))%24 if auto else time%24",
        "time%24",
        (("start", "起始时间"), ("first", None), ("rate", "每小时帧数"),
         ("auto", "自动时间"), ("time", "时间")),
    ),
    "cloud_moving": (
        "云接力原始位移",
        "offset + moving*(frame-start)/max(rate,1)*speed",
        "offset",
        (("offset", "云手动X位移"), ("moving", "云移动启用"), ("rate", "每小时帧数"),
         ("speed", "云移动速度"), ("start", None)),
    ),
    "aurora_motion": (
        "极光运动时间",
        "t if mode==0 else (phase/15 + ((frame-1)*24/max(period,1) if mode==1 else 0))%24",
        "t if mode==0 else (phase/15)%24",
        (("t", "计算时间"), ("mode", "极光运动"), ("phase", "极光相位"),
         ("period", "极光每圈帧数")),
    ),
}


def is_idle(controller, key: str) -> bool:
    """UI hint only. Never use a display-time check to authorize writes."""
    from . import sky

    name, _, idle, _ = _CLOCKS[key]
    animation = controller.animation_data if controller else None
    if animation is None:
        return False
    curve = animation.drivers.find(native_path(controller, name), index=0)
    return curve is not None and curve.driver.expression == sky._native_expression(idle)


def _matches(controller, path, expression, variables):
    curve = sky_repair.curve(controller, path)
    return (
        curve is not None and curve.array_index == 0 and not curve.lock
        and sky_contracts._identity_mapping(curve)
        and curve.driver.expression == expression
        and curve.driver.is_simple_expression
        and all(not getattr(v.targets[0], "use_fallback_value", False) for v in curve.driver.variables)
        and sky_repair.matches(controller, path, expression, variables)
    )


def _slot_matches(scene, controller):
    inputs = [("s", scene, sky_inputs.path("preset_slot")),
              ("e", scene, sky_inputs.path("preset_keyframes"))]
    inputs.extend((f"f{i}", scene, sky_inputs.path("filled", i)) for i in range(10))
    filled = " or ".join(f"(s=={i + 1} and f{i})" for i in range(10))
    return _matches(controller, _SLOT, f"s if e and ({filled}) else 0", inputs)


DIRECT_INPUTS = "oxal_sky_direct_inputs_v1"


def input_spec(scene, controller, key, index=None, *, direct=False):
    """Canonical sources for both scalar and color channels. Keep the light override intact."""
    suffix = "" if index is None else f"[{index}]"
    inputs = [("base", scene, sky_inputs.path(key) + suffix)]
    expression = "base"
    if not direct or key == "cloud_light_auto":
        inputs.append(("s", controller, _SLOT))
        for i in reversed(range(sky_state.SLOT_COUNT)):
            inputs.append((f"v{i}", scene, sky_inputs.path(key, i) + suffix))
            expression = f"v{i} if s=={i + 1} else {expression}"
    if key == "cloud_light_auto":
        inputs.append(("automatic", controller, native_path(controller, "自动时间")))
        expression = f"automatic or ({expression})"
    return expression, inputs


def _switch_matches(scene, controller, key):
    spec = input_spec(scene, controller, key, direct=controller.get(DIRECT_INPUTS) == 1)
    return _matches(controller, param_path(controller, key), *spec)


def _set_inputs(driver, expression, inputs):
    # Keep the F-curve and the base target alive, including during rollback.
    for variable in tuple(driver.variables)[1:]:
        driver.variables.remove(variable)
    for name, owner, path in inputs[1:]:
        variable = driver.variables.new()
        variable.name = name
        variable.type = "SINGLE_PROP"
        target = variable.targets[0]
        target.id_type = owner.id_type
        target.id = owner
        target.data_path = path
    driver.expression = expression


def _sync_inputs(scene, root, controller, stack, *, direct):
    """Specialize only the stock slot multiplexer. Never remove Scene values or keyframes."""
    current = controller.get(DIRECT_INPUTS)
    if (current == 1) == direct or current not in (None, 1):
        return
    if direct and not _slot_matches(scene, controller):
        return
    by_path = {(f.data_path, f.array_index): f for f in controller.animation_data.drivers}
    changes = []
    for key in sky_schema.PARAMETERS:
        if key == "cloud_light_auto" or key in sky_schema.CLOUD_STRUCTURE_KEYS:
            continue
        path = param_path(controller, key)
        for index in (range(3) if key in sky_schema.COLOR_KEYS else (None,)):
            curve = by_path.get((path, index or 0))
            if curve is None:
                continue
            before = input_spec(scene, controller, key, index, direct=not direct)
            if (curve.lock or not sky_contracts._identity_mapping(curve)
                    or curve.driver.expression != before[0]
                    or not curve.driver.is_simple_expression
                    or [v.name for v in curve.driver.variables] != [item[0] for item in before[1]]
                    or any(v.targets[0].use_fallback_value for v in curve.driver.variables)
                    or not sky_repair.matches(controller, path, *before, index=index)):
                if not direct:
                    raise ValueError("天空参数驱动已自定义，未覆盖保存值绑定：" + path)
                return
            changes.append((curve.driver, before, input_spec(scene, controller, key, index, direct=direct)))
    if not changes:
        return
    require_no_external_users(scene, root, (controller,))
    for driver, before, after in changes:
        stack.callback(_set_inputs, driver, *before)
        _set_inputs(driver, *after)
        if driver.expression != after[0] or not driver.is_simple_expression:
            raise ValueError("天空保存值驱动无法原生求值")
    if direct:
        controller[DIRECT_INPUTS] = 1
        stack.callback(controller.__delitem__, DIRECT_INPUTS)
    else:
        del controller[DIRECT_INPUTS]
        stack.callback(controller.__setitem__, DIRECT_INPUTS, 1)


def require_switch_sources(scene, controller, keys):
    """Never retire a branch when its visibility can come from a custom driver."""
    paths = {_SLOT, *(param_path(controller, key) for key in keys)}
    sky_repair._no_animation(controller, paths)
    if not _slot_matches(scene, controller) or not all(_switch_matches(scene, controller, k) for k in keys):
        raise ValueError("天空开关或保存值使用了自定义驱动。请选择「完整加载」以保留相关资源。")


def _eligible_keys(scene, controller):
    # Read persistent inputs before depsgraph evaluation. The controller may
    # still contain values from the preceding preset or even the source file.
    if scene.get(sky_inputs.key("preset_keyframes"), True) or not _slot_matches(scene, controller):
        return set()
    animated = sky_inputs.animated_flow_paths(scene)
    selection = {sky_inputs.path("preset_slot"), sky_inputs.path("preset_keyframes")}
    selection.update(sky_inputs.path("filled", i) for i in range(10))
    if animated & selection:
        return set()
    try:
        sky_repair._no_animation(controller, {_SLOT, *(param_path(controller, key) for key in _KEYS)})
    except ValueError:
        # An Action or NLA strip on the controller can override any switch.
        return set()
    result = set()
    for key in _KEYS:
        if any(sky_inputs.path(key, i) in animated for i in (None, *range(10))):
            continue
        if _switch_matches(scene, controller, key):
            result.add(key)
    return result


def requires_dynamic(scene, controller, key: str) -> bool:
    """Command-time animation preflight only. Use is_idle for drawing."""
    return key not in _eligible_keys(scene, controller)


def sync(scene, root, controller, stack: ExitStack, *, dynamic: bool = False) -> int:
    """Reconcile after input writes and ownership sealing, before view-layer update.

    Pass dynamic=True before allowing native switch animation. No playback
    callbacks are installed. The caller commits the entire command together.
    """
    from . import sky

    ensure_mutation_allowed()
    if root.get(VERSION) != sky.RESOURCE_VERSION or not sky_schema.is_grouped_controller(controller):
        return 0
    if sky.root_for(scene) != root or sky.controller_for(root) != controller:
        raise ValueError("天空控制器归属不匹配，未切换时间驱动")
    require_owned(root, (root, controller))
    eligible = set() if dynamic else _eligible_keys(scene, controller)
    idle = {key for key in eligible if scene.get(sky_inputs.key(key)) in
            ((0, 2) if key == "aurora_motion" else (0,))}
    # Keep the user's motion choice. A disabled layer must not keep its
    # former animation running. MASTER and motion commands restore it.
    if "cloud_moving" in eligible and not controller[sky_schema.param_native(controller, "cloud_enabled")]:
        idle.add("cloud_moving")
    if "aurora_motion" in eligible and (
        not scene.get(sky_inputs.key("aurora_enabled"), True)
        or scene.get(sky_inputs.key("aurora_pattern"), 1) == 0
    ):
        idle.add("aurora_motion")
    updates = []
    for key, (name, full, short, fields) in _CLOCKS.items():
        path = native_path(controller, name)
        full, short = sky._native_expression(full), sky._native_expression(short)
        target, previous = (short, full) if key in idle else (full, short)
        variables = [(var, controller, native_path(controller, field)) if field else
                     (var, scene, "frame_start") for var, field in fields]
        curve = sky_repair.curve(controller, path)
        if curve is None or curve.driver.expression != previous:
            continue
        if not _matches(controller, path, previous, variables):
            if previous == short:
                raise ValueError("静态天空时间驱动已被修改，无法自动恢复：" + name)
            continue
        sky_repair._no_animation(controller, {path})
        updates.append((curve.driver, previous, target))
    if updates:
        require_no_external_users(scene, root, (controller,))
    for driver, previous, target in updates:
        stack.callback(setattr, driver, "expression", previous)
        driver.expression = target
        if driver.expression != target or not driver.is_simple_expression:
            raise ValueError("天空时间表达式无法原生求值")
    _sync_inputs(scene, root, controller, stack, direct=not dynamic)
    return len(updates)
