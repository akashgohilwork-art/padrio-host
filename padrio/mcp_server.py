"""
Model Context Protocol (MCP) Server for Padrio
Exposes Padrio hardware HID execution primitives to Claude Code, Claude Desktop, and AI Agents.
"""

import os
import json
import time
import logging
from typing import List, Dict, Any, Optional, Union
from mcp.server.mcpserver import MCPServer
from padrio.adb import AdbManager
from padrio.client import PadrioClient
from padrio.transport import PadrioTransport
from padrio.models import ExecutionStatus

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("padrio.mcp")

# Initialize MCP Server
mcp_server = MCPServer("padrio")

# Initialize Client lazily
_client: Optional[PadrioClient] = None
_abs_digitizer_verified: Optional[bool] = None


def get_client() -> PadrioClient:
    global _client, _abs_digitizer_verified
    if _client is None:
        _abs_digitizer_verified = None
        port = int(os.environ.get("PADRIO_PORT", "8765"))
        host = os.environ.get("PADRIO_HOST", "127.0.0.1")
        device_serial = os.environ.get("PADRIO_DEVICE", "").strip() or None
        adb_mgr = AdbManager(target_serial=device_serial, port=port)
        transport = PadrioTransport(host=host, port=port, adb_manager=adb_mgr)
        _client = PadrioClient(transport=transport, session_id="mcp-agent-session")
    return _client


def _relative_move_and_click(
    client: PadrioClient,
    target_px_x: int,
    target_px_y: int,
    button: str,
    click_count: int,
    max_steps: int = 12,
):
    """Closed-loop Report ID 2 fallback when Absolute Digitizer (Report ID 3) is ignored."""
    import win32api
    from padrio.vision.desktop import ensure_default_desktop, ensure_dpi_awareness

    ensure_default_desktop()
    ensure_dpi_awareness()
    for _ in range(max_steps):
        cur_x, cur_y = win32api.GetCursorPos()
        dx = target_px_x - cur_x
        dy = target_px_y - cur_y
        if abs(dx) <= 6 and abs(dy) <= 6:
            break
        step_dx = max(-127, min(127, int(dx * 0.55) if abs(dx) > 12 else dx))
        step_dy = max(-127, min(127, int(dy * 0.55) if abs(dy) > 12 else dy))
        if step_dx == 0 and dx != 0:
            step_dx = 1 if dx > 0 else -1
        if step_dy == 0 and dy != 0:
            step_dy = 1 if dy > 0 else -1
        client.mouse_move(dx=step_dx, dy=step_dy, steps=1)
        time.sleep(0.05)
    return client.mouse_click(button=button, click_count=click_count)


def _is_entitlement_error(resp) -> bool:
    return bool(resp and resp.error and "ENTITLEMENT_REQUIRED" in resp.error)


def _is_mode_gate_error(resp) -> bool:
    return bool(resp and resp.error and "AI_OPERATOR_REQUIRED" in resp.error)


def _format_receipt(resp, extra_note: Optional[str] = None) -> Dict[str, Any]:
    is_blocked = _is_mode_gate_error(resp)
    out = {
        "command_id": resp.command_id,
        "status": resp.status.value,
        "error": resp.error,
        "details": resp.details.model_dump(exclude_none=True) if resp.details else {},
        "note": (
            "Execution blocked intentionally by the Padrio phone companion: "
            "Workspace Mode is not 'AI Operator'. Ask the user to switch Workspace Mode "
            "to 'AI Operator' in Padrio on their phone, then re-verify with padrio_status."
            if is_blocked
            else (
                "A status of 'completed' confirms the Android device dispatched the HID report. "
                "Per the Observe-Action-Verify (OAV) loop in AGENTS.md, visually re-observe the screen "
                "to assert that the target application accepted the input."
            )
        ),
    }
    if is_blocked:
        out["action_required"] = "Switch Workspace Mode to 'AI Operator' on the phone in Padrio."
    if extra_note:
        out["fallback_note"] = extra_note
    return out


# ==============================================================================
# MCP Tools (25 Primitives)
# ==============================================================================


@mcp_server.tool()
def padrio_status() -> Dict[str, Any]:
    """
    Returns the live operational status of the Padrio ecosystem
    (Bluetooth connection state, Workspace Mode / mcp_enabled, paired host, command queue, server port, and desktop session).
    Call this before initiating an automation task to verify link and AI Operator readiness.
    """
    client = get_client()
    resp = client.status()
    receipt = _format_receipt(resp)
    if receipt.get("details", {}).get("mcp_enabled") is False:
        mode_name = receipt["details"].get("workspace_mode", "REMOTE")
        receipt["action_required"] = (
            f"MCP execution is locked because the phone is in '{mode_name}' Workspace Mode. "
            "Ask the user to switch Workspace Mode to 'AI Operator' in the Padrio app."
        )
    try:
        from padrio.vision.desktop import check_session_state
        receipt["desktop_session"] = check_session_state()
    except Exception:
        pass
    return receipt


@mcp_server.tool()
def padrio_type_text(text: str, inter_key_delay_ms: int = 15, human_like: bool = True) -> Dict[str, Any]:
    """
    Types an ASCII text string on the host PC by translating characters to USB HID scancodes
    with automatic key-down, key-up, and debounce timing.

    Parameters:
    - text: The ASCII text string to type.
    - inter_key_delay_ms: Milliseconds between keystrokes when human_like is False (default: 15).
    - human_like: If True, applies biological log-normal typing cadence and dwell times (default: True).
      Falls back automatically to free single-primitive typing on non-Pro Play Store builds.
    """
    client = get_client()
    if human_like:
        resp = client.type_human(text=text)
        if _is_entitlement_error(resp):
            resp = client.type_text(text=text, inter_key_delay_ms=inter_key_delay_ms)
            return _format_receipt(resp, extra_note="Fell back to standard free type_text on non-Pro play build.")
    else:
        resp = client.type_text(text=text, inter_key_delay_ms=inter_key_delay_ms)
    return _format_receipt(resp)


@mcp_server.tool()
def padrio_press_key(key: str, hold_duration_ms: int = 50) -> Dict[str, Any]:
    """
    Presses and releases a single key (e.g. ENTER, ESCAPE, TAB, BACKSPACE, DELETE,
    UP, DOWN, LEFT, RIGHT, HOME, END, PAGE_UP, PAGE_DOWN, F1-F12, SPACE).

    Parameters:
    - key: Name of the key to press.
    - hold_duration_ms: Milliseconds the key is held down (default: 50).
    """
    client = get_client()
    resp = client.press_key(key=key, hold_duration_ms=hold_duration_ms)
    return _format_receipt(resp)


@mcp_server.tool()
def padrio_hotkey(modifiers: List[str], key: str) -> Dict[str, Any]:
    """
    Executes a multi-key shortcut combination in strict order (e.g., Ctrl+Shift+S, Alt+F4, Win+R).
    Modifiers are depressed, the target key is struck, and modifiers are cleanly released.

    Parameters:
    - modifiers: List of modifiers ("CTRL", "SHIFT", "ALT", "WIN" / "GUI").
    - key: The target key (e.g., "S", "F4", "R", "C", "V", "TAB").
    """
    client = get_client()
    resp = client.hotkey(modifiers=modifiers, key=key)
    return _format_receipt(resp)


@mcp_server.tool()
def padrio_mouse_move(dx: int, dy: int, steps: int = 20, human_like: bool = True) -> Dict[str, Any]:
    """
    Emits relative HID mouse movement reports to reposition the cursor.
    NOTE: Relative HID units do not equal absolute screen pixels due to Windows pointer acceleration.
    Move in conservative increments and observe visual hover state.

    Parameters:
    - dx: Relative horizontal displacement (-127 to 127).
    - dy: Relative vertical displacement (-127 to 127).
    - steps: Number of intermediate sub-steps for smooth pointer movement (default: 20).
    - human_like: If True, moves pointer along a biological cubic Bézier curve with tremor (default: True).
    """
    client = get_client()
    clamped_dx = max(-127, min(127, dx))
    clamped_dy = max(-127, min(127, dy))
    if human_like:
        resp = client.mouse_move_human(dx=dx, dy=dy, steps=steps)
        if _is_entitlement_error(resp):
            resp = client.mouse_move(dx=clamped_dx, dy=clamped_dy, steps=steps)
            return _format_receipt(resp, extra_note="Fell back to standard free mouse_move on non-Pro play build.")
    else:
        resp = client.mouse_move(dx=clamped_dx, dy=clamped_dy, steps=steps)
    return _format_receipt(resp)


@mcp_server.tool()
def padrio_mouse_click(button: str = "left", click_count: int = 1, human_like: bool = True) -> Dict[str, Any]:
    """
    Performs a mouse click, double click, or triple click at the current cursor location.

    Parameters:
    - button: 'left', 'right', or 'middle' (default: 'left').
    - click_count: Number of successive clicks (1 for single, 2 for double).
    - human_like: If True, applies biological click dwell and inter-click latency (default: True).
    """
    client = get_client()
    if human_like:
        resp = client.mouse_click_human(button=button, click_count=click_count)
        if _is_entitlement_error(resp):
            resp = client.mouse_click(button=button, click_count=click_count)
            return _format_receipt(resp, extra_note="Fell back to standard free mouse_click on non-Pro play build.")
    else:
        resp = client.mouse_click(button=button, click_count=click_count)
    return _format_receipt(resp)


@mcp_server.tool()
def padrio_mouse_scroll(amount: int, horizontal: bool = False) -> Dict[str, Any]:
    """
    Emits mouse wheel scroll reports.

    Parameters:
    - amount: Number of scroll notches (positive = scroll up, negative = scroll down).
    - horizontal: True for horizontal pan, False for vertical scroll (default: False).
    """
    client = get_client()
    resp = client.mouse_scroll(amount=amount, horizontal=horizontal)
    return _format_receipt(resp)


@mcp_server.tool()
def padrio_media_control(usage: str) -> Dict[str, Any]:
    """
    Dispatches a Bluetooth HID Consumer Control key (Report ID 4, Usage Page 0x0C).
    Requires hid_descriptor_version >= 2 (if the host paired under v2.0, Forget & Re-pair once).

    Parameters:
    - usage: PLAY_PAUSE, NEXT_TRACK, PREV_TRACK, STOP, MUTE, VOL_UP, VOL_DOWN,
             BRIGHTNESS_UP, BRIGHTNESS_DOWN, AC_HOME, AC_BACK (or hex ID).
    """
    client = get_client()
    resp = client.consumer_press(usage=usage)
    return _format_receipt(resp)


@mcp_server.tool()
def padrio_execute_sequence(sequence: List[Dict[str, Any]], abort_on_error: bool = True) -> Dict[str, Any]:
    """
    Dispatches an atomic sequence of keyboard and mouse operations in strict serialized order.

    Parameters:
    - sequence: Ordered list of action dictionaries (e.g. [{"action": "keyboard.type", "parameters": {"text": "foo"}}]).
    - abort_on_error: If True, halts execution immediately upon any sub-action error.
    """
    client = get_client()
    resp = client.execute_sequence(sequence=sequence, abort_on_error=abort_on_error)
    return _format_receipt(resp)


@mcp_server.tool()
def padrio_release_all() -> Dict[str, Any]:
    """
    Emergency clearing of all depressed keys, modifiers, and mouse buttons.
    Dispatches null reports (0x00) to both keyboard and mouse HID endpoints.
    Call this whenever recovering from an exception, when an unexpected popup appears,
    or at the conclusion of an automation workflow.
    """
    client = get_client()
    resp = client.release_all()
    return _format_receipt(resp)


@mcp_server.tool()
def padrio_emergency_stop() -> Dict[str, Any]:
    """
    Immediately aborts all queued and executing actions, flushes the Android daemon command queue,
    and forces all HID outputs to null state.
    """
    client = get_client()
    try:
        from padrio.hud import get_hud_manager
        get_hud_manager().notify_emergency_stop()
    except Exception:
        pass
    resp = client.emergency_stop()
    return _format_receipt(resp)


@mcp_server.tool()
def padrio_get_active_window() -> Dict[str, Any]:
    """
    Returns the metadata, title, PID, and screen bounding box of the active foreground window.
    Use this to observe window state and verify window focus during automation tasks.
    """
    from padrio.agent import AutonomousAgent
    agent = AutonomousAgent(client=get_client())
    return agent.get_active_window()


@mcp_server.tool()
def padrio_focus_window(title_substring: str) -> Dict[str, Any]:
    """
    Finds and brings to the foreground a target window matching title_substring.

    Parameters:
    - title_substring: Part of the window title (e.g. "Notepad", "Chrome", "Edge", "Excel").
    """
    from padrio.agent import AutonomousAgent
    agent = AutonomousAgent(client=get_client())
    success = agent.focus_window_by_title(title_substring)
    active = agent.get_active_window()
    return {
        "success": success,
        "target": title_substring,
        "active_window": active.get("title", ""),
        "message": (
            f"Window matching '{title_substring}' focused."
            if success
            else (
                f"Could not bring '{title_substring}' to foreground cleanly (current active: "
                f"'{active.get('title', '')}'). If blocked by Windows foreground lock, open or focus via Win+R or taskbar click."
            )
        )
    }


@mcp_server.tool()
def padrio_scrape_selection() -> Dict[str, Any]:
    """
    Extracts currently selected text or data from the active application by dispatching
    a genuine hardware Ctrl+C keystroke and reading the Windows clipboard.
    Includes automated safety checks that pause execution if a CAPTCHA or security gate appears.
    """
    from padrio.scraper import PadrioScraper, SecurityChallengeEncountered
    scraper = PadrioScraper(client=get_client())
    try:
        text = scraper.copy_selection()
        return {
            "status": "completed",
            "content": text,
            "characters_extracted": len(text)
        }
    except SecurityChallengeEncountered as sce:
        try:
            from padrio.hud import get_hud_manager
            get_hud_manager().notify_paused_for_human("Paused for Human (Security Gate)")
        except Exception:
            pass
        return {
            "status": "paused_for_human",
            "error": str(sce),
            "content": ""
        }


@mcp_server.tool()
def padrio_scrape_all_text() -> Dict[str, Any]:
    """
    Selects all content in the active window (Ctrl+A), copies it via hardware Ctrl+C,
    and extracts text directly into the agent context without triggering DOM anti-scraping traps.
    Includes automated safety checks that pause execution if a CAPTCHA appears.
    """
    from padrio.scraper import PadrioScraper, SecurityChallengeEncountered
    scraper = PadrioScraper(client=get_client())
    try:
        text = scraper.select_all_and_copy()
        return {
            "status": "completed",
            "content": text,
            "characters_extracted": len(text)
        }
    except SecurityChallengeEncountered as sce:
        try:
            from padrio.hud import get_hud_manager
            get_hud_manager().notify_paused_for_human("Paused for Human (Security Gate)")
        except Exception:
            pass
        return {
            "status": "paused_for_human",
            "error": str(sce),
            "content": ""
        }


# ==============================================================================
# MCP Vision Tools (Physical Observation Engine)
# ==============================================================================


@mcp_server.tool()
def padrio_capture_screen(
    output_path: Optional[str] = None,
    mode: Optional[str] = None,
    window_title: Optional[str] = None,
    roi: Optional[List[int]] = None,
    max_width: Optional[int] = None,
    quality: int = 85,
) -> Dict[str, Any]:
    """
    Captures the target computer screen using the active vision source
    (Desktop, Phone Camera with perspective warp, Hardware Capture Card, or USB Webcam).
    Supports full desktop, primary monitor, specific window, or rectangular ROI targeting.

    Parameters:
    - output_path: Optional file path to save the screenshot.
    - mode: Optional capture mode ('full', 'primary', 'window', 'roi') for desktop source.
    - window_title: Target window title or substring when mode is 'window'.
    - roi: [x, y, width, height] bounding coordinates when mode is 'roi'.
    - max_width: Optional maximum saved image width in pixels to trim vision token usage.
    - quality: Saved JPEG quality (1-100, default: 85).
    """
    from padrio.vision import get_vision_manager
    vm = get_vision_manager()

    if mode or window_title or roi:
        desktop_src: Any = vm.sources.get("desktop")
        roi_tuple = tuple(roi) if roi and len(roi) == 4 else None
        target_mode = mode or ("window" if window_title else ("roi" if roi_tuple else "full"))
        desktop_src.set_target(mode=target_mode, window=window_title, roi=roi_tuple)
        frame = desktop_src.capture()
    else:
        frame = vm.capture_frame()

    if frame is None:
        return {
            "status": "failed",
            "error": "Failed to capture visual frame from active vision source."
        }

    saved_path = vm.save_screenshot(output_path=output_path, frame=frame, quality=quality, max_width=max_width)
    return {
        "status": "completed",
        "screenshot_path": saved_path,
        "width": frame.width,
        "height": frame.height,
        "source": frame.source_name,
        "metadata": frame.metadata,
        "timestamp": frame.timestamp,
        "note": "Examine this screenshot to locate UI elements before dispatching clicks or keystrokes."
    }


@mcp_server.tool()
def padrio_get_desktop_windows() -> Dict[str, Any]:
    """
    Lists all visible top-level desktop application windows (titles, HWNDs, positions, sizes).
    Use this to identify which window to target for window-specific observation.
    """
    from padrio.vision import list_desktop_windows
    windows = list_desktop_windows()
    return {
        "status": "completed",
        "window_count": len(windows),
        "windows": windows
    }


@mcp_server.tool()
def padrio_capture_desktop_window(
    window_title_or_hwnd: Union[str, int],
    output_path: Optional[str] = None,
    max_width: Optional[int] = None,
    quality: int = 85,
) -> Dict[str, Any]:
    """
    Captures only the specified application window, saving token bandwidth and isolating visual clutter.

    Parameters:
    - window_title_or_hwnd: Substring of the window title (e.g. 'Chrome', 'WhatsApp') or integer HWND.
    - output_path: Optional file path to save the captured image.
    - max_width: Optional maximum saved image width in pixels to trim vision token usage.
    - quality: Saved JPEG quality (1-100, default: 85).
    """
    from padrio.vision import get_vision_manager
    vm = get_vision_manager()
    frame = vm.capture_window(window_title_or_hwnd)
    if frame is None:
        return {
            "status": "failed",
            "error": f"Failed to capture window '{window_title_or_hwnd}'."
        }

    saved_path = vm.save_screenshot(output_path=output_path, frame=frame, quality=quality, max_width=max_width)
    return {
        "status": "completed",
        "screenshot_path": saved_path,
        "width": frame.width,
        "height": frame.height,
        "metadata": frame.metadata,
        "timestamp": frame.timestamp
    }


@mcp_server.tool()
def padrio_get_vision_status() -> Dict[str, Any]:
    """
    Returns diagnostic telemetry across all vision sources:
    - Phone Camera: stream connectivity, desk angle calibration, corner coordinates.
    - Hardware Capture Card: device index, resolution, connection status.
    - Desktop: local fallback status.
    """
    from padrio.vision import get_vision_manager
    vm = get_vision_manager()
    return vm.get_status()


@mcp_server.tool()
def padrio_list_vision_devices(max_devices: int = 4) -> Dict[str, Any]:
    """
    Scans and lists connected UVC video devices (USB webcams, HDMI capture cards).
    Useful for discovering device indices when multiple cameras or capture cards are plugged into the host.

    Parameters:
    - max_devices: Maximum number of device indices to probe (default: 4).
    """
    from padrio.vision import list_uvc_devices
    devices = list_uvc_devices(max_devices=max_devices)
    return {
        "status": "completed",
        "device_count": len(devices),
        "devices": devices
    }


@mcp_server.tool()
def padrio_set_vision_source(source_name: str) -> Dict[str, Any]:
    """
    Selects the active vision source.
    Allowed options:
    - 'phone_camera': Spare mobile camera pointed at the monitor (zero hardware cost).
    - 'capture_card': Hardware HDMI-to-USB capture dongle (pixel-perfect digital frames).
    - 'webcam': External USB webcam, clip-on monitor camera, or tripod camera.
    - 'desktop': Local OS screen grab fallback for development.
    - 'auto': Automatically picks capture card -> phone camera -> desktop.

    Parameters:
    - source_name: Name of the vision source.
    """
    from padrio.vision import get_vision_manager
    vm = get_vision_manager()
    success = vm.set_source(source_name)
    return {
        "success": success,
        "source": source_name,
        "message": f"Active vision source set to '{source_name}'" if success else f"Invalid source '{source_name}'"
    }


@mcp_server.tool()
def padrio_calibrate_camera(
    corners: Optional[List[List[float]]] = None,
    auto: bool = True,
    source_name: Optional[str] = None
) -> Dict[str, Any]:
    """
    Calibrates the 4 corners of the computer monitor in an external webcam or optical camera's field of view.
    Straightens the angled view into a flat, rectangular desktop view matching native resolution.

    Parameters:
    - corners: Explicit list of 4 points [[x1, y1], [x2, y2], [x3, y3], [x4, y4]] in [TL, TR, BR, BL] order.
    - auto: If True and corners is None, automatically detects monitor borders via computer vision.
    - source_name: Target source ('webcam', 'capture_card', or 'phone_camera'). Defaults to active optical source or 'webcam'.
    """
    from padrio.vision import get_vision_manager
    vm = get_vision_manager()
    target = source_name if source_name in ("webcam", "capture_card", "phone_camera") else (
        vm.preferred_source if vm.preferred_source in ("webcam", "capture_card", "phone_camera") else "webcam"
    )
    tuple_corners = [tuple(c) for c in corners] if corners and len(corners) == 4 else None
    success = vm.calibrate_camera(corners=tuple_corners, auto=auto, source_name=target)
    status = vm.sources[target].get_status()
    return {
        "success": success,
        "source": target,
        "is_calibrated": status.get("is_calibrated", False),
        "corners": status.get("corners"),
        "message": f"Camera perspective calibrated on '{target}'." if success else f"Calibration failed on '{target}' or monitor borders not found."
    }


@mcp_server.tool()
def padrio_click_at(
    x: float,
    y: float,
    button: str = "left",
    click_count: int = 1,
    normalized: bool = True,
    window_bounds: Optional[List[int]] = None
) -> Dict[str, Any]:
    """
    Clicks at a specific coordinate (X, Y) on the target screen using absolute hardware positioning (Report ID 3).
    Supported on Windows and Linux X11; macOS and Google TV ignore Report ID 3 digitizer clicks
    (inspect padrio_status() details.supports_absolute_digitizer first when targeting mixed OS hosts).

    Parameters:
    - x: Horizontal coordinate (0.0 to 1.0 if normalized=True; otherwise pixel X).
    - y: Vertical coordinate (0.0 to 1.0 if normalized=True; otherwise pixel Y).
    - button: 'left', 'right', or 'middle' (default: 'left').
    - click_count: 1 for single click, 2 for double click.
    - normalized: If True, coordinates are fractions between 0.0 and 1.0 (default: True).
    - window_bounds: Optional [left, top, width, height] from window capture to auto-translate window-relative pixel coordinates.
    """
    client = get_client()

    if window_bounds and len(window_bounds) == 4 and not normalized:
        # Translate window-relative pixel (x, y) to virtual desktop coordinates
        from padrio.vision import screen_to_digitizer_coords, FrameData
        import numpy as np
        dummy_frame = FrameData(
            image_np=np.zeros((1, 1, 3), dtype=np.uint8),
            width=window_bounds[2],
            height=window_bounds[3],
            source_name="desktop",
            metadata={"bounds": tuple(window_bounds)}
        )
        norm_x, norm_y = screen_to_digitizer_coords(int(x), int(y), dummy_frame)
    elif normalized:
        norm_x = max(0.0, min(1.0, float(x)))
        norm_y = max(0.0, min(1.0, float(y)))
    else:
        # If absolute pixels provided across full desktop
        from padrio.vision import get_vision_manager
        vm = get_vision_manager()
        frame = vm.capture_frame()
        w = frame.width if frame else 1920
        h = frame.height if frame else 1080
        norm_x = max(0.0, min(1.0, float(x) / w))
        norm_y = max(0.0, min(1.0, float(y) / h))

    abs_x = int(norm_x * 32767)
    abs_y = int(norm_y * 32767)

    # On live PadrioClient sessions, verify Report ID 3 moves the OS cursor cleanly;
    # fall back to closed-loop Report ID 2 relative targeting when PnP drops Report ID 3.
    global _abs_digitizer_verified
    pointer_vector = "absolute_digitizer"
    fallback_note = None
    if isinstance(client, PadrioClient):
        import win32api
        from padrio.vision.desktop import ensure_default_desktop, ensure_dpi_awareness

        ensure_default_desktop()
        ensure_dpi_awareness()
        v_left = win32api.GetSystemMetrics(76)
        v_top = win32api.GetSystemMetrics(77)
        v_width = max(1, win32api.GetSystemMetrics(78))
        v_height = max(1, win32api.GetSystemMetrics(79))
        target_px_x = int(v_left + norm_x * (v_width - 1))
        target_px_y = int(v_top + norm_y * (v_height - 1))
        try:
            from padrio.hud import get_hud_manager
            get_hud_manager().notify_click(target_px_x, target_px_y, label=f"Clicking ({button.capitalize()})")
        except Exception:
            pass

        if _abs_digitizer_verified is None:
            client.mouse_move_abs(x=abs_x, y=abs_y)
            time.sleep(0.06)
            cur_x, cur_y = win32api.GetCursorPos()
            if abs(cur_x - target_px_x) <= 32 and abs(cur_y - target_px_y) <= 32:
                _abs_digitizer_verified = True
                resp = client.mouse_click(button=button, click_count=click_count)
            else:
                _abs_digitizer_verified = False
                pointer_vector = "relative_fallback"
                fallback_note = (
                    "Report ID 3 Absolute Digitizer did not move OS cursor (re-pair phone once in PC Bluetooth Settings to enable); "
                    "completed via closed-loop Report ID 2 relative fallback."
                )
                resp = _relative_move_and_click(client, target_px_x, target_px_y, button, click_count)
        elif _abs_digitizer_verified:
            resp = client.mouse_click_abs(x=abs_x, y=abs_y, button=button, click_count=click_count)
        else:
            pointer_vector = "relative_fallback"
            fallback_note = "Used closed-loop Report ID 2 relative fallback (Report ID 3 unavailable on current pairing)."
            resp = _relative_move_and_click(client, target_px_x, target_px_y, button, click_count)
    else:
        resp = client.mouse_click_abs(x=abs_x, y=abs_y, button=button, click_count=click_count)

    receipt = _format_receipt(resp, extra_note=fallback_note)
    receipt["pointer_vector"] = pointer_vector
    receipt["target_coordinate"] = {"x": x, "y": y, "normalized": normalized, "window_bounds": window_bounds}
    receipt["abs_hid_report"] = {"abs_x": abs_x, "abs_y": abs_y}
    return receipt


@mcp_server.tool()
def padrio_request_approval(
    summary: str,
    action_preview: str = "",
    tier: str = "level_3",
    timeout_sec: int = 45,
) -> Dict[str, Any]:
    """
    Requests two-factor confirmation on the user's phone (and paired Wear OS watch)
    before running a Level 2/3 action (purchases, deletes, passwords, production edits).
    Waits up to `timeout_sec` (max 45s) and fails closed (`approved=False`) if denied or expired.
    """
    client = get_client()
    return client.request_approval(
        summary=summary,
        action_preview=action_preview,
        tier=tier,
        timeout_sec=timeout_sec,
    )


@mcp_server.tool()
def padrio_set_status(
    step_label: str,
    progress: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Updates the live ephemeral AI step status on the user's phone Remote AI banner
    and Actions screen so the user can monitor the current AI Operator step and progress (0.0 to 1.0).
    """
    client = get_client()
    resp = client.set_status(step_label=step_label, progress=progress)
    return _format_receipt(resp)


# ==============================================================================
# MCP Resources
# ==============================================================================


@mcp_server.resource("padrio://status")
def get_status_resource() -> str:
    """Live ecosystem telemetry and Bluetooth link state."""
    client = get_client()
    resp = client.status()
    return json.dumps(_format_receipt(resp), indent=2)


@mcp_server.resource("padrio://history")
def get_history_resource() -> str:
    """Recent command execution history and receipts from the local SQLite audit store."""
    client = get_client()
    records = client.db.get_recent(limit=30)
    return json.dumps(records, indent=2)


def main(argv: Optional[List[str]] = None):
    import sys

    args = sys.argv[1:] if argv is None else argv
    if any(a in ("-h", "--help") for a in args):
        print("Padrio MCP stdio server. Run without flags from an MCP host (Claude Desktop, Claude Code, Cursor).")
        return
    if "--version" in args:
        print("padrio-mcp 2.2.0")
        return
    mcp_server.run(transport="stdio")


if __name__ == "__main__":
    main()
