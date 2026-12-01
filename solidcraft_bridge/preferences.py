import glob
import os
import platform
import shutil

import bpy


def find_solidcraft_cli() -> str:
    """Locate the solidcraft-cli executable across Windows, macOS, and Linux."""
    found = shutil.which("solidcraft-cli")
    if found:
        return found

    # Check alongside solidcraft desktop executable if solidcraft is on PATH
    app_exe = shutil.which("solidcraft")
    if app_exe:
        app_dir = os.path.dirname(os.path.realpath(app_exe))
        cli_name = "solidcraft-cli.exe" if platform.system() == "Windows" else "solidcraft-cli"
        sibling = os.path.join(app_dir, cli_name)
        if os.path.isfile(sibling):
            return sibling

    system = platform.system()
    candidates = []

    if system == "Windows":
        local_app = os.environ.get("LOCALAPPDATA", "")
        program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        program_files_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        user_profile = os.environ.get("USERPROFILE", "")

        candidates.extend([
            os.path.join(program_files, "SolidCraft", "solidcraft-cli.exe"),
            os.path.join(local_app, "Programs", "SolidCraft", "solidcraft-cli.exe"),
            os.path.join(local_app, "SolidCraft", "solidcraft-cli.exe"),
            os.path.join(program_files_x86, "SolidCraft", "solidcraft-cli.exe"),
            os.path.join(user_profile, ".cargo", "bin", "solidcraft-cli.exe"),
        ])

        # Also check ArtCraft Launcher install directories if present
        if local_app:
            for pattern in (
                os.path.join(local_app, "ArtCraft", "**", "solidcraft-cli.exe"),
                os.path.join(local_app, "Programs", "ArtCraft", "**", "solidcraft-cli.exe"),
            ):
                candidates.extend(glob.glob(pattern, recursive=True))

    elif system == "Darwin":
        home = os.path.expanduser("~")
        candidates.extend([
            "/Applications/SolidCraft.app/Contents/MacOS/solidcraft-cli",
            os.path.join(home, "Applications", "SolidCraft.app", "Contents", "MacOS", "solidcraft-cli"),
            "/usr/local/bin/solidcraft-cli",
            "/opt/homebrew/bin/solidcraft-cli",
            os.path.join(home, ".cargo", "bin", "solidcraft-cli"),
        ])
    else:
        home = os.path.expanduser("~")
        candidates.extend([
            "/usr/local/bin/solidcraft-cli",
            "/usr/bin/solidcraft-cli",
            os.path.join(home, ".local", "bin", "solidcraft-cli"),
            os.path.join(home, ".cargo", "bin", "solidcraft-cli"),
        ])

    for path in candidates:
        if path and os.path.isfile(path):
            return path

    return ""


def _redraw_viewports(self, context):
    try:
        for win in bpy.context.window_manager.windows:
            for area in win.screen.areas:
                if area.type == "VIEW_3D":
                    area.tag_redraw()
    except Exception:
        pass


class SolidCraftPreferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    cli_path: bpy.props.StringProperty(
        name="solidcraft-cli Path",
        description="Full path to the solidcraft-cli executable (leave blank to auto-detect)",
        subtype='FILE_PATH',
        default="",
    )

    temp_dir: bpy.props.StringProperty(
        name="Bridge Scratch Folder",
        description="Optional folder for temporary bridge exports (leave blank to use system temp)",
        subtype='DIR_PATH',
        default="",
    )

    ui_style: bpy.props.EnumProperty(
        name="Interface Style",
        description="Choose between the Cinema Slate floating viewport card or Blender's classic N-Panel",
        items=[
            ("CARD", "Floating Card (Cinema Slate)", "Modern top-lit floating card in the 3D Viewport"),
            ("CLASSIC", "Classic Blender Panel", "Standard Blender N-Panel sidebar layout"),
        ],
        default="CARD",
        update=_redraw_viewports,
    )

    ui_brightness: bpy.props.FloatProperty(
        name="Card Brightness",
        description="Adjust the surface brightness of the Cinema Slate floating card",
        default=1.0,
        min=0.75,
        max=1.35,
        precision=2,
        update=_redraw_viewports,
    )

    ui_corner_radius: bpy.props.FloatProperty(
        name="Corner Radius",
        description="Corner rounding of the Cinema Slate card and controls",
        default=8.0,
        min=2.0,
        max=14.0,
        precision=0,
        update=_redraw_viewports,
    )

    ui_cta_style: bpy.props.EnumProperty(
        name="Primary Button Accent",
        description="Accent color used for primary action buttons",
        items=[
            ("AMBER", "Amber Hero", "Warm amber primary CTA with electric cyan active states"),
            ("CYAN", "Cyan Hero", "Electric cyan primary CTA matching active controls"),
        ],
        default="AMBER",
        update=_redraw_viewports,
    )

    auto_check_updates: bpy.props.BoolProperty(
        name="Auto-check for updates on startup",
        description="Check GitHub Releases once every 24 hours when Blender starts (requires Online Access)",
        default=True,
    )

    def get_resolved_cli_path(self) -> str:
        if self.cli_path:
            expanded = bpy.path.abspath(self.cli_path)
            if os.path.isfile(expanded):
                return expanded
        return find_solidcraft_cli()

    def draw(self, context):
        from . import updater

        layout = self.layout
        layout.prop(self, "cli_path")
        layout.prop(self, "temp_dir")

        ui_box = layout.box()
        ui_box.label(text="Interface (Cinema Slate):", icon='WINDOW')
        ui_box.prop(self, "ui_style")
        if self.ui_style == "CARD":
            row = ui_box.row(align=True)
            row.prop(self, "ui_brightness")
            row.prop(self, "ui_corner_radius")
            ui_box.prop(self, "ui_cta_style")

        updater.draw_prefs_box(layout, self, "solidcraft.check_updates", "solidcraft.open_release_page")

        resolved = self.get_resolved_cli_path()
        box = layout.box()
        if resolved:
            box.label(text=f"Detected CLI: {resolved}", icon='CHECKMARK')
        else:
            box.label(text="solidcraft-cli not found automatically. Set path above.", icon='ERROR')

        box.separator()
        box.label(text="Setup in SolidCraft:", icon='INFO')
        box.label(text="1. Enable the Control Channel in SolidCraft Preferences (or launch with --control 7878).")
        box.label(text="2. In Blender, open View3D > Sidebar (N) > SolidCraft and click Connect.")


class CheckUpdatesButton(bpy.types.Operator):
    bl_idname = "solidcraft.check_updates"
    bl_label = "Check for Updates"
    bl_description = "Check GitHub Releases for a newer version of SolidCraft Bridge"

    def execute(self, context):
        from . import updater
        updater.check_async(force=True)
        return {'FINISHED'}


class OpenReleasePageButton(bpy.types.Operator):
    bl_idname = "solidcraft.open_release_page"
    bl_label = "Open Release Page"
    bl_description = "Open the latest SolidCraft Bridge release page on GitHub"

    def execute(self, context):
        from . import updater
        updater.open_release_page()
        return {'FINISHED'}
