"""Local Antigravity Control Panel v2 HTTP server (pure Python 3.12 stdlib).

Binds strictly to loopback 127.0.0.1 and serves static assets plus v1/v2 JSON APIs.
"""

from __future__ import annotations

import concurrent.futures
import contextlib
import json
import os
import platform
import socket
import sys
import threading
import urllib.parse
import urllib.request
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Iterator

PANEL_ROOT = Path(__file__).resolve().parent
if str(PANEL_ROOT) not in sys.path:
    sys.path.insert(0, str(PANEL_ROOT))

from core import data_map  # noqa: E402
from core import dialogs_decay  # noqa: E402
from core import legacy_bridge as legacy  # noqa: E402
from core import local_llm  # noqa: E402
from core import plugin_sync_audit  # noqa: E402
from core import post_diagnostics  # noqa: E402
from core import self_hosted_probe  # noqa: E402
from core import tray_win32  # noqa: E402
from core.state_prefs import (  # noqa: E402
    get_device_id,
    load_prefs,
    save_prefs,
    set_dialog_archived,
)

HOST = "127.0.0.1"
DEFAULT_PORT = 47821
VERSION = "2.6.0"
STATIC_DIR = PANEL_ROOT / "static"

STATIC_TYPES: dict[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json; charset=utf-8",
}


def compute_auto_tray_state(
    *,
    safe_mode: bool = False,
    syncing: bool = False,
    post_status: str = "PASS",
    max_decay: int = 0,
) -> str:
    """Compute automatic tray badge state strictly in memory (zero SSD writes)."""
    if safe_mode:
        return "offline"
    if syncing:
        return "syncing"
    if str(post_status or "PASS").upper() == "WARN" or int(max_decay or 0) >= 85:
        return "warning"
    return "online"


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"
    tray_controller: tray_win32.TrayController

    def server_bind(self) -> None:
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            try:
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            except OSError:
                pass
        super().server_bind()

    def _ensure_tray_runtime(self) -> threading.Lock:
        lock = getattr(self, "_tray_runtime_lock", None)
        if lock is None:
            lock = threading.Lock()
            self._tray_runtime_lock = lock
            self._safe_mode_active = False
            self._sync_ops_in_flight = 0
            self._last_post_status = "PASS"
            self._last_max_decay = 0
        return lock

    def refresh_auto_tray_icon(
        self,
        *,
        post_status: str | None = None,
        max_decay: int | None = None,
        safe_mode: bool | None = None,
    ) -> str:
        lock = self._ensure_tray_runtime()
        with lock:
            if post_status is not None:
                self._last_post_status = str(post_status)
            if max_decay is not None:
                self._last_max_decay = int(max_decay)
            if safe_mode is not None:
                self._safe_mode_active = bool(safe_mode)
            computed = compute_auto_tray_state(
                safe_mode=self._safe_mode_active,
                syncing=self._sync_ops_in_flight > 0,
                post_status=self._last_post_status,
                max_decay=self._last_max_decay,
            )
        ctrl = getattr(self, "tray_controller", None)
        if ctrl is not None:
            ctrl.set_icon_state(computed)
        return computed

    @contextlib.contextmanager
    def track_sync_operation(self) -> Iterator[None]:
        lock = self._ensure_tray_runtime()
        with lock:
            self._sync_ops_in_flight += 1
        self.refresh_auto_tray_icon()
        try:
            yield
        finally:
            with lock:
                self._sync_ops_in_flight = max(0, self._sync_ops_in_flight - 1)
            self.refresh_auto_tray_icon()

    def get_self_hosted_snapshot(self, *, refresh: bool = False) -> dict[str, Any]:
        lock = getattr(self, "_self_hosted_lock", None)
        if lock is None:
            lock = threading.Lock()
            self._self_hosted_lock = lock
        with lock:
            cached = getattr(self, "_self_hosted_cache", None)
            if cached is not None and not refresh:
                return cached
            bound_port = int(self.server_address[1]) if getattr(self, "server_address", None) else DEFAULT_PORT
            bound_host = str(self.server_address[0]) if getattr(self, "server_address", None) else HOST
            snapshot = self_hosted_probe.discover_self_hosted_servers(
                bound_host, bound_port, VERSION
            )
            self._self_hosted_cache = snapshot
            return snapshot


def _build_state_payload(server: ReusableThreadingHTTPServer | None = None) -> dict[str, Any]:
    prefs = load_prefs()
    env = legacy._clean_env_path()
    git_exe = legacy._find_tool("git", (r"C:\Program Files\Git\cmd\git.exe", r"C:\Program Files\Git\bin\git.exe", "/usr/bin/git"), env)
    plugins = legacy.scan_plugins()
    sr = legacy.load_smart_router()
    mea = legacy.load_model_escalation()
    so = legacy.load_second_opinion()
    psa = plugin_sync_audit.run_audit(pull_cloud=False)
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        fut_oxy = pool.submit(legacy.get_oxypet_status, env, git_exe)
        fut_sync = pool.submit(post_diagnostics._get_sync_repo_head, env, git_exe)
        fut_backups = pool.submit(legacy.list_backups, env, git_exe)
        oxy = fut_oxy.result()
        sync_info = fut_sync.result()
        backups = fut_backups.result()

    post_payload = post_diagnostics.run_post_check(
        installed_plugins=plugins,
        smart_router=sr,
        second_opinion=so,
        oxypet=oxy,
        sync_info=sync_info,
        self_hosted=server.get_self_hosted_snapshot(refresh=False) if server is not None else None,
        env=env,
        git_exe=git_exe,
    )
    dialogs_payload = dialogs_decay.scan_dialogs()

    if server is not None and isinstance(server, ReusableThreadingHTTPServer):
        auto_state = server.refresh_auto_tray_icon(
            post_status=post_payload.get("post_status", "PASS"),
            max_decay=int(dialogs_payload.get("max_decay") or 0),
        )
        tray_status = (
            server.tray_controller.get_status()
            if getattr(server, "tray_controller", None) is not None
            else {
                "supported": os.name == "nt",
                "win32_active": False,
                "visible": bool(prefs.get("show_tray_icon", True)),
                "icon_state": auto_state,
                "autostart": bool(prefs.get("autostart_windows", False)),
                "valid_states": list(tray_win32.VALID_ICON_STATES),
            }
        )
        tray_status["icon_state"] = auto_state
    else:
        auto_state = compute_auto_tray_state(
            safe_mode=False,
            syncing=False,
            post_status=post_payload.get("post_status", "PASS"),
            max_decay=int(dialogs_payload.get("max_decay") or 0),
        )
        tray_status = {
            "supported": os.name == "nt",
            "win32_active": False,
            "visible": bool(prefs.get("show_tray_icon", True)),
            "icon_state": auto_state,
            "autostart": bool(prefs.get("autostart_windows", False)),
            "valid_states": list(tray_win32.VALID_ICON_STATES),
        }
    tray_status["auto_mode"] = True

    return {
        "version": VERSION,
        "device": {
            "id": get_device_id(),
            "os": f"{platform.system()} {platform.release()}".strip(),
            "python": platform.python_version(),
        },
        "prefs": prefs,
        "tray": tray_status,
        "legacy": legacy.get_legacy_state(
            plugins=plugins,
            oxypet=oxy,
            smart_router=sr,
            model_escalation=mea,
            second_opinion=so,
            plugin_sync=psa,
            backups=backups,
        ),
        "post": post_payload,
        "data_map": data_map.get_data_map(
            oxypet=oxy,
            sync_info=sync_info,
            env=env,
            git_exe=git_exe,
        ),
        "disk_audit": data_map.get_cached_disk_audit(),
        "dialogs": dialogs_payload,
        "journals_summary": legacy.get_journals_summary(),
        "local_llm": (
            server.local_llm_mgr.get_status()
            if server is not None and getattr(server, "local_llm_mgr", None) is not None
            else local_llm.LocalLLMManager().get_status()
        ),
        "blocks": {
            "7.1": "done",
            "7.2": "done",
            "7.3": "done",
            "7.4": "done",
            "7.5": "done",
            "7.6": "done",
        },
    }


class ControlPanelV2Handler(BaseHTTPRequestHandler):
    server_version = f"AntigravityControlPanel/{VERSION}"

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'",
        )
        self.send_header("Referrer-Policy", "no-referrer")

    def _send_json(self, data: Any, status: int = 200) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._send_security_headers()
        self.end_headers()
        self.wfile.write(body)

    def _send_static(self, rel_path: str) -> None:
        static_root = STATIC_DIR.resolve()
        clean_rel = rel_path.lstrip("/") or "index.html"
        target = (static_root / clean_rel).resolve()
        if not target.is_relative_to(static_root) or not target.is_file():
            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
            return
        ext = target.suffix.lower()
        ctype = STATIC_TYPES.get(ext, "application/octet-stream")
        data = target.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self._send_security_headers()
        self.end_headers()
        self.wfile.write(data)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(min(length, 1024 * 1024))
        parsed = json.loads(raw.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise ValueError("JSON body must be an object")
        return parsed

    @staticmethod
    def _parse_int_param(qs: dict[str, list[str]], name: str, default: int) -> int:
        raw = qs.get(name, [str(default)])[0]
        if raw is None or not str(raw).strip():
            return default
        try:
            return int(str(raw).strip())
        except ValueError as exc:
            raise ValueError(f"Invalid integer parameter '{name}': {raw}") from exc

    def _validate_request_security(self, *, mutating: bool) -> tuple[int, str] | None:
        bound_port = self.server.server_address[1]
        host_hdr = (self.headers.get("Host") or "").strip()
        if host_hdr:
            try:
                parsed = urllib.parse.urlparse(f"http://{host_hdr}")
                parsed_host = (parsed.hostname or "").lower()
                parsed_port = parsed.port
            except ValueError:
                parsed_host = ""
                parsed_port = None
            if parsed_host not in ("127.0.0.1", "localhost") or (
                parsed_port is not None and parsed_port != bound_port
            ):
                return (HTTPStatus.FORBIDDEN, "Forbidden Host header")

        if not mutating:
            return None
        sfs = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if sfs and sfs not in ("same-origin", "none"):
            return (HTTPStatus.FORBIDDEN, "Cross-origin request blocked (Sec-Fetch-Site)")

        origin = (self.headers.get("Origin") or "").strip()
        if origin:
            try:
                parsed_origin = urllib.parse.urlparse(origin)
            except ValueError:
                return (HTTPStatus.FORBIDDEN, "Cross-origin request blocked (Origin)")
            if (
                parsed_origin.scheme != "http"
                or (parsed_origin.hostname or "").lower() not in ("127.0.0.1", "localhost")
                or parsed_origin.port != bound_port
            ):
                return (HTTPStatus.FORBIDDEN, "Cross-origin request blocked (Origin)")
        else:
            referer = (self.headers.get("Referer") or "").strip()
            if referer:
                try:
                    parsed_ref = urllib.parse.urlparse(referer)
                except ValueError:
                    return (HTTPStatus.FORBIDDEN, "Cross-origin request blocked (Referer)")
                if (
                    parsed_ref.scheme != "http"
                    or (parsed_ref.hostname or "").lower() not in ("127.0.0.1", "localhost")
                    or parsed_ref.port != bound_port
                ):
                    return (HTTPStatus.FORBIDDEN, "Cross-origin request blocked (Referer)")

        if self.command == "POST":
            ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if ctype != "application/json":
                return (HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Content-Type must be application/json")

        return None

    def do_GET(self) -> None:
        sec_err = self._validate_request_security(mutating=False)
        if sec_err is not None:
            self._send_json({"error": sec_err[1]}, status=sec_err[0])
            return
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)
        try:
            if path in ("/", "/index.html"):
                self._send_static("index.html")
                return
            if path.startswith(("/css/", "/js/")):
                self._send_static(path)
                return
            if path == "/api/health":
                port = self.server.server_address[1]
                self._send_json(
                    {
                        "ok": True,
                        "service": self_hosted_probe.SERVICE_ID,
                        "api_version": 2,
                        "version": VERSION,
                        "host": HOST,
                        "port": port,
                        "pid": os.getpid(),
                        "device_id": get_device_id(),
                    }
                )
                return
            if path == "/api/state":
                self._send_json(legacy.get_legacy_state())
                return
            if path == "/api/v2/prefs":
                prefs = load_prefs()
                if getattr(self.server, "tray_controller", None) is not None:
                    tr = self.server.tray_controller.get_status()
                    tr["auto_mode"] = True
                    prefs["tray"] = tr
                self._send_json(prefs)
                return
            if path == "/api/v2/state":
                srv = self.server if isinstance(self.server, ReusableThreadingHTTPServer) else None
                self._send_json(_build_state_payload(srv))
                return
            if path == "/api/v2/post":
                refresh = qs.get("refresh", ["0"])[0] == "1"
                srv = self.server if isinstance(self.server, ReusableThreadingHTTPServer) else None
                sh_snap = srv.get_self_hosted_snapshot(refresh=refresh) if srv is not None else None
                post_res = post_diagnostics.run_post_check(self_hosted=sh_snap)
                if srv is not None:
                    srv.refresh_auto_tray_icon(post_status=post_res.get("post_status", "PASS"))
                self._send_json(post_res)
                return
            if path == "/api/v2/self-hosted":
                refresh = qs.get("refresh", ["0"])[0] == "1"
                srv = self.server if isinstance(self.server, ReusableThreadingHTTPServer) else None
                if srv is not None:
                    self._send_json(srv.get_self_hosted_snapshot(refresh=refresh))
                else:
                    self._send_json(self_hosted_probe.discover_self_hosted_servers(HOST, DEFAULT_PORT, VERSION))
                return
            if path == "/api/v2/plugin-sync-audit":
                self._send_json(plugin_sync_audit.run_audit(pull_cloud=False))
                return
            if path == "/api/v2/local-llm":
                mgr = getattr(self.server, "local_llm_mgr", None) or local_llm.LocalLLMManager()
                self._send_json(mgr.get_status())
                return
            if path == "/api/v2/data-map":
                self._send_json({"zones": data_map.get_data_map()})
                return
            if path == "/api/v2/dialogs":
                lim = self._parse_int_param(qs, "limit", 80)
                raw_sort = (qs.get("sort", ["decay"])[0] or "decay").strip().lower()
                sort_by = raw_sort if raw_sort in ("decay", "recent") else "decay"
                dlgs = dialogs_decay.scan_dialogs(limit=lim, sort_by=sort_by)
                srv = self.server if isinstance(self.server, ReusableThreadingHTTPServer) else None
                if srv is not None:
                    srv.refresh_auto_tray_icon(max_decay=int(dlgs.get("max_decay") or 0))
                self._send_json(dlgs)
                return
            if path == "/api/memory":
                q = qs.get("q", [""])[0]
                proj = qs.get("project", [""])[0]
                lim = self._parse_int_param(qs, "limit", 50)
                self._send_json(
                    {
                        "items": legacy.query_memory(q=q, project=proj, limit=lim),
                        "stats": legacy.get_memory_stats(),
                    }
                )
                return
            if path == "/api/disk-writers":
                lim = self._parse_int_param(qs, "limit", 10)
                self._send_json({"items": legacy.get_top_disk_writers(limit=lim)})
                return
            if path == "/api/journals":
                self._send_json(legacy.read_journals())
                return
            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
        except Exception as exc:
            self._send_json({"error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_POST(self) -> None:
        sec_err = self._validate_request_security(mutating=True)
        if sec_err is not None:
            self._send_json({"error": sec_err[1]}, status=sec_err[0])
            return
        path = urllib.parse.urlparse(self.path).path
        srv = self.server if isinstance(self.server, ReusableThreadingHTTPServer) else None
        try:
            body = self._read_json_body()
            if path == "/api/v2/prefs":
                saved = save_prefs(body)
                ctrl = getattr(self.server, "tray_controller", None)
                if "autostart_windows" in body:
                    actual_auto = tray_win32.set_autostart_enabled(saved["autostart_windows"], Path(__file__).resolve())
                    if ctrl is not None:
                        ctrl.set_autostart_flag(actual_auto)
                if "show_tray_icon" in body and ctrl is not None:
                    ctrl.set_visible(saved["show_tray_icon"])
                tray_st = ctrl.get_status() if ctrl is not None else {}
                if tray_st:
                    tray_st["auto_mode"] = True
                self._send_json({"ok": True, "prefs": saved, "tray": tray_st})
                return
            if path == "/api/v2/tray":
                ctrl = getattr(self.server, "tray_controller", None)
                pref_patch: dict[str, Any] = {}
                if "autostart_windows" in body:
                    pref_patch["autostart_windows"] = bool(body["autostart_windows"])
                if "show_tray_icon" in body:
                    pref_patch["show_tray_icon"] = bool(body["show_tray_icon"])
                saved = save_prefs(pref_patch) if pref_patch else load_prefs()
                if "autostart_windows" in pref_patch:
                    actual_auto = tray_win32.set_autostart_enabled(saved["autostart_windows"], Path(__file__).resolve())
                    if ctrl is not None:
                        ctrl.set_autostart_flag(actual_auto)
                if "show_tray_icon" in pref_patch and ctrl is not None:
                    ctrl.set_visible(saved["show_tray_icon"])
                if "safe_mode" in body and srv is not None:
                    srv.refresh_auto_tray_icon(safe_mode=bool(body["safe_mode"]))
                elif "icon_state" in body and ctrl is not None:
                    ctrl.set_icon_state(str(body["icon_state"]))
                tray_st = ctrl.get_status() if ctrl is not None else {}
                if tray_st:
                    tray_st["auto_mode"] = True
                self._send_json({"ok": True, "prefs": saved, "tray": tray_st})
                return
            if path == "/api/v2/dialogs/archive":
                cid = str(body.get("id") or "")
                arch_flag = bool(body.get("archived", True))
                saved_prefs = set_dialog_archived(cid, arch_flag)
                dlgs = dialogs_decay.scan_dialogs()
                if srv is not None:
                    srv.refresh_auto_tray_icon(max_decay=int(dlgs.get("max_decay") or 0))
                self._send_json({"ok": True, "prefs": saved_prefs, "dialogs": dlgs})
                return
            if path == "/api/v2/dialogs/ide-sync":
                convs = body.get("conversations")
                if not isinstance(convs, list):
                    raise ValueError("'conversations' must be a list")
                sync_res = dialogs_decay.update_ide_dialogs_metadata(convs)
                self._send_json({"ok": True, **sync_res})
                return
            if path == "/api/v2/disk-audit":
                self._send_json(data_map.run_disk_audit())
                return
            if path == "/api/smart-router":
                saved = legacy.save_smart_router(body)
                self._send_json({"ok": True, "smart_router": saved})
                return
            if path == "/api/v2/model-escalation":
                saved = legacy.save_model_escalation(body)
                self._send_json({"ok": True, "model_escalation": saved})
                return
            if path == "/api/v2/local-llm/start":
                mgr = getattr(self.server, "local_llm_mgr", None) or local_llm.LocalLLMManager()
                self._send_json(mgr.start())
                return
            if path == "/api/v2/local-llm/stop":
                mgr = getattr(self.server, "local_llm_mgr", None) or local_llm.LocalLLMManager()
                self._send_json(mgr.stop())
                return
            if path == "/api/v2/local-llm/config":
                mgr = getattr(self.server, "local_llm_mgr", None) or local_llm.LocalLLMManager()
                self._send_json(mgr.set_idle_timeout(body.get("idle_timeout_minutes", 15)))
                return
            if path == "/api/v2/plugin-sync-audit/check":
                pull_flag = bool(body.get("pull", True))
                res = plugin_sync_audit.run_audit(pull_cloud=pull_flag)
                self._send_json({"ok": True, "plugin_sync_audit": res})
                return
            if path == "/api/v2/plugin-sync-audit/apply":
                exp_ver = str(body.get("expected_manifest_version") or "")
                exp_sha = str(body.get("expected_bundle_sha256") or "")
                allow_down = bool(body.get("allow_downgrade", False))
                res = plugin_sync_audit.apply_manifest_update(
                    exp_ver,
                    expected_bundle_sha256=exp_sha,
                    allow_downgrade=allow_down,
                )
                res["plugins"] = legacy.scan_plugins()
                self._send_json(res)
                return
            if path == "/api/v2/plugin-sync-audit/keep":
                exp_ver = str(body.get("expected_manifest_version") or "")
                exp_sha = str(body.get("expected_bundle_sha256") or "")
                res = plugin_sync_audit.keep_current_assembly(exp_ver, expected_bundle_sha256=exp_sha)
                self._send_json(res)
                return
            if path == "/api/windows-mcp":
                saved = legacy.save_windows_mcp(body)
                self._send_json({"ok": True, "windows_mcp": saved})
                return
            if path == "/api/second-opinion":
                saved = legacy.save_second_opinion(body)
                self._send_json({"ok": True, "second_opinion": saved})
                return
            if path == "/api/second-opinion/test":
                prov = str(body.get("provider", "auto"))
                self._send_json(legacy.test_second_opinion(prov))
                return
            if path == "/api/oxypet/pull":
                if srv is not None:
                    with srv.track_sync_operation():
                        self._send_json(legacy.pull_oxypet_files())
                else:
                    self._send_json(legacy.pull_oxypet_files())
                return
            if path == "/api/memory":
                res = legacy.upsert_memory(body)
                res["stats"] = legacy.get_memory_stats()
                self._send_json(res)
                return
            if path == "/api/backup":
                label = str(body.get("name", "manual-panel"))
                if srv is not None:
                    with srv.track_sync_operation():
                        self._send_json(legacy.run_infra_backup(label))
                else:
                    self._send_json(legacy.run_infra_backup(label))
                return
            if path == "/api/journals":
                res = legacy.append_journal(str(body.get("title", "")), str(body.get("summary", "")))
                self._send_json({"ok": True, **res})
                return
            if path == "/api/sync":
                action = str(body.get("action", "status"))
                if srv is not None and action in ("push", "pull"):
                    with srv.track_sync_operation():
                        self._send_json(legacy.run_cloud_sync(action))
                else:
                    self._send_json(legacy.run_cloud_sync(action))
                return
            if path == "/api/shutdown":
                self._send_json({"ok": True})
                ctrl = getattr(self.server, "tray_controller", None)
                if ctrl is not None:
                    ctrl.stop()
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
        except plugin_sync_audit.ManifestVersionMismatchError as exc:
            self._send_json({"error": str(exc), "error_code": "VERSION_MISMATCH"}, status=HTTPStatus.CONFLICT)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
        except json.JSONDecodeError as exc:
            self._send_json({"error": f"Invalid JSON: {exc}"}, status=HTTPStatus.BAD_REQUEST)
        except Exception as exc:
            self._send_json({"error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_DELETE(self) -> None:
        sec_err = self._validate_request_security(mutating=True)
        if sec_err is not None:
            self._send_json({"error": sec_err[1]}, status=sec_err[0])
            return
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/api/memory":
            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
            return
        qs = urllib.parse.parse_qs(parsed.query)
        proj = qs.get("project", ["global"])[0]
        key = qs.get("key", [""])[0]
        try:
            deleted = legacy.delete_memory(proj, key)
            self._send_json({"ok": True, "deleted": deleted, "stats": legacy.get_memory_stats()})
        except Exception as exc:
            self._send_json({"error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)


def create_server(
    host: str = HOST,
    port: int = DEFAULT_PORT,
    *,
    enable_tray: bool = False,
) -> ReusableThreadingHTTPServer:
    """Create a configured HTTP server bound strictly to loopback."""
    srv = ReusableThreadingHTTPServer((host, port), ControlPanelV2Handler)
    srv._self_hosted_lock = threading.Lock()
    srv._self_hosted_cache = None
    srv._ensure_tray_runtime()
    srv.local_llm_mgr = local_llm.LocalLLMManager()
    prefs = load_prefs()
    bound_port = srv.server_address[1]

    def _on_auto(val: bool) -> None:
        save_prefs({"autostart_windows": val})
        tray_win32.set_autostart_enabled(val, Path(__file__).resolve())

    def _on_vis(val: bool) -> None:
        save_prefs({"show_tray_icon": val})

    def _on_snap() -> None:
        with srv.track_sync_operation():
            try:
                legacy.run_infra_backup("tray-quick")
            except Exception:
                pass

    def _on_push() -> None:
        with srv.track_sync_operation():
            try:
                legacy.run_cloud_sync("push")
            except Exception:
                pass

    srv.tray_controller = tray_win32.TrayController(
        host=host,
        port=bound_port,
        visible=bool(prefs.get("show_tray_icon", True)),
        autostart=bool(prefs.get("autostart_windows", False)),
        icon_state="online",
        enable_win32=enable_tray,
        on_toggle_autostart=_on_auto,
        on_toggle_visible=_on_vis,
        on_snapshot=_on_snap,
        on_push=_on_push,
        on_shutdown=lambda: threading.Thread(target=srv.shutdown, daemon=True).start(),
    )
    return srv


def main() -> int:
    port_raw = os.environ.get("AG_PANEL_PORT", str(DEFAULT_PORT)).strip()
    try:
        port = int(port_raw)
    except ValueError:
        port = DEFAULT_PORT
    use_tray = os.name == "nt" and os.environ.get("AG_ENABLE_TRAY", "1") != "0"

    preflight = self_hosted_probe.preflight_port_check(HOST, port, VERSION)
    pf_status = preflight.get("status")
    if pf_status == "same_panel_same_version":
        return 0
    if pf_status == "same_panel_other_version":
        cl = preflight.get("classified") or {}
        owner = preflight.get("owner") or {}
        print(
            f"Port {HOST}:{port} already hosts Antigravity Control Panel version "
            f"{cl.get('version')} (pid={cl.get('pid') or owner.get('pid')}), expected {VERSION}.",
            file=sys.stderr,
        )
        return 2
    if pf_status == "foreign_service":
        owner = preflight.get("owner") or {}
        print(
            f"Port {HOST}:{port} is occupied by foreign service "
            f"({owner.get('process') or 'unknown'}, pid={owner.get('pid') or '?'}).",
            file=sys.stderr,
        )
        return 3

    try:
        server = create_server(HOST, port, enable_tray=use_tray)
    except OSError as exc:
        try:
            with urllib.request.urlopen(f"http://{HOST}:{port}/api/health", timeout=0.4) as resp:
                if resp.status == 200:
                    payload = json.loads(resp.read().decode("utf-8"))
                    if isinstance(payload, dict) and payload.get("ok") is True and payload.get("version") == VERSION:
                        return 0
        except Exception:
            pass
        print(f"Control Panel failed to bind {HOST}:{port}: {exc}", file=sys.stderr)
        return 1
    threading.Thread(
        target=lambda: server.get_self_hosted_snapshot(refresh=True),
        daemon=True,
    ).start()
    server.tray_controller.start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if getattr(server, "local_llm_mgr", None) is not None:
            server.local_llm_mgr.shutdown()
        server.tray_controller.stop()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
