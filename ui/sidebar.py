"""Native collapsible sidebar panels for the four feature modules."""

from typing import ClassVar

import bpy
from bpy.types import Context, Panel

from ..core.runtime import mutation_allowed
from ..util.identity import DISPLAY_VERSION, PRODUCT_NAME
from . import assets, common, human, inventory, preferences, sky

_QQ_GROUP = "1135962082"


class OXALMCSTUDIO_PT_sidebar(Panel):
    bl_idname = "OXALMCSTUDIO_PT_sidebar"
    bl_label = PRODUCT_NAME
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = PRODUCT_NAME
    bl_order = 0
    bl_options = {"HIDE_HEADER"}  # noqa: RUF012 -- Blender RNA class metadata.

    def draw(self, context: Context):
        layout = self.layout
        if layout is None:
            return

        units = common.UI(context, None, {}).units()
        # Use the theme's lighter subpanel tint only behind the two actions.
        header, contacts = layout.panel("BLOCKLOOM_sidebar_contacts", default_closed=False)
        header.ui_units_y = 2.3
        if units < 12:
            title = header.column(align=True)
            brand = title.row(align=True)
            preferences.draw_logo(brand, scale=1.1)
            brand.label(text=PRODUCT_NAME, translate=False)
            title.label(text=f"v{DISPLAY_VERSION}", translate=False)
        else:
            brand = header.row(align=True)
            preferences.draw_logo(brand, scale=2.3)
            title = brand.column(align=True)
            if units >= 16.5:
                title.scale_y = 2.0
                title.label(text=f"{PRODUCT_NAME} v{DISPLAY_VERSION}", translate=False)
            else:
                title.label(text=PRODUCT_NAME, translate=False)
                title.label(text=f"v{DISPLAY_VERSION}", translate=False)

        if contacts is None:
            return
        links = contacts.split(factor=0.32, align=True) if units >= 13 else contacts.column(align=True)
        links.scale_y = 1.2
        links.operator("wm.url_open", text="官网", icon="URL", emboss=False).url = preferences.WEBSITE
        copy = links.operator(
            "wm.context_set_string", text=f"QQ群 {_QQ_GROUP}", icon="COPYDOWN", emboss=False
        )
        copy.data_path = "window_manager.clipboard"
        copy.value = _QQ_GROUP


class _SidebarPanel:
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = PRODUCT_NAME
    bl_options: ClassVar = {"DEFAULT_CLOSED"}

    def draw(self, context: Context):
        pass


class OXALMCSTUDIO_PT_sky(_SidebarPanel, Panel):
    bl_idname = "OXALMCSTUDIO_PT_sky"
    bl_label = "OXAL天空"
    bl_order = 20

    def draw(self, context: Context):
        if self.layout is not None:
            self.layout.enabled = mutation_allowed()
            sky.draw(self.layout, context)


class OXALMCSTUDIO_PT_inventory(_SidebarPanel, Panel):
    bl_idname = "OXALMCSTUDIO_PT_inventory"
    bl_label = "OXAL物品栏"
    bl_order = 30

    def draw(self, context: Context):
        if self.layout is not None:
            self.layout.enabled = mutation_allowed()
            inventory.draw(self.layout, context)


class OXALMCSTUDIO_PT_human(_SidebarPanel, Panel):
    bl_idname = "OXALMCSTUDIO_PT_human"
    bl_label = "白珀人模"
    bl_order = 10

    def draw(self, context: Context):
        if self.layout is not None:
            self.layout.enabled = mutation_allowed()
            human.draw(self.layout, context)


class OXALMCSTUDIO_PT_assets(_SidebarPanel, Panel):
    bl_idname = "OXALMCSTUDIO_PT_assets"
    bl_label = "OXAL资产库"
    bl_order = 40

    def draw(self, context: Context):
        if self.layout is not None:
            self.layout.enabled = mutation_allowed()
            assets.draw(self.layout, context)


CLASSES = (
    OXALMCSTUDIO_PT_sidebar,
    OXALMCSTUDIO_PT_sky,
    OXALMCSTUDIO_PT_inventory,
    OXALMCSTUDIO_PT_human,
    OXALMCSTUDIO_PT_assets,
)


def register():
    registered = []
    try:
        for cls in CLASSES:
            bpy.utils.register_class(cls)
            registered.append(cls)
    except Exception:
        for cls in reversed(registered):
            bpy.utils.unregister_class(cls)
        raise


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
