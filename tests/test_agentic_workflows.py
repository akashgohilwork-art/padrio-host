"""Offline unit & integration test suite for the Padrio agentic OAV and MCP workflows."""

from unittest.mock import MagicMock, patch
import numpy as np
import pytest

from padrio import mcp_server
from padrio.agent import AutonomousAgent
from padrio.models import PadrioResponse, ExecutionStatus, ResponseDetails
from padrio.scraper import SecurityChallengeEncountered
from padrio.vision.base import FrameData


def _resp(
    cmd_id: str = "cmd-1",
    status: ExecutionStatus = ExecutionStatus.COMPLETED,
    error: str | None = None,
    **details_kwargs,
) -> PadrioResponse:
    return PadrioResponse(
        protocol="padrio/1.0",
        command_id=cmd_id,
        status=status,
        error=error,
        details=ResponseDetails(message="ok", **details_kwargs),
    )


def test_oav_loop_mcp_pipeline(tmp_path):
    """Verifies a full Observe -> Focus -> Act -> Re-observe -> Release OAV cycle over MCP."""
    shot_before = tmp_path / "before.png"
    shot_after = tmp_path / "after.png"

    fake_client = MagicMock()
    fake_client.status.return_value = _resp(
        "st-1",
        connected_host=True,
        server_running=True,
        connected_host_os="WINDOWS",
        hid_descriptor_version=2,
        supports_absolute_digitizer=True,
        supports_consumer_control=True,
    )
    fake_client.mouse_click_abs.return_value = _resp("clk-1")
    fake_client.type_human.return_value = _resp("typ-1")
    fake_client.release_all.return_value = _resp("rel-1")

    fake_desktop_src = MagicMock()
    fake_desktop_src.list_windows.return_value = [
        {"title": "Untitled - Notepad", "hwnd": 12345, "rect": [100, 100, 700, 500]}
    ]
    fake_desktop_src.capture.return_value = FrameData(
        image_np=np.zeros((400, 600, 3), dtype=np.uint8),
        width=600,
        height=400,
        source_name="desktop",
        timestamp=1700000000.0,
    )

    fake_vm = MagicMock()
    fake_vm.sources = {"desktop": fake_desktop_src}
    fake_vm.capture_window.return_value = fake_desktop_src.capture.return_value

    def _save_screenshot(output_path=None, frame=None, **_kwargs):
        with open(output_path, "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\n")
        return output_path

    fake_vm.save_screenshot.side_effect = _save_screenshot

    with (
        patch.object(mcp_server, "get_client", return_value=fake_client),
        patch("padrio.vision.get_vision_manager", return_value=fake_vm),
        patch(
            "padrio.vision.list_desktop_windows",
            return_value=[{"title": "Untitled - Notepad", "hwnd": 12345, "rect": [100, 100, 700, 500]}],
        ),
        patch("padrio.agent.AutonomousAgent.focus_window_by_title", return_value=True),
        patch("padrio.agent.AutonomousAgent.get_active_window", return_value={"title": "Untitled - Notepad", "hwnd": 12345}),
        patch("padrio.scraper.PadrioScraper.select_all_and_copy", return_value="PADRIO_OAV_PASS"),
    ):
        status = mcp_server.padrio_status()
        assert status["status"] == "completed"
        assert status["details"]["connected_host"] is True
        assert status["details"]["supports_absolute_digitizer"] is True

        windows = mcp_server.padrio_get_desktop_windows()
        assert windows["status"] == "completed"
        assert windows["window_count"] == 1

        focus = mcp_server.padrio_focus_window("Notepad")
        assert focus["success"] is True

        before = mcp_server.padrio_capture_desktop_window("Notepad", output_path=str(shot_before))
        assert before["status"] == "completed"

        click_res = mcp_server.padrio_click_at(0.4, 0.3, normalized=True)
        assert click_res["status"] == "completed"

        type_res = mcp_server.padrio_type_text("PADRIO_OAV_PASS", human_like=True)
        assert type_res["status"] == "completed"

        scraped = mcp_server.padrio_scrape_all_text()
        assert scraped["status"] == "completed"
        assert scraped["content"] == "PADRIO_OAV_PASS"

        after = mcp_server.padrio_capture_desktop_window("Notepad", output_path=str(shot_after))
        assert after["status"] == "completed"

        rel = mcp_server.padrio_release_all()
        assert rel["status"] == "completed"


def test_uncertain_receipt_does_not_retry_blindly():
    """Enforces Anti-Pattern 2: uncertain HID receipts must never blindly re-type."""
    fake_client = MagicMock()
    fake_client.hotkey.return_value = _resp("hk-1")
    fake_client.press_key.return_value = _resp("pk-1")
    fake_client.type_human.return_value = _resp("t-unc", status=ExecutionStatus.UNCERTAIN)
    fake_client.release_all.return_value = _resp("rel-1")
    fake_vision = MagicMock()

    agent = AutonomousAgent(client=fake_client, vision=fake_vision)
    ok = agent.enter_text_field("sensitive_once", clear_existing=False, wpm=60.0)

    assert ok is False
    assert fake_client.type_human.call_count == 1
    assert fake_client.type_text.call_count == 0


def test_security_challenge_pauses_agent_and_releases():
    """Verifies anti-bot / CAPTCHA gates halt agent scraping and release HID inputs cleanly."""
    fake_client = MagicMock()
    fake_client.release_all.return_value = _resp("rel-1")
    fake_vision = MagicMock()

    agent = AutonomousAgent(client=fake_client, vision=fake_vision)
    with (
        patch.object(agent, "get_active_window", return_value={"title": "Portal - Cloudflare"}),
        patch.object(agent.scraper, "scrape_paged_table", side_effect=SecurityChallengeEncountered("Turnstile detected")),
    ):
        with pytest.raises(SecurityChallengeEncountered):
            agent.scrape_active_window_data(pages=2)
    fake_client.release_all.assert_called_once()

    # MCP scrape wrapper must convert challenge into structured 'paused_for_human' response
    with (
        patch.object(mcp_server, "get_client", return_value=fake_client),
        patch("padrio.scraper.PadrioScraper.select_all_and_copy", side_effect=SecurityChallengeEncountered("Verify you are human")),
    ):
        mcp_res = mcp_server.padrio_scrape_all_text()
    assert mcp_res["status"] == "paused_for_human"
    assert "Verify you are human" in mcp_res["error"]


def test_mcp_execute_sequence_and_free_tier_fallback():
    """Covers atomic sequence dispatch and graceful non-Pro fallback for move/click."""
    fake_client = MagicMock()
    seq = [
        {"action": "keyboard.type", "parameters": {"text": "hello"}},
        {"action": "keyboard.press", "parameters": {"key": "ENTER"}},
    ]
    fake_client.execute_sequence.return_value = _resp("seq-1")

    # Entitlement error on human-like pointer primitives degrades to standard primitives
    ent_err = _resp("err-1", status=ExecutionStatus.FAILED, error="ENTITLEMENT_REQUIRED: Padrio Ultra required")
    fake_client.mouse_move_human.return_value = ent_err
    fake_client.mouse_move.return_value = _resp("mm-free")
    fake_client.mouse_click_human.return_value = ent_err
    fake_client.mouse_click.return_value = _resp("mc-free")

    with patch.object(mcp_server, "get_client", return_value=fake_client):
        seq_res = mcp_server.padrio_execute_sequence(seq, abort_on_error=True)
        mv_res = mcp_server.padrio_mouse_move(200, -200, steps=10, human_like=True)
        clk_res = mcp_server.padrio_mouse_click(button="right", click_count=1, human_like=True)

    assert seq_res["status"] == "completed"
    fake_client.execute_sequence.assert_called_once_with(sequence=seq, abort_on_error=True)
    assert mv_res["status"] == "completed"
    assert "fallback_note" in mv_res
    fake_client.mouse_move.assert_called_once_with(dx=127, dy=-127, steps=10)
    assert clk_res["status"] == "completed"
    assert "fallback_note" in clk_res
    fake_client.mouse_click.assert_called_once_with(button="right", click_count=1)


def test_tv_host_status_signals_no_absolute_digitizer():
    """Verifies MCP status reports TV target capabilities accurately before digitizer calls."""
    fake_client = MagicMock()
    fake_client.status.return_value = _resp(
        "tv-1",
        connected_host=True,
        server_running=True,
        connected_host_os="TV",
        supports_absolute_digitizer=False,
        supports_consumer_control=True,
    )
    with patch.object(mcp_server, "get_client", return_value=fake_client):
        st = mcp_server.padrio_status()
    assert st["details"]["connected_host_os"] == "TV"
    assert st["details"]["supports_absolute_digitizer"] is False
    assert st["details"]["supports_consumer_control"] is True


def test_vision_manager_defaults_to_desktop_when_unset(monkeypatch):
    """Prevents auto-probing built-in laptop webcam (device_index 0) unless explicitly configured."""
    from padrio.vision.manager import VisionManager

    monkeypatch.delenv("PADRIO_VISION_SOURCE", raising=False)
    vm = VisionManager()
    assert vm.preferred_source == "desktop"
    assert vm.get_active_source().name == "desktop"

    monkeypatch.setenv("PADRIO_VISION_SOURCE", "auto")
    vm_auto = VisionManager()
    assert vm_auto.preferred_source == "auto"


def test_click_at_falls_back_to_relative_when_abs_cursor_static(monkeypatch):
    """Proves self-healing Report ID 2 fallback when Report ID 3 leaves OS cursor frozen."""
    from padrio.client import PadrioClient

    class StubRealClient(PadrioClient):
        def __init__(self):
            # Bypass network/ADB init cleanly while remaining a PadrioClient instance
            self.abs_moves = []
            self.rel_moves = []
            self.clicks = []

        def mouse_move_abs(self, x: int, y: int):
            self.abs_moves.append((x, y))
            return _resp("abs-probe")

        def mouse_move(self, dx: int, dy: int, steps: int = 1):
            self.rel_moves.append((dx, dy, steps))
            # Advance simulated cursor cleanly toward center (960, 540)
            cursor[0] += dx
            cursor[1] += dy
            return _resp("rel-step")

        def mouse_click(self, button: str = "left", click_count: int = 1):
            self.clicks.append((button, click_count))
            return _resp("clk-ok")

    cursor = [100, 100]
    stub = StubRealClient()
    mcp_server._abs_digitizer_verified = None

    monkeypatch.setattr("win32api.GetSystemMetrics", lambda idx: {76: 0, 77: 0, 78: 1920, 79: 1080}[idx])
    monkeypatch.setattr("win32api.GetCursorPos", lambda: (cursor[0], cursor[1]))
    monkeypatch.setattr("time.sleep", lambda _s: None)

    with patch.object(mcp_server, "get_client", return_value=stub):
        res1 = mcp_server.padrio_click_at(0.5, 0.5, normalized=True)
        assert res1["status"] == "completed"
        assert res1["pointer_vector"] == "relative_fallback"
        assert len(stub.abs_moves) == 1
        assert len(stub.rel_moves) > 0
        assert abs(cursor[0] - 959) <= 6 and abs(cursor[1] - 539) <= 6
        assert mcp_server._abs_digitizer_verified is False

        # Second call skips wasted abs probe completely and goes straight to relative convergence
        prev_abs = len(stub.abs_moves)
        res2 = mcp_server.padrio_click_at(0.25, 0.25, normalized=True)
        assert res2["status"] == "completed"
        assert res2["pointer_vector"] == "relative_fallback"
        assert len(stub.abs_moves) == prev_abs
    mcp_server._abs_digitizer_verified = None


def test_frame_downscale_and_capture_token_trimming(tmp_path):
    """Track E2: Ensures max_width downscaling shrinks high-DPI captures cleanly."""
    from PIL import Image

    frame = FrameData(
        image_np=np.zeros((1440, 2560, 3), dtype=np.uint8),
        width=2560,
        height=1440,
        source_name="desktop",
    )
    out_jpg = tmp_path / "trimmed.jpg"
    frame.save(str(out_jpg), quality=75, max_width=1280)
    with Image.open(out_jpg) as img:
        assert img.size == (1280, 720)


def test_focus_window_verifies_actual_foreground_and_restores_iconic(monkeypatch):
    """Track D1/D3: Focus check restores minimized window and verifies foreground HWND honestly."""
    fake_client = MagicMock()
    monkeypatch.setattr("padrio.agent.ensure_default_desktop", lambda: None)
    monkeypatch.setattr("padrio.agent.time.sleep", lambda _s: None)
    monkeypatch.setattr("win32gui.IsWindowVisible", lambda hwnd: hwnd == 9001)
    monkeypatch.setattr("win32gui.GetWindowText", lambda hwnd: "My Target - Chrome" if hwnd == 9001 else "")

    def fake_enum(cb, _extra):
        cb(9001, None)

    monkeypatch.setattr("win32gui.EnumWindows", fake_enum)
    monkeypatch.setattr("win32gui.IsIconic", lambda hwnd: hwnd == 9001)
    shown = []
    monkeypatch.setattr("win32gui.ShowWindow", lambda hwnd, cmd: shown.append((hwnd, cmd)))
    monkeypatch.setattr("win32gui.SetForegroundWindow", lambda _hwnd: None)
    # Foreground lock simulated: GetForegroundWindow stays on 1111 instead of 9001
    monkeypatch.setattr("win32gui.GetForegroundWindow", lambda: 1111)

    with (
        patch.object(mcp_server, "get_client", return_value=fake_client),
        patch("win32gui.GetWindowRect", return_value=(0, 0, 800, 600)),
        patch("win32process.GetWindowThreadProcessId", return_value=(1, 2)),
    ):
        res = mcp_server.padrio_focus_window("Chrome")
    assert shown == [(9001, 9)]
    assert res["success"] is False
    assert "foreground lock" in res["message"].lower()


def test_status_surfaces_desktop_session_lock_state(monkeypatch):
    """Track D3: padrio_status surfaces Windows Lock Screen / Winlogon telemetry."""
    fake_client = MagicMock()
    fake_client.status.return_value = _resp("st-lock", connected_host=True)
    locked = {"status": "locked", "is_interactive": False, "desktop_name": "Winlogon"}
    with (
        patch.object(mcp_server, "get_client", return_value=fake_client),
        patch("padrio.vision.desktop.check_session_state", return_value=locked),
    ):
        res = mcp_server.padrio_status()
    assert res["desktop_session"]["status"] == "locked"
    assert res["desktop_session"]["is_interactive"] is False


def test_window_bounds_digitizer_translation(monkeypatch):
    """Track B2: Validates window_bounds pixel->HID coordinate translation."""
    import ctypes

    fake_client = MagicMock()
    fake_client.mouse_click_abs.return_value = _resp("wb-1")
    fake_user32 = MagicMock()
    fake_user32.GetSystemMetrics.side_effect = lambda idx: {76: 0, 77: 0, 78: 2560, 79: 1440}[idx]
    monkeypatch.setattr("padrio.vision.desktop.ensure_default_desktop", lambda: True)
    monkeypatch.setattr("padrio.vision.desktop.ensure_dpi_awareness", lambda: None)
    monkeypatch.setattr(ctypes.windll, "user32", fake_user32)

    with patch.object(mcp_server, "get_client", return_value=fake_client):
        res = mcp_server.padrio_click_at(
            x=300,
            y=200,
            normalized=False,
            window_bounds=[100, 100, 1000, 800],
        )
    assert res["status"] == "completed"
    # (100+300)/2560 = 400/2560 = 0.15625 -> 5119; (100+200)/1440 = 300/1440 = 0.20833 -> 6826
    called_kwargs = fake_client.mouse_click_abs.call_args.kwargs
    assert 5100 <= called_kwargs["x"] <= 5130
    assert 6810 <= called_kwargs["y"] <= 6840


