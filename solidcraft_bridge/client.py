import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time

import bpy


class SolidCraftClient:
    """JSON-RPC 2.0 stdio client bridging Blender to a running SolidCraft desktop instance via solidcraft-cli mcp."""

    def __init__(self, handler):
        self.handler = handler
        self.proc = None
        self.connected = False
        self.live_link = False
        self.server = ""
        self.design_name = ""
        self.available_tools = set()
        self.last_error = ""

        self._req_id = 0
        self._rpc_lock = threading.Lock()
        self._sync_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._live_thread = None
        self._stderr_thread = None
        self._stderr_tail = []
        self._last_fingerprint = None
        self.temp_dir = None
        self._owns_temp_dir = False

    def _ensure_temp_dir(self, custom_temp_dir=""):
        if self.temp_dir and os.path.isdir(self.temp_dir):
            return self.temp_dir
        if custom_temp_dir:
            expanded = bpy.path.abspath(custom_temp_dir)
            os.makedirs(expanded, exist_ok=True)
            self.temp_dir = expanded
            self._owns_temp_dir = False
        else:
            self.temp_dir = tempfile.mkdtemp(prefix="solidcraft_blender_")
            self._owns_temp_dir = True
        return self.temp_dir

    def _set_status(self, message, busy=None):
        def _apply():
            wm = getattr(bpy.context, "window_manager", None)
            if wm is not None:
                if hasattr(wm, "solidcraft_status"):
                    wm.solidcraft_status = message
                if busy is not None and hasattr(wm, "solidcraft_busy"):
                    wm.solidcraft_busy = busy
            for area in getattr(bpy.context, "screen", None).areas if getattr(bpy.context, "screen", None) else []:
                if area.type == 'VIEW_3D':
                    area.tag_redraw()
            return None

        bpy.app.timers.register(_apply, first_interval=0.001)

    def _read_stderr_loop(self, pipe):
        try:
            for line in iter(pipe.readline, ""):
                text = line.strip()
                if text:
                    self._stderr_tail.append(text)
                    if len(self._stderr_tail) > 20:
                        self._stderr_tail.pop(0)
        except Exception:
            pass

    def connect(self, cli_path, server="", custom_temp_dir=""):
        if self.connected:
            return

        if not cli_path or not os.path.isfile(cli_path):
            self.last_error = "solidcraft-cli not found. Set its path in Add-on Preferences."
            self.handler.report({'ERROR'}, self.last_error)
            self._set_status(self.last_error, busy=False)
            return

        self._stop_event.clear()
        self._set_status("Connecting to SolidCraft...", busy=True)
        thread = threading.Thread(
            target=self._connect_worker,
            args=(cli_path, server.strip(), custom_temp_dir),
            daemon=True,
        )
        thread.start()

    def _connect_worker(self, cli_path, server, custom_temp_dir):
        try:
            temp_dir = self._ensure_temp_dir(custom_temp_dir)
            cmd = [cli_path, "mcp", "--allow-path", temp_dir]
            if server:
                cmd.extend(["--connect", server])

            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            self._stderr_tail = []
            self.proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=creationflags,
            )

            self._stderr_thread = threading.Thread(
                target=self._read_stderr_loop,
                args=(self.proc.stderr,),
                daemon=True,
            )
            self._stderr_thread.start()

            # MCP JSON-RPC 2.0 handshake
            self._rpc("initialize", {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {
                    "name": "solidcraft-blender-bridge",
                    "version": "1.1.2",
                },
            })
            self._notify("notifications/initialized", {})

            # Discover available tools
            tools_res = self._rpc("tools/list", {})
            self.available_tools = {
                t.get("name", "") for t in tools_res.get("tools", []) if isinstance(t, dict)
            }

            self.connected = True
            self.server = server if server else "auto (local control)"
            self.last_error = ""
            self._last_fingerprint = None

            # Fetch initial design name safely
            try:
                info = self.inspect_design()
                self.design_name = _extract_design_name(info)
            except Exception:
                self.design_name = "SolidCraft_Design"

            bpy.app.timers.register(lambda: self.handler.on_connect(), first_interval=0.001)
            self._set_status(f"Connected ({self.server})", busy=False)

        except Exception as exc:
            tail = " | ".join(self._stderr_tail[-3:])
            self.last_error = f"Connect failed: {exc}" + (f" ({tail})" if tail else "")
            self.handler.report({'ERROR'}, self.last_error)
            self._cleanup_process()
            self._set_status(self.last_error, busy=False)

    def disconnect(self):
        self.live_link = False
        self._stop_event.set()
        self._cleanup_process()
        self.connected = False
        self.design_name = ""
        self.available_tools.clear()
        self._last_fingerprint = None
        bpy.app.timers.register(lambda: self.handler.on_disconnect(), first_interval=0.001)
        self._set_status("Disconnected", busy=False)

    def _cleanup_process(self):
        proc = self.proc
        self.proc = None
        if proc is not None:
            try:
                if proc.stdin:
                    proc.stdin.close()
            except Exception:
                pass
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

        if self._owns_temp_dir and self.temp_dir and os.path.isdir(self.temp_dir):
            try:
                shutil.rmtree(self.temp_dir, ignore_errors=True)
            except Exception:
                pass
            self.temp_dir = None

    def _rpc(self, method, params):
        if self.proc is None or self.proc.poll() is not None:
            raise ConnectionError("SolidCraft MCP process is not running")

        with self._rpc_lock:
            self._req_id += 1
            req_id = self._req_id
            payload = {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": method,
                "params": params,
            }
            self.proc.stdin.write(json.dumps(payload) + "\n")
            self.proc.stdin.flush()

            while True:
                line = self.proc.stdout.readline()
                if not line:
                    code = self.proc.poll()
                    raise ConnectionError(f"solidcraft-cli mcp exited (code={code})")
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue

                if msg.get("id") == req_id:
                    if "error" in msg:
                        err = msg["error"]
                        raise RuntimeError(err.get("message", str(err)))
                    return msg.get("result", {})

    def _notify(self, method, params):
        if self.proc is None or self.proc.poll() is not None:
            return
        with self._rpc_lock:
            payload = {
                "jsonrpc": "2.0",
                "method": method,
                "params": params,
            }
            self.proc.stdin.write(json.dumps(payload) + "\n")
            self.proc.stdin.flush()

    def _call_tool(self, name, arguments):
        result = self._rpc("tools/call", {"name": name, "arguments": arguments})
        if result.get("isError"):
            text = _extract_mcp_text(result)
            raise RuntimeError(text or f"Tool '{name}' returned an error")
        return _parse_mcp_payload(result)

    def inspect_design(self):
        # Always pass measure=False so large assemblies never stall SolidCraft's UI
        return self._call_tool("inspect_design", {"measure": False})

    def export_model(self, export_format="3mf-tagged", bodies=None):
        ext_map = {
            "3mf-tagged": "3mf",
            "3mf": "3mf",
            "glb": "glb",
            "obj": "obj",
            "stl": "stl",
        }
        ext = ext_map.get(export_format, "3mf")
        out_path = os.path.join(self.temp_dir, f"solidcraft_bridge_sync.{ext}")
        if os.path.exists(out_path):
            try:
                os.remove(out_path)
            except OSError:
                pass

        args = {"path": out_path, "format": export_format}
        if bodies:
            args["bodies"] = bodies

        try:
            self._call_tool("export", args)
        except RuntimeError as exc:
            # Graceful fallback if an older SolidCraft version rejects explicit format name (e.g. glb)
            if "format" in str(exc).lower() and export_format in ("glb", "3mf-tagged"):
                fallback_fmt = "3mf" if export_format == "3mf-tagged" else "obj"
                fallback_ext = "3mf" if fallback_fmt == "3mf" else "obj"
                out_path = os.path.join(self.temp_dir, f"solidcraft_bridge_sync.{fallback_ext}")
                self._call_tool("export", {"path": out_path, "format": fallback_fmt})
                return out_path, fallback_fmt
            raise

        return out_path, export_format

    def refresh(self, export_format="3mf-tagged", only_visible=True, unit_scale=0.001, weld_vertices=True, quad_mode="ALL_QUADS"):
        if not self.connected:
            return
        thread = threading.Thread(
            target=self._refresh_worker,
            args=(export_format, only_visible, unit_scale, weld_vertices, quad_mode),
            daemon=True,
        )
        thread.start()

    def _refresh_worker(self, export_format, only_visible, unit_scale, weld_vertices, quad_mode="ALL_QUADS"):
        if not self._sync_lock.acquire(blocking=False):
            return
        try:
            self._set_status("Syncing from SolidCraft...", busy=True)
            design_info = self.inspect_design()
            self.design_name = _extract_design_name(design_info)
            self._last_fingerprint = _compute_fingerprint(design_info)

            bodies_filter = None
            if only_visible:
                visible_bodies = _extract_visible_body_names(design_info)
                if visible_bodies is not None and len(visible_bodies) > 0:
                    bodies_filter = visible_bodies

            out_path, actual_fmt = self.export_model(export_format=export_format, bodies=bodies_filter)

            def _apply_sync():
                try:
                    count = self.handler.on_sync(
                        design_name=self.design_name,
                        design_info=design_info,
                        file_path=out_path,
                        file_format=actual_fmt,
                        unit_scale=unit_scale,
                        weld_vertices=weld_vertices,
                        quad_mode=quad_mode,
                    )
                    ts = time.strftime("%H:%M:%S")
                    self._set_status(f"Synced {count} bodies at {ts}", busy=False)
                except Exception as exc:
                    self.handler.report({'ERROR'}, f"Import failed: {exc}")
                    self._set_status(f"Import error: {exc}", busy=False)
                return None

            bpy.app.timers.register(_apply_sync, first_interval=0.001)

        except Exception as exc:
            self.last_error = str(exc)
            self.handler.report({'ERROR'}, f"Refresh failed: {exc}")
            self._set_status(f"Sync failed: {exc}", busy=False)
            if self.proc is None or self.proc.poll() is not None:
                self.connected = False
                self.live_link = False
        finally:
            self._sync_lock.release()

    def start_live_link(self, get_settings_fn):
        if not self.connected or self.live_link:
            return
        self.live_link = True
        self._stop_event.clear()
        self._live_thread = threading.Thread(
            target=self._live_link_loop,
            args=(get_settings_fn,),
            daemon=True,
        )
        self._live_thread.start()
        self._set_status("Live Link active")

    def stop_live_link(self):
        self.live_link = False
        self._set_status("Live Link stopped")

    def _live_link_loop(self, get_settings_fn):
        while self.connected and self.live_link and not self._stop_event.is_set():
            try:
                settings = get_settings_fn()
                interval = max(0.5, float(settings.get("interval", 1.5)))
                design_info = self.inspect_design()
                fp = _compute_fingerprint(design_info)
                if fp != self._last_fingerprint:
                    self._refresh_worker(
                        export_format=settings.get("format", "3mf-tagged"),
                        only_visible=settings.get("only_visible", True),
                        unit_scale=settings.get("unit_scale", 0.001),
                        weld_vertices=settings.get("weld_vertices", True),
                        quad_mode=settings.get("quad_mode", "ALL_QUADS"),
                    )
            except Exception as exc:
                self.handler.report({'WARNING'}, f"Live Link poll error: {exc}")
                interval = 2.0
                if self.proc is None or self.proc.poll() is not None:
                    self.connected = False
                    self.live_link = False
                    self._set_status("Disconnected (SolidCraft closed)", busy=False)
                    break

            self._stop_event.wait(interval)


def _extract_mcp_text(result):
    content = result.get("content", [])
    parts = []
    for item in content:
        if isinstance(item, dict) and item.get("type") == "text":
            parts.append(item.get("text", ""))
    return "\n".join(parts).strip()


def _parse_mcp_payload(result):
    if isinstance(result.get("structuredContent"), (dict, list)):
        return result["structuredContent"]
    text = _extract_mcp_text(result)
    if not text:
        return result
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"raw_text": text}


def _extract_design_name(info) -> str:
    if isinstance(info, dict):
        for key in ("design_name", "name", "filename", "file", "title"):
            val = info.get(key)
            if isinstance(val, str) and val.strip():
                return os.path.splitext(os.path.basename(val.strip()))[0]
        doc = info.get("document") or info.get("design")
        if isinstance(doc, dict):
            for key in ("name", "filename", "title"):
                val = doc.get(key)
                if isinstance(val, str) and val.strip():
                    return os.path.splitext(os.path.basename(val.strip()))[0]
    return "SolidCraft_Design"


def _extract_visible_body_names(info):
    if not isinstance(info, dict):
        return None
    bodies = info.get("bodies")
    if not isinstance(bodies, list):
        return None
    visible = []
    has_visibility_flag = False
    for body in bodies:
        if not isinstance(body, dict):
            continue
        if "visible" in body or "hidden" in body:
            has_visibility_flag = True
        is_vis = body.get("visible", True) and not body.get("hidden", False)
        if is_vis:
            name = body.get("name") or body.get("id")
            if name is not None:
                visible.append(str(name))
    return visible if has_visibility_flag else None


def _compute_fingerprint(info) -> str:
    canonical = json.dumps(info, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
