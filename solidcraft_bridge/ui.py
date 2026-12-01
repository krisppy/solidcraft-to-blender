import bpy

from . import get_version_string, solidcraft_client


def _get_addon_prefs(context):
    addon = context.preferences.addons.get(__package__)
    return addon.preferences if addon else None


class ConnectButton(bpy.types.Operator):
    bl_idname = "solidcraft.connect"
    bl_label = "Connect"
    bl_description = "Connect to the running SolidCraft desktop instance via solidcraft-cli mcp"

    @classmethod
    def poll(cls, context):
        return not solidcraft_client.connected and not context.window_manager.solidcraft_busy

    def execute(self, context):
        prefs = _get_addon_prefs(context)
        cli_path = prefs.get_resolved_cli_path() if prefs else ""
        temp_dir = prefs.temp_dir if prefs else ""
        server = context.scene.prop_solidcraft_server
        token = context.scene.prop_solidcraft_token
        solidcraft_client.connect(cli_path=cli_path, server=server, token=token, custom_temp_dir=temp_dir)
        return {'FINISHED'}


class DisconnectButton(bpy.types.Operator):
    bl_idname = "solidcraft.disconnect"
    bl_label = "Disconnect"
    bl_description = "Disconnect from SolidCraft"

    @classmethod
    def poll(cls, context):
        return solidcraft_client.connected

    def execute(self, context):
        context.window_manager.solidcraft_busy = False
        solidcraft_client.disconnect()
        return {'FINISHED'}


class RefreshButton(bpy.types.Operator):
    bl_idname = "solidcraft.refresh"
    bl_label = "Refresh"
    bl_description = "Pull latest geometry from SolidCraft and update meshes in-place"

    @classmethod
    def poll(cls, context):
        if context.window_manager.solidcraft_busy:
            return False
        return solidcraft_client.connected

    def execute(self, context):
        scene = context.scene
        solidcraft_client.refresh(
            export_format=scene.prop_solidcraft_export_format,
            only_visible=scene.prop_solidcraft_only_visible,
            unit_scale=scene.prop_solidcraft_unit_scale,
            weld_vertices=scene.prop_solidcraft_weld_vertices,
            quad_mode=scene.prop_solidcraft_quad_mode,
            quality=scene.prop_solidcraft_mesh_quality,
            chord=scene.prop_solidcraft_chord_mm,
            glb_hierarchy=scene.prop_solidcraft_glb_hierarchy,
            usd_render_setup=scene.prop_solidcraft_usd_render_setup,
        )
        return {'FINISHED'}


class StartLiveLinkButton(bpy.types.Operator):
    bl_idname = "solidcraft.start_live_link"
    bl_label = "Live Link"
    bl_description = "Automatically sync changes from SolidCraft on a background polling interval"

    @classmethod
    def poll(cls, context):
        return solidcraft_client.connected and not solidcraft_client.live_link

    def execute(self, context):
        def _read_settings():
            sc = bpy.context.scene
            return {
                "format": sc.prop_solidcraft_export_format,
                "only_visible": sc.prop_solidcraft_only_visible,
                "unit_scale": sc.prop_solidcraft_unit_scale,
                "weld_vertices": sc.prop_solidcraft_weld_vertices,
                "quad_mode": sc.prop_solidcraft_quad_mode,
                "quality": sc.prop_solidcraft_mesh_quality,
                "chord": sc.prop_solidcraft_chord_mm,
                "glb_hierarchy": sc.prop_solidcraft_glb_hierarchy,
                "usd_render_setup": sc.prop_solidcraft_usd_render_setup,
                "interval": sc.prop_solidcraft_live_interval,
            }

        solidcraft_client.start_live_link(_read_settings)
        return {'FINISHED'}


class StopLiveLinkButton(bpy.types.Operator):
    bl_idname = "solidcraft.stop_live_link"
    bl_label = "Disable Live Link"
    bl_description = "Stop automatic syncing from SolidCraft"

    @classmethod
    def poll(cls, context):
        return solidcraft_client.connected and solidcraft_client.live_link

    def execute(self, context):
        solidcraft_client.stop_live_link()
        return {'FINISHED'}


class OpenPreferencesButton(bpy.types.Operator):
    bl_idname = "solidcraft.open_preferences"
    bl_label = "Addon Preferences"
    bl_description = "Open SolidCraft Bridge preferences to configure solidcraft-cli path"

    def execute(self, context):
        bpy.ops.preferences.addon_show(module=__package__)
        return {'FINISHED'}


class RefreshTabsButton(bpy.types.Operator):
    bl_idname = "solidcraft.refresh_tabs"
    bl_label = "Refresh Design Tabs"
    bl_description = "Refresh open design tabs from SolidCraft (0.53+)"

    @classmethod
    def poll(cls, context):
        return solidcraft_client.connected

    def execute(self, context):
        solidcraft_client.refresh_tabs()
        return {'FINISHED'}


class SwitchTabButton(bpy.types.Operator):
    bl_idname = "solidcraft.switch_tab"
    bl_label = "Switch SolidCraft Tab"
    bl_description = "Switch the active design tab in SolidCraft and sync it to Blender"

    tab_index: bpy.props.IntProperty(name="Tab Index", default=0)

    @classmethod
    def poll(cls, context):
        return solidcraft_client.connected and not context.window_manager.solidcraft_busy

    def execute(self, context):
        sc = context.scene
        sync_settings = {
            "export_format": sc.prop_solidcraft_export_format,
            "only_visible": sc.prop_solidcraft_only_visible,
            "unit_scale": sc.prop_solidcraft_unit_scale,
            "weld_vertices": sc.prop_solidcraft_weld_vertices,
            "quad_mode": sc.prop_solidcraft_quad_mode,
            "quality": sc.prop_solidcraft_mesh_quality,
            "chord": sc.prop_solidcraft_chord_mm,
            "glb_hierarchy": sc.prop_solidcraft_glb_hierarchy,
            "usd_render_setup": sc.prop_solidcraft_usd_render_setup,
        }
        solidcraft_client.switch_tab(self.tab_index, sync_settings=sync_settings)
        return {'FINISHED'}


class SwitchToCardButton(bpy.types.Operator):
    bl_idname = "solidcraft.switch_to_card"
    bl_label = "Cinema Card UI"
    bl_description = "Switch to the Cinema Slate floating viewport card interface"

    def execute(self, context):
        from . import cinema_ui
        prefs = _get_addon_prefs(context)
        if prefs is not None:
            prefs.ui_style = "CARD"
        cinema_ui._STATE["failed"] = None
        if cinema_ui._STATE.get("handle") is None:
            cinema_ui.register_card()
        for win in context.window_manager.windows:
            for area in win.screen.areas:
                if area.type == "VIEW_3D":
                    area.tag_redraw()
        return {'FINISHED'}


class SolidCraftCardHostPanel(bpy.types.Panel):
    """Transparent tab host active only while the Cinema Slate floating card is on."""
    bl_idname = "OBJECT_PT_solidcraft_card_host"
    bl_label = "SolidCraft"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'SolidCraft'
    bl_options = {'HIDE_HEADER'}

    @classmethod
    def poll(cls, context):
        from . import cinema_ui
        return (
            cinema_ui.is_card_mode_enabled(context)
            and cinema_ui._STATE.get("handle") is not None
            and not cinema_ui._STATE.get("failed")
        )

    def draw(self, context):
        from . import cinema_ui
        cinema_ui.note_panel_drawn(context)


class SolidCraftPanel(bpy.types.Panel):
    bl_idname = "OBJECT_PT_solidcraft_panel"
    bl_label = f"SolidCraft (v{get_version_string()})"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'SolidCraft'

    @classmethod
    def poll(cls, context):
        return not SolidCraftCardHostPanel.poll(context)

    def draw(self, context):
        from . import cinema_ui

        layout = self.layout
        scene = context.scene
        wm = context.window_manager
        prefs = _get_addon_prefs(context)

        layout.operator("solidcraft.switch_to_card", text="Switch to Cinema Card", icon='WINDOW')

        if cinema_ui._STATE.get("failed"):
            err_box = layout.box()
            err_box.label(text="Cinema Card fallback active:", icon='ERROR')
            err_box.label(text=str(cinema_ui._STATE["failed"])[:64])

        # Connection section
        box = layout.box()
        if solidcraft_client.connected:
            box.operator("solidcraft.disconnect", text="Disconnect", icon='UNLINKED')
            ver_tag = f" v{solidcraft_client.solidcraft_version}" if solidcraft_client.solidcraft_version else ""
            box.label(text=f"Connected{ver_tag}: {solidcraft_client.server}", icon='LINKED')
            if solidcraft_client.design_name:
                row = box.row(align=True)
                row.label(text=f"Design: {solidcraft_client.design_name}")
                row.operator("solidcraft.refresh_tabs", text="", icon='FILE_REFRESH')
            if len(solidcraft_client.open_tabs) > 1:
                tabs_col = box.column(align=True)
                tabs_col.label(text="Open Tabs:", icon='DUPLICATE')
                for tab in solidcraft_client.open_tabs:
                    label = tab["name"] + (" *" if tab.get("dirty") else "")
                    op = tabs_col.operator(
                        "solidcraft.switch_tab",
                        text=label,
                        depress=bool(tab.get("active")),
                    )
                    op.tab_index = int(tab.get("index", 0))
        else:
            cli_ok = bool(prefs and prefs.get_resolved_cli_path())
            if not cli_ok:
                box.label(text="solidcraft-cli not found", icon='ERROR')
                box.operator("solidcraft.open_preferences", text="Set CLI Path...", icon='PREFERENCES')
            box.operator("solidcraft.connect", text="Connect", icon='LINKED')
            box.prop(scene, "prop_solidcraft_server", text="Host:Port")
            if scene.prop_solidcraft_server.strip():
                box.prop(scene, "prop_solidcraft_token", text="Token")

        if wm.solidcraft_status:
            layout.label(text=wm.solidcraft_status, icon='TIME' if wm.solidcraft_busy else 'INFO')

        if solidcraft_client.connected:
            layout.separator()

            # Sync controls
            box = layout.box()
            box.operator("solidcraft.refresh", text="Refresh", icon='FILE_REFRESH')
            box.prop(scene, "prop_solidcraft_export_format", text="Format")
            box.prop(scene, "prop_solidcraft_mesh_quality", text="Quality")
            if scene.prop_solidcraft_mesh_quality == "custom":
                box.prop(scene, "prop_solidcraft_chord_mm", text="Chord (mm)")
            box.prop(scene, "prop_solidcraft_only_visible", text="Only Visible")
            if scene.prop_solidcraft_export_format in ("3mf-tagged", "3mf", "obj", "stl"):
                box.prop(scene, "prop_solidcraft_unit_scale", text="Unit Scale")
            if scene.prop_solidcraft_export_format in ("3mf-tagged", "3mf"):
                box.prop(scene, "prop_solidcraft_weld_vertices", text="Weld Vertices")
            elif scene.prop_solidcraft_export_format == "glb":
                box.prop(scene, "prop_solidcraft_glb_hierarchy", text="Hierarchy")
            elif scene.prop_solidcraft_export_format in ("usdz", "usdc"):
                box.prop(scene, "prop_solidcraft_usd_render_setup", text="Render Setup")
            box.prop(scene, "prop_solidcraft_quad_mode", text="Quad Faces")

            layout.separator()

            # Live Link controls
            box = layout.box()
            if not solidcraft_client.live_link:
                box.operator("solidcraft.start_live_link", text="Live Link", icon='PLAY')
            else:
                box.operator("solidcraft.stop_live_link", text="Disable Live Link", icon='PAUSE')
            box.prop(scene, "prop_solidcraft_live_interval", text="Poll Interval (s)")

        layout.separator()

        # CAD Face Utilities (always available for already-synced objects)
        box = layout.box()
        box.label(text="Utilities:")
        box.operator("mesh.solidcraft_auto_mark_edges", text="Auto Mark Edges")
        box.operator("mesh.solidcraft_merge_uv_seams", text="Merge UV Seams")
        box.operator("mesh.select_by_solidcraft_face_id", text="Select SolidCraft Face(s)")
        box.operator("mesh.select_by_solidcraft_face_id_edge", text="Select SolidCraft Edges")
        box.operator("mesh.paint_solidcraft_faces", text="Paint SolidCraft Faces")
