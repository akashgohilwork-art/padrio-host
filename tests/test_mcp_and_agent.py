from unittest.mock import MagicMock, patch

from padrio import mcp_server
from padrio.agent import AutonomousAgent
from padrio.models import PadrioResponse, ExecutionStatus, ResponseDetails


def _ok_resp(cmd_id: str = "id-1", status: ExecutionStatus = ExecutionStatus.COMPLETED) -> PadrioResponse:
    return PadrioResponse(
        protocol="padrio/1.0",
        command_id=cmd_id,
        status=status,
        details=ResponseDetails(message="ok"),
    )


def test_mcp_server_registers_all_23_tools():
    # Verify expected core HID, consumer media, OAV window/scrape, and multi-source vision tools exist
    expected_tools = {
        "padrio_status",
        "padrio_type_text",
        "padrio_press_key",
        "padrio_hotkey",
        "padrio_mouse_move",
        "padrio_mouse_click",
        "padrio_mouse_scroll",
        "padrio_media_control",
        "padrio_execute_sequence",
        "padrio_release_all",
        "padrio_emergency_stop",
        "padrio_get_active_window",
        "padrio_focus_window",
        "padrio_scrape_selection",
        "padrio_scrape_all_text",
        "padrio_capture_screen",
        "padrio_get_desktop_windows",
        "padrio_capture_desktop_window",
        "padrio_get_vision_status",
        "padrio_list_vision_devices",
        "padrio_set_vision_source",
        "padrio_calibrate_camera",
        "padrio_click_at",
    }
    for name in expected_tools:
        assert callable(getattr(mcp_server, name)), f"Missing MCP tool {name}"


def test_mcp_click_at_media_and_free_tier_fallback(monkeypatch):
    fake_client = MagicMock()
    fake_client.status.return_value = _ok_resp("s1")
    fake_client.type_human.return_value = _ok_resp("t1")
    fake_client.press_key.return_value = _ok_resp("p1")
    fake_client.hotkey.return_value = _ok_resp("h1")
    fake_client.consumer_press.return_value = _ok_resp("m1")
    fake_client.mouse_click_abs.return_value = _ok_resp("c1")
    fake_client.release_all.return_value = _ok_resp("r1")
    fake_client.emergency_stop.return_value = _ok_resp("e1")

    with patch.object(mcp_server, "get_client", return_value=fake_client):
        assert mcp_server.padrio_status()["status"] == "completed"
        assert mcp_server.padrio_type_text("hi", human_like=True)["status"] == "completed"
        assert mcp_server.padrio_press_key("ENTER")["status"] == "completed"
        assert mcp_server.padrio_hotkey(["CTRL"], "S")["status"] == "completed"
        assert mcp_server.padrio_media_control("PLAY_PAUSE")["status"] == "completed"
        assert mcp_server.padrio_click_at(0.5, 0.25, normalized=True)["status"] == "completed"
        assert mcp_server.padrio_release_all()["status"] == "completed"
        assert mcp_server.padrio_emergency_stop()["status"] == "completed"

    fake_client.consumer_press.assert_called_once_with(usage="PLAY_PAUSE")
    fake_client.mouse_click_abs.assert_called_once_with(x=16383, y=8191, button="left", click_count=1)

    # Verify Lite play build ENTITLEMENT_REQUIRED falls back to single primitives cleanly
    entitlement_err = PadrioResponse(
        protocol="padrio/1.0",
        command_id="seq-fail",
        status=ExecutionStatus.FAILED,
        error="ENTITLEMENT_REQUIRED: Padrio Ultra required",
    )
    fake_client.type_human.return_value = entitlement_err
    fake_client.type_text.return_value = _ok_resp("t-free")
    with patch.object(mcp_server, "get_client", return_value=fake_client):
        res = mcp_server.padrio_type_text("abc", inter_key_delay_ms=10, human_like=True)
    assert res["status"] == "completed"
    assert "fallback_note" in res
    fake_client.type_text.assert_called_once_with(text="abc", inter_key_delay_ms=10)

    # Verify PADRIO_DEVICE wires into AdbManager
    monkeypatch.setenv("PADRIO_DEVICE", "pixel-usb-1")
    mcp_server._client = None
    c = mcp_server.get_client()
    assert c.transport.adb.target_serial == "pixel-usb-1"
    mcp_server._client = None


def test_autonomous_agent_click_and_type_always_releases_on_error():
    fake_client = MagicMock()
    fake_client.mouse_move_human.return_value = _ok_resp("m1")
    fake_client.mouse_click_human.side_effect = RuntimeError("simulated error")
    fake_client.release_all.return_value = _ok_resp("r1")
    fake_vision = MagicMock()

    agent = AutonomousAgent(client=fake_client, vision=fake_vision)
    try:
        agent.click_and_type(40, 20, "hello")
        assert False, "Expected RuntimeError to propagate"
    except RuntimeError:
        pass

    fake_client.release_all.assert_called_once()


def test_mcp_surfaces_ai_operator_required_without_entitlement_fallback():
    fake_client = MagicMock()
    blocked_resp = PadrioResponse(
        command_id="blocked-1",
        status=ExecutionStatus.FAILED,
        error="AI_OPERATOR_REQUIRED: Workspace Mode is currently 'Power'.",
        details=ResponseDetails(workspace_mode="POWER", mcp_enabled=False, required_mode="AGENT"),
    )
    fake_client.type_human.return_value = blocked_resp
    fake_client.status.return_value = PadrioResponse(
        command_id="st-1",
        status=ExecutionStatus.COMPLETED,
        details=ResponseDetails(workspace_mode="POWER", mcp_enabled=False, server_running=True),
    )

    with patch.object(mcp_server, "get_client", return_value=fake_client):
        res_type = mcp_server.padrio_type_text("hi", human_like=True)
        res_status = mcp_server.padrio_status()

    assert res_type["status"] == "failed"
    assert "AI_OPERATOR_REQUIRED" in res_type["error"]
    assert "AI Operator" in res_type["action_required"]
    fake_client.type_text.assert_not_called()

    assert res_status["details"]["mcp_enabled"] is False
    assert "AI Operator" in res_status["action_required"]
