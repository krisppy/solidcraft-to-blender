# SolidCraft Bridge for Blender (v1.5.1)

A Plasticity-style live bridge addon that syncs parametric CAD models from **SolidCraft** directly into **Blender** (4.2+ / 5.x) with zero external Python dependencies.

## Features
- **Cinema Slate Floating Viewport UI:** Zero-dependency `gpu` + `blf` floating card in the 3D Viewport with 1-click format/quality/quad chips, interactive sliders, animated hover tooltips, and a 1-click toggle to Blender's Classic N-Panel.
- **In-Place Mesh Updates:** Updates `SolidCraft/<Design>/Inbox` meshes in-place so Blender materials, modifiers, UV seams, and transforms are preserved across syncs.
- **Mesh Quality & Chord Control:** Choose `Standard`, `Fine`, `Finest`, or `Custom Chord (mm)` tessellation accuracy directly in the SolidCraft panel (`solidcraft-cli 0.51+`).
- **Multiple Export Formats:** Supports `3mf-tagged`, `3mf`, `usdz`, `usdc`, `glb`, `obj`, and `stl`.
- **Quad Faces:** Converts triangulated CAD exports into quad faces (`All Quads (100%)`, `Join Quads (Low Poly)`, or `Off`) while strictly preserving CAD B-Rep face boundaries and sharp edges.
- **CAD Face ID Utilities:** Supports `3mf-tagged` exports (with automatic dihedral-angle fallback) to power **Select SolidCraft Face(s)**, **Select SolidCraft Edges**, **Auto Mark Edges**, **Merge UV Seams**, and **Paint SolidCraft Faces**.
- **Instant Event-Driven Live Link:** Subscribes to `solidcraft://design` MCP resource updates (`solidcraft-cli 0.53+`) with revision-based polling fallback.
- **Open Design Tab Switcher:** Switch between open SolidCraft desktop tabs directly from the Blender panel (`solidcraft-cli 0.53+`).
- **Export Diagnostics:** Surfaces skipped unmeshable bodies and export warnings in Blender's status bar and console.
- **Undo-Safe:** Rescans the `Inbox` collection before every sync.

## Installation
1. In **Blender**, go to **Edit → Preferences → Add-ons**.
2. Click the top-right drop-down (or **Install...**) → **Install from Disk...** and select `solidcraft-blender-addon-v1.5.1.zip`.
3. Enable **Object: SolidCraft Bridge** and **restart Blender once** so the Cinema Slate floating viewport card initializes cleanly.
4. Expand the addon preferences and verify `solidcraft-cli` was auto-detected (or browse to `solidcraft-cli.exe`).

## Usage
1. In **SolidCraft**, enable the local Control Channel in **Preferences** (or launch SolidCraft with `solidcraft --control 7878`).
2. In **Blender**, open the 3D Viewport sidebar (`N`) → **SolidCraft** tab.
3. Click **Connect** (leave `Host:Port` blank for auto-detection, or enter `127.0.0.1:7878` and optional `Token`).
4. Click **Refresh** to pull your model, or **Live Link** for automatic updates.
