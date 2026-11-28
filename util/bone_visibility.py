"""Blender 4.5-5.3 compatible bone visibility helpers."""

from typing import Any

HIDDEN_COLLECTION = "内部机构（隐藏）"


def set_bone_hidden(pose_bone: Any, hidden: bool = True) -> None:
    """Hide or show a bone across Blender 4.5 (Bone.hide) and 5.0+ (PoseBone.hide)."""
    pose_bone.bone.hide = hidden
    if hasattr(pose_bone, "hide"):
        pose_bone.hide = hidden


def assign_hidden_collection(rig: Any, bone: Any, name: str = HIDDEN_COLLECTION) -> None:
    """Place an internal bone into a hidden bone collection so Alt+H will not reveal it."""
    collections = rig.data.collections
    hidden = collections.get(name)
    if hidden is None:
        hidden = collections.new(name)
        hidden.is_visible = False
    for coll in tuple(bone.collections):
        coll.unassign(bone)
    hidden.assign(bone)
