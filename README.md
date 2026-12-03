<p align="center">
  <img src="assets/banner.jpg" alt="SolidCraft Bridge — Live CAD to Blender Bridge" width="560" />
</p>

<h1 align="center">SolidCraft Bridge for Blender</h1>

<p align="center">
  <a href="https://github.com/krisppy/solidcraft-to-blender/releases/latest"><img src="https://img.shields.io/github/v/release/krisppy/solidcraft-to-blender?style=flat-square&color=f97316" alt="Latest Release" /></a>
  <img src="https://img.shields.io/badge/Blender-4.2%2B%20%7C%205.x-EA7600?style=flat-square&logo=blender&logoColor=white" alt="Blender 4.2+ / 5.x" />
  <img src="https://img.shields.io/badge/SolidCraft-CLI%200.54%2B-06b6d4?style=flat-square" alt="SolidCraft CLI 0.54+" />
  <img src="https://img.shields.io/badge/License-GPL--3.0--or--later-blue?style=flat-square" alt="License" />
</p>

A Plasticity-style live bridge addon that syncs parametric CAD models from **SolidCraft** directly into **Blender** (4.2+ / 5.x) with zero external Python dependencies.

> **Support Development ($3+ on Gumroad):** SolidCraft Bridge is open-source. If it saves you time in your pipeline, please consider picking it up for **$3+ on [Gumroad](https://pkrisppy.gumroad.com/l/dsmvir)** — every purchase directly helps support ongoing maintenance and new free 3D tools.

## Cinema Slate Viewport UI
<p align="center">
  <img src="assets/solidcraft-n-panel.png" alt="SolidCraft Bridge Cinema Slate Floating Card UI with Animated Hover Tooltip" width="520" />
</p>

- **Floating Viewport Card (`gpu` + `blf`):** Modern top-lit Charcoal Slate, Electric Cyan, and Warm Amber interface directly in the 3D Viewport with 1-click format/quality/quad chips, interactive sliders, and animated hover tooltips explaining CAD features visually.
- **Instant Classic Panel Toggle:** Switch between the Cinema Slate floating card and Blender's native N-Panel in one click from the card footer or Add-on Preferences (where you can also tune Brightness, Corner Radius, and CTA Accent).

## Features
- **In-Place Mesh Updates:** Updates `SolidCraft/<Design>/Inbox` meshes in-place so Blender materials, modifiers, UV seams, and transforms are preserved across syncs.
- **Mesh Quality & Chord Control:** Choose `Standard`, `Fine`, `Finest`, or an explicit `Custom Chord (mm)` tessellation tolerance directly from the Blender panel (`solidcraft-cli 0.51+`).
- **Multiple Export Formats:** Supports `3mf-tagged` (B-Rep face IDs), `3mf`, `usdz` / `usdc` (native Z-up OpenUSD in meters with materials, decals, and optional SolidCraft Render Setup PBR/glass textures), `glb` (PBR + Glass transmission + optional hierarchy), `obj`, and `stl`.
- **Quad Faces:** Converts triangulated CAD exports into quad faces (`All Quads (100%)`, `Join Quads (Low Poly)`, or `Off`) while strictly preserving CAD B-Rep face boundaries and sharp edges.
- **CAD Face ID Utilities:** Supports `3mf-tagged` exports (with automatic dihedral-angle fallback) to power **Select SolidCraft Face(s)**, **Select SolidCraft Edges**, **Auto Mark Edges**, **Merge UV Seams**, and **Paint SolidCraft Faces**.
- **Instant Event-Driven Live Link:** Subscribes to `solidcraft://design` MCP resource updates (`solidcraft-cli 0.53+`) to sync immediately when your design changes, with revision-based polling fallback.
- **Open Design Tab Switcher:** List and switch between open SolidCraft desktop tabs directly from Blender (`solidcraft-cli 0.53+`).
- **Export Diagnostics:** Surfaces skipped unmeshable bodies and export warnings in Blender's status bar and console.
- **Undo-Safe:** Rescans the `Inbox` collection before every sync.

## Installation
1. Download the latest `solidcraft-blender-addon-v1.5.3.zip` from [Releases](https://github.com/krisppy/solidcraft-to-blender/releases) (or zip the `solidcraft_bridge/` folder).
2. In **Blender**, go to **Edit → Preferences → Add-ons**.
3. Click the top-right drop-down (or **Install...**) → **Install from Disk...** and select `solidcraft-blender-addon-v1.5.3.zip`.
4. Enable **Object: SolidCraft Bridge**.
5. Expand the addon preferences and verify `solidcraft-cli` was auto-detected (or browse to `solidcraft-cli.exe`).

> [!IMPORTANT]
> **Restart Blender once after installing or upgrading** so the **Cinema Slate** floating viewport card initializes cleanly.

## Usage
1. In **SolidCraft**, enable the local Control Channel in **Preferences** (or launch SolidCraft with `solidcraft --control 7878`).
2. In **Blender**, open the 3D Viewport sidebar (`N`) → **SolidCraft** tab.
3. Click **Connect** (leave `Host:Port` blank for auto-detection, or enter `127.0.0.1:7878` and optional auth `Token`).
4. Click **Refresh** to pull your model, or **Live Link** for automatic updates.

## Requirements
- **Blender** 4.2.0 or newer
- **SolidCraft** with `solidcraft-cli` (`0.54+` recommended via `--all-tools`; backwards-compatible with `0.53.x` and older builds)

## Support, Feedback & Discussions
- **Bug Reports & Feature Requests:** Open a structured report in **[Issues](https://github.com/krisppy/solidcraft-to-blender/issues/new/choose)**.
- **Questions, Ideas & Show and Tell:** Join the community in **[Discussions](https://github.com/krisppy/solidcraft-to-blender/discussions)**.

## License
GNU General Public License v3.0 or later (`GPL-3.0-or-later`).
