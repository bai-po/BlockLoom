"""Read-only retirement proof against this operation's native armor template.

asset_id: oxal.human.armor_contract; version: 1; policy: NEW_INSTANCE;
scope: one precisely owned human. Source: the instance's versioned armor blend.
No current-state signature is published or accepted as an immutable baseline.
"""

from math import isclose
from typing import Any, cast

import bpy

from ...util import drivers
from ...util.geometry_nodes import _value_socket, get_input, input_path
from ...util.ownership import owned_ids, require_owned

_MODIFIER_UI = {"is_active", "show_expanded", "show_group_selector", "open_output_attributes_panel",
                "open_manage_panel", "open_bake_panel", "open_named_attributes_panel",
                "open_bake_data_blocks_panel", "open_warnings_panel"}
_NODE_UI = {"label", "location", "location_absolute", "width", "height", "dimensions",
            "select", "hide", "parent", "color", "use_custom_color"}
_CURVE_UI = {"select", "select_control_point", "select_left_handle", "select_right_handle", "hide"}
_CONTAINERS = {"targets", "capture_items", "enum_items", "index_switch_items", "repeat_items",
               "simulation_items", "bake_items", "curves", "points", "elements",
               "image_user", "texture_mapping", "color_mapping", "curve_mapping"}


class NativeArmorContract:
    """Temporary exact comparison; actual ID references never become names alone."""

    def __init__(self, root, references=()):
        from .human import parameter_owner, rig_of

        self.root = root
        self.rig = rig_of(root)
        self.controls = parameter_owner(root)
        # Reference objects come from the caller's unpublished, versioned
        # AppendTransaction. Their authored rig is older than the current
        # body's rig in some released profiles; map this actual source role,
        # never an arbitrary same-named Armature in the user's file.
        self.reference_rigs = {value for obj in references for value in (
            obj.parent, *(getattr(modifier, "object", None) for modifier in obj.modifiers))
            if isinstance(value, bpy.types.Object) and value.type == "ARMATURE"}
        self.trees = {}
        self.checked = {root, self.rig, self.rig.data, self.controls}
        self.object_roles = {}
        from .human_armor import dependency_identity

        for item in owned_ids(root):
            if isinstance(item, bpy.types.Object):
                self.object_roles.setdefault((item.type, dependency_identity(item)), []).append(item)
        require_owned(root, (root, self.rig, self.rig.data, self.controls))

    @staticmethod
    def _missing_rim_dependency(item):
        raise ValueError("护腿腰口缺少实例原有资源：" + item.name)

    def _owned(self, value):
        if value not in self.checked:
            require_owned(self.root, (value,))
            self.checked.add(value)

    def _id(self, value, actual):
        from .human import source_name
        from .human_armor import dependency_identity

        if actual:
            self._owned(value)
        if value == self.controls:
            return ("CONTROLS",)
        if isinstance(value, bpy.types.Object) and value.type == "ARMATURE":
            if actual and value != self.rig:
                raise ValueError("盔甲绑定不是此实例的实际主骨架，未移除")
            if not actual and value not in self.reference_rigs and value != self.rig:
                raise ValueError("盔甲源骨架角色不匹配，未移除")
            return ("MAIN_RIG",)
        if isinstance(value, bpy.types.Armature):
            if actual and value != self.rig.data:
                raise ValueError("盔甲驱动不是此实例的实际骨架数据，未移除")
            if not actual and value not in {rig.data for rig in self.reference_rigs} and value != self.rig.data:
                raise ValueError("盔甲源骨架数据角色不匹配，未移除")
            return ("MAIN_ARMATURE",)
        if (actual and isinstance(value, bpy.types.Object)
                and self.object_roles.get((value.type, dependency_identity(value))) != [value]):
            raise ValueError("盔甲原生依赖的实际来源引用不唯一，未按名称接管")
        return (value.id_type, dependency_identity(value) if isinstance(value, bpy.types.Object) else source_name(value))

    def _value(self, value, actual):
        if isinstance(value, bpy.types.ID):
            return self._id(value, actual)
        if hasattr(value, "items"):
            return {key: self._value(part, actual) for key, part in value.items() if key not in _CURVE_UI}
        if isinstance(value, (str, bool, int, type(None))):
            return value
        if isinstance(value, float):
            return round(value, 7)
        return tuple(self._value(part, actual) for part in value)

    def _rna(self, owner, actual, *, exclude=(), driven=()):
        result = {}
        for prop in owner.bl_rna.properties:
            name = prop.identifier
            if ((prop.is_readonly and name not in _CONTAINERS) or name in {"rna_type", *exclude}
                    or (hasattr(owner, "path_from_id") and owner.path_from_id(name) in driven)):
                continue
            value = getattr(owner, name)
            if prop.type in {"BOOLEAN", "INT", "FLOAT", "ENUM", "STRING"}:
                result[name] = self._value(value, actual)
            elif prop.type == "POINTER":
                if value is None or isinstance(value, bpy.types.ID):
                    result[name] = self._value(value, actual)
                elif isinstance(value, bpy.types.bpy_struct):
                    result[name] = self._rna(value, actual)
            elif prop.type == "COLLECTION":
                result[name] = tuple(self._rna(item, actual) for item in value)
        return result

    def _tree(self, tree, actual, seen=frozenset()):
        if tree in seen:
            raise ValueError("盔甲原生几何节点循环引用，未移除")
        cache = (tree, actual)
        if cache in self.trees:
            return self.trees[cache]
        if actual:
            self._owned(tree)
        animation = tree.animation_data
        if animation and (animation.action or animation.nla_tracks):
            raise ValueError("盔甲原生几何节点含独立Action/NLA，未移除")
        captured = drivers.capture(tree)
        driven = {curve["path"] for curve in captured["curves"]}
        nodes = []
        for node in tree.nodes:
            values = []
            for direction, sockets in (("IN", node.inputs), ("OUT", node.outputs)):
                for socket in sockets:
                    if hasattr(socket, "default_value"):
                        value = ("DRIVEN",) if socket.path_from_id("default_value") in driven else self._value(socket.default_value, actual)
                        values.append((direction, socket.identifier, value))
            child = getattr(node, "node_tree", None)
            nodes.append((node.name, node.bl_idname,
                          self._rna(node, actual, exclude=(*_NODE_UI, "node_tree"), driven=driven), values,
                          self._tree(child, actual, seen | {tree}) if child is not None else None))
        interface = [(item.item_type, self._rna(item, actual, exclude=("parent", "description")))
                     for item in tree.interface.items_tree]
        result = (nodes, interface, [(link.from_node.name, link.from_socket.identifier,
                           link.to_node.name, link.to_socket.identifier) for link in tree.links],
                  self._value(captured["curves"], actual))
        self.trees[cache] = result
        return result

    def _inputs(self, modifier, actual, driven):
        result = []
        for socket in modifier.node_group.interface.items_tree:
            if (getattr(socket, "in_out", "") != "INPUT"
                    or socket.bl_rna.properties.get("default_value") is None):
                continue
            field = _value_socket(modifier, socket.identifier)
            mode = (self._rna(field, actual, exclude=("value",)) if field is not None else
                    (modifier.get(socket.identifier + "_use_attribute"), modifier.get(socket.identifier + "_attribute_name")))
            value = get_input(modifier, socket.identifier)
            if input_path(modifier, socket.identifier) in driven:
                value = ("DRIVEN",)
            else:
                value = self._value(value, actual)
            result.append((socket.identifier, value, mode))
        return result

    def _snapshot(self, obj, actual):
        from .human_armor import generated_native_modifiers

        generated = generated_native_modifiers(self.root, obj) if actual else ()
        captured = drivers.capture(obj)
        if actual:
            from ..outline.outline_native import generated_driver_paths

            paths = generated_driver_paths(self.root, obj)
            captured["curves"] = [curve for curve in captured["curves"] if curve["path"] not in paths]
        driven = {curve["path"] for curve in captured["curves"]}
        modifiers = []
        for modifier in obj.modifiers:
            if modifier in generated:
                continue
            scalar = self._rna(modifier, actual, exclude=(*_MODIFIER_UI, "node_group", "properties"), driven=driven)
            modifiers.append((modifier.name, modifier.type, scalar,
                              self._inputs(modifier, actual, driven) if modifier.type == "NODES" else None,
                              self._tree(modifier.node_group, actual) if modifier.type == "NODES" and modifier.node_group else None))
        return {
            "modifiers": modifiers,
            "constraints": [(constraint.name, constraint.type, self._rna(constraint, actual, exclude=("show_expanded",), driven=driven)) for constraint in obj.constraints],
            "drivers": self._value(captured["curves"], actual),
            # Native parenting decomposes Euler matrices on publication. Its
            # sub-microunit roundoff is not a new authored transform.
            "binding": (self._value(obj.parent, actual), obj.parent_type, obj.parent_bone,
                        tuple(tuple(round(value, 5) for value in row) for row in obj.matrix_parent_inverse),
                        tuple(tuple(round(value, 5) for value in row) for row in obj.matrix_basis)),
            "key_drivers": self._value(drivers.capture(obj.data.shape_keys)["curves"], actual) if obj.data.shape_keys else (),
        }

    def validate_segment(self, root, obj, reference):
        """Rebuild the static segment from the immutable source before retirement."""
        from ...util.resources import live_ids
        from ..asset.segmented_limbs import _bake_one_limb, _limb, _load_temp_capture
        from .armor_rim import (
            CLEARANCE_FACTOR,
            FOLLOW,
            SEGMENT_CLEARANCE,
            bind_rigid_rim,
            bind_rims,
            bind_segment_clearance,
        )
        from .human import _prepare_controls
        from .human_armor import (
            _attribute_schema,
            _equivalent_attribute_schema,
            fit_knee,
            geometry_signature,
            model_uses_leg_plates,
            rebind_incoming,
        )
        from .segmented_armor import (
            MARK,
            SHELL_GAP,
            bind_relief,
            bind_shell_gap,
            prepare_leg_shell,
            relief_modifier,
            uses_outward_relief,
        )

        role = _limb(reference) if reference is not None else None
        if role is None and uses_outward_relief(obj):
            role = _limb(obj)
        if reference is None or role is None:
            raise ValueError("盔甲缺少同版本分段模板，未移除：" + obj.name)
        if obj.data.shape_keys or obj.data.animation_data:
            raise ValueError("分段盔甲含网格动画或形态键，未移除：" + obj.name)
        scene = cast(Any, bpy.context).scene
        layer = cast(Any, bpy.context).view_layer
        rig = self.rig
        # Variant switches use this same source library to build the incoming
        # parts. The contract bake must never replace a mesh in that library.
        reference = reference.copy()
        reference.data = reference.data.copy()
        created = [_load_temp_capture(), reference.data]
        pose = rig.data.pose_position
        if reference.parent in self.reference_rigs:
            rebind_incoming((reference,), {reference.parent: rig})
        scene.collection.objects.link(reference)
        try:
            if model_uses_leg_plates(root):
                fit_knee(reference, rig)
            shared = uses_outward_relief(obj)
            if shared:
                prepare_leg_shell(reference, rig, created.append)
            _prepare_controls(root, rig, objects=(reference,))
            rig.data.pose_position = "REST"
            layer.update()
            side, limb = role
            _bake_one_limb(scene, root, rig, reference, side, limb, False, created[0], created.append, None)
            relief = relief_modifier(obj)
            if relief is not None and relief.node_group.get(MARK):
                bind_relief(reference, created.append)
            if FOLLOW in obj.modifiers:
                bind_rims(root, rig, (reference,), self._missing_rim_dependency)
                modifier = obj.modifiers[FOLLOW]
                if obj.animation_data and obj.animation_data.drivers.find(modifier.path_from_id("show_viewport")):
                    bind_rigid_rim(reference, rig)
            if SEGMENT_CLEARANCE in obj.modifiers:
                actual_clearance = obj.modifiers[SEGMENT_CLEARANCE]
                scale = 1.008 if actual_clearance.node_group.get(CLEARANCE_FACTOR) == 1.008 else 1.03
                bind_segment_clearance((reference,), created.append, scale=scale)
            if SHELL_GAP in obj.modifiers:
                bind_shell_gap(reference, created.append)
            if (geometry_signature(obj, root=root, include_uv_values=False, include_coordinates=False)
                    != geometry_signature(reference, include_uv_values=False, include_coordinates=False)
                    or not _equivalent_attribute_schema(obj, _attribute_schema(obj, root=root),
                                                        _attribute_schema(reference), reference)):
                raise ValueError("分段盔甲网格或属性已有用户修改，未移除：" + obj.name)
            # The same native cut can differ by a float ULP after rebinding
            # its source transform or interpolating UVs on another Blender.
            if any(not isclose(a, b, rel_tol=0.0, abs_tol=2.5e-7)
                   for actual, source in zip(obj.data.vertices, reference.data.vertices, strict=True)
                   for a, b in zip(actual.co, source.co, strict=True)):
                raise ValueError("分段盔甲顶点位置已有用户修改，未移除：" + obj.name)
            for actual_uv, source_uv in zip(obj.data.uv_layers, reference.data.uv_layers, strict=True):
                if any(not isclose(a, b, rel_tol=0.0, abs_tol=2.5e-7)
                       for actual, source in zip(actual_uv.data, source_uv.data, strict=True)
                       for a, b in zip(actual.uv, source.uv, strict=True)):
                    raise ValueError("分段盔甲 UV 已有用户修改，未移除：" + obj.name)
            self._compare(obj, reference)
        finally:
            rig.data.pose_position = pose
            scene.collection.objects.unlink(reference)
            bpy.data.objects.remove(reference)
            bpy.data.batch_remove(ids=live_ids(created))
            layer.update()

    def validate(self, obj, reference, *, legacy_stack=()):
        from .human import _prepare_controls
        from .human_armor import (
            BOOT_BINDING,
            RIGID_BOOT_BINDING,
            SKIN_BOOT_BINDING,
            bind_boot,
            bind_legacy_leg_plate,
            bind_skin_boot,
            leg_plate_bone,
            model_uses_leg_plates,
            reconstruct_retired_rigid_boot,
        )
        from .segmented_armor import (
            BOOT_CUFF,
            BOOT_HINGE,
            RIGID_BOOT,
            SHELL_GAP,
            bind_boot_skin_weights,
            bind_boot_to_ankle,
            bind_leg_lattices,
            bind_shell_gap,
            prepare_leg_shell,
            uses_outward_relief,
        )

        if reference is None:
            raise ValueError("盔甲缺少同版本不可变原生模板，未移除：" + obj.name)
        # Only this operation's unpublished library reference is prepared. The
        # actual object is never rewritten or signed to make a mismatch pass.
        generated = []
        shared = uses_outward_relief(obj)
        if shared:
            prepare_leg_shell(reference, self.rig, generated.append)
        _prepare_controls(self.root, self.rig, objects=(reference,))
        bone = leg_plate_bone(obj)
        if obj.get(BOOT_BINDING) == SKIN_BOOT_BINDING:
            bind_skin_boot(reference, self.rig)
        elif obj.get(BOOT_BINDING) == RIGID_BOOT_BINDING:
            armature = next(m for m in obj.modifiers if m.type == "ARMATURE")
            reconstruct_retired_rigid_boot(reference, self.rig, visibly_disabled=not armature.show_viewport)
        elif bone and model_uses_leg_plates(self.root):
            if legacy_stack and not shared:
                from .native_ankle import _ANKLE_MODIFIER, _GROUPS, add_ankle_stack

                body = self.object_roles[("MESH", bone[0] + "腿")][0]
                knee = next(m for m in reference.modifiers if m.type == 'LATTICE')
                trees = [body.modifiers[name].node_group for name in _GROUPS]
                helper = body.modifiers[_ANKLE_MODIFIER].object
                add_ankle_stack(reference, knee, self.rig.data.bones[bone[0] + ".小腿IK"], trees, helper)
                # Some released paths prepared visibility after binding, some
                # before. The full comparison still rejects partial/custom drives.
                first = obj.modifiers.get(_GROUPS[0])
                if first and obj.animation_data and obj.animation_data.drivers.find(first.path_from_id("show_viewport")):
                    _prepare_controls(self.root, self.rig, objects=(reference,))
            if obj.parent_type == 'BONE':
                bind_legacy_leg_plate(reference, self.rig)
            elif obj.get(BOOT_BINDING) == 1:
                bind_boot(reference, self.rig)
        from ..asset.segmented_limbs import _CAP, _CUT, bind_segments, is_legacy_capture
        if obj.modifiers.get(_CUT) and not reference.modifiers.get(_CUT):
            def unexpected(item):
                raise ValueError("盔甲分段绑定缺少实例原有资源：" + item.name)
            old_cap = obj.modifiers.get(_CAP)
            template = old_cap.node_group if old_cap and old_cap.type == 'NODES' else None
            bind_segments(self.root, self.rig, (reference,), unexpected,
                          reference_capture=template if is_legacy_capture(template) else None)
            if template and template.get("blockloom_cap_revision") and obj.material_slots:
                from ...util.geometry_nodes import set_input
                from ..asset.segmented_limbs import armor_atlas

                cap = reference.modifiers[_CAP]
                set_input(cap, cap.node_group.interface.items_tree["Image"].identifier,
                          armor_atlas(obj.material_slots[0].material))
        from .armor_rim import FOLLOW, SEGMENT_BASE, bind_rims, legacy_official_rim
        if obj.modifiers.get(FOLLOW) and not reference.modifiers.get(FOLLOW):
            bind_rims(self.root, self.rig, (reference,), self._missing_rim_dependency,
                      segment_base=SEGMENT_BASE in obj.modifiers)
            legacy = legacy_official_rim(self.root, self.rig, obj)
            if legacy:
                from ...util.geometry_nodes import set_input
                _, port, previous, _ = legacy
                set_input(reference.modifiers[FOLLOW], port, previous)
        from ...util.resources import live_ids

        try:
            if obj.get(BOOT_BINDING) == SKIN_BOOT_BINDING:
                bind_boot_skin_weights(reference, self.rig, generated.append)
            if RIGID_BOOT in obj.modifiers:
                actual = obj.modifiers[RIGID_BOOT]
                tree = actual.node_group
                revision = "HINGE" if tree and tree.get(BOOT_HINGE) else "CUFF" if tree and tree.get(BOOT_CUFF) else "LEGACY"
                bind_boot_to_ankle(reference, self.rig, generated.append, root=self.root,
                                   reference_rigs=self.reference_rigs, revision=revision)
            if SHELL_GAP in obj.modifiers:
                bind_shell_gap(reference, generated.append)
            if shared:
                bind_leg_lattices(self.root, self.rig, reference)
            self._compare(obj, reference)
        finally:
            bpy.data.batch_remove(ids=live_ids(generated))

    def _compare(self, obj, reference):
        from .human_parts import _leg_driver_matches

        expected, actual = self._snapshot(reference, False), self._snapshot(obj, True)
        if actual["drivers"] != expected["drivers"] and len(actual["drivers"]) == len(expected["drivers"]):
            prefixes = tuple(m.path_from_id() + suffix for m in reference.modifiers if m.type == "NODES"
                             for suffix in (".", "["))
            if all(_leg_driver_matches(a, e, True, prefixes)
                   for a, e in zip(actual["drivers"], expected["drivers"], strict=True)):
                actual["drivers"] = expected["drivers"]
        changed = [name for name in expected if expected[name] != actual[name]]
        if changed:
            raise ValueError("盔甲原生修改器／约束／绑定／驱动含用户修改，未移除：" + obj.name + "（" + "、".join(changed) + "）")
