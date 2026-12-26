"""Native Windows 11 System Tray icon & HKCU Run Autostart controller.

100% pure Python 3.12 stdlib (ctypes + winreg + zlib/struct in-memory PNG icons).
Zero third-party dependencies, zero temporary icon files written to SSD.
"""

from __future__ import annotations

import atexit
import ctypes
import os
import struct
import sys
import threading
import webbrowser
import zlib
from pathlib import Path
from typing import Any, Callable

VALID_ICON_STATES: tuple[str, ...] = ("online", "syncing", "warning", "offline")
AUTOSTART_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_VALUE_NAME = "AntigravityControlPanel"

_STATE_DOT_COLORS: dict[str, tuple[int, int, int, int]] = {
    "online": (34, 197, 94, 255),
    "syncing": (79, 140, 255, 255),
    "warning": (245, 158, 11, 255),
    "offline": (100, 116, 139, 255),
}

_MOCK_AUTOSTART_STATE = False


def reset_mock_autostart() -> None:
    """Reset in-memory autostart flag (for isolated unit tests)."""
    global _MOCK_AUTOSTART_STATE
    _MOCK_AUTOSTART_STATE = False


def _winreg_disabled() -> bool:
    return os.name != "nt" or os.environ.get("AG_DISABLE_WINREG", "") == "1"


def build_autostart_command(server_script: Path | None = None) -> str:
    """Build silent pythonw.exe launch command for HKCU Run."""
    script = (server_script or (Path(__file__).resolve().parent.parent / "server.py")).resolve()
    cur_exe = Path(sys.executable)
    pythonw = cur_exe.with_name("pythonw.exe")
    exe = pythonw if pythonw.is_file() else cur_exe
    return f'"{exe}" "{script}"'


def is_autostart_enabled() -> bool:
    if _winreg_disabled():
        return _MOCK_AUTOSTART_STATE
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_RUN_KEY, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, AUTOSTART_VALUE_NAME)
            return bool(str(val).strip())
    except FileNotFoundError:
        return False
    except OSError:
        return False


def set_autostart_enabled(enabled: bool, server_script: Path | None = None) -> bool:
    """Enable or disable HKCU Run autostart on Windows (mocked safely under AG_DISABLE_WINREG=1)."""
    global _MOCK_AUTOSTART_STATE
    flag = bool(enabled)
    if _winreg_disabled():
        _MOCK_AUTOSTART_STATE = flag
        return _MOCK_AUTOSTART_STATE
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, AUTOSTART_RUN_KEY) as key:
        if flag:
            cmd = build_autostart_command(server_script)
            winreg.SetValueEx(key, AUTOSTART_VALUE_NAME, 0, winreg.REG_SZ, cmd)
        else:
            try:
                winreg.DeleteValue(key, AUTOSTART_VALUE_NAME)
            except FileNotFoundError:
                pass
    return is_autostart_enabled()


# ---------------------------------------------------------------------------
# In-memory 32x32 RGBA PNG icon generator (for Win32 CreateIconFromResourceEx)
# ---------------------------------------------------------------------------
def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def build_tray_icon_png(state: str = "online") -> bytes:
    """Render a crisp 32x32 RGBA PNG badge ('AG' + status dot) strictly in memory."""
    if state not in VALID_ICON_STATES:
        raise ValueError(f"Unsupported tray icon state: {state}")

    size = 32
    bg = (19, 26, 38, 255)
    border = (79, 140, 255, 255) if state != "offline" else (100, 116, 139, 255)
    fg = (230, 237, 247, 255)
    dot = _STATE_DOT_COLORS[state]

    # Simple 5x7 pixel font for 'A' and 'G'
    glyph_a = (
        "01110",
        "10001",
        "10001",
        "11111",
        "10001",
        "10001",
        "10001",
    )
    glyph_g = (
        "01111",
        "10000",
        "10000",
        "10111",
        "10001",
        "10001",
        "01110",
    )

    rows = bytearray()
    for y in range(size):
        rows.append(0)  # PNG filter type 0
        for x in range(size):
            px = (0, 0, 0, 0)
            in_box = 2 <= x <= 29 and 2 <= y <= 29
            is_corner = (x in (2, 29) and y in (2, 29))
            if in_box and not is_corner:
                is_edge = x in (2, 29) or y in (2, 29) or (x in (3, 28) and y in (3, 28))
                px = border if is_edge else bg

            # Draw 'A' at (7..11, 10..16) scaled 1x or 2x? Draw 2x scaled crisp glyphs!
            # 'A' at x=5..14 (5*2=10), y=9..22 (7*2=14)
            if 5 <= x < 15 and 9 <= y < 23:
                gx = (x - 5) // 2
                gy = (y - 9) // 2
                if glyph_a[gy][gx] == "1":
                    px = fg
            # 'G' at x=17..26, y=9..23
            if 17 <= x < 27 and 9 <= y < 23:
                gx = (x - 17) // 2
                gy = (y - 9) // 2
                if glyph_g[gy][gx] == "1":
                    px = fg

            # Status dot circle bottom-right centered at (25.5, 25.5), radius ~5px
            dx = x - 25.5
            dy = y - 25.5
            dist2 = dx * dx + dy * dy
            if dist2 <= 28.0:
                px = (11, 15, 23, 255)  # dark ring cutout
            if dist2 <= 17.5:
                px = dot

            rows.extend(px)

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(rows), level=6)
    return b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"")


# ---------------------------------------------------------------------------
# Thread-safe TrayController (Win32 ctypes on Windows + safe headless mode)
# ---------------------------------------------------------------------------
def _post_win32_message(hwnd: int, msg: int) -> None:
    if os.name != "nt" or not hwnd:
        return
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
        user32.PostMessageW.restype = ctypes.c_int
        user32.PostMessageW(ctypes.c_void_p(hwnd), msg, 0, 0)
    except Exception:
        pass


class TrayController:
    """Manages the Windows 11 notification area icon and mirrors prefs."""

    WM_APP_TRAY = 0x8000 + 1
    WM_APP_SYNC = 0x8000 + 2
    WM_APP_QUIT = 0x8000 + 3
    WM_COMMAND = 0x0111
    WM_DESTROY = 0x0002
    WM_LBUTTONUP = 0x0202
    WM_LBUTTONDBLCLK = 0x0203
    WM_RBUTTONUP = 0x0205

    CMD_OPEN = 1001
    CMD_SNAPSHOT = 1002
    CMD_PUSH = 1003
    CMD_TOGGLE_AUTOSTART = 1004
    CMD_TOGGLE_VISIBLE = 1005
    CMD_EXIT = 1006

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 47821,
        visible: bool = True,
        autostart: bool = False,
        icon_state: str = "online",
        enable_win32: bool = False,
        on_toggle_autostart: Callable[[bool], None] | None = None,
        on_toggle_visible: Callable[[bool], None] | None = None,
        on_snapshot: Callable[[], None] | None = None,
        on_push: Callable[[], None] | None = None,
        on_shutdown: Callable[[], None] | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self._lock = threading.Lock()
        self._visible = bool(visible)
        self._autostart = bool(autostart)
        self._icon_state = icon_state if icon_state in VALID_ICON_STATES else "online"
        self._enable_win32 = bool(enable_win32 and os.name == "nt")
        self._on_toggle_autostart = on_toggle_autostart
        self._on_toggle_visible = on_toggle_visible
        self._on_snapshot = on_snapshot
        self._on_push = on_push
        self._on_shutdown = on_shutdown

        self._thread: threading.Thread | None = None
        self._hwnd: int = 0
        self._ready = threading.Event()
        self._stopped = False

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "supported": os.name == "nt",
                "win32_active": bool(self._enable_win32 and self._hwnd),
                "visible": self._visible,
                "icon_state": self._icon_state,
                "autostart": self._autostart,
                "valid_states": list(VALID_ICON_STATES),
            }

    def set_icon_state(self, state: str) -> dict[str, Any]:
        if state not in VALID_ICON_STATES:
            raise ValueError(f"Unsupported tray icon state '{state}'")
        with self._lock:
            self._icon_state = state
        self._post_sync()
        return self.get_status()

    def set_visible(self, visible: bool) -> dict[str, Any]:
        with self._lock:
            self._visible = bool(visible)
        self._post_sync()
        return self.get_status()

    def set_autostart_flag(self, enabled: bool) -> dict[str, Any]:
        with self._lock:
            self._autostart = bool(enabled)
        return self.get_status()

    def _post_sync(self) -> None:
        if self._enable_win32 and self._hwnd:
            _post_win32_message(self._hwnd, self.WM_APP_SYNC)

    def start(self) -> None:
        if not self._enable_win32 or self._thread is not None:
            return
        self._stopped = False
        self._thread = threading.Thread(target=self._run_win32_loop, name="ag-tray-sta", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=2.0)
        atexit.register(self.stop)

    def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        if self._enable_win32 and self._hwnd:
            _post_win32_message(self._hwnd, self.WM_APP_QUIT)
        if self._thread is not None and threading.current_thread() is not self._thread:
            self._thread.join(timeout=1.5)

    def _run_win32_loop(self) -> None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        WNDPROC = ctypes.WINFUNCTYPE(
            ctypes.c_ssize_t,
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_size_t,
            ctypes.c_ssize_t,
        )

        class WNDCLASSEXW(ctypes.Structure):
            _fields_ = [
                ("cbSize", ctypes.c_uint),
                ("style", ctypes.c_uint),
                ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int),
                ("hInstance", ctypes.c_void_p),
                ("hIcon", ctypes.c_void_p),
                ("hCursor", ctypes.c_void_p),
                ("hbrBackground", ctypes.c_void_p),
                ("lpszMenuName", ctypes.c_wchar_p),
                ("lpszClassName", ctypes.c_wchar_p),
                ("hIconSm", ctypes.c_void_p),
            ]

        class GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", ctypes.c_uint32),
                ("Data2", ctypes.c_uint16),
                ("Data3", ctypes.c_uint16),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        class NOTIFYICONDATAW(ctypes.Structure):
            _fields_ = [
                ("cbSize", ctypes.c_uint),
                ("hWnd", ctypes.c_void_p),
                ("uID", ctypes.c_uint),
                ("uFlags", ctypes.c_uint),
                ("uCallbackMessage", ctypes.c_uint),
                ("hIcon", ctypes.c_void_p),
                ("szTip", ctypes.c_wchar * 128),
                ("dwState", ctypes.c_uint),
                ("dwStateMask", ctypes.c_uint),
                ("szInfo", ctypes.c_wchar * 256),
                ("uVersion", ctypes.c_uint),
                ("szInfoTitle", ctypes.c_wchar * 64),
                ("dwInfoFlags", ctypes.c_uint),
                ("guidItem", GUID),
                ("hBalloonIcon", ctypes.c_void_p),
            ]

        class POINT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

        class MSG(ctypes.Structure):
            _fields_ = [
                ("hwnd", ctypes.c_void_p),
                ("message", ctypes.c_uint),
                ("wParam", ctypes.c_size_t),
                ("lParam", ctypes.c_ssize_t),
                ("time", ctypes.c_uint),
                ("pt", POINT),
            ]

        NIM_ADD = 0x0
        NIM_MODIFY = 0x1
        NIM_DELETE = 0x2
        NIF_MESSAGE = 0x1
        NIF_ICON = 0x2
        NIF_TIP = 0x4
        MF_STRING = 0x0
        MF_CHECKED = 0x8
        MF_SEPARATOR = 0x800
        TPM_RETURNCMD = 0x0100
        TPM_RIGHTBUTTON = 0x0002

        kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
        kernel32.GetModuleHandleW.restype = ctypes.c_void_p
        user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
        user32.RegisterClassExW.restype = ctypes.c_uint16
        user32.CreateWindowExW.argtypes = [
            ctypes.c_uint,
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
        user32.CreateWindowExW.restype = ctypes.c_void_p
        user32.DestroyWindow.argtypes = [ctypes.c_void_p]
        user32.DestroyWindow.restype = ctypes.c_int
        user32.PostQuitMessage.argtypes = [ctypes.c_int]
        user32.PostQuitMessage.restype = None
        user32.RegisterWindowMessageW.argtypes = [ctypes.c_wchar_p]
        user32.RegisterWindowMessageW.restype = ctypes.c_uint
        user32.CreatePopupMenu.argtypes = []
        user32.CreatePopupMenu.restype = ctypes.c_void_p
        user32.AppendMenuW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_wchar_p]
        user32.AppendMenuW.restype = ctypes.c_int
        user32.TrackPopupMenu.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
        user32.TrackPopupMenu.restype = ctypes.c_int
        user32.DestroyMenu.argtypes = [ctypes.c_void_p]
        user32.DestroyMenu.restype = ctypes.c_int
        user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
        user32.GetCursorPos.restype = ctypes.c_int
        user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
        user32.SetForegroundWindow.restype = ctypes.c_int
        user32.GetMessageW.argtypes = [ctypes.POINTER(MSG), ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint]
        user32.GetMessageW.restype = ctypes.c_int
        user32.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
        user32.TranslateMessage.restype = ctypes.c_int
        user32.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
        user32.DispatchMessageW.restype = ctypes.c_ssize_t
        user32.DefWindowProcW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
        user32.DefWindowProcW.restype = ctypes.c_ssize_t
        user32.CreateIconFromResourceEx.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_uint, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        user32.CreateIconFromResourceEx.restype = ctypes.c_void_p
        user32.DestroyIcon.argtypes = [ctypes.c_void_p]
        user32.DestroyIcon.restype = ctypes.c_int
        shell32.Shell_NotifyIconW.argtypes = [ctypes.c_uint, ctypes.POINTER(NOTIFYICONDATAW)]
        shell32.Shell_NotifyIconW.restype = ctypes.c_int

        icons: dict[str, int] = {}
        for st_name in VALID_ICON_STATES:
            png = build_tray_icon_png(st_name)
            buf = ctypes.create_string_buffer(png)
            h_ico = user32.CreateIconFromResourceEx(buf, len(png), 1, 0x00030000, 32, 32, 0)
            icons[st_name] = int(h_ico or 0)

        icon_added = False
        taskbar_msg = user32.RegisterWindowMessageW("TaskbarCreated")

        def sync_notify_icon(hwnd_val: int) -> None:
            nonlocal icon_added
            with self._lock:
                vis = self._visible
                st_name = self._icon_state
                auto = self._autostart
            if not vis:
                if icon_added:
                    nid = NOTIFYICONDATAW()
                    nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
                    nid.hWnd = hwnd_val
                    nid.uID = 1
                    shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
                    icon_added = False
                return
            nid = NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
            nid.hWnd = hwnd_val
            nid.uID = 1
            nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
            nid.uCallbackMessage = self.WM_APP_TRAY
            nid.hIcon = icons.get(st_name, 0)
            nid.szTip = f"Antigravity Panel :{self.port} ({st_name}, autostart={'ON' if auto else 'OFF'})"[:127]
            op = NIM_MODIFY if icon_added else NIM_ADD
            if shell32.Shell_NotifyIconW(op, ctypes.byref(nid)):
                icon_added = True

        def show_context_menu(hwnd_val: int) -> None:
            with self._lock:
                vis = self._visible
                auto = self._autostart
            hmenu = user32.CreatePopupMenu()
            hmenu_p = ctypes.c_void_p(hmenu)
            user32.AppendMenuW(hmenu_p, MF_STRING, self.CMD_OPEN, f"Открыть панель (127.0.0.1:{self.port})")
            user32.AppendMenuW(hmenu_p, MF_STRING, self.CMD_SNAPSHOT, "Быстрый снапшот")
            user32.AppendMenuW(hmenu_p, MF_STRING, self.CMD_PUSH, "Облако Push")
            user32.AppendMenuW(hmenu_p, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(hmenu_p, MF_STRING | (MF_CHECKED if auto else 0), self.CMD_TOGGLE_AUTOSTART, "Автозапуск с Windows")
            user32.AppendMenuW(hmenu_p, MF_STRING | (MF_CHECKED if vis else 0), self.CMD_TOGGLE_VISIBLE, "Показывать значок в трее")
            user32.AppendMenuW(hmenu_p, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(hmenu_p, MF_STRING, self.CMD_EXIT, "Остановить сервер и выйти")

            pt = POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            user32.SetForegroundWindow(ctypes.c_void_p(hwnd_val))
            cmd = user32.TrackPopupMenu(hmenu_p, TPM_RETURNCMD | TPM_RIGHTBUTTON, pt.x, pt.y, 0, ctypes.c_void_p(hwnd_val), None)
            user32.DestroyMenu(hmenu_p)

            if cmd == self.CMD_OPEN:
                webbrowser.open(f"http://{self.host}:{self.port}/")
            elif cmd == self.CMD_SNAPSHOT and self._on_snapshot:
                threading.Thread(target=self._on_snapshot, daemon=True).start()
            elif cmd == self.CMD_PUSH and self._on_push:
                threading.Thread(target=self._on_push, daemon=True).start()
            elif cmd == self.CMD_TOGGLE_AUTOSTART:
                new_val = not auto
                with self._lock:
                    self._autostart = new_val
                if self._on_toggle_autostart:
                    self._on_toggle_autostart(new_val)
                sync_notify_icon(hwnd_val)
            elif cmd == self.CMD_TOGGLE_VISIBLE:
                new_vis = not vis
                with self._lock:
                    self._visible = new_vis
                if self._on_toggle_visible:
                    self._on_toggle_visible(new_vis)
                sync_notify_icon(hwnd_val)
            elif cmd == self.CMD_EXIT:
                if icon_added:
                    nid = NOTIFYICONDATAW()
                    nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
                    nid.hWnd = hwnd_val
                    nid.uID = 1
                    shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
                    icon_added = False
                user32.PostQuitMessage(0)
                if self._on_shutdown:
                    threading.Thread(target=self._on_shutdown, daemon=True).start()

        @WNDPROC
        def wnd_proc(hwnd_p, msg, wparam, lparam):
            nonlocal icon_added
            hwnd_val = int(hwnd_p or 0)
            if msg == taskbar_msg and taskbar_msg:
                icon_added = False
                sync_notify_icon(hwnd_val)
                return 0
            if msg == self.WM_APP_SYNC:
                sync_notify_icon(hwnd_val)
                return 0
            if msg == self.WM_APP_QUIT:
                if icon_added:
                    nid = NOTIFYICONDATAW()
                    nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
                    nid.hWnd = hwnd_val
                    nid.uID = 1
                    shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
                user32.DestroyWindow(ctypes.c_void_p(hwnd_val))
                return 0
            if msg == self.WM_APP_TRAY:
                ev = int(lparam) & 0xFFFF
                if ev in (self.WM_LBUTTONUP, self.WM_LBUTTONDBLCLK):
                    webbrowser.open(f"http://{self.host}:{self.port}/")
                elif ev == self.WM_RBUTTONUP:
                    show_context_menu(hwnd_val)
                return 0
            if msg == self.WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd_p, msg, wparam, lparam)

        hinst = kernel32.GetModuleHandleW(None)
        cls_name = f"AntigravityPanelTrayClass_{os.getpid()}_{id(self)}"
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = wnd_proc
        wc.hInstance = ctypes.c_void_p(hinst)
        wc.lpszClassName = cls_name
        user32.RegisterClassExW(ctypes.byref(wc))

        hwnd_p = user32.CreateWindowExW(
            0, cls_name, "AntigravityTray", 0, 0, 0, 0, 0, None, None, ctypes.c_void_p(hinst), None
        )
        self._hwnd = int(hwnd_p or 0)
        if self._hwnd:
            sync_notify_icon(self._hwnd)
        self._ready.set()

        msg_struct = MSG()
        while self._hwnd and user32.GetMessageW(ctypes.byref(msg_struct), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg_struct))
            user32.DispatchMessageW(ctypes.byref(msg_struct))

        for h_ico in icons.values():
            if h_ico:
                user32.DestroyIcon(ctypes.c_void_p(h_ico))
        self._hwnd = 0
