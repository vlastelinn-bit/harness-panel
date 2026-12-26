"""PreToolUse hook: deterministic Safety Gate protecting Windows 11 & production systems.

Decisions:
  - deny      : hard-blocks catastrophic system/boot/disk wipes (cannot bypass)
  - force_ask : always prompts user confirmation (ignores 'Always Allow' cache) for
                remote SSH, kernel/boot/service/firewall/registry/DB-drop/force-push
  - allow     : everything else passes cleanly in <25ms
"""

from __future__ import annotations

import json
import re
import sys

from config_state import load_state

HARD_DENY_PATTERNS: list[tuple[str, str]] = [
    (
        r"(rm\s+-[a-zA-Z]*r[a-zA-Z]*f|rm\s+-[a-zA-Z]*f[a-zA-Z]*r|Remove-Item\b[^\n]*-Recurse)[^\n]*(\s+/(\s|\*|$)|[cC]:\\Windows\\?(System32|SysWOW64|Boot|WinSxS|\s|$)|\\EFI\\)",
        "Blocked: attempt to recursively delete critical OS/Windows system or root directory.",
    ),
    (
        r"\b(format(\.com)?\s+[a-zA-Z]:|diskpart\b[^\n]*(clean|delete\s+(disk|partition|volume))|bcdedit\b[^\n]*/delete\b|mkfs\.[a-z0-9]+\b)",
        "Blocked: destructive disk format, partition wipe, or Windows bootloader deletion.",
    ),
    (
        r"\bdd\s+[^\n]*\bof=/dev/(sd[a-z]|nvme\d+n\d+|vd[a-z]|hd[a-z]|disk\d+)\b",
        "Blocked: raw block device overwrite with dd.",
    ),
    (
        r"\b(reg(\.exe)?\s+delete|Remove-Item\b)[^\n]*(HKLM\\SYSTEM\\CurrentControlSet|HKLM:\\SYSTEM\\CurrentControlSet|Winlogon|Session\s+Manager)",
        "Blocked: attempt to delete critical Windows boot/kernel registry keys.",
    ),
    (
        r"\b(del|erase|rd|rmdir)\b[^\n]*[cC]:\\Windows\\(System32|SysWOW64|Boot|WinSxS)\b",
        "Blocked: attempt to delete critical Windows 11 system files.",
    ),
]

FORCE_ASK_PATTERNS: list[tuple[str, str, str]] = [
    (
        "guard_ssh",
        r"\b(ssh|scp|sftp|plink|Enter-PSSession|mstsc)\b|Invoke-Command\b[^\n]*-ComputerName\b|rsync\b[^\n]*@[^\s]+:",
        "Remote server connection detected (SSH/SCP/WinRM). Explicit user confirmation required.",
    ),
    (
        "guard_kernel",
        r"\b(bcdedit|update-grub|grub-install|update-initramfs|dracut|sysctl\s+-w|make\s+(menuconfig|oldconfig|bzImage|modules_install|install))\b",
        "Kernel, bootloader, or OS-level configuration change detected. Explicit user confirmation required.",
    ),
    (
        "guard_services",
        r"\b(systemctl\s+(stop|disable|mask|restart)|Stop-Service|Disable-Service|netsh\s+advfirewall|iptables|nft\s+|ufw\s+)\b",
        "System service or firewall modification detected. Explicit user confirmation required.",
    ),
    (
        "guard_db",
        r"\b(DROP\s+DATABASE|DROP\s+TABLE|TRUNCATE\s+TABLE)\b",
        "Destructive SQL operation (DROP/TRUNCATE) detected. Explicit user confirmation required.",
    ),
    (
        "guard_git",
        r"\bgit\s+(push\b[^\n]*(--force|-f\b|--force-with-lease)|reset\s+--hard\b|clean\s+-[a-zA-Z]*f)",
        "Destructive Git operation (force push / hard reset / clean) detected. Explicit user confirmation required.",
    ),
    (
        "guard_registry",
        r"\b(reg(\.exe)?\s+(add|delete|import)|Remove-ItemProperty|Set-ItemProperty\b[^\n]*HKLM:)",
        "Windows Registry write/delete operation detected. Explicit user confirmation required.",
    ),
]


def _extract_inspected_text(tool_name: str, args: dict) -> str:
    if tool_name == "run_command":
        return str(args.get("CommandLine", "") or "")
    if tool_name == "call_mcp_tool":
        mcp_tool = str(args.get("ToolName", "") or "")
        # Inspect Windows-MCP system tools (PowerShell, Registry, FileSystem)
        if mcp_tool in ("PowerShell", "Registry", "FileSystem"):
            return json.dumps(args.get("Arguments", {}), ensure_ascii=False)
    return ""


def main() -> int:
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    sys.stdout.reconfigure(encoding="utf-8")

    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except Exception:
        print('{"decision": "allow"}')
        return 0

    state = load_state()
    if not state.get("safety_gate", True):
        print('{"decision": "allow"}')
        return 0

    tool_call = payload.get("toolCall") or {}
    tool_name = str(tool_call.get("name", "") or "")
    args = tool_call.get("args") or {}
    if not isinstance(args, dict):
        print('{"decision": "allow"}')
        return 0

    # For Windows-MCP Registry writes, force_ask directly if guard_registry is enabled
    if (
        state.get("guard_registry", True)
        and tool_name == "call_mcp_tool"
        and str(args.get("ToolName", "")) == "Registry"
    ):
        raw_args = json.dumps(args.get("Arguments", {}), ensure_ascii=False)
        if re.search(r"\b(set|write|delete|remove|create)\b", raw_args, flags=re.IGNORECASE):
            print(json.dumps({
                "decision": "force_ask",
                "reason": "Safety Gate: Windows Registry modification via MCP requires explicit confirmation.",
            }, ensure_ascii=False))
            return 0

    text = _extract_inspected_text(tool_name, args)
    if not text:
        print('{"decision": "allow"}')
        return 0

    for pattern, reason in HARD_DENY_PATTERNS:
        if re.search(pattern, text, flags=re.IGNORECASE):
            print(json.dumps({"decision": "deny", "reason": f"Safety Gate: {reason}"}, ensure_ascii=False))
            return 0

    for flag, pattern, reason in FORCE_ASK_PATTERNS:
        if state.get(flag, True) and re.search(pattern, text, flags=re.IGNORECASE):
            print(json.dumps({"decision": "force_ask", "reason": f"Safety Gate: {reason}"}, ensure_ascii=False))
            return 0

    print('{"decision": "allow"}')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
