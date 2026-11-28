# SolidCraft Bridge for Blender (`v1.1.2`)

A Plasticity-style live bridge addon that syncs parametric CAD models from **SolidCraft** directly into **Blender** (4.2+ / 5.x) with zero external Python dependencies.

## Features
- **In-Place Mesh Updates:** Updates `SolidCraft/<Design>/Inbox` meshes in-place so Blender materials, modifiers, UV seams, and transforms are preserved across syncs.
- **Quad Faces:** Automatically converts triangulated CAD exports into quad faces (`tris_to_quads`) while strictly preserving CAD B-Rep face boundaries and sharp edges.
- **CAD Face ID Utilities:** Supports `3mf-tagged` exports (with automatic dihedral-angle fallback) to power **Select SolidCraft Face(s)**, **Select SolidCraft Edges**, **Auto Mark Edges**, **Merge UV Seams**, and **Paint SolidCraft Faces**.
- **Live Link:** Background polling via `inspect_design(measure=False)` automatically re-syncs only when your SolidCraft design actually changes.
- **Undo-Safe:** Rescans the `Inbox` collection before every sync.

## Installation
1. Download the latest `solidcraft-blender-addon-v1.1.2.zip` from [Releases](https://github.com/krisppy/solidcraft-to-blender/releases) (or zip the `solidcraft_bridge/` folder).
2. In **Blender**, go to **Edit → Preferences → Add-ons**.
3. Click the top-right drop-down (or **Install...**) → **Install from Disk...** and select `solidcraft-blender-addon-v1.1.2.zip`.
4. Enable **Object: SolidCraft Bridge**.
5. Expand the addon preferences and verify `solidcraft-cli` was auto-detected (or browse to `solidcraft-cli.exe`).

## Usage
1. In **SolidCraft**, enable the local Control Channel in **Preferences** (or launch SolidCraft with `solidcraft --control 7878`).
2. In **Blender**, open the 3D Viewport sidebar (`N`) → **SolidCraft** tab.
3. Click **Connect** (leave `Host:Port` blank for auto-detection, or enter `127.0.0.1:7878`).
4. Click **Refresh** to pull your model, or **Live Link** for automatic updates.

## Requirements
- **Blender** 4.2.0 or newer
- **SolidCraft** with `solidcraft-cli`

## License
GNU General Public License v3.0 or later (`GPL-3.0-or-later`).
