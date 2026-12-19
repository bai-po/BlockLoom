"""Decouple aurora drift and the day/night envelope without advancing the sky."""

from ...util.ownership import require_no_external_users, require_owned
from . import sky_schema

REVISION = "oxal_sky_aurora_motion_revision"
MOTION = "极光运动时间"
VISIBILITY = "极光显隐时间"


def needs_upgrade(root):
    from . import sky_repair

    carrier = sky_repair._aurora_carrier(root)
    return carrier is not None and REVISION not in carrier[1].active_material


def add_clocks(controller, stack):
    """One native frame calculation for both axes. No Python playback callback."""
    from . import sky, sky_repair

    common = [
        ("t", controller, sky_schema.native_path(controller, "计算时间")),
        ("mode", controller, sky_schema.param_path(controller, "aurora_motion")),
    ]
    for name, expression, extra in (
        (MOTION, "t if mode==0 else (phase/15 + ((frame-1)*24/max(period,1) if mode==1 else 0))%24",
         (("phase", "aurora_phase"), ("period", "aurora_period"))),
        # Midnight gives the original fade curve full intensity. The master
        # switch, strength, brightness and distance still apply in every mode.
        (VISIBILITY, "t if mode==0 or follow else 0", (("follow", "aurora_follow_day"),)),
    ):
        native = sky_schema.native_name(controller, name)
        path = sky_schema.native_path(controller, name)
        sky_repair._no_animation(controller, {path})
        if native in controller or sky_repair.curve(controller, path) is not None:
            raise ValueError(f"已有同名极光时间或驱动，保留原工程：{native}")
        controller[native] = 0.0
        stack.callback(controller.__delitem__, native)
        variables = [*common, *((var, controller, sky_schema.param_path(controller, key)) for var, key in extra)]
        stack.callback(controller.driver_remove, path)
        if not sky._driver(controller, path, expression, variables).driver.is_simple_expression:
            raise ValueError("极光时间驱动无法原生求值")


def _channels(obj):
    """Only the five released single-property bindings may be retargeted."""
    tree = obj.active_material.node_tree
    visible = (("en", "aurora_enabled"), ("st", "aurora_strength"),
               ("br", "aurora_brightness"), ("s0", "aurora_fade"))
    for path in ("hide_viewport", "hide_render"):
        yield obj, path, VISIBILITY, "not (en and st > 0.001 and br > 0.001 and abs(t - 12.0) > (s0 - 12.0))", visible

    def output(label):
        node = tree.nodes.get("OXAL极光·" + label)
        if not node or node.type != "VALUE" or node.mute or not node.outputs[0].is_linked:
            raise ValueError(f"极光{label}节点已更改，保留原工程")
        return node.outputs[0].path_from_id("default_value")

    yield (tree, output("可见度"), VISIBILITY,
           "en*st*br*(1-cos(pi*max(0,min(1,(abs(t-12)-(s0-12))/min(max(du,.05),24-s0)))))/2",
           (*visible, ("du", "aurora_transition")))
    for axis, func, factor in (("X", "cos", "0.3719"), ("Y", "sin", "0.6183")):
        yield (tree, output("漂移" + axis), MOTION,
               f"{func}(t*0.261799388)*0.11*spd + ((sd+44)*{factor})%1.0",
               (("spd", "aurora_speed"), ("sd", "aurora_seed")))


def plan(root, controller, *, scene):
    """Verify ownership and the old generated bindings before writing any input."""
    from . import sky, sky_repair

    carrier = sky_repair._aurora_carrier(root)
    if not carrier:
        raise ValueError("极光承载面不唯一，保留原工程")
    collection, obj = carrier
    material = obj.active_material
    if not material.node_tree or REVISION in material:
        raise ValueError("极光材质缺失或已有运动标记，保留原工程")
    if scene is not None:
        members = (controller, collection, obj, obj.data, material)
        require_owned(root, (root, *members))
        require_no_external_users(scene, root, members)
        if any(item.library or item.override_library for item in (root, *members)):
            raise ValueError("极光含链接或外部覆盖，保留原工程")

    bindings = []
    for owner, path, clock, expression, inputs in _channels(obj):
        sky_repair._no_animation(owner, {path})
        variables = [("t", controller, sky_schema.native_path(controller, "计算时间"))]
        variables.extend((var, controller, sky_schema.param_path(controller, key)) for var, key in inputs)
        native = sky._native_expression(expression)
        curve = sky_repair.curve(owner, path)
        if not curve or not any(sky_repair.matches(owner, path, expr, variables) for expr in {expression, native}):
            raise ValueError(f"极光驱动已自定义，保留原工程：{path}")
        bindings.append((curve.driver, clock, native))

    return material, bindings


def connect(controller, material, bindings, stack):
    """Preserve the original shader, drift radius, seed, fades and F-curves."""
    add_clocks(controller, stack)
    for driver, clock, native in bindings:
        target = driver.variables["t"].targets[0]
        stack.callback(setattr, target, "data_path", target.data_path)
        target.data_path = sky_schema.native_path(controller, clock)
        if "%" in driver.expression:
            stack.callback(setattr, driver, "expression", driver.expression)
            driver.expression = native
    material[REVISION] = 1
    stack.callback(material.__delitem__, REVISION)
