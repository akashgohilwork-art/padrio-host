"""
Unit tests for PadrioClient and Mock Transport
"""

import tempfile
from pathlib import Path
from padrio.models import (
    PadrioCommand,
    PadrioResponse,
    ActionType,
    ExecutionStatus,
    ResponseDetails,
)
from padrio.client import PadrioClient
from padrio.database import HistoryDatabase


class MockTransport:
    def __init__(self, response_status: ExecutionStatus = ExecutionStatus.COMPLETED):
        self.response_status = response_status
        self.last_command = None

    def send_command(self, cmd: PadrioCommand) -> PadrioResponse:
        self.last_command = cmd
        return PadrioResponse(
            command_id=cmd.command_id,
            status=self.response_status,
            details=ResponseDetails(
                characters_dispatched=len(cmd.parameters.text) if cmd.parameters and cmd.parameters.text else 1
            )
        )


def test_client_type_text():
    with tempfile.TemporaryDirectory() as tmpdir:
        db = HistoryDatabase(db_path=Path(tmpdir) / "test.db")
        transport = MockTransport()
        client = PadrioClient(transport=transport, db=db, session_id="test-client-sess")

        resp = client.type_text("Hello World", inter_key_delay_ms=25)
        assert resp.status == ExecutionStatus.COMPLETED
        assert resp.details.characters_dispatched == 11
        assert transport.last_command.action == ActionType.KEYBOARD_TYPE
        assert transport.last_command.parameters.text == "Hello World"
        assert transport.last_command.parameters.inter_key_delay_ms == 25


def test_client_hotkey():
    with tempfile.TemporaryDirectory() as tmpdir:
        db = HistoryDatabase(db_path=Path(tmpdir) / "test.db")
        transport = MockTransport()
        client = PadrioClient(transport=transport, db=db)

        resp = client.hotkey(modifiers=["CTRL", "SHIFT"], key="S")
        assert resp.status == ExecutionStatus.COMPLETED
        assert transport.last_command.action == ActionType.KEYBOARD_HOTKEY
        assert transport.last_command.parameters.modifiers == ["CTRL", "SHIFT"]
        assert transport.last_command.parameters.key == "S"


def test_client_mouse_move():
    with tempfile.TemporaryDirectory() as tmpdir:
        db = HistoryDatabase(db_path=Path(tmpdir) / "test.db")
        transport = MockTransport()
        client = PadrioClient(transport=transport, db=db)

        resp = client.mouse_move(dx=50, dy=-30, steps=3)
        assert resp.status == ExecutionStatus.COMPLETED
        assert transport.last_command.action == ActionType.MOUSE_MOVE
        assert transport.last_command.parameters.dx == 50
        assert transport.last_command.parameters.dy == -30
        assert transport.last_command.parameters.steps == 3


def test_client_mouse_abs():
    with tempfile.TemporaryDirectory() as tmpdir:
        db = HistoryDatabase(db_path=Path(tmpdir) / "test.db")
        transport = MockTransport()
        client = PadrioClient(transport=transport, db=db)

        resp = client.mouse_move_abs(x=10000, y=5000)
        assert resp.status == ExecutionStatus.COMPLETED
        assert transport.last_command.action == ActionType.MOUSE_MOVE_ABS
        assert transport.last_command.parameters.x == 10000
        assert transport.last_command.parameters.y == 5000

        resp_click = client.mouse_click_abs(x=12000, y=6000, button="right", click_count=2)
        assert resp_click.status == ExecutionStatus.COMPLETED
        assert transport.last_command.action == ActionType.MOUSE_CLICK_ABS
        assert transport.last_command.parameters.x == 12000
        assert transport.last_command.parameters.y == 6000
        assert transport.last_command.parameters.button == "right"
