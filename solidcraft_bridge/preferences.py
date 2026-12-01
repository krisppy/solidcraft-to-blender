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

    def get_resolved_cli_path(self) -> str:
        if self.cli_path:
            expanded = bpy.path.abspath(self.cli_path)
            if os.path.isfile(expanded):
                return expanded
        return find_solidcraft_cli()

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "cli_path")
        layout.prop(self, "temp_dir")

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
