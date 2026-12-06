"""Reusable FOX native NLA sharing & style-switch regression check for Blender 4.5–5.3.

Run in background Blender:
    blender -b --factory-startup --python-exit-code 1 \
        -P .agents/skills/oxal-project/scripts/fox_nla_sharing_check.py -- \
        --out .dev/nla_sharing_test --render
"""

import argparse
import importlib.util
import json
import os
import sys
import traceback
from pathlib import Path
from uuid import uuid4

import addon_utils
import bpy
from mathutils import Vector

DEFAULT_FOX_BLEND = (
    r"D:\codex\OXAL\输入\生物关键帧测试\FOX原生NLA互用验证\FOX原工程 · NLA.blend"
)
FOX_ACTION_NAME = "白珀人模2.0动作.003"
STRIP_START = 384
SAMPLE_FRAMES = (384, 430, 451, 486)
RENDER_FRAMES = (430, 451)
CONTROL_BONES = (
    "上身",
    "肚",
    "胸口",
    "下半身",
    "l.下盘",
    "r.下盘",
    "L.脚控制器",
    "R.脚控制器",
    "L.胳膊控制器",
    "R.胳膊控制器",
    "头",
)
ROSTER = (
    "baipo_human",
    "drowned",
    "zombie",
    "skeleton",
    "pillager",
    "villager",
    "baby_drowned",
    "baby_skeleton",
    "iron_golem",
    "creaking",
)


def _parse_args() -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    parser = argparse.ArgumentParser(description="FOX native NLA sharing check")
    parser.add_argument("--fox", default=DEFAULT_FOX_BLEND, help="Path to FOX NLA .blend")
    parser.add_argument("--out", default="", help="Output directory for JSON/renders")
    parser.add_argument("--render", action="store_true", help="Render frame 430 & 451")
    return parser.parse_args(argv)


def _enable_working_tree(repo_root: Path) -> None:
    class _Finder:
        def find_spec(self, fullname, path=None, target=None):
            if fullname == "blockloom":
                return importlib.util.spec_from_file_location(
                    fullname,
                    repo_root / "__init__.py",
                    submodule_search_locations=[str(repo_root)],
                )
            return None

    sys.meta_path.insert(0, _Finder())
    assert addon_utils.enable("blockloom", default_set=False), "Failed to enable blockloom"


def _flatten(matrix) -> list[float]:
    return [float(v) for row in matrix for v in row]


def _capture(rig) -> dict[str, dict[str, list[float]]]:
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = rig.evaluated_get(depsgraph)
    return {
        bone.name: {
            "basis": _flatten(bone.matrix_basis),
            "world": _flatten(evaluated.matrix_world @ bone.matrix),
        }
        for bone in evaluated.pose.bones
    }


def _nla_state(rig) -> list[dict]:
    anim = rig.animation_data
    if not anim:
        return []
    return [
        {
            "track": track.name,
            "mute": track.mute,
            "strips": [
                {
                    "name": strip.name,
                    "action": strip.action.name if strip.action else None,
                    "slot": strip.action_slot.identifier if strip.action_slot else None,
                    "start": strip.frame_start,
                    "end": strip.frame_end,
                }
                for strip in track.strips
            ],
        }
        for track in anim.nla_tracks
    ]


def main() -> int:
    args = _parse_args()
    repo_root = Path(__file__).resolve().parents[4]
    out_dir = Path(args.out).resolve() if args.out else repo_root / ".dev" / "nla_sharing_test"
    out_dir.mkdir(parents=True, exist_ok=True)

    _enable_working_tree(repo_root)
    from blockloom.business.asset import creature_armor_fit, creatures
    from blockloom.business.human import human, human_armor, human_state

    fox_path = Path(args.fox)
    if not fox_path.is_file():
        raise FileNotFoundError(f"FOX NLA source blend not found: {fox_path}")

    version = bpy.app.version_string
    report: dict = {
        "version": version,
        "fox_file": str(fox_path),
        "errors": [],
        "imports": {},
        "slots": {},
        "frames": {},
        "switches": {},
        "renders": [],
    }

    def record_error(tag: str) -> None:
        tb = traceback.format_exc()
        report["errors"].append([tag, tb])
        print("ERROR", tag, tb, flush=True)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene

    def set_depth(root, rig, name: str, enabled: bool) -> None:
        for part in ("head", "chest", "legs", "feet"):
            if name == "baipo_human":
                owner = human.parameter_owner(root)
                owner[human_state.key(part + "_3d")] = enabled
                owner.update_tag()
            else:
                prop = creature_armor_fit.control(part.upper(), "3d")
                if prop in rig:
                    rig[prop] = enabled
        rig.update_tag()
        bpy.context.view_layer.update()

    def set_armor(root, rig, name: str, enabled: bool) -> None:
        if name == "baipo_human":
            human_armor.set_parts(root, rig, ("head", "chest", "legs", "feet"), enabled)
        else:
            creatures._style(scene, root, rig, "armor_ALL", enabled)

    def set_style(root, rig, name: str, field: str, value) -> None:
        if name == "baipo_human":
            mapped = int(value == "OFFICIAL") if field == "leg_mode" else value
            human.HumanTool().edit(
                scene.session_uid,
                {
                    "action": "apply_style",
                    "instance_id": root["oxal_mc_studio_instance_id"],
                    "values": {field: mapped},
                },
            )
        else:
            creatures._style(scene, root, rig, field, value)
        bpy.context.view_layer.update()

    with bpy.data.libraries.load(str(fox_path), link=False) as (_, dst):
        dst.actions = [FOX_ACTION_NAME]
    action = dst.actions[0]
    if not action:
        raise RuntimeError(f"Action {FOX_ACTION_NAME!r} missing in {fox_path}")

    instances = {}
    for idx, name in enumerate(ROSTER):
        try:
            pos = ((idx - 4.5) * 2.3, 0.0, 0.0)
            if name == "baipo_human":
                human.HumanTool().load(scene.session_uid, {"position": pos, "at_cursor": True})
                root = human.roots(scene)[-1]
                rig = human.rig_of(root)
            else:
                uid = uuid4().hex
                label = (
                    ("幼年" if name.startswith("baby_") else "")
                    + "白珀生物 · "
                    + name.removeprefix("baby_")
                )
                creatures.load(scene, {"creature": label, "position": pos, "creation_id": uid})
                root = creatures.find_instance(scene, uid)
                rig = root[creatures.RIG]
            instances[name] = (root, rig)
            report["imports"][name] = {"rig": rig.name, "bones": len(rig.pose.bones)}
            if name not in {"iron_golem", "creaking"}:
                try:
                    set_armor(root, rig, name, True)
                    set_depth(root, rig, name, bool(idx % 2))
                except Exception:  # noqa: BLE001 - Record failures per matrix case.
                    record_error(f"{name} armor setup")
            rig.animation_data_create()
            track = rig.animation_data.nla_tracks.new()
            track.name = "FOX共享测试"
            strip = track.strips.new("FOX原生动作", STRIP_START, action)
            auto_slot = strip.action_slot.identifier if strip.action_slot else None
            if not strip.action_slot and action.slots:
                strip.action_slot = action.slots[0]
            report["slots"][name] = {
                "auto": auto_slot,
                "final": strip.action_slot.identifier if strip.action_slot else None,
                "same_action": strip.action == action,
                "start": strip.frame_start,
                "end": strip.frame_end,
            }
        except Exception:  # noqa: BLE001 - Record failures per matrix case.
            record_error(f"{name} import/bind")

    for frame in SAMPLE_FRAMES:
        scene.frame_set(frame)
        bpy.context.view_layer.update()
        report["frames"][str(frame)] = {}
        for name, (_, rig) in instances.items():
            snap = _capture(rig)
            report["frames"][str(frame)][name] = {
                bone: snap[bone] for bone in CONTROL_BONES if bone in snap
            }

    for name in ("baipo_human", "drowned", "baby_drowned"):
        if name not in instances:
            continue
        root, rig = instances[name]
        scene.frame_set(451)
        bpy.context.view_layer.update()
        baseline_nla = _nla_state(rig)
        baseline_pose = _capture(rig)
        report["switches"][name] = []
        steps = [
            ("limb_style", 0),
            ("limb_style", 1),
            ("limb_style", 2),
            ("limb_style", 0),
            ("leg_mode", "NORMAL"),
            ("leg_mode", "OFFICIAL"),
            ("leg_mode", "NORMAL"),
            ("armor", False),
            ("armor", True),
            ("depth", False),
            ("depth", True),
        ]
        for field, val in steps:
            entry: dict = {"operation": field, "value": val}
            try:
                if field == "armor":
                    set_armor(root, rig, name, val)
                elif field == "depth":
                    set_depth(root, rig, name, val)
                else:
                    set_style(root, rig, name, field, val)
                scene.frame_set(451)
                bpy.context.view_layer.update()
                current = _capture(rig)
                entry["tracks_same"] = _nla_state(rig) == baseline_nla
                diffs = [
                    abs(a - b)
                    for bone in CONTROL_BONES
                    if bone in baseline_pose and bone in current
                    for a, b in zip(baseline_pose[bone]["basis"], current[bone]["basis"])
                ]
                entry["max_basis_delta"] = max(diffs) if diffs else None
            except Exception:  # noqa: BLE001 - Record failures per matrix case.
                entry["error"] = traceback.format_exc()
                record_error(f"{name} {field}={val}")
            report["switches"][name].append(entry)

    if args.render:
        scene.render.engine = "BLENDER_WORKBENCH"
        scene.render.resolution_x = 1920
        scene.render.resolution_y = 720
        scene.render.resolution_percentage = 100
        scene.render.threads_mode = "FIXED"
        scene.render.threads = max(1, (os.cpu_count() or 2) - 2)
        scene.render.fps = 30
        scene.display.shading.light = "STUDIO"
        scene.display.shading.color_type = "TEXTURE"
        scene.display.shading.background_type = "WORLD"
        if not scene.world:
            scene.world = bpy.data.worlds.new("NLA_world")
        scene.world.color = (0.16, 0.16, 0.16)
        scene.frame_set(451)
        bpy.context.view_layer.update()
        points = []
        depsgraph = bpy.context.evaluated_depsgraph_get()
        for root, _ in instances.values():
            for obj in root.all_objects:
                if obj.type == "MESH" and not obj.hide_render and obj.visible_get():
                    ev = obj.evaluated_get(depsgraph)
                    points.extend(ev.matrix_world @ Vector(corner) for corner in ev.bound_box)
        low = Vector(tuple(min(p[i] for p in points) for i in range(3)))
        high = Vector(tuple(max(p[i] for p in points) for i in range(3)))
        center = (low + high) / 2
        cam_data = bpy.data.cameras.new("NLA_cam")
        cam = bpy.data.objects.new("NLA_cam", cam_data)
        scene.collection.objects.link(cam)
        scene.camera = cam
        cam_data.type = "ORTHO"
        cam_data.ortho_scale = (high.x - low.x) * 1.08
        cam.location = center + Vector((1.5, -24.0, 5.5))
        cam.rotation_euler = (center - cam.location).to_track_quat("-Z", "Y").to_euler()

        # Render full FOX NLA range (384–486) as MP4 playback video
        scene.frame_start = STRIP_START
        scene.frame_end = 486
        video_path = out_dir / "FOX_NLA_共享回放_test.mp4"
        if hasattr(scene.render.image_settings, "media_type"):
            scene.render.image_settings.media_type = "VIDEO"
        scene.render.image_settings.file_format = "FFMPEG"
        scene.render.ffmpeg.format = "MPEG4"
        scene.render.ffmpeg.codec = "H264"
        scene.render.ffmpeg.constant_rate_factor = "MEDIUM"
        scene.render.ffmpeg.ffmpeg_preset = "GOOD"
        scene.render.filepath = str(video_path)
        bpy.ops.render.render(animation=True)
        report["renders"].append(str(video_path))

        # Also save key still frames for quick inspection
        if hasattr(scene.render.image_settings, "media_type"):
            scene.render.image_settings.media_type = "IMAGE"
        scene.render.image_settings.file_format = "PNG"
        for frame in RENDER_FRAMES:
            scene.frame_set(frame)
            img_path = out_dir / f"FOX_{frame}_test.png"
            scene.render.filepath = str(img_path)
            bpy.ops.render.render(write_still=True)
            report["renders"].append(str(img_path))

    result_path = out_dir / f"fox_nla_{version.replace('.', '_')}_test.json"
    result_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        "FOX_NLA_DONE",
        json.dumps(
            {
                "version": version,
                "instances": len(instances),
                "errors": len(report["errors"]),
                "result": str(result_path),
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    return 0 if not report["errors"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
