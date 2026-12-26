"""Smart launcher for the local Antigravity Control Panel.

Ensures the background server on 127.0.0.1:47821 is up and matches the current version before opening the browser.
"""

from __future__ import annotations

import ctypes
import os
import webbrowser

from ensure_running import SERVER_SCRIPT, ensure_latest_running

PANEL_BROWSER_URL = "http://127.0.0.1:47821"


def _show_error(message: str) -> None:
    if os.name == "nt":
        try:
            ctypes.windll.user32.MessageBoxW(
                None,
                f"{message}\n\nServer script: {SERVER_SCRIPT}",
                "Antigravity Control Panel",
                0x10,
            )
        except Exception:
            pass


def main() -> int:
    ok, detail = ensure_latest_running(wait_seconds=6.0)
    if not ok:
        _show_error(detail)
        return 1

    webbrowser.open(PANEL_BROWSER_URL)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
