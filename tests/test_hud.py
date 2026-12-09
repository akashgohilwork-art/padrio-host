"""Offline unit tests for the Padrio Visual Control HUD, alerts throttling, and window filtering."""

from unittest.mock import MagicMock, patch
from click.testing import CliRunner

from padrio import alerts, hud, mcp_server
from padrio.cli import cli
from padrio.client import PadrioClient
from padrio.models import (
    ActionType,
    PadrioCommand,
    PadrioResponse,
    CommandParameters,
    ExecutionStatus,
    ResponseDetails,
)


class RecordingSink:
    def __init__(self):
        self.activities = []
        self.pulses = []
        self.hides = 0
        self.shutdown_called = False

    def emit_activity(self, label: str, state: str = "active", target_xy=None) -> None:
        self.activities.append((label, state, target_xy))

    def emit_click_pulse(self, x: int, y: int, color_state: str = "active") -> None:
        self.pulses.append((x, y, color_state))

    def emit_hide(self) -> None:
        self.hides += 1

    def shutdown(self) -> None:
        self.shutdown_called = True


def _ok_resp(cmd_id: str = "c1") -> PadrioResponse:
    return PadrioResponse(
        protocol="padrio/1.0",
        command_id=cmd_id,
        status=ExecutionStatus.COMPLETED,
        details=ResponseDetails(message="ok"),
    )


def test_format_command_label_masks_passwords_and_skips_polling():
    assert hud.format_command_label(PadrioCommand(action=ActionType.SYSTEM_STATUS)) is None
    assert hud.format_command_label(PadrioCommand(action=ActionType.SYSTEM_PING)) is None
    assert hud.format_command_label(PadrioCommand(action=ActionType.KEYBOARD_RELEASE_ALL)) is None

    typed = PadrioCommand(
        action=ActionType.KEYBOARD_TYPE,
        parameters=CommandParameters(text="SuperSecretPassword!"),
    )
    label = hud.format_command_label(typed)
    assert label == "Typing (20 chars)"
    assert "SuperSecret" not in label

    hk = PadrioCommand(
        action=ActionType.KEYBOARD_HOTKEY,
        parameters=CommandParameters(modifiers=["CTRL"], key="s"),
    )
    assert hud.format_command_label(hk) == "Shortcut · CTRL+S"

    media = PadrioCommand(
        action=ActionType.CONSUMER_PRESS,
        parameters=CommandParameters(usage="play_pause"),
    )
    assert hud.format_command_label(media) == "Media · PLAY_PAUSE"

    estop = PadrioCommand(action=ActionType.SYSTEM_EMERGENCY_STOP)
    assert hud.format_command_label(estop) == "Emergency Stop · All Released"


def test_client_execute_triggers_hud_for_inputs_only(tmp_path):
    from padrio.database import HistoryDatabase

    sink = RecordingSink()
    mgr = hud.VisualHudManager(sink=sink, default_mode_state="active", enable_toast=False)
    fake_transport = MagicMock()
    fake_transport.send_command.return_value = _ok_resp()
    db = HistoryDatabase(db_path=tmp_path / "hist.db")
    client = PadrioClient(transport=fake_transport, db=db, hud=mgr)

    client.status()
    client.ping()
    assert len(sink.activities) == 0

    client.type_text("secret123")
    assert sink.activities[-1][0] == "Typing (9 chars)"
    assert sink.activities[-1][1] == "active"

    client.emergency_stop()
    assert sink.activities[-1][0] == "Emergency Stop · All Released"
    assert sink.activities[-1][1] == "estop"


def test_pytest_env_and_no_hud_flag_prevent_real_overlay(monkeypatch):
    mgr = hud.VisualHudManager()
    assert isinstance(mgr._sink, hud.NoOpHudSink)

    runner = CliRunner()
    res_help = runner.invoke(cli, ["hud", "--help"])
    assert res_help.exit_code == 0
    assert "Visual Control HUD" in res_help.output

    with patch("padrio.cli.PadrioClient.status", return_value=_ok_resp("st")):
        res = runner.invoke(cli, ["--no-hud", "status"])
    assert res.exit_code == 0
    monkeypatch.delenv("PADRIO_HUD", raising=False)


def test_list_desktop_windows_filters_hud_toolwindows(monkeypatch):
    import ctypes
    from padrio.vision import desktop

    fake_user32 = MagicMock()
    fake_user32.IsWindowVisible.return_value = True

    titles = {
        101: "Google Chrome",
        102: "Padrio Visual HUD Pill",
        103: "Hidden Tool Strip",
    }

    def fake_len(hwnd):
        return len(titles.get(hwnd, ""))

    def fake_text(hwnd, buf, _max_len):
        buf.value = titles.get(hwnd, "")
        return len(buf.value)

    def fake_ex_style(hwnd, _idx):
        return hud.WS_EX_TOOLWINDOW if hwnd == 103 else 0

    def fake_enum(cb, _lparam):
        for h in (101, 102, 103):
            cb(h, 0)
        return True

    fake_user32.GetWindowTextLengthW.side_effect = fake_len
    fake_user32.GetWindowTextW.side_effect = fake_text
    fake_user32.GetWindowLongW.side_effect = fake_ex_style
    fake_user32.EnumWindows.side_effect = fake_enum

    monkeypatch.setattr("padrio.vision.desktop.ensure_default_desktop", lambda: True)
    monkeypatch.setattr("padrio.vision.desktop.get_window_bounds", lambda _h: (0, 0, 800, 600))
    monkeypatch.setattr(ctypes.windll, "user32", fake_user32)

    wins = desktop.list_desktop_windows()
    assert [w["hwnd"] for w in wins] == [101]


def test_alerts_session_toast_throttled_within_cooldown(monkeypatch):
    alerts._LAST_SESSION_TOAST_TS = 0.0
    sent = []
    monkeypatch.setattr(alerts, "send_windows_toast", lambda *a, **kw: sent.append((a, kw)) or True)

    assert alerts.notify_session_control("Session 1", cooldown_sec=30.0) is True
    assert alerts.notify_session_control("Session 2", cooldown_sec=30.0) is False
    assert len(sent) == 1
    alerts._LAST_SESSION_TOAST_TS = 0.0


def test_mcp_click_at_triggers_hud_pulse(monkeypatch):
    sink = RecordingSink()
    mgr = hud.VisualHudManager(sink=sink, enable_toast=False)

    class StubClient(PadrioClient):
        def __init__(self):
            self.clicks = []

        def mouse_move_abs(self, x: int, y: int):
            return _ok_resp("probe")

        def mouse_move(self, dx: int, dy: int, steps: int = 1):
            cursor[0] += dx
            cursor[1] += dy
            return _ok_resp("mv")

        def mouse_click(self, button: str = "left", click_count: int = 1):
            self.clicks.append((button, click_count))
            return _ok_resp("clk")

    cursor = [100, 100]
    stub = StubClient()
    mcp_server._abs_digitizer_verified = None

    monkeypatch.setattr("win32api.GetSystemMetrics", lambda idx: {76: 0, 77: 0, 78: 1920, 79: 1080}[idx])
    monkeypatch.setattr("win32api.GetCursorPos", lambda: (cursor[0], cursor[1]))
    monkeypatch.setattr("time.sleep", lambda _s: None)
    monkeypatch.setattr("padrio.hud.get_hud_manager", lambda: mgr)

    with patch.object(mcp_server, "get_client", return_value=stub):
        res = mcp_server.padrio_click_at(0.5, 0.5, normalized=True)

    assert res["status"] == "completed"
    assert len(sink.pulses) == 1
    assert sink.pulses[0][0] == 959 and sink.pulses[0][1] == 539
    mcp_server._abs_digitizer_verified = None


def test_reduced_motion_flag_reads_system_parameters(monkeypatch):
    import ctypes

    fake_user32 = MagicMock()

    def fake_spi(action, _ui, pv, _fwin):
        ctypes.cast(pv, ctypes.POINTER(ctypes.c_int))[0] = 0
        return 1

    fake_user32.SystemParametersInfoW.side_effect = fake_spi
    monkeypatch.setattr(ctypes.windll, "user32", fake_user32)
    assert hud.is_reduced_motion_enabled() is True
