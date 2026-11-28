"""Native transforms for the two Java vibration sheets and the receiver cycle."""

import math
from typing import Any, cast

import bpy
from mathutils import Matrix

from .asset_effects import native
from .asset_playback import retarget


def orient(tx, obj, root):
    mesh = cast(bpy.types.Mesh, obj.data)
    mesh.transform(Matrix.Rotation(math.pi / 2, 4, "X"))
    group = tx.track(bpy.data.node_groups.new("振动波 · 双面传播", "GeometryNodeTree"))
    for direction in ("INPUT", "OUTPUT"):
        group.interface.new_socket(
            name="Geometry", in_out=direction, socket_type="NodeSocketGeometry"
        )
    nodes = cast(Any, group.nodes)
    link = group.links.new
    source, output = nodes.new("NodeGroupInput"), nodes.new("NodeGroupOutput")
    join = nodes.new("GeometryNodeJoinGeometry")
    coords = [(n, "内部粒子目标" + str(i)) for i, n in enumerate("xyz")]

    def rotate(geometry, axis, expression, variables):
        transform = nodes.new("GeometryNodeTransform")
        link(geometry, transform.inputs["Geometry"])
        native(
            transform.inputs["Rotation"],
            "default_value",
            expression,
            root,
            variables,
            axis,
        )
        return transform.outputs["Geometry"]

    # Java composes Y-X-Y rotations. Its vertical Y is Blender Z.
    roll = nodes.new("GeometryNodeTransform")
    link(source.outputs["Geometry"], roll.inputs["Geometry"])
    curve = native(
        roll.inputs["Rotation"],
        "default_value",
        "2*sin((age*duration*20-2*pi)*.05)",
        root,
        [("duration", "振动飞行时长")],
        2,
    )
    variable = curve.driver.variables.new()
    variable.name = "age"
    variable.targets[0].id = obj
    variable.targets[0].data_path = '["age"]'
    for back in (False, True):
        pitch = "atan2(z-.5,sqrt(x*x+y*y))+pi/2"
        plane = rotate(
            roll.outputs["Geometry"], 0, pitch if back else f"-({pitch})", coords
        )
        oriented = rotate(plane, 2, "atan2(x,-y)" + ("-pi" if back else ""), coords)
        link(oriented, join.inputs["Geometry"])
    link(join.outputs["Geometry"], output.inputs["Geometry"])
    cast(
        bpy.types.NodesModifier, obj.modifiers.new("振动波原生双面", "NODES")
    ).node_group = group


def setup_cycle(root, short, clock):
    active_time = 0.5 if short == "calibrated_sculk_sensor" else 1.5
    radius = 16 if short == "calibrated_sculk_sensor" else 8
    root["振动范围内"] = 1.0
    native(
        root,
        '["振动范围内"]',
        f"x*x+y*y+(z-.5)**2<={radius**2}",
        root,
        [(n, "内部粒子目标" + str(i)) for i, n in enumerate("xyz")],
    )
    root["振动周期位置"] = 0.0
    curve = native(
        root,
        '["振动周期位置"]',
        f"frame%max(period,duration+{active_time}+.5)",
        root,
        [("duration", "振动飞行时长"), ("period", "oxal_mc_studio_particle_period")],
    )
    retarget(curve, clock)


def bind_phase(root, channel, values, short, clock):
    """A manual phase rail remains available when the loop is stopped."""
    curve = root.animation_data.drivers.find('["' + channel + '"]')
    if curve is None:
        raise ValueError("感测阶段没有原生驱动")
    active_time = 0.5 if short == "calibrated_sculk_sensor" else 1.5
    inactive, active, cooldown = (
        values.index(s) for s in ("inactive", "active", "cooldown")
    )
    curve.driver.expression = (
        f"v if not loop else ({inactive} if not (inside and window) or t<d else "
        f"{active} if t<d+{active_time} else {cooldown} if t<d+{active_time}+.5 else {inactive})"
    )
    for name, owner, key in (
        ("loop", root, "oxal_mc_studio_particle_loop"),
        ("inside", root, "振动范围内"),
        ("t", root, "振动周期位置"),
        ("d", root, "振动飞行时长"),
        ("window", clock, "时间窗有效"),
    ):
        variable = curve.driver.variables.new()
        variable.name = name
        variable.targets[0].id = owner
        variable.targets[0].data_path = '["' + key + '"]'
