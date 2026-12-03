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
        self.solidcraft_version = ""
        self.available_tools = set()
        self.open_tabs = []
        self.supports_subscriptions = False
        self.last_error = ""
        self._legacy_inspect = False

        self._req_id = 0
        self._write_lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._pending_responses = {}
        self._sync_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._design_changed_event = threading.Event()
        self._live_thread = None
        self._stdout_thread = None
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

    def _tag_redraw(self):
        def _apply():
            screen = getattr(bpy.context, "screen", None)
            if screen:
                for area in screen.areas:
                    if area.type == 'VIEW_3D':
                        area.tag_redraw()
            return None

        bpy.app.timers.register(_apply, first_interval=0.001)

    def _set_status(self, message, busy=None):
        def _apply():
            wm = getattr(bpy.context, "window_manager", None)
            if wm is not None:
                if hasattr(wm, "solidcraft_status"):
                    wm.solidcraft_status = message
                if busy is not None and hasattr(wm, "solidcraft_busy"):
                    wm.solidcraft_busy = busy
            screen = getattr(bpy.context, "screen", None)
            if screen:
                for area in screen.areas:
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

    def _read_stdout_loop(self, proc):
        """Continuously read JSON-RPC responses and server notifications from solidcraft-cli mcp."""
        try:
            for line in iter(proc.stdout.readline, ""):
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue

                if not isinstance(msg, dict):
                    continue

                if "id" in msg and msg["id"] is not None:
                    req_id = msg["id"]
                    with self._pending_lock:
                        entry = self._pending_responses.pop(req_id, None)
                    if entry is not None:
                        entry["msg"] = msg
                        entry["event"].set()
                elif "method" in msg:
                    self._handle_notification(msg.get("method", ""), msg.get("params"))
        except Exception:
            pass
        finally:
            code = proc.poll()
            err = ConnectionError(f"solidcraft-cli mcp exited (code={code})")
            with self._pending_lock:
                pending = list(self._pending_responses.values())
                self._pending_responses.clear()
            for entry in pending:
                entry["error"] = err
                entry["event"].set()
            self._design_changed_event.set()

    def _handle_notification(self, method, params):
        if method == "notifications/resources/updated":
            uri = params.get("uri", "") if isinstance(params, dict) else ""
            if not uri or uri == "solidcraft://design":
                self._design_changed_event.set()
        elif method == "notifications/resources/list_changed":
            self._design_changed_event.set()

    def connect(self, cli_path, server="", token="", custom_temp_dir=""):
        if self.connected:
            return

        if not cli_path or not os.path.isfile(cli_path):
            self.last_error = "solidcraft-cli not found. Set its path in Add-on Preferences."
            self.handler.report({'ERROR'}, self.last_error)
            self._set_status(self.last_error, busy=False)
            return

        self._stop_event.clear()
        self._design_changed_event.clear()
        self._set_status("Connecting to SolidCraft...", busy=True)
        thread = threading.Thread(
            target=self._connect_worker,
            args=(cli_path, server.strip(), token.strip(), custom_temp_dir),
            daemon=True,
        )
        thread.start()

    def _spawn_mcp_process(self, cli_path, server, token, temp_dir, extra_flags=()):
        cmd = [cli_path, "mcp", "--allow-path", temp_dir]
        if extra_flags:
            cmd.extend(list(extra_flags))
        if server:
            cmd.extend(["--connect", server])
            if token:
                cmd.extend(["--token", token])

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self._stderr_tail = []
        with self._pending_lock:
            self._pending_responses.clear()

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

        self._stdout_thread = threading.Thread(
            target=self._read_stdout_loop,
            args=(self.proc,),
            daemon=True,
        )
        self._stdout_thread.start()

        self._stderr_thread = threading.Thread(
            target=self._read_stderr_loop,
            args=(self.proc.stderr,),
            daemon=True,
        )
        self._stderr_thread.start()

        # MCP JSON-RPC 2.0 handshake
        init_res = self._rpc("initialize", {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {
                "name": "solidcraft-blender-bridge",
                "version": "1.5.2",
            },
        })
        self._notify("notifications/initialized", {})
        return init_res

    def _connect_worker(self, cli_path, server, token, custom_temp_dir):
        try:
            temp_dir = self._ensure_temp_dir(custom_temp_dir)
            init_res = None
            last_spawn_exc = None
            for flag_set in (
                ("--compact", "--structured", "--all-tools"),
                ("--compact", "--structured"),
                (),
            ):
                try:
                    init_res = self._spawn_mcp_process(
                        cli_path, server, token, temp_dir, extra_flags=flag_set
                    )
                    break
                except Exception as exc:
                    last_spawn_exc = exc
                    self._terminate_process_only()
            if init_res is None:
                raise last_spawn_exc or RuntimeError("Failed to start solidcraft-cli mcp")

            # Discover available tools
            tools_res = self._rpc("tools/list", {})
            self.available_tools = {
                t.get("name", "") for t in tools_res.get("tools", []) if isinstance(t, dict)
            }

            # Read SolidCraft version from serverInfo or version tool
            server_info = init_res.get("serverInfo") if isinstance(init_res, dict) else None
            sc_ver = server_info.get("version", "") if isinstance(server_info, dict) else ""
            if not sc_ver:
                try:
                    ver_info = self._call_tool("version", {})
                    if isinstance(ver_info, dict) and ver_info.get("version"):
                        sc_ver = str(ver_info["version"])
                except Exception:
                    pass

            # Subscribe to solidcraft://design resource updates when supported (solidcraft-cli 0.53+)
            self.supports_subscriptions = False
            caps = init_res.get("capabilities") if isinstance(init_res, dict) else None
            res_caps = caps.get("resources") if isinstance(caps, dict) else None
            if isinstance(res_caps, dict) and res_caps.get("subscribe"):
                try:
                    self._rpc("resources/subscribe", {"uri": "solidcraft://design"})
                    self.supports_subscriptions = True
                except Exception:
                    self.supports_subscriptions = False

            self.connected = True
            self.server = server if server else "auto (local control)"
            self.solidcraft_version = sc_ver
            self.last_error = ""
            self._last_fingerprint = None
            self._legacy_inspect = False

            # Fetch initial design name safely
            try:
                info = self.inspect_design()
                self.design_name = _extract_design_name(info)
            except Exception:
                self.design_name = "SolidCraft_Design"

            # Fetch open desktop tabs (solidcraft-cli 0.53+, ignored on headless/older CLI)
            self.open_tabs = self._fetch_open_tabs()

            bpy.app.timers.register(lambda: self.handler.on_connect(), first_interval=0.001)
            ver_suffix = f" v{sc_ver}" if sc_ver else ""
            self._set_status(f"Connected{ver_suffix} ({self.server})", busy=False)

        except Exception as exc:
            tail = " | ".join(self._stderr_tail[-3:])
            self.last_error = f"Connect failed: {exc}" + (f" ({tail})" if tail else "")
            self.handler.report({'ERROR'}, self.last_error)
            self._cleanup_process()
            self._set_status(self.last_error, busy=False)

    def disconnect(self):
        self.live_link = False
        self._stop_event.set()
        self._design_changed_event.set()
        self._cleanup_process()
        self.connected = False
        self.design_name = ""
        self.solidcraft_version = ""
        self.supports_subscriptions = False
        self.open_tabs = []
        self.available_tools.clear()
        self._last_fingerprint = None
        bpy.app.timers.register(lambda: self.handler.on_disconnect(), first_interval=0.001)
        self._set_status("Disconnected", busy=False)

    def _terminate_process_only(self):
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

    def _cleanup_process(self):
        self._terminate_process_only()

        if self._owns_temp_dir and self.temp_dir and os.path.isdir(self.temp_dir):
            try:
                shutil.rmtree(self.temp_dir, ignore_errors=True)
            except Exception:
                pass
            self.temp_dir = None

    def _rpc(self, method, params, timeout=120.0):
        if self.proc is None or self.proc.poll() is not None:
            raise ConnectionError("SolidCraft MCP process is not running")

        event = threading.Event()
        entry = {"event": event, "msg": None, "error": None}

        with self._write_lock:
            self._req_id += 1
            req_id = self._req_id
            with self._pending_lock:
                self._pending_responses[req_id] = entry
            payload = {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": method,
                "params": params,
            }
            try:
                self.proc.stdin.write(json.dumps(payload) + "\n")
                self.proc.stdin.flush()
            except Exception as exc:
                with self._pending_lock:
                    self._pending_responses.pop(req_id, None)
                raise ConnectionError(f"Failed to send RPC '{method}': {exc}") from exc

        if not event.wait(timeout=timeout):
            with self._pending_lock:
                self._pending_responses.pop(req_id, None)
            raise TimeoutError(f"SolidCraft MCP timed out waiting for '{method}'")

        if entry["error"] is not None:
            raise entry["error"]

        msg = entry["msg"] or {}
        if "error" in msg:
            err = msg["error"]
            raise RuntimeError(err.get("message", str(err)))
        return msg.get("result", {})

    def _notify(self, method, params):
        if self.proc is None or self.proc.poll() is not None:
            return
        with self._write_lock:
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

    def _fetch_open_tabs(self):
        """Query open SolidCraft desktop tabs via the 0.53+ documents MCP tool."""
        try:
            res = self._call_tool("documents", {})
            return _parse_documents_tabs(res)
        except Exception:
            return []

    def refresh_tabs(self):
        if not self.connected:
            return

        def _worker():
            tabs = self._fetch_open_tabs()
            self.open_tabs = tabs
            self._tag_redraw()

        threading.Thread(target=_worker, daemon=True).start()

    def switch_tab(self, index, sync_settings=None):
        if not self.connected:
            return

        def _worker():
            try:
                self._set_status("Switching SolidCraft tab...", busy=True)
                self._call_tool("documents", {"action": "switch", "index": int(index)})
                self.open_tabs = self._fetch_open_tabs()
                info = self.inspect_design()
                self.design_name = _extract_design_name(info)
                self._last_fingerprint = None
                self._set_status(f"Switched to {self.design_name}", busy=False)
                if sync_settings is not None:
                    self._refresh_worker(**sync_settings)
            except Exception as exc:
                self.handler.report({'WARNING'}, f"Tab switch failed: {exc}")
                self._set_status(f"Tab switch failed: {exc}", busy=False)

        threading.Thread(target=_worker, daemon=True).start()

    def inspect_design(self):
        # Request minimal metadata (no heavy geometry measurement, sketches, timeline, or joints)
        if not self._legacy_inspect:
            try:
                return self._call_tool("inspect_design", {
                    "measure": False,
                    "sketches": False,
                    "timeline": False,
                    "joints": False,
                })
            except RuntimeError:
                self._legacy_inspect = True
        return self._call_tool("inspect_design", {"measure": False})

    def export_model(
        self,
        export_format="3mf-tagged",
        bodies=None,
        quality="standard",
        chord=0.0,
        glb_hierarchy=True,
        usd_render_setup="",
    ):
        ext_map = {
            "3mf-tagged": "3mf",
            "3mf": "3mf",
            "usdz": "usdz",
            "usdc": "usdc",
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

        # Tessellation quality or explicit chord tolerance (mm)
        if quality == "custom" and chord and float(chord) >= 0.001:
            args["chord"] = max(0.001, min(1000.0, float(chord)))
        elif quality in ("standard", "fine", "finest"):
            args["quality"] = quality

        # Format-specific SolidCraft 0.51+ options
        if export_format == "glb":
            args["hierarchy"] = bool(glb_hierarchy)
        elif export_format in ("usdz", "usdc"):
            args["purpose"] = "distribution"
            if export_format == "usdz":
                args["images"] = True
            if usd_render_setup and usd_render_setup.strip():
                args["render_setup"] = usd_render_setup.strip()

        export_res = None
        try:
            export_res = self._call_tool("export", args)
        except RuntimeError as exc:
            err_lower = str(exc).lower()
            # Graceful fallback if an older SolidCraft version rejects newer parameters
            if any(k in err_lower for k in ("quality", "chord", "hierarchy", "purpose", "images", "render_setup", "unknown field")):
                minimal_args = {"path": out_path, "format": export_format}
                if bodies:
                    minimal_args["bodies"] = bodies
                try:
                    export_res = self._call_tool("export", minimal_args)
                    return out_path, export_format, _extract_export_meta(export_res)
                except RuntimeError as exc2:
                    exc = exc2
                    err_lower = str(exc2).lower()

            if "format" in err_lower and export_format in ("glb", "3mf-tagged", "usdz", "usdc"):
                fallback_fmt = "3mf" if export_format == "3mf-tagged" else "glb" if export_format in ("usdz", "usdc") else "obj"
                fallback_ext = ext_map.get(fallback_fmt, "obj")
                out_path = os.path.join(self.temp_dir, f"solidcraft_bridge_sync.{fallback_ext}")
                export_res = self._call_tool("export", {"path": out_path, "format": fallback_fmt})
                return out_path, fallback_fmt, _extract_export_meta(export_res)
            raise

        return out_path, export_format, _extract_export_meta(export_res)

    def refresh(
        self,
        export_format="3mf-tagged",
        only_visible=True,
        unit_scale=0.001,
        weld_vertices=True,
        quad_mode="ALL_QUADS",
        quality="standard",
        chord=0.0,
        glb_hierarchy=True,
        usd_render_setup="",
    ):
        if not self.connected:
            return
        thread = threading.Thread(
            target=self._refresh_worker,
            args=(
                export_format,
                only_visible,
                unit_scale,
                weld_vertices,
                quad_mode,
                quality,
                chord,
                glb_hierarchy,
                usd_render_setup,
            ),
            daemon=True,
        )
        thread.start()

    def _refresh_worker(
        self,
        export_format,
        only_visible,
        unit_scale,
        weld_vertices,
        quad_mode="ALL_QUADS",
        quality="standard",
        chord=0.0,
        glb_hierarchy=True,
        usd_render_setup="",
    ):
        if not self._sync_lock.acquire(blocking=False):
            return
        try:
            self._set_status("Syncing from SolidCraft...", busy=True)
            design_info = self.inspect_design()
            self.design_name = _extract_design_name(design_info)
            self._last_fingerprint = _compute_fingerprint(design_info)
            self.open_tabs = self._fetch_open_tabs() or self.open_tabs

            bodies_filter = None
            if only_visible:
                visible_bodies = _extract_visible_body_names(design_info)
                if visible_bodies is not None and len(visible_bodies) > 0:
                    bodies_filter = visible_bodies

            out_path, actual_fmt, export_meta = self.export_model(
                export_format=export_format,
                bodies=bodies_filter,
                quality=quality,
                chord=chord,
                glb_hierarchy=glb_hierarchy,
                usd_render_setup=usd_render_setup,
            )

            skipped = export_meta.get("skipped", [])
            warnings = export_meta.get("warnings", [])
            if skipped:
                self.handler.report({'WARNING'}, f"Skipped unmeshable bodies: {', '.join(skipped)}")
            for warn in warnings[:5]:
                self.handler.report({'WARNING'}, f"SolidCraft export warning: {warn}")

            notes = []
            if skipped:
                notes.append(f"{len(skipped)} skipped")
            if warnings:
                notes.append(f"{len(warnings)} warn")
            note_suffix = f" ({', '.join(notes)})" if notes else ""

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
                    self._set_status(f"Synced {count} bodies{note_suffix} at {ts}", busy=False)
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
        self._design_changed_event.clear()
        self._live_thread = threading.Thread(
            target=self._live_link_loop,
            args=(get_settings_fn,),
            daemon=True,
        )
        self._live_thread.start()
        mode_tag = " (instant push)" if self.supports_subscriptions else ""
        self._set_status(f"Live Link active{mode_tag}")

    def stop_live_link(self):
        self.live_link = False
        self._design_changed_event.set()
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
                        quality=settings.get("quality", "standard"),
                        chord=settings.get("chord", 0.0),
                        glb_hierarchy=settings.get("glb_hierarchy", True),
                        usd_render_setup=settings.get("usd_render_setup", ""),
                    )
            except Exception as exc:
                self.handler.report({'WARNING'}, f"Live Link poll error: {exc}")
                interval = 2.0
                if self.proc is None or self.proc.poll() is not None:
                    self.connected = False
                    self.live_link = False
                    self._set_status("Disconnected (SolidCraft closed)", busy=False)
                    break

            # Wake immediately on MCP resources/updated push notification, or fall back to poll interval
            self._design_changed_event.wait(timeout=interval)
            self._design_changed_event.clear()


def _extract_mcp_text(result):
    content = result.get("content", [])
    parts = []
    for item in content:
        if isinstance(item, dict) and item.get("type") == "text":
            parts.append(item.get("text", ""))
    return "\n".join(parts).strip()


def _parse_mcp_payload(result):
    sc = result.get("structuredContent")
    if isinstance(sc, dict):
        if "result" in sc:
            return sc["result"]
        return sc
    if isinstance(sc, list):
        return sc
    text = _extract_mcp_text(result)
    if not text:
        return result
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"raw_text": text}


def _extract_export_meta(export_res):
    skipped = []
    warnings = []
    if isinstance(export_res, dict):
        raw_skipped = export_res.get("skipped")
        if isinstance(raw_skipped, list):
            skipped = [str(x) for x in raw_skipped if x]
        raw_warnings = export_res.get("warnings")
        if isinstance(raw_warnings, list):
            warnings = [str(x) for x in raw_warnings if x]
    return {"skipped": skipped, "warnings": warnings}


def _parse_documents_tabs(res):
    raw_list = None
    if isinstance(res, list):
        raw_list = res
    elif isinstance(res, dict):
        for key in ("documents", "tabs", "items"):
            if isinstance(res.get(key), list):
                raw_list = res[key]
                break
    if not raw_list:
        return []

    tabs = []
    for i, item in enumerate(raw_list):
        if isinstance(item, dict):
            idx = item.get("index", i)
            name = item.get("name") or item.get("title") or f"Tab {idx + 1}"
            tabs.append({
                "index": int(idx),
                "name": str(name),
                "active": bool(item.get("active", False)),
                "dirty": bool(item.get("dirty", False) or item.get("unsaved", False)),
            })
        elif isinstance(item, str):
            tabs.append({"index": i, "name": item, "active": False, "dirty": False})
    return tabs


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
    if isinstance(info, dict) and "revision" in info:
        bodies = info.get("bodies")
        body_sig = []
        if isinstance(bodies, list):
            for b in bodies:
                if isinstance(b, dict):
                    body_sig.append((
                        b.get("name") or b.get("id"),
                        b.get("visible", True),
                        b.get("hidden", False),
                    ))
                else:
                    body_sig.append(str(b))
        sig = {
            "name": _extract_design_name(info),
            "revision": info.get("revision"),
            "bodies": body_sig,
        }
        canonical = json.dumps(sig, sort_keys=True, default=str)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    canonical = json.dumps(info, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
