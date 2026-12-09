"""
Live Hardware Agentic End-to-End Test (OAV Loop: ADB -> Android BT HID -> Windows 11).

Skipped by default in normal unit runs; execute live with:
    PADRIO_LIVE_E2E=1 pytest tests/test_live_agentic_e2e.py -v -s
"""

import os
import time
import pytest

from padrio import mcp_server
from padrio.scraper import ClipboardManager


pytestmark = pytest.mark.skipif(
    not os.environ.get("PADRIO_LIVE_E2E"),
    reason="Set PADRIO_LIVE_E2E=1 to execute live phone -> Windows Bluetooth HID E2E test",
)


def test_live_oav_notepad_roundtrip(tmp_path):
    """
    Runs a closed-loop Observe-Action-Verify test on Windows 11 using real MCP tools:
    1. Preflight daemon + Bluetooth HID link (`padrio_status`)
    2. Spawn clean temporary Notepad document & focus (`padrio_focus_window`)
    3. Observe active window (`padrio_get_active_window` + `padrio_capture_desktop_window`)
    4. Click inside editor (`padrio_click_at` Absolute Digitizer Report ID 3)
    5. Type unique verification marker (`padrio_type_text` Keyboard Report ID 1)
    6. Re-observe screen (`padrio_capture_desktop_window`) & scrape text (`padrio_scrape_all_text`)
    7. Clean up buffer, close window cleanly without save prompt, and call `padrio_release_all`
    """
    mcp_server._client = None
    status = mcp_server.padrio_status()
    assert status.get("status") == "completed", f"Daemon offline: {status}"
    details = status.get("details") or {}
    assert details.get("connected_host") is True, f"Phone is not connected to PC over Bluetooth: {details}"
    assert details.get("supports_absolute_digitizer") is True, f"Host OS does not support Report ID 3 digitizer: {details}"

    sample_file = tmp_path / "padrio_e2e_scratch.txt"
    sample_file.write_text("", encoding="utf-8")
    token = f"PADRIO_LIVE_OAV_{int(time.time())}"

    try:
        # Step 2: Launch Notepad via genuine hardware Win+R, observing that Run actually focuses first
        run_open = mcp_server.padrio_hotkey(["WIN"], "R")
        assert run_open.get("status") == "completed", run_open

        run_focused = False
        for _ in range(15):
            time.sleep(0.2)
            fg = mcp_server.padrio_get_active_window()
            if "run" in fg.get("title", "").strip().lower():
                run_focused = True
                break
        assert run_focused, f"Run dialog did not gain focus before typing (foreground={mcp_server.padrio_get_active_window()})"

        cmd_text = f'notepad "{sample_file}"'
        cmd_typed = mcp_server.padrio_type_text(cmd_text, inter_key_delay_ms=15, human_like=False)
        assert cmd_typed.get("status") == "completed", cmd_typed
        time.sleep(0.15)
        enter_res = mcp_server.padrio_press_key("ENTER")
        assert enter_res.get("status") == "completed", enter_res

        focused = False
        for _ in range(20):
            time.sleep(0.3)
            res = mcp_server.padrio_focus_window("padrio_e2e_scratch")
            if res.get("success"):
                focused = True
                break
        if not focused:
            res = mcp_server.padrio_focus_window("Notepad")
            focused = bool(res.get("success"))
        assert focused, "Timed out waiting for temporary Notepad window to appear and focus"

        active = mcp_server.padrio_get_active_window()
        title = active.get("title", "")
        assert "notepad" in title.lower() or "padrio_e2e_scratch" in title.lower(), f"Unexpected foreground: {active}"

        before_path = tmp_path / "notepad_before.png"
        before_cap = mcp_server.padrio_capture_desktop_window("Notepad", output_path=str(before_path))
        assert before_cap.get("status") == "completed", before_cap
        assert before_path.exists() and before_path.stat().st_size > 0

        # Click inside window-relative editor client area using Report ID 3 Absolute Digitizer
        rect = active["rect"]
        bounds = [rect["left"], rect["top"], rect["width"], rect["height"]]
        rel_x = int(rect["width"] * 0.45)
        rel_y = int(max(140, rect["height"] * 0.45))
        clk = mcp_server.padrio_click_at(
            x=rel_x,
            y=rel_y,
            normalized=False,
            window_bounds=bounds,
        )
        assert clk.get("status") == "completed", clk
        time.sleep(0.15)

        # Dispatch genuine physical Bluetooth HID keystrokes
        typed = mcp_server.padrio_type_text(token, inter_key_delay_ms=15, human_like=False)
        assert typed.get("status") == "completed", typed
        time.sleep(0.25)

        # Re-observe screen + hardware Ctrl+A / Ctrl+C verification
        after_path = tmp_path / "notepad_after.png"
        after_cap = mcp_server.padrio_capture_desktop_window("Notepad", output_path=str(after_path))
        assert after_cap.get("status") == "completed", after_cap
        assert after_path.exists() and after_path.stat().st_size > 0

        ClipboardManager.set_text("PADRIO_SENTINEL_EMPTY")
        scraped = mcp_server.padrio_scrape_all_text()
        assert scraped.get("status") == "completed", scraped
        assert token in scraped.get("content", ""), f"Expected typed token {token!r}, got {scraped!r}"

        # Clear text buffer and save blank file so closing causes zero dialog prompts
        mcp_server.padrio_hotkey(["CTRL"], "A")
        time.sleep(0.1)
        mcp_server.padrio_press_key("BACKSPACE")
        time.sleep(0.1)
        mcp_server.padrio_hotkey(["CTRL"], "S")
        time.sleep(0.15)
        mcp_server.padrio_hotkey(["ALT"], "F4")
    finally:
        mcp_server.padrio_release_all()


def test_live_mcp_calibration_benchmark(tmp_path):
    """
    Tracks B1/B3/E2 live pointer calibration & vision timing benchmark (zero UI clicks).
    Measures cursor convergence step count, pixel error, and desktop capture latency.
    """
    import json
    import win32api
    from padrio.vision.desktop import ensure_default_desktop, ensure_dpi_awareness

    mcp_server._client = None
    st = mcp_server.padrio_status()
    assert st.get("status") == "completed"
    assert (st.get("details") or {}).get("connected_host") is True

    ensure_default_desktop()
    ensure_dpi_awareness()
    w = max(1, win32api.GetSystemMetrics(78))
    h = max(1, win32api.GetSystemMetrics(79))
    client = mcp_server.get_client()

    # Probe 4 safe non-clicking relative pointer targets across the desktop
    targets = [
        (int(w * 0.25), int(h * 0.30)),
        (int(w * 0.75), int(h * 0.30)),
        (int(w * 0.75), int(h * 0.70)),
        (int(w * 0.50), int(h * 0.50)),
    ]
    pointer_metrics = []
    try:
        for tx, ty in targets:
            t0 = time.perf_counter()
            steps = 0
            for _ in range(12):
                cx, cy = win32api.GetCursorPos()
                dx, dy = tx - cx, ty - cy
                if abs(dx) <= 6 and abs(dy) <= 6:
                    break
                sx = max(-127, min(127, int(dx * 0.55) if abs(dx) > 12 else dx))
                sy = max(-127, min(127, int(dy * 0.55) if abs(dy) > 12 else dy))
                if sx == 0 and dx != 0:
                    sx = 1 if dx > 0 else -1
                if sy == 0 and dy != 0:
                    sy = 1 if dy > 0 else -1
                client.mouse_move(dx=sx, dy=sy, steps=1)
                steps += 1
                time.sleep(0.05)
            fx, fy = win32api.GetCursorPos()
            err = ((fx - tx) ** 2 + (fy - ty) ** 2) ** 0.5
            pointer_metrics.append({
                "target": [tx, ty],
                "actual": [fx, fy],
                "error_px": round(err, 2),
                "steps": steps,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            })

        # Measure full vs max_width=1280 vision capture latency & byte savings
        cap0 = time.perf_counter()
        full_path = tmp_path / "bench_full.jpg"
        r_full = mcp_server.padrio_capture_screen(mode="full", output_path=str(full_path), quality=85)
        full_ms = round((time.perf_counter() - cap0) * 1000.0, 1)

        cap1 = time.perf_counter()
        trim_path = tmp_path / "bench_1280.jpg"
        r_trim = mcp_server.padrio_capture_screen(mode="full", output_path=str(trim_path), max_width=1280, quality=75)
        trim_ms = round((time.perf_counter() - cap1) * 1000.0, 1)

        summary = {
            "pointer_metrics": pointer_metrics,
            "full_capture": {"status": r_full["status"], "ms": full_ms, "bytes": full_path.stat().st_size},
            "trimmed_1280_capture": {"status": r_trim["status"], "ms": trim_ms, "bytes": trim_path.stat().st_size},
        }
        print("BENCHMARK_SUMMARY:", json.dumps(summary, indent=2))
        assert all(m["error_px"] <= 10.0 for m in pointer_metrics), pointer_metrics
        assert trim_path.stat().st_size < full_path.stat().st_size
    finally:
        mcp_server.padrio_release_all()

