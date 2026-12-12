"""
Model Context Protocol (MCP) Server for Padrio
Exposes Padrio hardware HID execution primitives to Claude Code, Claude Desktop, and AI Agents.
"""

import os
import json
import time
import logging
from typing import Annotated, List, Dict, Any, Optional, Union
from pydantic import Field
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
    Check live Bluetooth HID link health, Workspace Mode (`mcp_enabled`), paired host, and desktop session state.

    Use when: Starting an automation session or diagnosing `AI_OPERATOR_REQUIRED` / dropped link errors.
    Do not use when: Capturing screenshots or enumerating cameras (use `padrio_get_vision_status`).
    Returns: Receipt dict with `status`, `details` (`mcp_enabled`, `workspace_mode`, `supports_absolute_digitizer`), `desktop_session`, and `action_required` if locked.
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
def padrio_type_text(
    text: Annotated[str, Field(description="ASCII text string to type on the host using US QWERTY HID scancodes.")],
    inter_key_delay_ms: Annotated[int, Field(description="Delay in milliseconds between keystrokes when human_like is False.", ge=0, le=2000)] = 15,
    human_like: Annotated[bool, Field(description="Use biological log-normal typing cadence; falls back automatically on non-Pro Play builds.")] = True,
) -> Dict[str, Any]:
    """
    Type an ASCII text string on the focused host control via genuine Bluetooth keyboard HID reports.

    Use when: Entering text into an already focused input field; verify focus first with `padrio_click_at` or `padrio_get_active_window`.
    Do not use when: Pressing shortcuts (`padrio_hotkey`) or single non-printable keys (`padrio_press_key`).
    Returns: Execution receipt (`status`: 'completed' | 'uncertain' | 'failed'); re-observe the screen before retrying on 'uncertain'.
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
def padrio_press_key(
    key: Annotated[str, Field(description="Key identifier such as ENTER, ESCAPE, TAB, BACKSPACE, DELETE, UP, DOWN, LEFT, RIGHT, HOME, END, PAGE_UP, PAGE_DOWN, SPACE, or F1-F12.")],
    hold_duration_ms: Annotated[int, Field(description="Milliseconds the key is held down before release.", ge=10, le=5000)] = 50,
) -> Dict[str, Any]:
    """
    Press and release a single keyboard key via Bluetooth HID.

    Use when: Confirming forms (`ENTER`), dismissing dialogs (`ESCAPE`), tabbing (`TAB`), or navigating (`UP`/`DOWN`/`F1`-`F12`).
    Do not use when: Typing multi-character strings (`padrio_type_text`) or modifier combos (`padrio_hotkey`).
    Returns: Execution receipt (`status`, `command_id`, `error`); visually re-observe to confirm the UI reacted.
    """
    client = get_client()
    resp = client.press_key(key=key, hold_duration_ms=hold_duration_ms)
    return _format_receipt(resp)


@mcp_server.tool()
def padrio_hotkey(
    modifiers: Annotated[List[str], Field(description="Ordered modifier keys to hold: CTRL, SHIFT, ALT, WIN, or GUI.")],
    key: Annotated[str, Field(description="Primary key to strike while modifiers are held (e.g., S, R, C, V, F4, TAB).")],
) -> Dict[str, Any]:
    """
    Execute a serialized multi-key shortcut (modifiers down -> key strike -> key up -> modifiers up) for Windows 11/macOS/Linux compatibility.

    Use when: Dispatching OS or app shortcuts (e.g. `Win+R`, `Ctrl+S`, `Alt+F4`). Request confirmation first (`padrio_request_approval`) for destructive combos.
    Do not use when: Pressing a single unmodified key (`padrio_press_key`) or typing text (`padrio_type_text`).
    Returns: Execution receipt (`status`, `command_id`, `error`); re-observe the active window afterward.
    """
    client = get_client()
    resp = client.hotkey(modifiers=modifiers, key=key)
    return _format_receipt(resp)


@mcp_server.tool()
def padrio_mouse_move(
    dx: Annotated[int, Field(description="Relative horizontal displacement in HID units (-127 to 127).", ge=-127, le=127)],
    dy: Annotated[int, Field(description="Relative vertical displacement in HID units (-127 to 127).", ge=-127, le=127)],
    steps: Annotated[int, Field(description="Intermediate sub-steps for smooth pointer travel.", ge=1, le=100)] = 20,
    human_like: Annotated[bool, Field(description="Use biological cubic Bezier trajectory; falls back to linear relative move on non-Pro Play builds.")] = True,
) -> Dict[str, Any]:
    """
    Move the cursor by a relative HID delta (`dx`, `dy`), NOT absolute screen pixels (affected by OS pointer acceleration).

    Use when: Nudging the cursor, hovering, or targeting macOS/Google TV hosts that ignore Absolute Digitizer coordinates.
    Do not use when: Clicking exact screen coordinates on Windows/Linux (prefer `padrio_click_at` to avoid acceleration drift).
    Returns: Execution receipt (`status`, `command_id`, `error`); re-observe cursor hover state before clicking.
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
def padrio_mouse_click(
    button: Annotated[str, Field(description="Mouse button to click: 'left', 'right', or 'middle'.")] = "left",
    click_count: Annotated[int, Field(description="Successive clicks to dispatch (1=single, 2=double, 3=triple).", ge=1, le=3)] = 1,
    human_like: Annotated[bool, Field(description="Apply biological click dwell and inter-click latency; falls back on non-Pro Play builds.")] = True,
) -> Dict[str, Any]:
    """
    Click, double-click, or triple-click at the cursor's current location.

    Use when: The pointer is already positioned over the target control (e.g. after `padrio_mouse_move`).
    Do not use when: You know the target's screen coordinates (prefer single-shot `padrio_click_at`).
    Returns: Execution receipt (`status`, `command_id`, `error`); re-observe the screen to confirm the UI transition.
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
def padrio_mouse_scroll(
    amount: Annotated[int, Field(description="Scroll wheel notches (positive=up/left, negative=down/right).", ge=-50, le=50)],
    horizontal: Annotated[bool, Field(description="True for horizontal pan; False for vertical scroll.")] = False,
) -> Dict[str, Any]:
    """
    Emit vertical or horizontal Bluetooth HID mouse wheel scroll notches.

    Use when: Scrolling a focused window, list, or web page; ensure the target window is focused or hovered first.
    Do not use when: Moving the cursor (`padrio_mouse_move`) or paging cleanly by screen (`padrio_press_key` with `PAGE_DOWN`).
    Returns: Execution receipt (`status`, `command_id`, `error`); re-capture screen to inspect newly revealed content.
    """
    client = get_client()
    resp = client.mouse_scroll(amount=amount, horizontal=horizontal)
    return _format_receipt(resp)


@mcp_server.tool()
def padrio_media_control(
    usage: Annotated[str, Field(description="Consumer usage name (PLAY_PAUSE, NEXT_TRACK, PREV_TRACK, STOP, MUTE, VOL_UP, VOL_DOWN, BRIGHTNESS_UP, BRIGHTNESS_DOWN, AC_HOME, AC_BACK) or hex usage ID.")],
) -> Dict[str, Any]:
    """
    Dispatch a Bluetooth HID Consumer Control key (Report ID 4, Usage Page 0x0C; requires `hid_descriptor_version >= 2`).

    Use when: Controlling host media playback, system volume, display brightness, or Android/TV Home/Back.
    Do not use when: Sending standard keyboard keys (`padrio_press_key`) or shortcuts (`padrio_hotkey`).
    Returns: Execution receipt (`status`, `command_id`, `error`). If unsupported, user must Forget & Re-pair under v2+ HID descriptor.
    """
    client = get_client()
    resp = client.consumer_press(usage=usage)
    return _format_receipt(resp)


@mcp_server.tool()
def padrio_execute_sequence(
    sequence: Annotated[List[Dict[str, Any]], Field(description="Ordered action dicts (e.g. [{'action': 'keyboard.type', 'parameters': {'text': 'hi'}}]).")],
    abort_on_error: Annotated[bool, Field(description="Halt remaining steps immediately if any sub-action fails.")] = True,
) -> Dict[str, Any]:
    """
    Execute an atomic, serialized batch of keyboard and mouse HID operations in strict order.

    Use when: Running known deterministic multi-step input sequences without round-trip latency between steps.
    Do not use when: Each step depends on visual verification of the previous step (use individual tools + `padrio_capture_screen`).
    Returns: Execution receipt (`status`, `command_id`, `error`); call `padrio_release_all` and re-observe if aborted or 'uncertain'.
    """
    client = get_client()
    resp = client.execute_sequence(sequence=sequence, abort_on_error=abort_on_error)
    return _format_receipt(resp)


@mcp_server.tool()
def padrio_release_all() -> Dict[str, Any]:
    """
    Send null HID reports (`0x00`) to release all held keys, modifiers, and mouse buttons without flushing queued jobs.

    Use when: Recovering from an error, unexpected popup, or at the end of a multi-step workflow.
    Do not use when: You need to abort queued/in-flight commands immediately (use `padrio_emergency_stop`).
    Returns: Execution receipt (`status`, `command_id`, `error`).
    """
    client = get_client()
    resp = client.release_all()
    return _format_receipt(resp)


@mcp_server.tool()
def padrio_emergency_stop() -> Dict[str, Any]:
    """
    Abort all queued and running commands, flush the Android daemon queue, and reset all HID endpoints to null (`0x00`).

    Use when: Halting runaway automation, an unexpected security prompt, or an urgent user stop request.
    Do not use when: Only clearing a stuck modifier between normal steps (`padrio_release_all`).
    Returns: Execution receipt (`status`, `command_id`, `error`).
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
    Inspect the title, PID, HWND, and screen bounding box of the current foreground host window.

    Use when: Confirming which app has keyboard/mouse focus before typing or dispatching shortcuts.
    Do not use when: Listing all open windows (`padrio_get_desktop_windows`) or reading UI pixels (`padrio_capture_screen`).
    Returns: Metadata dict (`title`, `pid`, `hwnd`, `bounds`).
    """
    from padrio.agent import AutonomousAgent
    agent = AutonomousAgent(client=get_client())
    return agent.get_active_window()


@mcp_server.tool()
def padrio_focus_window(
    title_substring: Annotated[str, Field(description="Case-insensitive substring of the target window title (e.g. 'Chrome', 'Notepad', 'Excel').")],
) -> Dict[str, Any]:
    """
    Find a visible top-level window matching `title_substring` and bring it to the foreground.

    Use when: Switching focus to a known open application before sending text or hotkeys.
    Do not use when: Launching a closed app (use `padrio_hotkey` with `WIN+R`) or if Windows foreground lock blocks OS focus (click taskbar instead).
    Returns: Dict with `success`, `target`, `active_window`, and diagnostic `message`.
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
    Copy the user's current selection via hardware `Ctrl+C` and read the Windows clipboard, pausing on security/CAPTCHA gates.

    Use when: Extracting already-highlighted text from an active desktop app or browser without modifying selection.
    Do not use when: Nothing is selected yet and you want the entire document/page (`padrio_scrape_all_text`).
    Returns: Dict with `status` ('completed' | 'paused_for_human'), `content`, and `characters_extracted` (or `error`).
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
    Select all text in the active window (`Ctrl+A`), copy via hardware `Ctrl+C`, and return clipboard text while checking for CAPTCHAs.

    Use when: Capturing full readable text from a focused document or page; ensure a non-destructive focus target first.
    Do not use when: Only a specific highlighted snippet is needed (`padrio_scrape_selection`) or visual layout matters (`padrio_capture_screen`).
    Returns: Dict with `status` ('completed' | 'paused_for_human'), `content`, and `characters_extracted` (or `error`).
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
    output_path: Annotated[Optional[str], Field(description="Optional file path where the captured JPEG/PNG image is saved.")] = None,
    mode: Annotated[Optional[str], Field(description="Desktop capture scope: 'full', 'primary', 'window', or 'roi'.")] = None,
    window_title: Annotated[Optional[str], Field(description="Window title substring when mode is 'window'.")] = None,
    roi: Annotated[Optional[List[int]], Field(description="Bounding box [x, y, width, height] in pixels when mode is 'roi'.")] = None,
    max_width: Annotated[Optional[int], Field(description="Optional max width in pixels to downscale output and save vision tokens.", ge=100)] = None,
    quality: Annotated[int, Field(description="Saved JPEG quality from 1 to 100.", ge=1, le=100)] = 85,
) -> Dict[str, Any]:
    """
    Capture the current monitor frame from the active vision source (Desktop, Phone Camera, Capture Card, or Webcam).

    Use when: Observing full desktop state, a specific ROI, or optical camera feeds in the OAV loop.
    Do not use when: Isolating a single known desktop window (`padrio_capture_desktop_window` saves tokens and avoids clutter).
    Returns: Dict with `status`, `screenshot_path`, `width`, `height`, `source`, `metadata`, and `timestamp`.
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
    List all visible top-level host windows with their titles, HWNDs, positions, and sizes.

    Use when: Discovering window titles or HWNDs before calling `padrio_capture_desktop_window` or `padrio_focus_window`.
    Do not use when: Inspecting only the currently focused window (`padrio_get_active_window`).
    Returns: Dict with `status`, `window_count`, and `windows` list.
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
    window_title_or_hwnd: Annotated[Union[str, int], Field(description="Window title substring (e.g. 'Chrome') or integer HWND from padrio_get_desktop_windows.")],
    output_path: Annotated[Optional[str], Field(description="Optional file path where the captured window image is saved.")] = None,
    max_width: Annotated[Optional[int], Field(description="Optional max width in pixels to trim vision token usage.", ge=100)] = None,
    quality: Annotated[int, Field(description="Saved JPEG quality from 1 to 100.", ge=1, le=100)] = 85,
) -> Dict[str, Any]:
    """
    Capture only a single desktop application window, isolating UI clutter and reducing vision tokens.

    Use when: Working inside a specific window; pass `metadata.bounds` to `padrio_click_at(window_bounds=...)` for exact window-relative clicks.
    Do not use when: Observing full-screen modals, OS system trays, or optical camera feeds (`padrio_capture_screen`).
    Returns: Dict with `status`, `screenshot_path`, `width`, `height`, `metadata` (`bounds`), and `timestamp`.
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
    Return diagnostic telemetry for all vision sources (phone camera calibration, capture card index/resolution, desktop session).

    Use when: Checking which vision source is active or verifying optical camera calibration before capturing frames.
    Do not use when: Scanning for newly plugged USB devices (`padrio_list_vision_devices`) or checking Bluetooth HID (`padrio_status`).
    Returns: Status dict detailing configured sources, active selection, and calibration state.
    """
    from padrio.vision import get_vision_manager
    vm = get_vision_manager()
    return vm.get_status()


@mcp_server.tool()
def padrio_list_vision_devices(
    max_devices: Annotated[int, Field(description="Maximum USB UVC device indices (0..max_devices-1) to probe.", ge=1, le=16)] = 4,
) -> Dict[str, Any]:
    """
    Probe and enumerate connected USB UVC webcams and HDMI capture cards on the host.

    Use when: Discovering available camera indices before configuring `padrio_set_vision_source` or `padrio_calibrate_camera`.
    Do not use when: Checking current active vision telemetry (`padrio_get_vision_status`).
    Returns: Dict with `status`, `device_count`, and `devices` metadata list.
    """
    from padrio.vision import list_uvc_devices
    devices = list_uvc_devices(max_devices=max_devices)
    return {
        "status": "completed",
        "device_count": len(devices),
        "devices": devices
    }


@mcp_server.tool()
def padrio_set_vision_source(
    source_name: Annotated[str, Field(description="Target vision source: 'phone_camera', 'capture_card', 'webcam', 'desktop', or 'auto'.")],
) -> Dict[str, Any]:
    """
    Switch the active vision capture source used by `padrio_capture_screen`.

    Use when: Choosing between `desktop` (local OS grab), `capture_card` (HDMI), `webcam` (USB UVC), `phone_camera`, or `auto`.
    Do not use when: Calibrating an optical camera's monitor corners (`padrio_calibrate_camera`).
    Returns: Dict with `success`, `source`, and confirmation `message`.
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
    corners: Annotated[Optional[List[List[float]]], Field(description="Optional 4 corner points [[x1,y1],[x2,y2],[x3,y3],[x4,y4]] in TL, TR, BR, BL order.")] = None,
    auto: Annotated[bool, Field(description="Automatically detect monitor borders via computer vision when corners is omitted.")] = True,
    source_name: Annotated[Optional[str], Field(description="Optical source to calibrate: 'webcam', 'capture_card', or 'phone_camera'.")] = None,
) -> Dict[str, Any]:
    """
    Perspective-calibrate the 4 monitor corners for an optical camera (`webcam`, `capture_card`, or `phone_camera`).

    Use when: Setting up or re-aligning an angled external/phone camera before reading screen coordinates.
    Do not use when: Using the `desktop` software capture source (no optical warp needed).
    Returns: Dict with `success`, `source`, `is_calibrated`, `corners`, and `message`.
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
    x: Annotated[float, Field(description="Target X coordinate: 0.0-1.0 fraction when normalized=True, or pixel X otherwise.")],
    y: Annotated[float, Field(description="Target Y coordinate: 0.0-1.0 fraction when normalized=True, or pixel Y otherwise.")],
    button: Annotated[str, Field(description="Mouse button to click: 'left', 'right', or 'middle'.")] = "left",
    click_count: Annotated[int, Field(description="Number of clicks (1=single, 2=double).", ge=1, le=3)] = 1,
    normalized: Annotated[bool, Field(description="True if x and y are normalized 0.0-1.0 desktop fractions; False for pixel coordinates.")] = True,
    window_bounds: Annotated[Optional[List[int]], Field(description="Optional [left, top, width, height] from padrio_capture_desktop_window when normalized=False.")] = None,
) -> Dict[str, Any]:
    """
    Click exact screen coordinates via Absolute Digitizer HID (Report ID 3), with automatic closed-loop Report ID 2 fallback on Windows.

    Use when: Clicking any UI element located in a screenshot (`padrio_capture_screen` or `padrio_capture_desktop_window`).
    Do not use when: Clicking directly on macOS/Google TV without relative fallback (`padrio_mouse_move` + `padrio_mouse_click` is safer there).
    Returns: Execution receipt with `pointer_vector`, `target_coordinate`, `abs_hid_report`, and `status`; re-observe screen after clicking.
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
    summary: Annotated[str, Field(description="Plain-English summary of the action displayed on the phone and Wear OS confirmation prompt.")],
    action_preview: Annotated[str, Field(description="Optional exact command, shortcut, or UI target preview shown to the user.")] = "",
    tier: Annotated[str, Field(description="Risk classification label, typically 'level_2' or 'level_3'.")] = "level_3",
    timeout_sec: Annotated[int, Field(description="Approval timeout in seconds (bounded 5-45s); fails closed on expiry.", ge=5, le=45)] = 45,
) -> Dict[str, Any]:
    """
    Request out-of-band human confirmation (`Allow Once` / `Stop AI`) on the user's phone and paired Wear OS watch before high-risk actions.

    Use when: Executing Level 2/3 operations (payments, file/record deletion, credential entry, system/OS changes); abort if `approved` is False.
    Do not use when: Performing routine Level 1 navigation, scrolling, or read-only observation.
    Returns: Dict with `approved` (bool, fails closed on timeout/disconnect) and decision metadata.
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
    step_label: Annotated[str, Field(description="Concise human-readable label for the current step shown on the phone banner.")],
    progress: Annotated[Optional[float], Field(description="Optional normalized task progress from 0.0 to 1.0.", ge=0.0, le=1.0)] = None,
) -> Dict[str, Any]:
    """
    Update the ephemeral Live AI Step banner on the user's phone Remote & Actions screens (not persisted to audit logs).

    Use when: Keeping the user informed during multi-step autonomous workflows.
    Do not use when: Requesting confirmation for risky actions (use `padrio_request_approval`).
    Returns: Execution receipt (`status`, `command_id`, `error`).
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
        print("padrio-mcp 2.2.1")
        return
    mcp_server.run(transport="stdio")


if __name__ == "__main__":
    main()
