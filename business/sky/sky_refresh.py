"""Refresh the Eevee environment on lighting changes, never quantize the camera sky."""

from dataclasses import dataclass, field
from math import dist
from typing import Any

import bpy
from bpy.app.handlers import persistent

from ...core.runtime import mutation_allowed

REVISION = "oxal_sky_world_playback"
CONTROLLER = "oxal_sky_input"
CLOCK = "oxal_sky_world_clock"
CHANNELS = tuple(f"99·{i}_World" for i in range(24, 31))


@dataclass(frozen=True)
class _Sample:
    frame: int = field(compare=False)
    time: float
    flags: tuple
    ambient: float
    stars: float
    sine: float
    sun: float
    moon: float
    saturation: float
    phase: float
    tint: tuple
    vector: tuple


@dataclass
class _History:
    captured: _Sample
    last: _Sample
    direction: int


_history: dict[tuple[int, int], _History] = {}


def _sample(scene, world):
    obj = world.get(CONTROLLER)
    if not isinstance(obj, bpy.types.Object):
        return None
    try:
        flags, light, strength, blend, tint, vector, _ = (obj[k] for k in CHANNELS)
        return _Sample(
            scene.frame_current,
            float(obj[world[CLOCK]]),
            tuple(flags),
            light[0],
            light[1],
            light[2],
            strength[0],
            strength[2],
            blend[1],
            blend[2],
            tuple(tint[:3]),
            tuple(vector),
        )
    except (KeyError, TypeError, IndexError, ValueError):
        # A damaged or partially removed sky must not interrupt other scenes.
        return None


def _due(a: _Sample, b: _Sample) -> bool:
    """Bound error in sky hours, angular movement, light/color and elapsed frames."""
    if a.flags != b.flags or abs(a.saturation - b.saturation) >= 0.012:
        return True
    if max(abs(x - y) for x, y in zip(a.tint, b.tint)) >= 0.025:
        return True
    elapsed = abs(b.frame - a.frame)
    hours = abs(a.time - b.time)
    phase = abs(a.phase - b.phase)
    sun = abs(a.sun - b.sun)
    moon = abs(a.moon - b.moon)
    ambient = abs(a.ambient - b.ambient)
    elevation = min(abs(a.sine), abs(b.sine))
    fading = any(0.00005 < p < 0.99995 for p in (a.phase, b.phase))
    if fading and elevation >= 0.14 and a.sine * b.sine > 0:
        # Allow a little more lag away from the bright band at the horizon.
        step, energy, blend, frames, radius = (
            (0.44, 0.023, 0.058, 10, 0.525)
            if elevation >= 0.28
            else (0.30, 0.0145, 0.036, 8, 0.335)
        )
        return (
            hours >= step
            or elapsed >= frames
            or ambient >= energy
            or sun >= 2.1
            or moon >= 1.92
            or phase >= blend
            or dist(a.vector, b.vector) > min(radius, 0.045 + 1.7 * hours)
        )
    if (
        ambient >= 0.002
        or abs(a.stars - b.stars) >= 0.065
        or sun >= 0.07
        or moon >= 0.075
        or phase >= 0.007
    ):
        return True
    if b.sun <= 0.00001 and b.phase >= 0.99995 and b.moon > 0:
        return hours >= 0.48 or elapsed >= 24 or dist(a.vector, b.vector) > 0.105
    return hours >= 0.15 or dist(a.vector, b.vector) > 0.105


def _refresh(scene, *, playing=False, stop=False):
    world = getattr(scene, "world", None)
    if (
        not world
        or world.get(REVISION) != 1
        or not mutation_allowed()
        or scene.render.engine not in {"BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"}
    ):
        return
    b = _sample(scene, world)
    if b is None:
        return
    key = scene.session_uid, world.session_uid
    state = _history.get(key)
    direction = 0
    if state:
        a, last = state.captured, state.last
        delta = b.frame - last.frame
        direction = (delta > 0) - (delta < 0)
        jump = abs(delta) > 1 or (direction and state.direction == -direction)
        state.last = b
        if direction:
            state.direction = direction
        # An edit callback can be caused by our own tag. Never tag recursively.
        if not stop and not jump and a == b:
            return
        if playing and not jump and delta and b.time != last.time and not _due(a, b):
            return
    elif len(_history) >= 32:
        _history.clear()
    _history[key] = _History(b, b, direction)
    world.update_tag()


@persistent
def _frame(scene, depsgraph=None):
    if depsgraph is not None and depsgraph.mode != "VIEWPORT":
        return
    screen: Any = bpy.context.screen
    _refresh(scene, playing=bool(screen and screen.is_animation_playing))


@persistent
def _edited(scene, depsgraph):
    screen: Any = bpy.context.screen
    if (
        screen
        and not screen.is_animation_playing
        and depsgraph.mode == "VIEWPORT"
        and depsgraph.id_type_updated("OBJECT")
    ):
        _refresh(scene)


@persistent
def _stopped(scene, *_):
    _refresh(scene, stop=True)


@persistent
def _clear(*_):
    _history.clear()


def _hooks() -> tuple[tuple[Any, Any], ...]:
    hooks = bpy.app.handlers
    return (
        (hooks.frame_change_post, _frame),
        (hooks.depsgraph_update_post, _edited),
        (hooks.animation_playback_post, _stopped),
        (hooks.load_pre, _clear),
        (hooks.undo_post, _clear),
        (hooks.redo_post, _clear),
    )


def register():
    for collection, func in _hooks():
        if func not in collection:
            collection.append(func)


def unregister():
    for collection, func in _hooks():
        if func in collection:
            collection.remove(func)
    _clear()
