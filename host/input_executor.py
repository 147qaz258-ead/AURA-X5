"""AURA Platform Capability: Safe Desktop Input Executor (`cap.desktop.input_control`).

Provides permission-gated, auditable mouse & keyboard actions on Windows:
  - Strictly checks `kill_latched` before any action
  - Validates target coordinates against virtual screen bounds
  - Supports whitelisted hotkeys, clipboard paste, and safe left/right clicks
  - Supports dry-run mode for automated verification without touching live desktop state
"""
from dataclasses import dataclass, asdict
import ctypes
import os
import time
from typing import Any, Dict, Optional, Tuple

from host.proactive_engine import copy_to_clipboard, send_windows_hotkey


WHITELISTED_HOTKEYS: Dict[str, Tuple[bool, int]] = {
    "ctrl_s": (True, 0x53),
    "ctrl_c": (True, 0x43),
    "ctrl_v": (True, 0x56),
    "ctrl_z": (True, 0x5A),
    "enter": (False, 0x0D),
    "escape": (False, 0x1B),
}


@dataclass
class InputExecutionResult:
    ok: bool
    action: str
    detail: str
    dry_run: bool = False
    timestamp: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class SafeDesktopInputExecutor:
    """Permission-gated Windows input executor with virtual-screen bounds & kill-switch latch."""

    def __init__(self, dry_run: bool = False):
        self.dry_run = dry_run
        self.kill_latched = False

    def trigger_kill_switch(self) -> None:
        self.kill_latched = True

    def reset_kill_switch(self) -> None:
        self.kill_latched = False

    @staticmethod
    def get_virtual_bounds() -> Tuple[int, int, int, int]:
        if os.name != "nt":
            return (0, 0, 1920, 1080)
        u = ctypes.windll.user32
        vx = int(u.GetSystemMetrics(76))
        vy = int(u.GetSystemMetrics(77))
        vw = int(u.GetSystemMetrics(78)) or 1920
        vh = int(u.GetSystemMetrics(79)) or 1080
        return (vx, vy, vx + vw, vy + vh)

    def execute_hotkey(self, hotkey_name: str, approved: bool = False) -> InputExecutionResult:
        now = time.time()
        if self.kill_latched:
            return InputExecutionResult(False, hotkey_name, "blocked_kill_switch_latched", self.dry_run, now)
        if not approved:
            return InputExecutionResult(False, hotkey_name, "blocked_requires_physical_approval", self.dry_run, now)
        spec = WHITELISTED_HOTKEYS.get(hotkey_name)
        if not spec:
            return InputExecutionResult(False, hotkey_name, "blocked_not_in_whitelist", self.dry_run, now)
        if self.dry_run or os.name != "nt":
            return InputExecutionResult(True, hotkey_name, "dry_run_hotkey_ok", True, now)
        ctrl, vk = spec
        ok = send_windows_hotkey(ctrl=ctrl, key_vk=vk)
        return InputExecutionResult(ok, hotkey_name, "executed_hotkey" if ok else "hotkey_failed", False, now)

    def paste_text(self, text: str, approved: bool = False) -> InputExecutionResult:
        now = time.time()
        if self.kill_latched:
            return InputExecutionResult(False, "paste_text", "blocked_kill_switch_latched", self.dry_run, now)
        if not approved:
            return InputExecutionResult(False, "paste_text", "blocked_requires_physical_approval", self.dry_run, now)
        if not text:
            return InputExecutionResult(False, "paste_text", "empty_text", self.dry_run, now)
        if self.dry_run or os.name != "nt":
            return InputExecutionResult(True, "paste_text", f"dry_run_paste_len={len(text)}", True, now)
        copied = copy_to_clipboard(text)
        if not copied:
            return InputExecutionResult(False, "paste_text", "clipboard_write_failed", False, now)
        time.sleep(0.05)
        ok = send_windows_hotkey(ctrl=True, key_vk=0x56)
        return InputExecutionResult(ok, "paste_text", "executed_paste" if ok else "paste_hotkey_failed", False, now)

    def click_point(self, x: int, y: int, button: str = "left", approved: bool = False) -> InputExecutionResult:
        now = time.time()
        if self.kill_latched:
            return InputExecutionResult(False, "click_point", "blocked_kill_switch_latched", self.dry_run, now)
        if not approved:
            return InputExecutionResult(False, "click_point", "blocked_requires_physical_approval", self.dry_run, now)
        vx0, vy0, vx1, vy1 = self.get_virtual_bounds()
        if not (vx0 <= x < vx1 and vy0 <= y < vy1):
            return InputExecutionResult(
                False,
                "click_point",
                f"coordinates_out_of_bounds: ({x},{y}) not in ({vx0},{vy0})..({vx1},{vy1})",
                self.dry_run,
                now,
            )
        if self.dry_run or os.name != "nt":
            return InputExecutionResult(True, "click_point", f"dry_run_click_{button}({x},{y})", True, now)

        user32 = ctypes.windll.user32
        user32.SetCursorPos(int(x), int(y))
        time.sleep(0.03)
        if button == "right":
            user32.mouse_event(0x0008, 0, 0, 0, 0)  # RIGHTDOWN
            time.sleep(0.02)
            user32.mouse_event(0x0010, 0, 0, 0, 0)  # RIGHTUP
        else:
            user32.mouse_event(0x0002, 0, 0, 0, 0)  # LEFTDOWN
            time.sleep(0.02)
            user32.mouse_event(0x0004, 0, 0, 0, 0)  # LEFTUP
        return InputExecutionResult(True, "click_point", f"executed_click_{button}({x},{y})", False, now)
