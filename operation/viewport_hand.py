"""Move a single wrist through the original, keyable arm control during a gesture."""

from typing import TYPE_CHECKING, Any, cast

import bpy
from bpy.props import BoolProperty, FloatVectorProperty
from bpy.types import Operator
from bpy_extras import view3d_utils
from mathutils import Vector

from ..business.human import viewport_character_state as state
from ..business.human import viewport_pose as pose
from ..business.human.arm_follow import HandMove, supports
from ..core.runtime import mutation_allowed
from ..module import human

if TYPE_CHECKING:
    from bpy.stub_internal.rna_enums import OperatorReturnItems


def can_drag(context):
    bone = context.active_pose_bone
    return bool(
        context.mode == "POSE"
        and context.region_data
        and context.screen
        and not context.screen.is_animation_playing
        and bone
        and supports(context.active_object, bone)
        and not any(bone.lock_location)
        and (context.selected_pose_bones or []) == [bone]
    )


def start_drag(*, release_confirm=False, origin=(0, 0)):
    return cast(Any, bpy.ops).oxal_mc_studio.hand_move(
        "INVOKE_DEFAULT", release_confirm=release_confirm, origin=origin
    )


def _record(context, rig):
    return state.auto(rig) or context.scene.tool_settings.use_keyframe_insert_auto


class OXALMCSTUDIO_OT_hand_move(Operator):
    bl_idname = "oxal_mc_studio.hand_move"
    bl_label = "移动手端 IK"
    bl_description = "从当前手腕拖动，保持小臂 FK 输入，记录原胳膊控制器位置"
    bl_options = {"UNDO", "BLOCKING", "INTERNAL"}  # noqa: RUF012 -- Blender RNA metadata.
    release_confirm: BoolProperty(options={"HIDDEN", "SKIP_SAVE"})
    origin: FloatVectorProperty(size=2, options={"HIDDEN", "SKIP_SAVE"})

    @classmethod
    def poll(cls, context: Any):
        return bool(
            context.area
            and context.area.type == "VIEW_3D"
            and context.region
            and context.region.type == "WINDOW"
            and mutation_allowed()
            and can_drag(context)
        )

    def invoke(self, context: Any, event: Any) -> "set[OperatorReturnItems]":
        rig, bone = context.active_object, context.active_pose_bone
        found = pose.character_of(context.scene, rig)
        if not found or found[1] != rig:
            return {"PASS_THROUGH"}
        try:
            if human.commands.busy(context.scene.session_uid):
                raise ValueError("请等待当前角色操作完成")
            self.token = pose.target(found[0], rig)
            pose._resolve(context.scene, self.token)
            self.record = _record(context, rig)
            pose.guard_transform(rig, bone, "MOVE", self.record)
            self.session = HandMove(rig, bone.name[:2], context)
        except (ValueError, RuntimeError, ArithmeticError) as exc:
            self.report({"WARNING"}, str(exc))
            return {"CANCELLED"}
        self.scene_uid = context.scene.session_uid
        self.frame = context.scene.frame_current_final
        self.mouse = (
            Vector(self.origin)
            if self.release_confirm
            else Vector((event.mouse_region_x, event.mouse_region_y))
        )
        self.axis = None
        self.where = Vector((0.0, 0.0, 0.0))
        context.window_manager.modal_handler_add(self)
        self._header(context)
        return {"RUNNING_MODAL"}

    def _header(self, context):
        hint = "已达当前弯曲方向的可达边界" if self.session.bad else "移动手端"
        confirm = "松开确认" if self.release_confirm else "左键确认"
        context.area.header_text_set(
            f"手端 IK   {hint}   {self.axis or '视图'}    {confirm}   右键取消   X / Y / Z 锁定方向"
        )

    def cancel(self, context: Any):
        try:
            if (
                mutation_allowed()
                and self.session.t.id_data.session_uid == self.token["rig_uid"]
            ):
                self.session.undo()
        except ReferenceError:
            # The source object has already been removed.
            return
        finally:
            if context.area:
                context.area.header_text_set(None)
                context.area.tag_redraw()

    def _delta(self, context, event):
        region, view = context.region, context.region_data
        now = Vector((event.mouse_region_x, event.mouse_region_y))
        start = self.session.start
        project = view3d_utils.region_2d_to_location_3d
        delta = project(region, view, now, start) - project(
            region, view, self.mouse, start
        )
        if self.axis:
            unit = Vector((0.0, 0.0, 0.0))
            unit["XYZ".index(self.axis)] = 1.0
            screen = view3d_utils.location_3d_to_region_2d
            p, q = screen(region, view, start), screen(region, view, start + unit)
            if p is not None and q is not None and (q - p).length > 1e-3:
                delta = unit * (now - self.mouse).dot(q - p) / (q - p).length_squared
            else:
                delta = (
                    unit
                    * (now.y - self.mouse.y)
                    * delta.length
                    / max((now - self.mouse).length, 1.0)
                )
        return delta * 0.1 if event.shift else delta

    def modal(self, context: Any, event: Any) -> "set[OperatorReturnItems]":
        try:
            if (
                event.type in {"ESC", "RIGHTMOUSE", "WINDOW_DEACTIVATE"}
                or not mutation_allowed()
                or context.scene.session_uid != self.scene_uid
                or context.scene.frame_current_final != self.frame
                or not context.region_data
                or context.active_pose_bone != self.session.t
            ):
                self.cancel(context)
                return {"CANCELLED"}
            confirm = (
                event.type == "LEFTMOUSE"
                and event.value == ("RELEASE" if self.release_confirm else "PRESS")
            ) or (
                event.type in {"RET", "NUMPAD_ENTER", "SPACE"}
                and event.value == "PRESS"
            )
            if event.type in {"X", "Y", "Z"} and event.value == "PRESS":
                self.axis = None if self.axis == event.type else event.type
            elif not confirm and event.type != "MOUSEMOVE":
                return {"RUNNING_MODAL"}
            if not confirm or self.release_confirm:
                delta = self._delta(context, event)
                if (delta - self.where).length > 1e-7:
                    self.session.move(self.session.start + delta)
                    self.where = delta
                    self._header(context)
                    context.area.tag_redraw()
            if not confirm:
                return {"RUNNING_MODAL"}
            bone = self.session.t
            if (bone.location - self.session.original).length < 1e-7:
                self.cancel(context)
                return {"CANCELLED"}
            rig = pose._resolve(context.scene, self.token)
            if self.record != _record(context, rig):
                raise ValueError("自动记录设置已改变，请重新拖动")
            if self.record:
                state.insert_keys(rig, [bone], self.frame, "MOVE")
            context.area.header_text_set(None)
            context.area.tag_redraw()
            return {"FINISHED"}
        except (
            ValueError,
            RuntimeError,
            ReferenceError,
            ArithmeticError,
            KeyError,
        ) as exc:
            self.cancel(context)
            self.report({"WARNING"}, str(exc))
            return {"CANCELLED"}
