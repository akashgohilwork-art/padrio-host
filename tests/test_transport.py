import json
import socket
from unittest.mock import MagicMock, patch

import pytest

from padrio.models import PadrioCommand, ExecutionStatus
from padrio.transport import (
    PadrioTransport,
    ConnectionTimeoutError,
    ProtocolError,
    TransportError,
)


def _sample_cmd(cmd_id: str = "cmd-1") -> PadrioCommand:
    return PadrioCommand(command_id=cmd_id, action="system.ping", parameters={})


def test_send_command_parses_fragmented_json_response():
    mock_adb = MagicMock()
    mock_adb.ensure_forward.return_value = True

    resp_line = json.dumps({
        "protocol": "padrio/1.0",
        "command_id": "cmd-1",
        "status": "completed",
        "details": {"message": "pong"},
    }) + "\n"

    fake_sock = MagicMock()
    # Split response across two recv chunks and ignore an out-of-order stale frame first
    stale_line = json.dumps({"protocol": "padrio/1.0", "command_id": "old", "status": "completed"}) + "\n"
    fake_sock.recv.side_effect = [
        (stale_line + resp_line[:18]).encode("utf-8"),
        resp_line[18:].encode("utf-8"),
    ]

    with patch("socket.create_connection", return_value=fake_sock):
        transport = PadrioTransport(adb_manager=mock_adb, auto_forward_adb=True, timeout=2.0)
        with transport:
            resp = transport.send_command(_sample_cmd("cmd-1"))

    assert resp.status == ExecutionStatus.COMPLETED
    assert resp.command_id == "cmd-1"
    mock_adb.ensure_forward.assert_called_once()
    fake_sock.shutdown.assert_called_once()


def test_send_command_reconnects_on_broken_pipe():
    mock_adb = MagicMock()
    mock_adb.ensure_forward.return_value = False

    sock1 = MagicMock()
    sock1.sendall.side_effect = BrokenPipeError("broken pipe")

    sock2 = MagicMock()
    sock2.recv.return_value = (
        json.dumps({"protocol": "padrio/1.0", "command_id": "cmd-2", "status": "completed"}) + "\n"
    ).encode("utf-8")

    with patch("socket.create_connection", side_effect=[sock1, sock2]):
        transport = PadrioTransport(adb_manager=mock_adb, auto_forward_adb=False, timeout=2.0)
        resp = transport.send_command(_sample_cmd("cmd-2"))

    assert resp.status == ExecutionStatus.COMPLETED
    assert sock2.sendall.call_count == 1
    transport.disconnect()


def test_read_response_returns_uncertain_on_timeout():
    mock_adb = MagicMock()
    fake_sock = MagicMock()
    fake_sock.recv.side_effect = socket.timeout("timed out")

    with patch("socket.create_connection", return_value=fake_sock):
        transport = PadrioTransport(adb_manager=mock_adb, auto_forward_adb=False, timeout=0.3)
        resp = transport.send_command(_sample_cmd("cmd-timeout"))

    assert resp.status == ExecutionStatus.UNCERTAIN
    assert resp.command_id == "cmd-timeout"
    assert "timed out" in (resp.error or "")
    transport.disconnect()


def test_malformed_json_and_unexpected_eof_raise_clean_errors():
    mock_adb = MagicMock()
    bad_sock = MagicMock()
    bad_sock.recv.return_value = b"{not-json}\n"

    with patch("socket.create_connection", return_value=bad_sock):
        transport = PadrioTransport(adb_manager=mock_adb, auto_forward_adb=False, timeout=1.0)
        with pytest.raises(ProtocolError):
            transport.send_command(_sample_cmd("cmd-bad"))
        transport.disconnect()

    eof_sock = MagicMock()
    eof_sock.recv.return_value = b""
    with patch("socket.create_connection", return_value=eof_sock):
        transport = PadrioTransport(adb_manager=mock_adb, auto_forward_adb=False, timeout=1.0)
        with pytest.raises(TransportError):
            transport.send_command(_sample_cmd("cmd-eof"))


def test_connect_timeout_when_daemon_unreachable():
    mock_adb = MagicMock()
    with patch("socket.create_connection", side_effect=ConnectionRefusedError("refused")):
        transport = PadrioTransport(adb_manager=mock_adb, auto_forward_adb=False, timeout=0.2)
        with pytest.raises(ConnectionTimeoutError):
            transport.connect()
