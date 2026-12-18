bl_info = {
    "name": "SolidCraft Bridge",
    "description": "Live bridge from SolidCraft parametric CAD to Blender via solidcraft-cli MCP",
    "author": "SolidCraft Bridge Contributors",
    "version": (1, 5, 4),
    "blender": (4, 2, 0),
    "location": "View3D > Sidebar > SolidCraft",
    "category": "Object",
}


_ADDON_VERSION = ".".join(str(v) for v in bl_info["version"])


def get_version_string():
    return _ADDON_VERSION


import importlib
import bpy

_reloading = "cinema_ui" in locals()
if _reloading:
    importlib.reload(client)
    importlib.reload(handler)
else:
    from . import client, handler

handler_inst = handler.SceneHandler()
solidcraft_client = client.SolidCraftClient(handler_inst)
handler_inst.client = solidcraft_client

if _reloading:
    importlib.reload(preferences)
    importlib.reload(operators)
    importlib.reload(updater)
    importlib.reload(cinema_ui)
    importlib.reload(ui)
else:
    from . import cinema_ui, operators, preferences, ui, updater


def select_similar(self, context):
    self.layout.operator(operators.SelectByFaceIDOperator.bl_idname)


CLASSES = (
    preferences.SolidCraftPreferences,
    preferences.CheckUpdatesButton,
    preferences.OpenReleasePageButton,
    ui.ConnectButton,
    ui.DisconnectButton,
    ui.RefreshButton,
    ui.StartLiveLinkButton,
    ui.StopLiveLinkButton,
    ui.OpenPreferencesButton,
    ui.RefreshTabsButton,
    ui.SwitchTabButton,
    ui.SwitchToCardButton,
    ui.SolidCraftCardHostPanel,
    ui.SolidCraftPanel,
    cinema_ui.SolidCraftCinemaCardModal,
    operators.SelectByFaceIDOperator,
    operators.SelectByFaceIDEdgeOperator,
    operators.AutoMarkEdgesOperator,
    operators.MergeUVSeams,
    operators.PaintSolidCraftFacesOperator,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)

    bpy.types.VIEW3D_MT_edit_mesh_select_similar.append(select_similar)

    bpy.types.Scene.prop_solidcraft_server = bpy.props.StringProperty(
        name="Host:Port",
        description="Leave blank to auto-detect running SolidCraft, or specify e.g. 127.0.0.1:7878",
        default="",
    )
    bpy.types.Scene.prop_solidcraft_token = bpy.props.StringProperty(
        name="Token",
        description="Optional control-channel auth token when connecting to Host:Port",
        default="",
        subtype='PASSWORD',
    )
    bpy.types.Scene.prop_solidcraft_export_format = bpy.props.EnumProperty(
        name="Export Format",
        items=[
            ("3mf-tagged", "3MF Tagged (Face IDs)", "Export 3MF with B-Rep face tags for CAD face selection & edge marking"),
            ("3mf", "3MF", "Standard 3MF mesh export"),
            ("usdz", "USDZ (Materials & Textures)", "OpenUSD package in meters (Z-up) with materials, decals, and PBR textures"),
            ("usdc", "USDC (Fast OpenUSD)", "Binary OpenUSD in meters (Z-up) with materials and assembly hierarchy"),
            ("glb", "GLB (Materials)", "Binary glTF export preserving SolidCraft colors, PBR, and Glass transmission"),
            ("obj", "OBJ", "Wavefront OBJ export"),
            ("stl", "STL", "Binary STL export"),
        ],
        default="3mf-tagged",
    )
    bpy.types.Scene.prop_solidcraft_mesh_quality = bpy.props.EnumProperty(
        name="Mesh Quality",
        description="SolidCraft tessellation accuracy for curved faces (chord tolerance)",
        items=[
            ("standard", "Standard (2e-4)", "Balanced mesh density (chord 2e-4 of body size)"),
            ("fine", "Fine (5e-5)", "Smoother curved surfaces (chord 5e-5 of body size)"),
            ("finest", "Finest (1e-5)", "Highest tessellation accuracy (chord 1e-5 of body size)"),
            ("custom", "Custom Chord (mm)", "Use an explicit chord tolerance in millimeters"),
        ],
        default="standard",
    )
    bpy.types.Scene.prop_solidcraft_chord_mm = bpy.props.FloatProperty(
        name="Chord (mm)",
        description="Explicit tessellation chord tolerance in millimeters (0.001 to 1000)",
        default=0.05,
        min=0.001,
        max=1000.0,
        precision=3,
    )
    bpy.types.Scene.prop_solidcraft_glb_hierarchy = bpy.props.BoolProperty(
        name="GLB Hierarchy",
        description="Preserve per-occurrence node hierarchy in GLB exports",
        default=True,
    )
    bpy.types.Scene.prop_solidcraft_usd_render_setup = bpy.props.StringProperty(
        name="Render Setup",
        description="Optional saved SolidCraft render setup name for USDZ image textures and glass IOR",
        default="",
    )
    bpy.types.Scene.prop_solidcraft_only_visible = bpy.props.BoolProperty(
        name="Only Visible",
        description="Sync only visible bodies from SolidCraft",
        default=True,
    )
    bpy.types.Scene.prop_solidcraft_unit_scale = bpy.props.FloatProperty(
        name="Unit Scale",
        description="Scale factor applied to imported geometry (0.001 converts SolidCraft mm to Blender meters)",
        default=0.001,
        min=0.0001,
        max=1000.0,
        precision=4,
    )
    bpy.types.Scene.prop_solidcraft_weld_vertices = bpy.props.BoolProperty(
        name="Weld Vertices",
        description="Merge coincident vertices in 3MF meshes for clean smooth shading and edge selection",
        default=True,
    )
    bpy.types.Scene.prop_solidcraft_quad_mode = bpy.props.EnumProperty(
        name="Quad Faces",
        description="How to convert triangulated CAD meshes into quad faces",
        items=[
            ("ALL_QUADS", "All Quads (100%)", "Join triangle pairs then subdivide remaining triangles so 100% of faces are quads"),
            ("JOIN", "Join Quads (Low Poly)", "Merge adjacent triangle pairs into quads without adding vertices (some triangles may remain)"),
            ("NONE", "Off (Triangles)", "Keep original triangulated CAD geometry"),
        ],
        default="ALL_QUADS",
    )
    bpy.types.Scene.prop_solidcraft_live_interval = bpy.props.FloatProperty(
        name="Poll Interval",
        description="Seconds between background design checks while Live Link is enabled",
        default=1.5,
        min=0.5,
        max=30.0,
    )
    bpy.types.WindowManager.solidcraft_busy = bpy.props.BoolProperty(
        name="SolidCraft Busy",
        default=False,
        options={'HIDDEN'},
    )
    bpy.types.WindowManager.solidcraft_status = bpy.props.StringProperty(
        name="SolidCraft Status",
        default="",
        options={'HIDDEN'},
    )

    cinema_ui.register_card()

    def _auto_upd_enabled():
        addon = bpy.context.preferences.addons.get(__package__)
        return bool(addon and getattr(addon.preferences, "auto_check_updates", True))

    updater.schedule_startup_check(_auto_upd_enabled)


def unregister():
    cinema_ui.unregister_card()

    try:
        solidcraft_client.disconnect()
    except Exception:
        pass

    bpy.types.VIEW3D_MT_edit_mesh_select_similar.remove(select_similar)

    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)

    for prop in (
        "prop_solidcraft_server",
        "prop_solidcraft_token",
        "prop_solidcraft_export_format",
        "prop_solidcraft_mesh_quality",
        "prop_solidcraft_chord_mm",
        "prop_solidcraft_glb_hierarchy",
        "prop_solidcraft_usd_render_setup",
        "prop_solidcraft_only_visible",
        "prop_solidcraft_unit_scale",
        "prop_solidcraft_weld_vertices",
        "prop_solidcraft_quad_mode",
        "prop_solidcraft_live_interval",
    ):
        if hasattr(bpy.types.Scene, prop):
            delattr(bpy.types.Scene, prop)

    for prop in ("solidcraft_busy", "solidcraft_status"):
        if hasattr(bpy.types.WindowManager, prop):
            delattr(bpy.types.WindowManager, prop)


if __name__ == "__main__":
    register()
