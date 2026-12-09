"""
Unit tests for Padrio CLI runner
"""

from unittest.mock import MagicMock, patch
from click.testing import CliRunner
from padrio.cli import cli
from padrio.models import PadrioResponse, ExecutionStatus, ResponseDetails


def _ok_resp(cmd_id: str = "cli-1") -> PadrioResponse:
    return PadrioResponse(protocol="padrio/1.0", command_id=cmd_id, status=ExecutionStatus.COMPLETED)


def test_cli_help():
    runner = CliRunner()
    result = runner.invoke(cli, ["--help"])
    assert result.exit_code == 0
    assert "Padrio: The Universal Hands for AI Agents CLI" in result.output
    assert "status" in result.output
    assert "type" in result.output
    assert "hotkey" in result.output
    assert "mouse" in result.output
    assert "release-all" in result.output
    assert "stop" in result.output


def test_cli_mouse_help():
    runner = CliRunner()
    result = runner.invoke(cli, ["mouse", "--help"])
    assert result.exit_code == 0
    assert "move" in result.output
    assert "click" in result.output
    assert "scroll" in result.output


def test_cli_input_commands_dispatch_to_client():
    fake_client = MagicMock()
    fake_client.status.return_value = _ok_resp()
    fake_client.type_text.return_value = _ok_resp()
    fake_client.type_human.return_value = _ok_resp()
    fake_client.press_key.return_value = _ok_resp()
    fake_client.hotkey.return_value = _ok_resp()
    fake_client.mouse_move.return_value = _ok_resp()
    fake_client.mouse_click.return_value = _ok_resp()
    fake_client.mouse_scroll.return_value = _ok_resp()
    fake_client.release_all.return_value = _ok_resp()
    fake_client.emergency_stop.return_value = _ok_resp()

    runner = CliRunner()
    with patch("padrio.cli.PadrioClient", return_value=fake_client):
        assert runner.invoke(cli, ["status"]).exit_code == 0
        assert runner.invoke(cli, ["type", "hello"]).exit_code == 0
        assert runner.invoke(cli, ["type", "human", "--human", "--wpm", "75"]).exit_code == 0
        assert runner.invoke(cli, ["key", "ENTER"]).exit_code == 0
        assert runner.invoke(cli, ["hotkey", "ctrl", "shift", "s"]).exit_code == 0
        assert runner.invoke(cli, ["hotkey", "ONLY_KEY"]).exit_code == 1
        assert runner.invoke(cli, ["mouse", "move", "--", "300", "-200"]).exit_code == 0
        assert runner.invoke(cli, ["mouse", "click", "right", "--count", "2"]).exit_code == 0
        assert runner.invoke(cli, ["mouse", "scroll", "down", "5"]).exit_code == 0
        assert runner.invoke(cli, ["release-all"]).exit_code == 0
        assert runner.invoke(cli, ["stop"]).exit_code == 0

    fake_client.hotkey.assert_called_once_with(modifiers=["CTRL", "SHIFT"], key="s")
    assert [c.kwargs for c in fake_client.mouse_move.call_args_list] == [
        {"dx": 127, "dy": -127, "steps": 6},
        {"dx": 127, "dy": -73, "steps": 6},
        {"dx": 46, "dy": 0, "steps": 6},
    ]
    fake_client.mouse_scroll.assert_called_once_with(amount=-5, horizontal=False)


def test_chunk_mouse_delta_exact_sum_and_zero():
    from padrio.cli import chunk_mouse_delta
    assert chunk_mouse_delta(0, 0) == [(0, 0)]
    chunks = chunk_mouse_delta(300, -260)
    assert all(-127 <= x <= 127 and -127 <= y <= 127 for x, y in chunks)
    assert sum(x for x, _ in chunks) == 300
    assert sum(y for _, y in chunks) == -260


def test_cli_setup_warns_when_mcp_locked_and_handles_offline():
    from padrio.adb import AdbDevice
    fake_mgr = MagicMock()
    fake_mgr.list_devices.return_value = [AdbDevice("dev-123", "device")]
    fake_mgr.ensure_forward.return_value = True

    locked_client = MagicMock()
    locked_client.status.return_value = PadrioResponse(
        command_id="s1",
        status=ExecutionStatus.COMPLETED,
        details=ResponseDetails(connected_host=True, server_running=True, workspace_mode="POWER", mcp_enabled=False),
    )

    runner = CliRunner()
    with patch("padrio.cli.PadrioClient", return_value=locked_client), \
         patch("padrio.adb.AdbManager", return_value=fake_mgr):
        res_locked = runner.invoke(cli, ["setup"])
    assert res_locked.exit_code == 0
    assert "AI Operator" in res_locked.output
    assert "claude_desktop_config.json" in res_locked.output

    offline_client = MagicMock()
    offline_client.status.side_effect = ConnectionRefusedError("closed")
    with patch("padrio.cli.PadrioClient", return_value=offline_client), \
         patch("padrio.adb.AdbManager", return_value=fake_mgr):
        res_offline = runner.invoke(cli, ["setup"])
    assert res_offline.exit_code == 0
    assert "not reachable" in res_offline.output
    assert "claude_desktop_config.json" in res_offline.output


def test_cli_setup_doctor_and_media():
    fake_client = MagicMock()
    fake_client.ping.return_value = _ok_resp()
    fake_client.status.return_value = _ok_resp()
    fake_client.consumer_press.return_value = _ok_resp()

    from padrio.adb import AdbDevice
    fake_mgr = MagicMock()
    fake_mgr.list_devices.return_value = [AdbDevice("dev-123", "device", model="Pixel", product="shiba")]
    fake_mgr.discover_target.return_value = AdbDevice("dev-123", "device")
    fake_mgr.ensure_forward.return_value = True

    runner = CliRunner()
    with patch("padrio.cli.PadrioClient", return_value=fake_client), \
         patch("padrio.adb.AdbManager", return_value=fake_mgr):
        res_media = runner.invoke(cli, ["media", "PLAY_PAUSE"])
        assert res_media.exit_code == 0
        fake_client.consumer_press.assert_called_once_with(usage="PLAY_PAUSE")

        res_doc = runner.invoke(cli, ["doctor"])
        assert res_doc.exit_code == 0
        assert "dev-123" in res_doc.output

        res_setup = runner.invoke(cli, ["setup"])
        assert res_setup.exit_code == 0
        assert "PADRIO_DEVICE" in res_setup.output
        assert "dev-123" in res_setup.output


def test_cli_doctor_warns_when_mcp_locked_by_workspace_mode():
    from padrio.adb import AdbDevice
    fake_mgr = MagicMock()
    fake_mgr.list_devices.return_value = [AdbDevice("dev-123", "device")]
    fake_mgr.discover_target.return_value = AdbDevice("dev-123", "device")
    fake_mgr.ensure_forward.return_value = True

    fake_client = MagicMock()
    fake_client.ping.return_value = PadrioResponse(
        command_id="p1",
        status=ExecutionStatus.COMPLETED,
        details=ResponseDetails(message="pong", workspace_mode="POWER", mcp_enabled=False),
    )
    fake_client.status.return_value = PadrioResponse(
        command_id="s1",
        status=ExecutionStatus.COMPLETED,
        details=ResponseDetails(connected_host=True, server_running=True, workspace_mode="POWER", mcp_enabled=False),
    )

    runner = CliRunner()
    with patch("padrio.cli.PadrioClient", return_value=fake_client), \
         patch("padrio.adb.AdbManager", return_value=fake_mgr):
        res_doc = runner.invoke(cli, ["doctor"])

    assert res_doc.exit_code == 0
    assert "MCP Gate" in res_doc.output
    assert "POWER" in res_doc.output
    assert "AI Operator" in res_doc.output


def test_cli_doctor_reports_unauthorized_adb_device():
    from padrio.adb import AdbDevice
    fake_mgr = MagicMock()
    fake_mgr.list_devices.return_value = [AdbDevice("pixel-usb", "unauthorized")]
    fake_mgr.discover_target.return_value = None

    runner = CliRunner()
    with patch("padrio.adb.AdbManager", return_value=fake_mgr):
        res_doc = runner.invoke(cli, ["doctor"])

    assert res_doc.exit_code == 1
    assert "unauthorized" in res_doc.output.lower()
    assert "Allow USB debugging" in res_doc.output


def test_cli_setup_uvx_and_mcp_stdio_clean():
    from padrio.adb import AdbDevice
    fake_mgr = MagicMock()
    fake_mgr.list_devices.return_value = [AdbDevice("usb-01", "device")]

    runner = CliRunner()
    with patch("padrio.adb.AdbManager", return_value=fake_mgr), \
         patch("padrio.client.PadrioClient.status", side_effect=OSError("offline")):
        res_setup = runner.invoke(cli, ["setup", "--uvx"])

    assert res_setup.exit_code == 0
    assert '"command": "uvx"' in res_setup.output
    assert '"mcp"' in res_setup.output

    with patch("padrio.mcp_server.main") as mock_mcp_main:
        res_mcp = runner.invoke(cli, ["mcp"])
    assert res_mcp.exit_code == 0
    assert res_mcp.output == ""
    mock_mcp_main.assert_called_once()


def test_require_cv2_raises_helpful_optional_extra_error(monkeypatch):
    import builtins
    from padrio.vision.base import require_cv2

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "cv2":
            raise ImportError("No module named 'cv2'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    import pytest
    with pytest.raises(RuntimeError, match=r'pip install "padrio\[vision\]"'):
        require_cv2()
