bl_info = {
    "name": "SolidCraft Bridge",
    "description": "Live bridge from SolidCraft parametric CAD to Blender via solidcraft-cli MCP",
    "author": "SolidCraft Bridge Contributors",
    "version": (1, 1, 2),
    "blender": (4, 2, 0),
    "location": "View3D > Sidebar > SolidCraft",
    "category": "Object",
}


def get_version_string():
    return ".".join(str(v) for v in bl_info["version"])


import bpy

from .client import SolidCraftClient
from .handler import SceneHandler

handler = SceneHandler()
solidcraft_client = SolidCraftClient(handler)
handler.client = solidcraft_client

from . import operators, preferences, ui


def select_similar(self, context):
    self.layout.operator(operators.SelectByFaceIDOperator.bl_idname)


CLASSES = (
    preferences.SolidCraftPreferences,
    ui.ConnectButton,
    ui.DisconnectButton,
    ui.RefreshButton,
    ui.StartLiveLinkButton,
    ui.StopLiveLinkButton,
    ui.OpenPreferencesButton,
    ui.SolidCraftPanel,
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
    bpy.types.Scene.prop_solidcraft_export_format = bpy.props.EnumProperty(
        name="Export Format",
        items=[
            ("3mf-tagged", "3MF Tagged (Face IDs)", "Export 3MF with B-Rep face tags for CAD face selection & edge marking"),
            ("3mf", "3MF", "Standard 3MF mesh export"),
            ("glb", "GLB (Materials)", "Binary glTF export preserving SolidCraft colors/materials"),
            ("obj", "OBJ", "Wavefront OBJ export"),
            ("stl", "STL", "Binary STL export"),
        ],
        default="3mf-tagged",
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


def unregister():
    try:
        solidcraft_client.disconnect()
    except Exception:
        pass

    bpy.types.VIEW3D_MT_edit_mesh_select_similar.remove(select_similar)

    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)

    for prop in (
        "prop_solidcraft_server",
        "prop_solidcraft_export_format",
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
