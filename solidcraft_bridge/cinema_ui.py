"""Cinema Slate — Floating GPU/BLF Viewport Card UI for SolidCraft Bridge.

Zero-dependency modern floating card rendered in Blender's 3D Viewport
(SpaceView3D POST_PIXEL) whenever the SolidCraft sidebar tab is open.
Users can switch instantaneously between this Cinema Slate card and
Blender's classic N-Panel in Add-on Preferences or via the footer toggle.
"""

from __future__ import annotations

import math
import time

import blf
import bpy
import gpu
from gpu_extras.batch import batch_for_shader

from . import get_version_string, solidcraft_client

TAB_NAME = "SolidCraft"
CARD_WIDTH = 286.0
TAB_STRIP_W = 26.0
PAD = 14.0
GAP = 8.0
TIP_DELAY = 0.52
TIP_WIDTH = 232.0
DRIVER_NS_KEY = "_solidcraft_cinema_card_handle"

# ---------------------------------------------------------------------------
# Cinema Slate Design Tokens (Charcoal Slate + Electric Cyan + Warm Amber)
# ---------------------------------------------------------------------------

_BASE_CARD_TOP = (0.102, 0.125, 0.141)
_BASE_CARD_BOT = (0.067, 0.086, 0.098)
_BASE_PANEL_TOP = (0.129, 0.157, 0.176)
_BASE_PANEL_BOT = (0.094, 0.118, 0.133)
_BASE_PANEL_EDGE = (0.200, 0.243, 0.275)
_BASE_CTRL_TOP = (0.169, 0.204, 0.231)
_BASE_CTRL_BOT = (0.133, 0.161, 0.184)
_BASE_CTRL_HOV_TOP = (0.212, 0.255, 0.290)
_BASE_CTRL_HOV_BOT = (0.169, 0.204, 0.231)
_BASE_TRACK = (0.176, 0.216, 0.243)
_BASE_INPUT_BG = (0.051, 0.067, 0.078)

CYAN = (0.275, 0.863, 0.922, 1.0)
CYAN_TOP = (0.424, 0.922, 1.000, 1.0)
CYAN_BOT = (0.141, 0.722, 0.800, 1.0)
CYAN_PICK_TOP = (0.118, 0.310, 0.353, 1.0)
CYAN_PICK_BOT = (0.078, 0.208, 0.243, 1.0)
CYAN_EDGE = (0.275, 0.863, 0.922, 0.58)

AMBER = (1.000, 0.588, 0.212, 1.0)
AMBER_TOP = (1.000, 0.694, 0.369, 1.0)
AMBER_BOT = (0.902, 0.482, 0.118, 1.0)
AMBER_SOFT = (0.235, 0.141, 0.063, 1.0)

TEXT_MAIN = (0.918, 0.941, 0.953, 1.0)
TEXT_SOFT = (0.765, 0.816, 0.847, 1.0)
TEXT_DIM = (0.494, 0.557, 0.600, 1.0)
TEXT_ON_ACCENT = (0.063, 0.082, 0.094, 1.0)
CARD_BORDER = (1.0, 1.0, 1.0, 0.09)
KNOB_COLOR = (0.961, 0.976, 0.988, 1.0)

# ---------------------------------------------------------------------------
# Runtime State
# ---------------------------------------------------------------------------

_STATE = {
    "handle": None,
    "quit": False,
    "failed": None,
    "token": 0,
    "modal_alive": False,
    "was_visible": False,
    "panel_seen": {},    # area_ptr -> timestamp when SolidCraftPanel.draw() ran
    "open_panels": {"conn", "sync", "live", "utils"},
    "regions": {},       # region_ptr -> (widgets, card_rect)
    "hot_region": None,
    "hot_area": None,
    "widgets": [],
    "card_rect": (0.0, 0.0, 0.0, 0.0),
    "hover": None,       # widget index
    "tip": None,         # (widget_index, tip_key, start_time)
    "drag": None,        # widget index being dragged
    "typing": None,      # dict for active inline text/number edit
    "scroll": 0.0,
    "overflow": 0.0,
    "tick_running": False,
}

_SHADERS = {
    "uniform": None,
    "smooth": None,
    "poly": None,
}

_CLIP_BAND = [None]      # (y_min_px, y_max_px) in physical viewport pixels


# ---------------------------------------------------------------------------
# Helpers & Preferences
# ---------------------------------------------------------------------------

def _get_prefs(context=None):
    ctx = context or bpy.context
    try:
        addon = ctx.preferences.addons.get(__package__)
        return addon.preferences if addon else None
    except Exception:
        return None


def is_card_mode_enabled(context=None) -> bool:
    prefs = _get_prefs(context)
    if prefs is None:
        return True
    return getattr(prefs, "ui_style", "CARD") == "CARD"


def _theme_tokens(context=None):
    prefs = _get_prefs(context)
    bright = float(getattr(prefs, "ui_brightness", 1.0)) if prefs else 1.0
    bright = max(0.70, min(1.40, bright))
    r_ctl = float(getattr(prefs, "ui_corner_radius", 8.0)) if prefs else 8.0
    r_ctl = max(2.0, min(14.0, r_ctl))
    cta_mode = getattr(prefs, "ui_cta_style", "AMBER") if prefs else "AMBER"

    def lit(rgb, alpha=1.0):
        return (min(1.0, rgb[0] * bright), min(1.0, rgb[1] * bright), min(1.0, rgb[2] * bright), alpha)

    return {
        "card_top": lit(_BASE_CARD_TOP, 0.96),
        "card_bot": lit(_BASE_CARD_BOT, 0.96),
        "panel_top": lit(_BASE_PANEL_TOP, 1.0),
        "panel_bot": lit(_BASE_PANEL_BOT, 1.0),
        "panel_edge": lit(_BASE_PANEL_EDGE, 1.0),
        "ctrl_top": lit(_BASE_CTRL_TOP, 1.0),
        "ctrl_bot": lit(_BASE_CTRL_BOT, 1.0),
        "ctrl_hov_top": lit(_BASE_CTRL_HOV_TOP, 1.0),
        "ctrl_hov_bot": lit(_BASE_CTRL_HOV_BOT, 1.0),
        "track": lit(_BASE_TRACK, 1.0),
        "input_bg": lit(_BASE_INPUT_BG, 1.0),
        "r_ctl": r_ctl,
        "r_panel": r_ctl + 2.0,
        "r_card": r_ctl * 1.65 + 2.0,
        "cta_top": AMBER_TOP if cta_mode == "AMBER" else CYAN_TOP,
        "cta_bot": AMBER_BOT if cta_mode == "AMBER" else CYAN_BOT,
    }


def _current_tab_name() -> str:
    """Return the live bl_category (respects CleanPanels / Simple Tabs renames)."""
    try:
        from . import ui
        cat = getattr(ui.SolidCraftCardHostPanel, "bl_category", "")
        if cat:
            return cat
    except Exception:
        pass
    return _STATE.get("live_category") or TAB_NAME


def note_panel_drawn(context):
    """Called by SolidCraftCardHostPanel.draw() whenever our sidebar tab is active."""
    area = getattr(context, "area", None)
    if area is None or area.type != "VIEW_3D":
        return
    for r in area.regions:
        if r.type == "UI":
            cat = getattr(r, "active_panel_category", "")
            if cat and cat != "UNSUPPORTED":
                _STATE["live_category"] = cat
            break
    _STATE["panel_seen"][area.as_pointer()] = time.time()
    if not _STATE["was_visible"]:
        _STATE["was_visible"] = True
        area.tag_redraw()
    if not _STATE["modal_alive"] and not bpy.app.timers.is_registered(_wake_modal_once):
        bpy.app.timers.register(_wake_modal_once, first_interval=0.0)


def _area_shows_card(context, area) -> bool:
    if not is_card_mode_enabled(context) or _STATE.get("failed"):
        return False
    if area is None or area.type != "VIEW_3D":
        return False
    space = area.spaces.active
    if not getattr(space, "show_region_ui", False):
        return False
    expected = _current_tab_name()
    for region in area.regions:
        if region.type == "UI":
            if region.width < 40:
                return False
            cat = getattr(region, "active_panel_category", "")
            if cat in (TAB_NAME, expected) or (cat and cat == _STATE.get("live_category")):
                return True
            if cat in ("", "UNSUPPORTED"):
                last_seen = _STATE["panel_seen"].get(area.as_pointer(), 0.0)
                return (time.time() - last_seen) < 2.0
            return False
    return False


def _any_viewport_showing() -> bool:
    if not is_card_mode_enabled():
        return False
    try:
        for win in bpy.context.window_manager.windows:
            for area in win.screen.areas:
                if _area_shows_card(bpy.context, area):
                    return True
    except Exception:
        pass
    return False


def _tag_redraw_all():
    try:
        for win in bpy.context.window_manager.windows:
            for area in win.screen.areas:
                if area.type == "VIEW_3D":
                    area.tag_redraw()
    except Exception:
        pass


def _file_browser_open(context) -> bool:
    try:
        wm = context.window_manager
        main = context.window
        for win in wm.windows:
            if win == main:
                continue
            for area in win.screen.areas:
                if area.type == "FILE_BROWSER":
                    return True
    except Exception:
        pass
    return False


# ---------------------------------------------------------------------------
# GPU & BLF Drawing Primitives (with manual Y-band clipping)
# ---------------------------------------------------------------------------

def _get_shader(kind: str):
    sh = _SHADERS.get(kind)
    if sh is not None:
        return sh if sh is not False else None
    builtin_map = {
        "uniform": "UNIFORM_COLOR",
        "smooth": "SMOOTH_COLOR",
        "poly": "POLYLINE_UNIFORM_COLOR",
    }
    try:
        sh = gpu.shader.from_builtin(builtin_map[kind])
        _SHADERS[kind] = sh
        return sh
    except Exception:
        _SHADERS[kind] = False
        return None


def _rounded_rect_tris(x, y, w, h, r, steps=5):
    r = max(0.0, min(r, w * 0.5, h * 0.5))
    pts = []
    corners = (
        (x + w - r, y + h - r, 0.0),
        (x + r, y + h - r, math.pi * 0.5),
        (x + r, y + r, math.pi),
        (x + w - r, y + r, math.pi * 1.5),
    )
    for cx, cy, a0 in corners:
        for i in range(steps + 1):
            a = a0 + (math.pi * 0.5) * (i / steps)
            pts.append((cx + math.cos(a) * r, cy + math.sin(a) * r))
    mid = (x + w * 0.5, y + h * 0.5)
    tris = []
    n = len(pts)
    for i in range(n):
        tris.extend((mid, pts[i], pts[(i + 1) % n]))
    return tris


def _clip_y_range(y, h):
    band = _CLIP_BAND[0]
    if band is None:
        return (y, h)
    y0, y1 = band
    top = min(y + h, y1)
    bot = max(y, y0)
    if top - bot <= 0.0:
        return None
    return (bot, top - bot)


def _inside_band(y, h=0.0) -> bool:
    band = _CLIP_BAND[0]
    return band is None or (y >= band[0] and y + h <= band[1])


def _draw_fill(x, y, w, h, r, color):
    if w <= 0.0 or h <= 0.0:
        return
    cut = _clip_y_range(y, h)
    if cut is None:
        return
    sh = _get_shader("uniform")
    if sh is None:
        return
    pts = _rounded_rect_tris(x, y, w, h, r)
    if cut != (y, h):
        y0, ch = cut
        pts = [(p[0], min(max(p[1], y0), y0 + ch)) for p in pts]
    sh.bind()
    sh.uniform_float("color", color)
    batch_for_shader(sh, "TRIS", {"pos": pts}).draw(sh)


def _draw_grad_v(x, y, w, h, r, c_bot, c_top):
    if w <= 0.0 or h <= 0.0:
        return
    cut = _clip_y_range(y, h)
    if cut is None:
        return
    sh = _get_shader("smooth")
    if sh is None:
        _draw_fill(x, y, w, h, r, c_bot)
        return
    pts = _rounded_rect_tris(x, y, w, h, r)
    if cut != (y, h):
        y0, ch = cut
        pts = [(p[0], min(max(p[1], y0), y0 + ch)) for p in pts]
    hh = h if h > 1e-6 else 1.0
    cols = []
    for p in pts:
        t = max(0.0, min(1.0, (p[1] - y) / hh))
        cols.append((
            c_bot[0] + (c_top[0] - c_bot[0]) * t,
            c_bot[1] + (c_top[1] - c_bot[1]) * t,
            c_bot[2] + (c_top[2] - c_bot[2]) * t,
            c_bot[3] + (c_top[3] - c_bot[3]) * t,
        ))
    sh.bind()
    batch_for_shader(sh, "TRIS", {"pos": pts, "color": cols}).draw(sh)


def _draw_grad_h(x, y, w, h, r, c_left, c_right):
    """Horizontal gradient fill (used for the signature Amber -> Cyan bar)."""
    if w <= 0.0 or h <= 0.0:
        return
    cut = _clip_y_range(y, h)
    if cut is None:
        return
    sh = _get_shader("smooth")
    if sh is None:
        _draw_fill(x, y, w, h, r, c_right)
        return
    pts = _rounded_rect_tris(x, y, w, h, r)
    if cut != (y, h):
        y0, ch = cut
        pts = [(p[0], min(max(p[1], y0), y0 + ch)) for p in pts]
    ww = w if w > 1e-6 else 1.0
    cols = []
    for p in pts:
        t = max(0.0, min(1.0, (p[0] - x) / ww))
        cols.append((
            c_left[0] + (c_right[0] - c_left[0]) * t,
            c_left[1] + (c_right[1] - c_left[1]) * t,
            c_left[2] + (c_right[2] - c_left[2]) * t,
            c_left[3] + (c_right[3] - c_left[3]) * t,
        ))
    sh.bind()
    batch_for_shader(sh, "TRIS", {"pos": pts, "color": cols}).draw(sh)


def _draw_polyline(pts, width, color, closed=False):
    if len(pts) < 2:
        return
    band = _CLIP_BAND[0]
    if band is not None:
        ys = [p[1] for p in pts]
        if min(ys) < band[0] - 1.0 or max(ys) > band[1] + 1.0:
            return
    sh = _get_shader("poly")
    if sh is None:
        return
    pl = list(pts) + ([pts[0]] if closed else [])
    vp = gpu.state.viewport_get()
    sh.bind()
    sh.uniform_float("viewportSize", (float(vp[2]), float(vp[3])))
    sh.uniform_float("lineWidth", float(width))
    sh.uniform_float("color", color)
    batch_for_shader(sh, "LINE_STRIP", {"pos": pl}).draw(sh)


def _text_width(text: str, size: float, scale: float) -> float:
    blf.size(0, size * scale)
    return blf.dimensions(0, text)[0] / scale


def _truncate(text: str, max_w: float, size: float, scale: float) -> str:
    if max_w <= 0:
        return text
    if _text_width(text, size, scale) <= max_w:
        return text
    t = text
    while len(t) > 2 and _text_width(t + "...", size, scale) > max_w:
        t = t[:-1]
    return t + "..."


def _draw_text(text: str, x, y, size, color, scale, mid=None, right=None, bold=False, max_w=None):
    if not _inside_band(y - 1.0 * scale, size * scale * 1.35):
        return
    if max_w is not None:
        text = _truncate(text, max_w, size, scale)
    blf.size(0, size * scale)
    blf.color(0, *color)
    if mid is not None or right is not None:
        tw, _ = blf.dimensions(0, text)
        x = (mid - tw * 0.5) if mid is not None else (right - tw)
    blf.position(0, x, y, 0)
    blf.draw(0, text)
    if bold:
        blf.position(0, x + max(0.6, 0.5 * scale), y, 0)
        blf.draw(0, text)


def _wrap_text(text: str, max_w: float, size: float, scale: float):
    words = text.split()
    lines, cur = [], ""
    for wd in words:
        cand = (cur + " " + wd).strip()
        if cur and _text_width(cand, size, scale) > max_w:
            lines.append(cur)
            cur = wd
        else:
            cur = cand
    if cur:
        lines.append(cur)
    return lines or [""]


# ---------------------------------------------------------------------------
# Animated Hover Tooltips
# ---------------------------------------------------------------------------

TIPS = {
    "quad_mode": (
        "Quad Conversion",
        "Converts triangulated CAD exports into clean quads. All Quads guarantees 100% quad topology; Join keeps polygon count low.",
        "quads",
    ),
    "quality": (
        "Mesh Tessellation Quality",
        "Controls SolidCraft's chord tolerance on curved CAD faces. Finer settings give smoother fillets at higher polygon counts.",
        "tess",
    ),
    "live_link": (
        "Live Link (Instant + Fallback)",
        "Subscribes to SolidCraft 0.53+ design push events for instant updates, with background polling as automatic fallback.",
        "pulse",
    ),
    "weld": (
        "Weld Coincident Vertices",
        "Merges split 3MF vertices along CAD edges so smooth shading, bevels, and edge loops work cleanly.",
        "weld",
    ),
    "mark_edges": (
        "Auto Mark CAD Edges",
        "Uses SolidCraft B-Rep Face IDs to automatically mark sharp edges and UV seams along real CAD boundaries.",
        "edges",
    ),
    "format": (
        "Export Format",
        "3MF Tagged carries exact B-Rep Face IDs for CAD face tools. USDZ/USDC/GLB preserve SolidCraft materials and hierarchy.",
        None,
    ),
}


def _draw_tip_diagram(kind: str, x, y, w, h, phase: float, scale: float):
    # Inner dark canvas
    _draw_fill(x * scale, y * scale, w * scale, h * scale, 6.0 * scale, (0.045, 0.060, 0.070, 1.0))
    cx = (x + w * 0.5) * scale
    cy = (y + h * 0.5) * scale

    if kind == "quads":
        # Morphing diagonals fading out from triangulated grid to clean quads
        side = min(w - 28.0, h - 18.0)
        ox = x + (w - side) * 0.5
        oy = y + (h - side) * 0.5
        cells = 3
        step = side / cells
        tri_alpha = 0.5 + 0.5 * math.cos(phase * math.pi * 2.0)
        # Diagonals (triangles) fade in & out
        if tri_alpha > 0.08:
            col_d = (AMBER[0], AMBER[1], AMBER[2], 0.75 * tri_alpha)
            for ix in range(cells):
                for iy in range(cells):
                    x0 = (ox + ix * step) * scale
                    y0 = (oy + iy * step) * scale
                    x1 = (ox + (ix + 1) * step) * scale
                    y1 = (oy + (iy + 1) * step) * scale
                    _draw_polyline([(x0, y0), (x1, y1)], 1.3 * scale, col_d)
        # Clean quad grid highlights in cyan when diagonals fade
        col_q = (CYAN[0], CYAN[1], CYAN[2], 0.45 + 0.55 * (1.0 - tri_alpha))
        for i in range(cells + 1):
            px = (ox + i * step) * scale
            py = (oy + i * step) * scale
            _draw_polyline([(px, oy * scale), (px, (oy + side) * scale)], 1.6 * scale, col_q)
            _draw_polyline([(ox * scale, py), ((ox + side) * scale, py)], 1.6 * scale, col_q)

    elif kind == "tess":
        # Curve refining from coarse segments to smooth arc
        segs = 3 + int(round((0.5 - 0.5 * math.cos(phase * math.pi * 2.0)) * 11))
        rad = min(w * 0.34, h * 0.38)
        pts = []
        for i in range(segs + 1):
            a = math.pi * (0.15 + 0.70 * (i / segs))
            pts.append((cx + math.cos(a) * rad * scale, (y + h * 0.24) * scale + math.sin(a) * rad * scale))
        _draw_polyline(pts, 2.2 * scale, CYAN)
        for p in pts:
            _draw_fill(p[0] - 2.4 * scale, p[1] - 2.4 * scale, 4.8 * scale, 4.8 * scale, 2.4 * scale, AMBER)

    elif kind == "pulse":
        # SolidCraft node -> animated pulse -> Blender node
        lx = (x + 34.0) * scale
        rx = (x + w - 34.0) * scale
        _draw_polyline([(lx, cy), (rx, cy)], 2.0 * scale, (0.25, 0.32, 0.36, 1.0))
        t = phase % 1.0
        px = lx + (rx - lx) * t
        _draw_polyline([(lx, cy), (px, cy)], 2.4 * scale, CYAN)
        _draw_fill(lx - 8.0 * scale, cy - 8.0 * scale, 16.0 * scale, 16.0 * scale, 4.0 * scale, AMBER)
        _draw_fill(rx - 8.0 * scale, cy - 8.0 * scale, 16.0 * scale, 16.0 * scale, 4.0 * scale, CYAN)
        _draw_fill(px - 4.0 * scale, cy - 4.0 * scale, 8.0 * scale, 8.0 * scale, 4.0 * scale, TEXT_MAIN)

    elif kind == "weld":
        # Two split vertices merging into one cyan dot
        sep = (0.5 + 0.5 * math.cos(phase * math.pi * 2.0)) * 18.0
        _draw_polyline([((x + 26.0) * scale, cy), ((x + w - 26.0) * scale, cy)], 1.6 * scale, (0.28, 0.35, 0.40, 1.0))
        if sep < 2.5:
            _draw_fill(cx - 6.0 * scale, cy - 6.0 * scale, 12.0 * scale, 12.0 * scale, 6.0 * scale, CYAN)
        else:
            _draw_fill(cx - (sep + 4.0) * scale, cy - 4.0 * scale, 8.0 * scale, 8.0 * scale, 4.0 * scale, AMBER)
            _draw_fill(cx + (sep - 4.0) * scale, cy - 4.0 * scale, 8.0 * scale, 8.0 * scale, 4.0 * scale, AMBER)

    elif kind == "edges":
        # Isometric face boundary lighting up sharp cyan edge
        side = min(w - 40.0, h - 20.0)
        ox = x + (w - side) * 0.5
        oy = y + (h - side) * 0.5
        p0 = (ox * scale, oy * scale)
        p1 = ((ox + side) * scale, oy * scale)
        p2 = ((ox + side) * scale, (oy + side) * scale)
        p3 = (ox * scale, (oy + side) * scale)
        glow = 0.4 + 0.6 * abs(math.sin(phase * math.pi))
        _draw_polyline([p0, p1, p2, p3], 2.2 * scale, (CYAN[0], CYAN[1], CYAN[2], glow), closed=True)
        mid_x = (ox + side * 0.5) * scale
        _draw_polyline([(mid_x, oy * scale), (mid_x, (oy + side) * scale)], 2.4 * scale, AMBER)


def _draw_tooltip(card_rect, scale: float):
    tip_state = _STATE.get("tip")
    if not tip_state:
        return
    _, tip_key, t0 = tip_state
    elapsed = time.time() - t0
    if elapsed < TIP_DELAY:
        return
    info = TIPS.get(tip_key)
    if not info:
        return
    title, body, diag = info
    pad = 11.0
    w = TIP_WIDTH
    lines = _wrap_text(body, w - pad * 2.0, 11.0, scale)
    diag_h = 84.0 if diag else 0.0
    h = pad * 2.0 + (diag_h + 8.0 if diag else 0.0) + 18.0 + len(lines) * 15.0

    cx, cy, cw, ch = card_rect
    tx = max(8.0, cx - w - 12.0)
    ty = max(12.0, cy + ch - h - 24.0)

    # Outer cyan hairline + dark body
    _draw_fill((tx - 1.0) * scale, (ty - 1.0) * scale, (w + 2.0) * scale, (h + 2.0) * scale, 11.0 * scale, CYAN_EDGE)
    _draw_grad_v(tx * scale, ty * scale, w * scale, h * scale, 10.0 * scale, (0.063, 0.082, 0.094, 0.98), (0.102, 0.129, 0.145, 0.98))

    cur_y = ty + h - pad
    if diag:
        cur_y -= diag_h
        phase = ((elapsed - TIP_DELAY) / 2.2) % 1.0
        _draw_tip_diagram(diag, tx + pad, cur_y, w - pad * 2.0, diag_h, phase, scale)
        cur_y -= 8.0

    cur_y -= 13.0
    _draw_text(title, (tx + pad) * scale, cur_y * scale, 12.0, CYAN, scale, bold=True)
    cur_y -= 6.0
    for ln in lines:
        cur_y -= 14.5
        _draw_text(ln, (tx + pad) * scale, cur_y * scale, 11.0, TEXT_SOFT, scale)


# ---------------------------------------------------------------------------
# Card Layout Builder (1x logical coordinates)
# ---------------------------------------------------------------------------

def _build_card(context, region):
    scene = context.scene
    wm = context.window_manager
    prefs = _get_prefs(context)
    scale = context.preferences.system.ui_scale or 1.0

    header_h = 0.0
    ui_overlaps = True
    area = getattr(context, "area", None)
    if area is not None:
        for r in area.regions:
            if r.type in {"HEADER", "TOOL_HEADER"}:
                header_h += r.height
            elif r.type == "UI":
                ui_overlaps = (r.x < region.x + region.width)

    right_pad = (TAB_STRIP_W + 4.0) if ui_overlaps else 8.0
    x = max(8.0, region.width / scale - right_pad - CARD_WIDTH)
    top = (region.height - header_h) / scale - 8.0

    widgets = []
    outer_l = x + PAD
    outer_w = CARD_WIDTH - PAD * 2.0
    inner_l = outer_l + 10.0
    inner_w = outer_w - 20.0
    y = [top - PAD + _STATE["scroll"]]

    def add_w(kind, h, gap=GAP, x_pos=None, w_val=None, **kw):
        kw["kind"] = kind
        lx = inner_l if x_pos is None else x_pos
        lw = inner_w if w_val is None else w_val
        kw["rect"] = (lx, y[0] - h, lw, h)
        widgets.append(kw)
        y[0] -= h + gap
        return kw

    def begin_panel(key: str, title: str, right_badge: str = ""):
        panel_w = {"kind": "panel", "rect": (outer_l, 0.0, outer_w, 0.0), "top": y[0]}
        widgets.append(panel_w)
        y[0] -= 8.0
        is_open = key in _STATE["open_panels"]
        add_w(
            "panel_head",
            22.0,
            gap=8.0 if is_open else 2.0,
            text=title,
            badge=right_badge,
            is_open=is_open,
            act=("fold", key),
        )
        return is_open, panel_w

    def end_panel(panel_w):
        bottom = y[0] + GAP - 9.0
        panel_w["rect"] = (outer_l, bottom, outer_w, panel_w["top"] - bottom)
        y[0] = bottom - GAP

    def add_chip_row(items, current_val, prop_name, h=26.0, tip=None):
        n = len(items)
        gap_x = 5.0
        cw = (inner_w - gap_x * (n - 1)) / n
        for idx, (code, label) in enumerate(items):
            widgets.append({
                "kind": "chip",
                "rect": (inner_l + idx * (cw + gap_x), y[0] - h, cw, h),
                "text": label,
                "active": current_val == code,
                "tip": tip,
                "act": ("enum", (scene, prop_name, code)),
            })
        y[0] -= h + 6.0

    def add_toggle(label: str, prop_name: str, tip=None):
        val = bool(getattr(scene, prop_name, False))
        add_w(
            "toggle",
            24.0,
            gap=5.0,
            text=label,
            on=val,
            tip=tip,
            act=("bool", (scene, prop_name)),
        )

    def add_slider(label: str, prop_name: str, lo: float, hi: float, decimals: int = 2, suffix: str = "", tip=None):
        val = float(getattr(scene, prop_name, lo))
        shown = f"{val:.{decimals}f}{suffix}"
        add_w(
            "slider",
            36.0,
            gap=6.0,
            text=label,
            shown=shown,
            value=val,
            lo=lo,
            hi=hi,
            decimals=decimals,
            suffix=suffix,
            tip=tip,
            act=("slider", (scene, prop_name, lo, hi, decimals)),
        )

    def add_text_field(label: str, prop_name: str, placeholder: str = "", password: bool = False):
        val = str(getattr(scene, prop_name, ""))
        add_w(
            "textfield",
            40.0,
            gap=6.0,
            label=label,
            value=val,
            placeholder=placeholder,
            password=password,
            act=("text", (scene, prop_name)),
        )

    # Signature 2px Amber -> Cyan brand accent bar
    add_w("topbar", 2.5, gap=10.0, x_pos=outer_l, w_val=outer_w)

    # Header (Logo + Title + Version + Status Dot)
    from . import updater
    connected = solidcraft_client.connected
    busy = bool(wm.solidcraft_busy)
    has_upd = updater.has_update()
    add_w(
        "header",
        34.0,
        gap=10.0,
        x_pos=outer_l,
        w_val=outer_w,
        version=f"{updater.latest_tag()} !" if has_upd else f"v{get_version_string()}",
        has_update=has_upd,
        connected=connected,
        busy=busy,
        act=("op", "solidcraft.open_release_page") if has_upd else None,
    )

    # --- 1. CONNECTION PANEL ---
    conn_badge = (f"v{solidcraft_client.solidcraft_version}" if (connected and solidcraft_client.solidcraft_version)
                  else ("LIVE" if connected else "OFFLINE"))
    is_open, p_conn = begin_panel("conn", "CONNECTION", conn_badge)
    if is_open:
        if connected:
            host_label = solidcraft_client.server or "Auto-detected"
            add_w("info_row", 16.0, gap=4.0, left_text="Host", right_text=host_label, right_color=CYAN)
            if solidcraft_client.design_name:
                add_w(
                    "design_row",
                    24.0,
                    gap=6.0,
                    text=solidcraft_client.design_name,
                    act=("op", "solidcraft.refresh_tabs"),
                )
            if len(solidcraft_client.open_tabs) > 1:
                add_w("sublabel", 14.0, gap=4.0, text="OPEN TABS")
                for tab in solidcraft_client.open_tabs:
                    t_label = tab["name"] + (" *" if tab.get("dirty") else "")
                    add_w(
                        "tab_btn",
                        24.0,
                        gap=4.0,
                        text=t_label,
                        active=bool(tab.get("active")),
                        act=("switch_tab", int(tab.get("index", 0))),
                    )
                y[0] -= 3.0
            add_w("btn", 26.0, gap=4.0, text="Disconnect", act=("op", "solidcraft.disconnect"))
        else:
            cli_ok = bool(prefs and prefs.get_resolved_cli_path())
            if not cli_ok:
                add_w("warn_row", 20.0, gap=5.0, text="solidcraft-cli not found")
                add_w("btn", 26.0, gap=6.0, text="Set CLI Path in Preferences...", act=("op", "solidcraft.open_preferences"))
            add_text_field("Host:Port", "prop_solidcraft_server", placeholder="Auto-detect local SolidCraft")
            if scene.prop_solidcraft_server.strip():
                add_text_field("Auth Token", "prop_solidcraft_token", placeholder="Optional token", password=True)
            add_w(
                "cta",
                34.0,
                gap=4.0,
                text="Connect to SolidCraft" if not busy else "Connecting...",
                enabled=not busy,
                act=("op", "solidcraft.connect"),
            )
    end_panel(p_conn)

    # Status strip (if present)
    if wm.solidcraft_status:
        add_w("status", 24.0, gap=8.0, x_pos=outer_l, w_val=outer_w, text=wm.solidcraft_status, busy=busy)

    # --- 2. SYNC & EXPORT PANEL (Connected) ---
    if connected:
        fmt = scene.prop_solidcraft_export_format
        is_open, p_sync = begin_panel("sync", "SYNC & EXPORT", fmt.upper())
        if is_open:
            add_w(
                "cta",
                34.0,
                gap=9.0,
                text="Sync Geometry" if not busy else "Syncing...",
                enabled=not busy,
                act=("op", "solidcraft.refresh"),
            )
            add_w("sublabel", 14.0, gap=4.0, text="FORMAT", tip="format")
            add_chip_row(
                [("3mf-tagged", "3MF Tag"), ("3mf", "3MF"), ("usdz", "USDZ"), ("usdc", "USDC")],
                fmt,
                "prop_solidcraft_export_format",
                h=24.0,
                tip="format",
            )
            add_chip_row(
                [("glb", "GLB"), ("obj", "OBJ"), ("stl", "STL")],
                fmt,
                "prop_solidcraft_export_format",
                h=24.0,
                tip="format",
            )

            add_w("sublabel", 14.0, gap=4.0, text="MESH QUALITY", tip="quality")
            add_chip_row(
                [("standard", "Std"), ("fine", "Fine"), ("finest", "Finest"), ("custom", "Custom")],
                scene.prop_solidcraft_mesh_quality,
                "prop_solidcraft_mesh_quality",
                h=24.0,
                tip="quality",
            )
            if scene.prop_solidcraft_mesh_quality == "custom":
                add_slider("Chord (mm)", "prop_solidcraft_chord_mm", 0.005, 5.0, decimals=3, suffix=" mm", tip="quality")

            add_w("sublabel", 14.0, gap=4.0, text="QUAD FACES", tip="quad_mode")
            add_chip_row(
                [("ALL_QUADS", "All Quads"), ("JOIN", "Join"), ("NONE", "Off")],
                scene.prop_solidcraft_quad_mode,
                "prop_solidcraft_quad_mode",
                h=24.0,
                tip="quad_mode",
            )

            add_toggle("Only Visible Bodies", "prop_solidcraft_only_visible")
            if fmt in ("3mf-tagged", "3mf", "obj", "stl"):
                add_slider("Unit Scale", "prop_solidcraft_unit_scale", 0.0001, 1.0, decimals=4, suffix="x")
            if fmt in ("3mf-tagged", "3mf"):
                add_toggle("Weld Vertices", "prop_solidcraft_weld_vertices", tip="weld")
            elif fmt == "glb":
                add_toggle("Preserve GLB Hierarchy", "prop_solidcraft_glb_hierarchy")
            elif fmt in ("usdz", "usdc"):
                add_text_field("Render Setup", "prop_solidcraft_usd_render_setup", placeholder="Default setup")
        end_panel(p_sync)

        # --- 3. LIVE LINK PANEL ---
        ll_on = bool(solidcraft_client.live_link)
        is_open, p_live = begin_panel("live", "LIVE LINK", "ACTIVE" if ll_on else "OFF")
        if is_open:
            add_w(
                "live_btn",
                30.0,
                gap=8.0,
                text="Disable Live Link" if ll_on else "Enable Live Link",
                active=ll_on,
                tip="live_link",
                act=("op", "solidcraft.stop_live_link" if ll_on else "solidcraft.start_live_link"),
            )
            add_slider("Poll Fallback", "prop_solidcraft_live_interval", 0.5, 15.0, decimals=1, suffix=" s", tip="live_link")
        end_panel(p_live)

    # --- 4. CAD UTILITIES PANEL ---
    is_open, p_utils = begin_panel("utils", "CAD UTILITIES")
    if is_open:
        half_w = (inner_w - 5.0) * 0.5
        util_rows = (
            (("Auto Mark Edges", "mesh.solidcraft_auto_mark_edges", "mark_edges"),
             ("Merge UV Seams", "mesh.solidcraft_merge_uv_seams", None)),
            (("Select Face(s)", "mesh.select_by_solidcraft_face_id", None),
             ("Select Edges", "mesh.select_by_solidcraft_face_id_edge", None)),
        )
        for left_item, right_item in util_rows:
            widgets.append({
                "kind": "btn",
                "rect": (inner_l, y[0] - 25.0, half_w, 25.0),
                "text": left_item[0],
                "tip": left_item[2],
                "act": ("op", left_item[1]),
            })
            widgets.append({
                "kind": "btn",
                "rect": (inner_l + half_w + 5.0, y[0] - 25.0, half_w, 25.0),
                "text": right_item[0],
                "tip": right_item[2],
                "act": ("op", right_item[1]),
            })
            y[0] -= 25.0 + 5.0
        add_w("btn", 25.0, gap=2.0, text="Paint SolidCraft Faces", act=("op", "mesh.paint_solidcraft_faces"))
    end_panel(p_utils)

    # Footer row (Classic Panel switch + Preferences)
    y[0] -= 2.0
    half_foot = (outer_w - 6.0) * 0.5
    widgets.append({
        "kind": "foot_btn",
        "rect": (outer_l, y[0] - 22.0, half_foot, 22.0),
        "text": "Classic Panel",
        "act": ("set_classic", None),
    })
    widgets.append({
        "kind": "foot_btn",
        "rect": (outer_l + half_foot + 6.0, y[0] - 22.0, half_foot, 22.0),
        "text": "Preferences",
        "act": ("op", "solidcraft.open_preferences"),
    })
    y[0] -= 22.0 + 4.0

    bottom = y[0] - PAD
    full_h = (top - bottom) + _STATE["scroll"]
    max_h = max(140.0, top - 12.0)
    _STATE["overflow"] = max(0.0, full_h - max_h)
    if _STATE["scroll"] > _STATE["overflow"] + 0.5 and not _STATE.get("_relayout"):
        _STATE["scroll"] = _STATE["overflow"]
        _STATE["_relayout"] = True
        try:
            return _build_card(context, region)
        finally:
            _STATE["_relayout"] = False

    shown_h = min(full_h, max_h)
    card_rect = (x, top - shown_h, CARD_WIDTH, shown_h)
    return widgets, card_rect


# ---------------------------------------------------------------------------
# Card Renderer
# ---------------------------------------------------------------------------

def _draw_card_callback():
    try:
        _draw_card_impl()
    except Exception as exc:
        import traceback
        traceback.print_exc()
        _STATE["failed"] = f"{type(exc).__name__}: {exc}"
        _CLIP_BAND[0] = None
        try:
            gpu.state.blend_set("NONE")
        except Exception:
            pass
        _tag_redraw_all()


def _draw_card_impl():
    context = bpy.context
    area = getattr(context, "area", None)
    region = getattr(context, "region", None)
    if area is None or region is None or not _area_shows_card(context, area):
        return

    scale = context.preferences.system.ui_scale or 1.0
    tokens = _theme_tokens(context)
    widgets, card_rect = _build_card(context, region)

    reg_key = region.as_pointer()
    _STATE["regions"][reg_key] = (widgets, card_rect)
    if _STATE["hot_region"] is None or _STATE["hot_region"] == reg_key:
        _STATE["widgets"] = widgets
        _STATE["card_rect"] = card_rect

    cx, cy, cw, ch = card_rect
    hover_idx = _STATE["hover"] if _STATE["hot_region"] == reg_key else None
    typing = _STATE["typing"]

    gpu.state.blend_set("ALPHA")
    try:
        # Card drop shadow + 1px hairline border + top-lit gradient body
        _draw_fill((cx - 2.0) * scale, (cy - 4.0) * scale, (cw + 4.0) * scale, (ch + 4.0) * scale,
                   (tokens["r_card"] + 2.0) * scale, (0.0, 0.0, 0.0, 0.42))
        _draw_fill((cx - 1.0) * scale, (cy - 1.0) * scale, (cw + 2.0) * scale, (ch + 2.0) * scale,
                   (tokens["r_card"] + 1.0) * scale, CARD_BORDER)
        _draw_grad_v(cx * scale, cy * scale, cw * scale, ch * scale,
                     tokens["r_card"] * scale, tokens["card_bot"], tokens["card_top"])

        # Clip contents inside card bounds
        _CLIP_BAND[0] = ((cy + 6.0) * scale, (cy + ch - 4.0) * scale)

        for idx, it in enumerate(widgets):
            kind = it["kind"]
            rx, ry, rw, rh = it["rect"]
            hov = (idx == hover_idx)

            if kind == "topbar":
                _draw_grad_h(rx * scale, ry * scale, rw * scale, rh * scale, 1.5 * scale, AMBER, CYAN)

            elif kind == "header":
                # Monogram badge
                _draw_fill(rx * scale, (ry + 2.0) * scale, 30.0 * scale, 30.0 * scale, 7.0 * scale, CYAN_EDGE)
                _draw_grad_v((rx + 1.0) * scale, (ry + 3.0) * scale, 28.0 * scale, 28.0 * scale, 6.0 * scale,
                             CYAN_PICK_BOT, CYAN_PICK_TOP)
                _draw_text("SC", 0, (ry + 12.0) * scale, 12.0, CYAN, scale, mid=(rx + 15.0) * scale, bold=True)

                # Title & Subtitle
                _draw_text("SolidCraft Bridge", (rx + 38.0) * scale, (ry + 18.0) * scale, 13.0, TEXT_MAIN, scale, bold=True)
                status_txt = "Syncing..." if it["busy"] else ("Connected" if it["connected"] else "Ready to connect")
                dot_col = AMBER if it["busy"] else (CYAN if it["connected"] else TEXT_DIM)
                _draw_fill((rx + 38.0) * scale, (ry + 6.5) * scale, 6.0 * scale, 6.0 * scale, 3.0 * scale, dot_col)
                _draw_text(status_txt, (rx + 48.0) * scale, (ry + 5.0) * scale, 10.5, TEXT_DIM, scale)

                # Version pill on right (turns Amber & clickable when an update is available)
                ver = it["version"]
                vw = _text_width(ver, 10.0, scale) + 12.0
                vx = rx + rw - vw
                if it.get("has_update"):
                    _draw_fill(vx * scale, (ry + 16.0) * scale, vw * scale, 16.0 * scale, 5.0 * scale, AMBER_TOP if hov else AMBER)
                    _draw_text(ver, 0, (ry + 20.0) * scale, 10.0, TEXT_ON_ACCENT, scale, mid=(vx + vw * 0.5) * scale, bold=True)
                else:
                    _draw_fill(vx * scale, (ry + 16.0) * scale, vw * scale, 16.0 * scale, 5.0 * scale, CYAN_PICK_BOT)
                    _draw_text(ver, 0, (ry + 20.0) * scale, 10.0, CYAN, scale, mid=(vx + vw * 0.5) * scale)

            elif kind == "panel":
                _draw_fill((rx - 1.0) * scale, (ry - 1.0) * scale, (rw + 2.0) * scale, (rh + 2.0) * scale,
                           (tokens["r_panel"] + 1.0) * scale, tokens["panel_edge"])
                _draw_grad_v(rx * scale, ry * scale, rw * scale, rh * scale,
                             tokens["r_panel"] * scale, tokens["panel_bot"], tokens["panel_top"])

            elif kind == "panel_head":
                chev_col = CYAN if hov else TEXT_DIM
                cx0 = (rx + 4.0) * scale
                cy0 = (ry + 10.5) * scale
                if it["is_open"]:
                    pts = [(cx0 - 3.5 * scale, cy0 + 2.0 * scale), (cx0, cy0 - 2.0 * scale), (cx0 + 3.5 * scale, cy0 + 2.0 * scale)]
                else:
                    pts = [(cx0 - 2.0 * scale, cy0 + 3.5 * scale), (cx0 + 2.0 * scale, cy0), (cx0 - 2.0 * scale, cy0 - 3.5 * scale)]
                _draw_polyline(pts, 1.6 * scale, chev_col)
                _draw_text(it["text"], (rx + 14.0) * scale, (ry + 6.0) * scale, 10.5,
                           TEXT_MAIN if hov else TEXT_DIM, scale, bold=True)
                if it.get("badge"):
                    bcol = CYAN if it["badge"] in ("ACTIVE", "LIVE") or it["badge"].startswith("v") else TEXT_DIM
                    _draw_text(it["badge"], 0, (ry + 6.0) * scale, 10.0, bcol, scale, right=(rx + rw) * scale)

            elif kind == "sublabel":
                _draw_text(it["text"], rx * scale, (ry + 2.0) * scale, 9.5, TEXT_DIM, scale, bold=True)
                if it.get("tip"):
                    qx = rx + rw - 12.0
                    _draw_fill(qx * scale, (ry + 1.0) * scale, 12.0 * scale, 12.0 * scale, 6.0 * scale,
                               CYAN_PICK_TOP if hov else tokens["track"])
                    _draw_text("?", 0, (ry + 3.0) * scale, 9.0, CYAN, scale, mid=(qx + 6.0) * scale, bold=True)

            elif kind == "info_row":
                _draw_text(it["left_text"], rx * scale, (ry + 3.0) * scale, 10.5, TEXT_DIM, scale)
                _draw_text(it["right_text"], 0, (ry + 3.0) * scale, 10.5, it["right_color"], scale,
                           right=(rx + rw) * scale, max_w=rw - 45.0)

            elif kind == "design_row":
                _draw_text(it["text"], rx * scale, (ry + 7.0) * scale, 11.5, TEXT_MAIN, scale, bold=True, max_w=rw - 56.0)
                bw = 50.0
                bx = rx + rw - bw
                _draw_grad_v(bx * scale, (ry + 2.0) * scale, bw * scale, 20.0 * scale, 5.0 * scale,
                             tokens["ctrl_hov_bot"] if hov else tokens["ctrl_bot"],
                             tokens["ctrl_hov_top"] if hov else tokens["ctrl_top"])
                _draw_text("Tabs", 0, (ry + 7.5) * scale, 10.0, CYAN if hov else TEXT_SOFT, scale, mid=(bx + bw * 0.5) * scale)

            elif kind == "warn_row":
                _draw_fill(rx * scale, ry * scale, rw * scale, rh * scale, 5.0 * scale, AMBER_SOFT)
                _draw_text("! " + it["text"], (rx + 8.0) * scale, (ry + 5.0) * scale, 10.5, AMBER, scale, bold=True)

            elif kind == "status":
                _draw_fill(rx * scale, ry * scale, rw * scale, rh * scale, 6.0 * scale,
                           AMBER_SOFT if it["busy"] else (0.075, 0.140, 0.165, 0.95))
                _draw_text(it["text"], (rx + 8.0) * scale, (ry + 7.0) * scale, 10.5,
                           AMBER if it["busy"] else CYAN, scale, max_w=rw - 16.0)

            elif kind == "cta":
                enabled = it.get("enabled", True)
                if enabled:
                    c_bot = tokens["cta_top"] if hov else tokens["cta_bot"]
                    c_top = tokens["cta_top"]
                    _draw_grad_v(rx * scale, ry * scale, rw * scale, rh * scale, tokens["r_ctl"] * scale, c_bot, c_top)
                    _draw_text(it["text"], 0, (ry + rh * 0.5 - 4.5) * scale, 12.0, TEXT_ON_ACCENT, scale,
                               mid=(rx + rw * 0.5) * scale, bold=True)
                else:
                    _draw_grad_v(rx * scale, ry * scale, rw * scale, rh * scale, tokens["r_ctl"] * scale,
                                 tokens["ctrl_bot"], tokens["ctrl_top"])
                    _draw_text(it["text"], 0, (ry + rh * 0.5 - 4.5) * scale, 11.5, TEXT_DIM, scale,
                               mid=(rx + rw * 0.5) * scale)

            elif kind == "live_btn":
                if it["active"]:
                    _draw_fill((rx - 1.0) * scale, (ry - 1.0) * scale, (rw + 2.0) * scale, (rh + 2.0) * scale,
                               (tokens["r_ctl"] + 1.0) * scale, CYAN_EDGE)
                    _draw_grad_v(rx * scale, ry * scale, rw * scale, rh * scale, tokens["r_ctl"] * scale,
                                 CYAN_PICK_BOT, CYAN_PICK_TOP)
                    _draw_fill((rx + 12.0) * scale, (ry + rh * 0.5 - 3.5) * scale, 7.0 * scale, 7.0 * scale, 3.5 * scale, CYAN)
                    _draw_text(it["text"], 0, (ry + rh * 0.5 - 4.5) * scale, 11.5, CYAN, scale,
                               mid=(rx + rw * 0.5 + 4.0) * scale, bold=True)
                else:
                    _draw_grad_v(rx * scale, ry * scale, rw * scale, rh * scale, tokens["r_ctl"] * scale,
                                 tokens["ctrl_hov_bot"] if hov else tokens["ctrl_bot"],
                                 tokens["ctrl_hov_top"] if hov else tokens["ctrl_top"])
                    _draw_text(it["text"], 0, (ry + rh * 0.5 - 4.5) * scale, 11.5, TEXT_MAIN, scale,
                               mid=(rx + rw * 0.5) * scale)

            elif kind in ("chip", "tab_btn"):
                if it["active"]:
                    _draw_fill((rx - 1.0) * scale, (ry - 1.0) * scale, (rw + 2.0) * scale, (rh + 2.0) * scale,
                               (tokens["r_ctl"] + 1.0) * scale, CYAN_EDGE)
                    _draw_grad_v(rx * scale, ry * scale, rw * scale, rh * scale, tokens["r_ctl"] * scale,
                                 CYAN_PICK_BOT, CYAN_PICK_TOP)
                    _draw_text(it["text"], 0, (ry + rh * 0.5 - 4.0) * scale, 10.5, CYAN, scale,
                               mid=(rx + rw * 0.5) * scale, bold=True, max_w=rw - 8.0)
                else:
                    _draw_grad_v(rx * scale, ry * scale, rw * scale, rh * scale, tokens["r_ctl"] * scale,
                                 tokens["ctrl_hov_bot"] if hov else tokens["ctrl_bot"],
                                 tokens["ctrl_hov_top"] if hov else tokens["ctrl_top"])
                    _draw_text(it["text"], 0, (ry + rh * 0.5 - 4.0) * scale, 10.5, TEXT_SOFT, scale,
                               mid=(rx + rw * 0.5) * scale, max_w=rw - 8.0)

            elif kind == "btn":
                _draw_grad_v(rx * scale, ry * scale, rw * scale, rh * scale, tokens["r_ctl"] * scale,
                             tokens["ctrl_hov_bot"] if hov else tokens["ctrl_bot"],
                             tokens["ctrl_hov_top"] if hov else tokens["ctrl_top"])
                _draw_text(it["text"], 0, (ry + rh * 0.5 - 4.0) * scale, 10.5, TEXT_MAIN if hov else TEXT_SOFT, scale,
                           mid=(rx + rw * 0.5) * scale, max_w=rw - 10.0)

            elif kind == "foot_btn":
                _draw_fill(rx * scale, ry * scale, rw * scale, rh * scale, 6.0 * scale,
                           tokens["ctrl_hov_bot"] if hov else (0.11, 0.14, 0.16, 0.85))
                _draw_text(it["text"], 0, (ry + 6.5) * scale, 10.0, CYAN if hov else TEXT_DIM, scale,
                           mid=(rx + rw * 0.5) * scale)

            elif kind == "toggle":
                _draw_text(it["text"], rx * scale, (ry + 7.0) * scale, 11.0, TEXT_MAIN if hov else TEXT_SOFT, scale,
                           max_w=rw - 42.0)
                tw, th = 32.0, 16.0
                tx = rx + rw - tw
                ty = ry + (rh - th) * 0.5
                if it["on"]:
                    _draw_grad_h(tx * scale, ty * scale, tw * scale, th * scale, th * 0.5 * scale, CYAN_BOT, CYAN)
                else:
                    _draw_fill(tx * scale, ty * scale, tw * scale, th * scale, th * 0.5 * scale, tokens["track"])
                kx = tx + (tw - 14.0 if it["on"] else 2.0)
                _draw_fill(kx * scale, (ty + 2.0) * scale, 12.0 * scale, 12.0 * scale, 6.0 * scale, KNOB_COLOR)

            elif kind == "slider":
                is_typing = bool(typing and typing.get("prop") == it["act"][1][1])
                _draw_text(it["text"], rx * scale, (ry + 21.0) * scale, 11.0, TEXT_SOFT, scale)
                shown_val = (typing["text"] + "|") if is_typing else it["shown"]
                _draw_text(shown_val, 0, (ry + 21.0) * scale, 11.0, AMBER if is_typing else CYAN, scale,
                           right=(rx + rw) * scale, bold=True)
                # Track
                tr_y = ry + 6.0
                tr_h = 5.0
                _draw_fill(rx * scale, tr_y * scale, rw * scale, tr_h * scale, 2.5 * scale, tokens["track"])
                span = max(1e-6, it["hi"] - it["lo"])
                frac = max(0.0, min(1.0, (it["value"] - it["lo"]) / span))
                fw = max(tr_h, rw * frac)
                _draw_grad_h(rx * scale, tr_y * scale, fw * scale, tr_h * scale, 2.5 * scale, CYAN_BOT, CYAN)
                # Knob
                kx = rx + rw * frac
                _draw_fill((kx - 6.0) * scale, (tr_y - 3.5) * scale, 12.0 * scale, 12.0 * scale, 6.0 * scale, CYAN)
                _draw_fill((kx - 4.0) * scale, (tr_y - 1.5) * scale, 8.0 * scale, 8.0 * scale, 4.0 * scale, KNOB_COLOR)

            elif kind == "textfield":
                is_typing = bool(typing and typing.get("prop") == it["act"][1][1])
                _draw_text(it["label"], rx * scale, (ry + 27.0) * scale, 10.0, TEXT_DIM, scale)
                bh = 22.0
                border_col = CYAN if is_typing else (tokens["panel_edge"] if not hov else CYAN_EDGE)
                _draw_fill((rx - 1.0) * scale, (ry - 1.0) * scale, (rw + 2.0) * scale, (bh + 2.0) * scale,
                           6.0 * scale, border_col)
                _draw_fill(rx * scale, ry * scale, rw * scale, bh * scale, 5.0 * scale, tokens["input_bg"])
                raw_txt = typing["text"] if is_typing else it["value"]
                if raw_txt:
                    disp = ("*" * len(raw_txt)) if (it.get("password") and not is_typing) else raw_txt
                    if is_typing:
                        disp += "|"
                    _draw_text(disp, (rx + 7.0) * scale, (ry + 6.5) * scale, 10.5, TEXT_MAIN, scale, max_w=rw - 14.0)
                else:
                    disp = "|" if is_typing else it.get("placeholder", "")
                    _draw_text(disp, (rx + 7.0) * scale, (ry + 6.5) * scale, 10.5, TEXT_DIM, scale, max_w=rw - 14.0)

        # Scrollbar indicator if card overflows viewport height
        if _STATE["overflow"] > 1.0:
            sb_h = max(24.0, (ch - 24.0) * (ch / (ch + _STATE["overflow"])))
            frac = _STATE["scroll"] / max(1.0, _STATE["overflow"])
            sb_y = cy + ch - 12.0 - sb_h - frac * (ch - 24.0 - sb_h)
            _draw_fill((cx + cw - 5.0) * scale, sb_y * scale, 3.0 * scale, sb_h * scale, 1.5 * scale, CYAN_EDGE)

        # Unclip for floating hover tooltip beside the card
        _CLIP_BAND[0] = None
        if _STATE["hot_region"] == reg_key:
            _draw_tooltip(card_rect, scale)
    finally:
        _CLIP_BAND[0] = None
        gpu.state.blend_set("NONE")


# ---------------------------------------------------------------------------
# Interaction & Modal Operator
# ---------------------------------------------------------------------------

def _hit_test(widgets, mx: float, my: float):
    # Top-most interactive widget wins (skip passive containers)
    for idx in range(len(widgets) - 1, -1, -1):
        it = widgets[idx]
        if "act" not in it and "tip" not in it:
            continue
        rx, ry, rw, rh = it["rect"]
        if rx <= mx <= rx + rw and ry <= my <= ry + rh:
            return idx
    return None


def _point_in_card(mx: float, my: float) -> bool:
    cx, cy, cw, ch = _STATE["card_rect"]
    return cx <= mx <= cx + cw and cy <= my <= cy + ch


def _commit_typing(apply: bool):
    t = _STATE["typing"]
    _STATE["typing"] = None
    if not t or not apply:
        return
    owner, prop = t["owner"], t["prop"]
    if t["numeric"]:
        try:
            v = float(t["text"].strip())
            v = max(t["lo"], min(t["hi"], v))
            setattr(owner, prop, v)
        except Exception:
            pass
    else:
        try:
            setattr(owner, prop, t["text"])
        except Exception:
            pass


def _run_operator_safe(op_idname: str, kwargs=None):
    parts = op_idname.split(".", 1)
    if len(parts) != 2:
        return
    try:
        mod = getattr(bpy.ops, parts[0])
        fn = getattr(mod, parts[1])
        if fn.poll():
            if kwargs:
                fn("INVOKE_DEFAULT", **kwargs)
            else:
                fn("INVOKE_DEFAULT")
    except Exception as exc:
        print(f"[SolidCraft Cinema UI] Operator {op_idname} error: {exc}")


def _update_slider_from_x(it, mx: float):
    owner, prop, lo, hi, decimals = it["act"][1]
    rx, _, rw, _ = it["rect"]
    frac = max(0.0, min(1.0, (mx - rx) / max(1.0, rw)))
    val = round(lo + frac * (hi - lo), decimals)
    try:
        setattr(owner, prop, val)
    except Exception:
        pass


def _handle_click(context, it, idx: int, mx: float, my: float):
    act = it.get("act")
    if not act:
        return
    kind, data = act
    if kind == "fold":
        if data in _STATE["open_panels"]:
            _STATE["open_panels"].remove(data)
        else:
            _STATE["open_panels"].add(data)
    elif kind == "enum":
        owner, prop, val = data
        setattr(owner, prop, val)
    elif kind == "bool":
        owner, prop = data
        setattr(owner, prop, not bool(getattr(owner, prop)))
    elif kind == "op":
        if it.get("enabled", True):
            _run_operator_safe(data)
    elif kind == "switch_tab":
        _run_operator_safe("solidcraft.switch_tab", {"tab_index": int(data)})
    elif kind == "set_classic":
        prefs = _get_prefs(context)
        if prefs is not None:
            prefs.ui_style = "CLASSIC"
    elif kind == "slider":
        owner, prop, lo, hi, decimals = data
        rx, ry, rw, rh = it["rect"]
        # Clicking the top value row opens inline numeric typing; dragging the track slides
        if my >= ry + 16.0:
            cur = float(getattr(owner, prop, lo))
            _STATE["typing"] = {
                "owner": owner,
                "prop": prop,
                "text": f"{cur:.{decimals}f}",
                "fresh": True,
                "numeric": True,
                "lo": lo,
                "hi": hi,
            }
        else:
            _STATE["drag"] = idx
            _update_slider_from_x(it, mx)
    elif kind == "text":
        owner, prop = data
        _STATE["typing"] = {
            "owner": owner,
            "prop": prop,
            "text": str(getattr(owner, prop, "")),
            "fresh": False,
            "numeric": False,
        }


def _tip_tick():
    if _STATE["quit"] or _STATE["tip"] is None:
        _STATE["tick_running"] = False
        return None
    _tag_redraw_all()
    return 0.04


def _ensure_tip_tick():
    if not _STATE["tick_running"]:
        _STATE["tick_running"] = True
        bpy.app.timers.register(_tip_tick, first_interval=0.05)


class SolidCraftCinemaCardModal(bpy.types.Operator):
    bl_idname = "solidcraft.cinema_card_modal"
    bl_label = "SolidCraft Cinema Card Interaction"
    bl_options = {"INTERNAL"}

    def invoke(self, context, event):
        _STATE["token"] += 1
        self._token = _STATE["token"]
        _STATE["modal_alive"] = True
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if getattr(self, "_token", None) != _STATE["token"]:
            return {"CANCELLED", "PASS_THROUGH"}
        if _STATE["quit"]:
            _STATE["modal_alive"] = False
            return {"CANCELLED", "PASS_THROUGH"}
        if _file_browser_open(context):
            _STATE["hover"] = None
            _STATE["tip"] = None
            return {"PASS_THROUGH"}

        # Locate which 3D Viewport window region the pointer is in
        hot_area = None
        hot_region = None
        locked = (_STATE["drag"] is not None or _STATE["typing"] is not None)
        for area in context.window.screen.areas:
            if area.type != "VIEW_3D":
                continue
            for reg in area.regions:
                if reg.type != "WINDOW":
                    continue
                if locked and reg.as_pointer() == _STATE["hot_region"]:
                    hot_area, hot_region = area, reg
                elif not locked and (reg.x <= event.mouse_x < reg.x + reg.width
                                     and reg.y <= event.mouse_y < reg.y + reg.height):
                    hot_area, hot_region = area, reg

        if hot_region is not None:
            rkey = hot_region.as_pointer()
            cached = _STATE["regions"].get(rkey)
            if cached is not None and rkey != _STATE["hot_region"]:
                _STATE["hot_region"] = rkey
                _STATE["widgets"], _STATE["card_rect"] = cached
                _STATE["hover"] = None
                _STATE["tip"] = None
            _STATE["hot_area"] = hot_area.as_pointer()

        if not _area_shows_card(context, hot_area):
            if _STATE["typing"] is not None:
                _commit_typing(False)
            if _STATE["hover"] is not None or _STATE["drag"] is not None:
                _STATE["hover"] = None
                _STATE["drag"] = None
                _STATE["tip"] = None
            if _STATE["was_visible"]:
                _STATE["was_visible"] = False
                _tag_redraw_all()
            if not _any_viewport_showing():
                _STATE["modal_alive"] = False
                return {"CANCELLED", "PASS_THROUGH"}
            return {"PASS_THROUGH"}

        if not _STATE["was_visible"]:
            _STATE["was_visible"] = True
            _tag_redraw_all()

        scale = context.preferences.system.ui_scale or 1.0
        if hot_region is not None:
            mx = (event.mouse_x - hot_region.x) / scale
            my = (event.mouse_y - hot_region.y) / scale
        else:
            mx = event.mouse_region_x / scale
            my = event.mouse_region_y / scale

        # Inline typing captures keyboard until Enter / Esc / click-away
        if _STATE["typing"] is not None:
            if event.type == "LEFTMOUSE" and event.value == "PRESS":
                _commit_typing(True)
                _tag_redraw_all()
                return {"RUNNING_MODAL"} if _point_in_card(mx, my) else {"PASS_THROUGH"}
            if event.value != "PRESS":
                return {"RUNNING_MODAL"}
            if event.type in {"RET", "NUMPAD_ENTER"}:
                _commit_typing(True)
                _tag_redraw_all()
                return {"RUNNING_MODAL"}
            if event.type == "ESC":
                _commit_typing(False)
                _tag_redraw_all()
                return {"RUNNING_MODAL"}
            if event.type == "BACK_SPACE":
                t = _STATE["typing"]
                t["text"] = "" if t.get("fresh") else t["text"][:-1]
                t["fresh"] = False
                _tag_redraw_all()
                return {"RUNNING_MODAL"}
            ch = event.ascii
            if ch:
                t = _STATE["typing"]
                if t["numeric"] and not (ch.isdigit() or ch in ".-"):
                    return {"RUNNING_MODAL"}
                if t.get("fresh"):
                    t["text"] = ""
                    t["fresh"] = False
                t["text"] += ch
                _tag_redraw_all()
            return {"RUNNING_MODAL"}

        widgets = _STATE["widgets"]

        # Active slider drag
        if _STATE["drag"] is not None:
            if event.type == "MOUSEMOVE":
                d_idx = _STATE["drag"]
                if 0 <= d_idx < len(widgets):
                    _update_slider_from_x(widgets[d_idx], mx)
                    _tag_redraw_all()
                return {"RUNNING_MODAL"}
            if event.type == "LEFTMOUSE" and event.value == "RELEASE":
                _STATE["drag"] = None
                _tag_redraw_all()
                return {"RUNNING_MODAL"}
            return {"RUNNING_MODAL"}

        # Pointer outside card -> let Blender handle everything normally
        if not _point_in_card(mx, my):
            if _STATE["hover"] is not None or _STATE["tip"] is not None:
                _STATE["hover"] = None
                _STATE["tip"] = None
                _tag_redraw_all()
            return {"PASS_THROUGH"}

        over = _hit_test(widgets, mx, my)
        if over != _STATE["hover"]:
            _STATE["hover"] = over
            tip_key = widgets[over].get("tip") if (over is not None and over < len(widgets)) else None
            if tip_key and tip_key in TIPS:
                _STATE["tip"] = (over, tip_key, time.time())
                _ensure_tip_tick()
            else:
                _STATE["tip"] = None
            _tag_redraw_all()

        # Mouse wheel scrolls card when taller than viewport
        if event.type in {"WHEELUPMOUSE", "WHEELDOWNMOUSE"}:
            if _STATE["overflow"] > 0.5:
                step = -32.0 if event.type == "WHEELUPMOUSE" else 32.0
                _STATE["scroll"] = max(0.0, min(_STATE["overflow"], _STATE["scroll"] + step))
                _tag_redraw_all()
            return {"RUNNING_MODAL"}

        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            if over is not None and over < len(widgets):
                _handle_click(context, widgets[over], over, mx, my)
                _tag_redraw_all()
            return {"RUNNING_MODAL"}

        return {"PASS_THROUGH"}


# ---------------------------------------------------------------------------
# Lifecycle & Keep-Alive Timer
# ---------------------------------------------------------------------------

def _is_modal_running() -> bool:
    try:
        for win in bpy.context.window_manager.windows:
            for op in win.modal_operators:
                if op.bl_idname == "SOLIDCRAFT_OT_cinema_card_modal":
                    return True
    except Exception:
        return bool(_STATE["modal_alive"])
    return False


def _keep_alive_timer():
    if _STATE["quit"]:
        return None
    _STATE["modal_alive"] = _is_modal_running()
    up = _any_viewport_showing()
    if up != _STATE["was_visible"]:
        _STATE["was_visible"] = up
        _tag_redraw_all()

    if up and not _STATE["modal_alive"]:
        _start_modal_if_needed()
    elif not up and _STATE["modal_alive"]:
        _STATE["token"] += 1
        _STATE["modal_alive"] = False
    return 0.2


def _start_modal_if_needed():
    try:
        for win in bpy.context.window_manager.windows:
            for area in win.screen.areas:
                if area.type != "VIEW_3D":
                    continue
                reg = next((r for r in area.regions if r.type == "WINDOW"), None)
                if reg is None:
                    continue
                with bpy.context.temp_override(window=win, area=area, region=reg):
                    bpy.ops.solidcraft.cinema_card_modal("INVOKE_DEFAULT")
                break
            if _STATE["modal_alive"]:
                break
    except Exception:
        pass


def _wake_modal_once():
    if not _STATE["quit"] and _any_viewport_showing() and not _is_modal_running():
        _start_modal_if_needed()
    return None


def _remove_stale_handle():
    old = bpy.app.driver_namespace.pop(DRIVER_NS_KEY, None)
    if old is not None:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(old, "WINDOW")
        except Exception:
            pass


def register_card():
    _STATE["quit"] = False
    _STATE["failed"] = None
    _remove_stale_handle()
    if _STATE["handle"] is None:
        _STATE["handle"] = bpy.types.SpaceView3D.draw_handler_add(
            _draw_card_callback, (), "WINDOW", "POST_PIXEL"
        )
        bpy.app.driver_namespace[DRIVER_NS_KEY] = _STATE["handle"]
    if not bpy.app.timers.is_registered(_keep_alive_timer):
        bpy.app.timers.register(_keep_alive_timer, first_interval=0.25, persistent=True)


def unregister_card():
    _STATE["quit"] = True
    if bpy.app.timers.is_registered(_keep_alive_timer):
        bpy.app.timers.unregister(_keep_alive_timer)
    if _STATE["handle"] is not None:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(_STATE["handle"], "WINDOW")
        except Exception:
            pass
        _STATE["handle"] = None
    _remove_stale_handle()
    _STATE["regions"].clear()
    _STATE["widgets"] = []
    _STATE["hover"] = None
    _STATE["tip"] = None
    _STATE["drag"] = None
    _STATE["typing"] = None
    _tag_redraw_all()
