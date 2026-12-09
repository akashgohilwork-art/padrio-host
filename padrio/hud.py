"""
Padrio Visual Control HUD
Provides a topmost, click-through, zero-focus, screenshot-excluded Windows overlay
whenever Padrio is actively controlling a host computer via Bluetooth HID.
"""

from __future__ import annotations

import atexit
import ctypes
import ctypes.wintypes as wintypes
import gc
import json
import logging
import os
import queue
import socket
import sys
import threading
import time
from typing import Any, Callable, Dict, Optional, Protocol, Tuple

from padrio.models import ActionType, PadrioCommand

logger = logging.getLogger("padrio.hud")

HUD_WINDOW_TITLE_PREFIX = "Padrio Visual HUD"
DEFAULT_HUD_IPC_PORT = int(os.environ.get("PADRIO_HUD_PORT", "8766"))

# Win32 Constants
GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000

HWND_TOPMOST = wintypes.HWND(-1)
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
SWP_HIDEWINDOW = 0x0080
SW_HIDE = 0
SW_SHOWNOACTIVATE = 4

WDA_NONE = 0x00000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011
SPI_GETCLIENTAREAANIMATION = 0x1042


def _bind_win32_signatures() -> Any:
    """Binds explicit 64-bit-safe argtypes/restypes for Win32 overlay APIs."""
    u32 = ctypes.windll.user32
    u32.GetParent.argtypes = [wintypes.HWND]
    u32.GetParent.restype = wintypes.HWND
    u32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    u32.GetWindowLongW.restype = ctypes.c_long
    u32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
    u32.SetWindowLongW.restype = ctypes.c_long
    u32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    u32.ShowWindow.restype = wintypes.BOOL
    u32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint,
    ]
    u32.SetWindowPos.restype = wintypes.BOOL
    u32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
    u32.SetWindowDisplayAffinity.restype = wintypes.BOOL
    return u32

STATE_COLORS: Dict[str, str] = {
    "active": "#7856EA",   # Intelligence Violet (AI / MCP)
    "manual": "#315CF5",   # Primary Blue (Direct CLI / Remote)
    "paused": "#D97706",   # Amber (Security Gate / Human Action)
    "estop": "#E04848",    # Coral Red (Emergency Stop)
}


def is_reduced_motion_enabled() -> bool:
    """Queries Windows accessibility animation preference cleanly."""
    if sys.platform != "win32":
        return False
    try:
        anim_enabled = ctypes.c_int(1)
        ok = ctypes.windll.user32.SystemParametersInfoW(
            SPI_GETCLIENTAREAANIMATION, 0, ctypes.byref(anim_enabled), 0
        )
        if ok:
            return anim_enabled.value == 0
    except Exception:
        pass
    return False


def format_command_label(cmd: PadrioCommand) -> Optional[str]:
    """
    Converts a PadrioCommand into a concise, privacy-safe HUD activity label.
    Returns None for read-only polling commands so status probes never trigger the HUD.
    """
    action = cmd.action
    params = cmd.parameters

    if action in (ActionType.SYSTEM_STATUS, ActionType.SYSTEM_PING):
        return None
    if action == ActionType.SYSTEM_EMERGENCY_STOP:
        return "Emergency Stop · All Released"
    if action == ActionType.KEYBOARD_RELEASE_ALL:
        return None
    if action == ActionType.KEYBOARD_TYPE:
        char_len = len(params.text or "") if params else 0
        return f"Typing ({char_len} chars)"
    if action == ActionType.KEYBOARD_PRESS:
        key = (params.key or "Key").upper() if params else "Key"
        return f"Key · {key}"
    if action == ActionType.KEYBOARD_HOTKEY:
        mods = "+".join((params.modifiers or [])) if params else ""
        key = (params.key or "").upper() if params else ""
        combo = f"{mods}+{key}".strip("+")
        return f"Shortcut · {combo or 'Hotkey'}"
    if action in (ActionType.MOUSE_MOVE, ActionType.MOUSE_MOVE_ABS):
        return "Moving Pointer"
    if action in (ActionType.MOUSE_CLICK, ActionType.MOUSE_CLICK_ABS, ActionType.MOUSE_DOWN, ActionType.MOUSE_UP):
        btn = (params.button or "left").capitalize() if params else "Left"
        return f"Clicking ({btn})"
    if action == ActionType.MOUSE_SCROLL:
        return "Scrolling"
    if action == ActionType.CONSUMER_PRESS:
        usage = (params.usage or "Media").upper() if params else "Media"
        return f"Media · {usage}"
    if action == ActionType.SYSTEM_EXECUTE_SEQUENCE:
        count = len(params.sequence or []) if params else 0
        return f"Sequence ({count} steps)"
    return "HID Active"


class HudSink(Protocol):
    """Abstract overlay rendering backend (real Win32 overlay or mock in unit tests)."""

    def emit_activity(self, label: str, state: str = "active", target_xy: Optional[Tuple[int, int]] = None) -> None:
        ...

    def emit_click_pulse(self, x: int, y: int, color_state: str = "active") -> None:
        ...

    def emit_hide(self) -> None:
        ...

    def shutdown(self) -> None:
        ...


class NoOpHudSink:
    """Zero-overhead sink used when HUD is disabled, headless, or running in pytest."""

    def emit_activity(self, label: str, state: str = "active", target_xy: Optional[Tuple[int, int]] = None) -> None:
        return

    def emit_click_pulse(self, x: int, y: int, color_state: str = "active") -> None:
        return

    def emit_hide(self) -> None:
        return

    def shutdown(self) -> None:
        return


class Win32OverlaySink:
    """
    Click-through, focus-free, capture-excluded multi-HWND overlay rendered cleanly
    on WinSta0\\Default using built-in tkinter + Win32 extended styles.
    """

    def __init__(self, idle_hide_sec: float = 2.5, border_px: int = 3):
        self.idle_hide_sec = idle_hide_sec
        self.border_px = border_px
        self._queue: queue.SimpleQueue[Tuple[str, Any]] = queue.SimpleQueue()
        self._ready = threading.Event()
        self._stop = threading.Event()
        self._init_ok = False
        self._thread = threading.Thread(target=self._run_loop, name="PadrioVisualHud", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=2.0)

    def _apply_overlay_styles(self, user32: Any, hwnd: int) -> None:
        ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        ex_style |= WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex_style)
        if os.environ.get("PADRIO_HUD_CAPTURE_VISIBLE", "0") != "1":
            try:
                user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
            except Exception:
                pass

    def _get_monitor_rect(self, target_xy: Optional[Tuple[int, int]]) -> Tuple[int, int, int, int]:
        try:
            import win32api
            import win32con
            pt = target_xy if target_xy is not None else win32api.GetCursorPos()
            hmon = win32api.MonitorFromPoint(pt, win32con.MONITOR_DEFAULTTONEAREST)
            info = win32api.GetMonitorInfo(hmon)
            left, top, right, bottom = info["Monitor"]
            return (left, top, right, bottom)
        except Exception:
            try:
                u32 = ctypes.windll.user32
                return (0, 0, max(800, u32.GetSystemMetrics(0)), max(600, u32.GetSystemMetrics(1)))
            except Exception:
                return (0, 0, 1920, 1080)

    def _run_loop(self) -> None:
        try:
            from padrio.vision.desktop import ensure_default_desktop, ensure_dpi_awareness
            ensure_default_desktop()
            ensure_dpi_awareness()
            import tkinter as tk
        except Exception as ex:
            logger.debug("HUD unavailable in current environment: %s", ex)
            self._ready.set()
            return

        try:
            user32 = _bind_win32_signatures()
            root = tk.Tk()
            root.title(f"{HUD_WINDOW_TITLE_PREFIX} Root")
            root.withdraw()

            def _make_strip(suffix: str, alpha: float = 0.88) -> Tuple[Any, int]:
                win = tk.Toplevel(root)
                win.title(f"{HUD_WINDOW_TITLE_PREFIX} {suffix}")
                win.overrideredirect(True)
                win.geometry("4x4+-32000+-32000")
                win.attributes("-topmost", True)
                win.attributes("-disabled", True)
                win.attributes("-alpha", alpha)
                win.configure(bg=STATE_COLORS["active"])
                win.update()
                hwnd = user32.GetParent(win.winfo_id()) or win.winfo_id()
                self._apply_overlay_styles(user32, hwnd)
                user32.ShowWindow(hwnd, SW_HIDE)
                return win, hwnd

            top_win, top_hwnd = _make_strip("BorderTop")
            bot_win, bot_hwnd = _make_strip("BorderBottom")
            left_win, left_hwnd = _make_strip("BorderLeft")
            right_win, right_hwnd = _make_strip("BorderRight")
            strips = [(top_win, top_hwnd), (bot_win, bot_hwnd), (left_win, left_hwnd), (right_win, right_hwnd)]

            # Top-center floating pill (2px accent border frame around dark navy interior)
            pill_win, pill_hwnd = _make_strip("Pill", alpha=0.94)
            pill_win.configure(bg=STATE_COLORS["active"])
            pill_label = tk.Label(
                pill_win,
                text="Padrio Active",
                fg="#F8FAFC",
                bg="#0F172A",
                font=("Segoe UI Semibold", 10),
                padx=14,
                pady=5,
            )
            pill_label.pack(padx=2, pady=2)
            pill_win.update()
            self._apply_overlay_styles(user32, pill_hwnd)
            user32.ShowWindow(pill_hwnd, SW_HIDE)

            # Click-target pulse window (chroma-key cutout so only the ring shows, no square box)
            pulse_win, pulse_hwnd = _make_strip("Pulse", alpha=0.92)
            pulse_win.configure(bg="#010203")
            pulse_win.attributes("-transparentcolor", "#010203")
            pulse_canvas = tk.Canvas(pulse_win, width=40, height=40, bg="#010203", highlightthickness=0)
            pulse_canvas.pack()
            ring_id = pulse_canvas.create_oval(4, 4, 36, 36, outline=STATE_COLORS["active"], width=3)
            pulse_win.update()
            self._apply_overlay_styles(user32, pulse_hwnd)
            user32.ShowWindow(pulse_hwnd, SW_HIDE)

            visible = False
            hide_deadline = 0.0
            pulse_deadline = 0.0
            reduced_motion = is_reduced_motion_enabled()

            def _position_hwnd(hwnd: int, x: int, y: int, w: int, h: int, show: bool = True) -> None:
                if show:
                    user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
                flags = SWP_NOACTIVATE | (SWP_SHOWWINDOW if show else SWP_HIDEWINDOW)
                user32.SetWindowPos(hwnd, HWND_TOPMOST, x, y, max(1, w), max(1, h), flags)

            def _show_frame(label: str, state: str, target_xy: Optional[Tuple[int, int]]) -> None:
                nonlocal visible, hide_deadline
                color = STATE_COLORS.get(state, STATE_COLORS["active"])
                mon_l, mon_t, mon_r, mon_b = self._get_monitor_rect(target_xy)
                mon_w = max(200, mon_r - mon_l)
                mon_h = max(200, mon_b - mon_t)
                b = self.border_px

                for win, _ in strips:
                    win.configure(bg=color)
                pill_win.configure(bg=color)
                pill_label.configure(text=f"  Padrio · {label}  ")
                pill_win.update_idletasks()
                pw = max(180, pill_win.winfo_reqwidth())
                ph = max(28, pill_win.winfo_reqheight())

                _position_hwnd(top_hwnd, mon_l, mon_t, mon_w, b, True)
                _position_hwnd(bot_hwnd, mon_l, mon_b - b, mon_w, b, True)
                _position_hwnd(left_hwnd, mon_l, mon_t, b, mon_h, True)
                _position_hwnd(right_hwnd, mon_r - b, mon_t, b, mon_h, True)
                _position_hwnd(pill_hwnd, mon_l + (mon_w - pw) // 2, mon_t + 10, pw, ph, True)

                visible = True
                timeout = 0.7 if state == "estop" else self.idle_hide_sec
                hide_deadline = time.monotonic() + timeout

            def _hide_all() -> None:
                nonlocal visible, pulse_deadline
                for _, hwnd in strips:
                    user32.ShowWindow(hwnd, SW_HIDE)
                user32.ShowWindow(pill_hwnd, SW_HIDE)
                user32.ShowWindow(pulse_hwnd, SW_HIDE)
                visible = False
                pulse_deadline = 0.0

            def _show_pulse(px: int, py: int, state: str) -> None:
                nonlocal pulse_deadline
                color = STATE_COLORS.get(state, STATE_COLORS["active"])
                pulse_canvas.itemconfig(ring_id, outline=color)
                pulse_canvas.coords(ring_id, 4, 4, 36, 36)
                _position_hwnd(pulse_hwnd, int(px) - 20, int(py) - 20, 40, 40, True)
                pulse_deadline = time.monotonic() + (0.28 if reduced_motion else 0.42)

            self._init_ok = True
            self._ready.set()

            def _tick() -> None:
                if self._stop.is_set():
                    root.quit()
                    return
                now = time.monotonic()
                while True:
                    try:
                        kind, payload = self._queue.get_nowait()
                    except queue.Empty:
                        break
                    if kind == "activity":
                        _show_frame(payload["label"], payload["state"], payload["target_xy"])
                    elif kind == "pulse":
                        _show_pulse(payload["x"], payload["y"], payload["state"])
                    elif kind == "hide":
                        _hide_all()
                    elif kind == "stop":
                        root.quit()
                        return

                if visible and hide_deadline > 0 and now >= hide_deadline:
                    _hide_all()
                if pulse_deadline > 0 and now >= pulse_deadline:
                    user32.ShowWindow(pulse_hwnd, SW_HIDE)
                root.after(25, _tick)

            root.after(25, _tick)
            root.mainloop()
            # Cleanly destroy all Tk widgets & break closures inside the owning UI thread
            for _, hwnd in strips:
                user32.ShowWindow(hwnd, SW_HIDE)
            root.destroy()
            del strips, top_win, bot_win, left_win, right_win, pill_win, pill_label, pulse_win, pulse_canvas, _tick, _show_frame, _hide_all, _show_pulse, _position_hwnd, root
            gc.collect()
        except Exception as ex:
            logger.debug("HUD UI loop exited safely: %s", ex)
        finally:
            gc.collect()
            self._ready.set()

    def emit_activity(self, label: str, state: str = "active", target_xy: Optional[Tuple[int, int]] = None) -> None:
        if self._init_ok:
            self._queue.put(("activity", {"label": label, "state": state, "target_xy": target_xy}))

    def emit_click_pulse(self, x: int, y: int, color_state: str = "active") -> None:
        if self._init_ok:
            self._queue.put(("pulse", {"x": x, "y": y, "state": color_state}))

    def emit_hide(self) -> None:
        if self._init_ok:
            self._queue.put(("hide", None))

    def shutdown(self) -> None:
        self._stop.set()
        try:
            self._queue.put(("stop", None))
        except Exception:
            pass
        if self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=1.5)


def try_send_ipc_event(payload: Dict[str, Any], port: int = DEFAULT_HUD_IPC_PORT) -> bool:
    """
    Sends a fire-and-forget UDP HUD event to a standalone `padrio hud` listener if present.
    Never blocks or raises if no standalone listener is running.
    """
    try:
        data = json.dumps(payload).encode("utf-8")
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(0.05)
            sock.sendto(data, ("127.0.0.1", port))
        return True
    except Exception:
        return False


class VisualHudManager:
    """Coordinates live visual HUD events across MCP, CLI, and AutonomousAgent."""

    def __init__(self, sink: Optional[HudSink] = None, default_mode_state: str = "active", enable_toast: Optional[bool] = None):
        self.default_mode_state = default_mode_state
        real_enabled = self._should_enable_real_overlay()
        self._enable_toast = enable_toast if enable_toast is not None else (real_enabled and os.environ.get("PADRIO_TOAST_ALERTS", "1") != "0")
        if sink is not None:
            self._sink = sink
        elif real_enabled:
            self._sink = Win32OverlaySink()
            atexit.register(self.shutdown)
        else:
            self._sink = NoOpHudSink()

    @staticmethod
    def _should_enable_real_overlay() -> bool:
        if sys.platform != "win32":
            return False
        if os.environ.get("PYTEST_CURRENT_TEST"):
            return False
        if os.environ.get("PADRIO_HUD", "1") == "0":
            return False
        return True

    def notify_command(self, cmd: PadrioCommand, mode_state: Optional[str] = None) -> None:
        label = format_command_label(cmd)
        if not label:
            return
        state = "estop" if cmd.action == ActionType.SYSTEM_EMERGENCY_STOP else (mode_state or self.default_mode_state)
        self._sink.emit_activity(label=label, state=state)
        try_send_ipc_event({"kind": "activity", "label": label, "state": state})
        if self._enable_toast:
            try:
                from padrio.alerts import notify_session_control
                notify_session_control(f"Padrio controlling screen: {label}")
            except Exception:
                pass

    def notify_click(self, x: int, y: int, label: str = "Clicking", mode_state: Optional[str] = None) -> None:
        state = mode_state or self.default_mode_state
        self._sink.emit_activity(label=label, state=state, target_xy=(x, y))
        self._sink.emit_click_pulse(x=x, y=y, color_state=state)
        try_send_ipc_event({"kind": "click", "x": x, "y": y, "label": label, "state": state})

    def notify_paused_for_human(self, reason: str = "Paused for Human") -> None:
        self._sink.emit_activity(label=reason, state="paused")
        try_send_ipc_event({"kind": "activity", "label": reason, "state": "paused"})

    def notify_emergency_stop(self) -> None:
        self._sink.emit_activity(label="Emergency Stop · All Released", state="estop")
        try_send_ipc_event({"kind": "activity", "label": "Emergency Stop · All Released", "state": "estop"})

    def hide(self) -> None:
        self._sink.emit_hide()

    def shutdown(self) -> None:
        self._sink.shutdown()


_HUD_MANAGER: Optional[VisualHudManager] = None


def get_hud_manager() -> VisualHudManager:
    global _HUD_MANAGER
    if _HUD_MANAGER is None:
        _HUD_MANAGER = VisualHudManager()
    return _HUD_MANAGER


def run_standalone_hud_server(port: int = DEFAULT_HUD_IPC_PORT, on_event: Optional[Callable[[Dict[str, Any]], None]] = None) -> None:
    """
    Runs a persistent Visual Control HUD daemon listening on 127.0.0.1:<port> for CLI / script events.
    """
    prev_env = os.environ.get("PADRIO_HUD")
    os.environ["PADRIO_HUD"] = "1"
    mgr = VisualHudManager(sink=Win32OverlaySink())
    mgr._sink.emit_activity("Monitor Active · Waiting for HID", state="manual")
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind(("127.0.0.1", port))
            sock.settimeout(0.25)
            while True:
                try:
                    raw, _ = sock.recvfrom(4096)
                except socket.timeout:
                    continue
                try:
                    evt = json.loads(raw.decode("utf-8"))
                except Exception:
                    continue
                if on_event:
                    on_event(evt)
                kind = evt.get("kind")
                if kind == "click":
                    mgr._sink.emit_activity(
                        label=evt.get("label", "Clicking"),
                        state=evt.get("state", "manual"),
                        target_xy=(int(evt["x"]), int(evt["y"])),
                    )
                    mgr._sink.emit_click_pulse(int(evt["x"]), int(evt["y"]), evt.get("state", "manual"))
                elif kind == "activity":
                    mgr._sink.emit_activity(label=evt.get("label", "HID Active"), state=evt.get("state", "active"))
                elif kind == "hide":
                    mgr.hide()
    except KeyboardInterrupt:
        pass
    finally:
        mgr.shutdown()
        if prev_env is None:
            os.environ.pop("PADRIO_HUD", None)
        else:
            os.environ["PADRIO_HUD"] = prev_env
