"""
Unit tests for Padrio protocol models
"""

import pytest
from padrio.models import (
    PadrioCommand,
    PadrioResponse,
    ActionType,
    ExecutionStatus,
    CommandParameters,
    ResponseDetails,
)


def test_command_defaults():
    cmd = PadrioCommand(action=ActionType.KEYBOARD_TYPE)
    assert cmd.protocol == "padrio/1.0"
    assert cmd.command_id.startswith("cmd-")
    assert cmd.action == ActionType.KEYBOARD_TYPE
    assert cmd.parameters is not None


def test_command_serialization():
    params = CommandParameters(text="Hello", inter_key_delay_ms=20)
    cmd = PadrioCommand(
        command_id="cmd-123",
        action=ActionType.KEYBOARD_TYPE,
        parameters=params,
    )
    data = cmd.model_dump()
    assert data["protocol"] == "padrio/1.0"
    assert data["command_id"] == "cmd-123"
    assert data["action"] == "keyboard.type"
    assert data["parameters"]["text"] == "Hello"
    assert data["parameters"]["inter_key_delay_ms"] == 20


def test_response_deserialization():
    raw = {
        "protocol": "padrio/1.0",
        "command_id": "cmd-test-1",
        "status": "completed",
        "details": {
            "characters_dispatched": 5,
            "execution_duration_ms": 75,
            "connected_host": True
        }
    }
    resp = PadrioResponse.model_validate(raw)
    assert resp.protocol == "padrio/1.0"
    assert resp.command_id == "cmd-test-1"
    assert resp.status == ExecutionStatus.COMPLETED
    assert resp.details.characters_dispatched == 5
    assert resp.details.execution_duration_ms == 75


def test_mouse_move_bounds():
    with pytest.raises(Exception):
        CommandParameters(dx=200)  # max is 127

    with pytest.raises(Exception):
        CommandParameters(dy=-150)  # min is -127

    valid = CommandParameters(dx=100, dy=-50)
    assert valid.dx == 100
    assert valid.dy == -50


def test_mouse_abs_parameters():
    valid = CommandParameters(x=16384, y=8192)
    assert valid.x == 16384
    assert valid.y == 8192

    cmd = PadrioCommand(
        action=ActionType.MOUSE_CLICK_ABS,
        parameters=CommandParameters(x=1000, y=2000, button="left")
    )
    dumped = cmd.model_dump()
    assert dumped["action"] == "mouse.click_abs"
    assert dumped["parameters"]["x"] == 1000
    assert dumped["parameters"]["y"] == 2000
