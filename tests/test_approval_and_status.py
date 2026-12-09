import pytest
from unittest.mock import MagicMock

from padrio.client import PadrioClient
from padrio.database import HistoryDatabase
from padrio.models import PadrioResponse, ExecutionStatus
from padrio.mcp_server import padrio_request_approval, padrio_set_status


def _make_client_with_responses(tmp_path, responses):
    transport = MagicMock()
    transport.send_command.side_effect = responses
    db = HistoryDatabase(db_path=tmp_path / "history.db")
    return PadrioClient(transport=transport, db=db)


def test_request_approval_polls_until_approved(monkeypatch, tmp_path):
    monkeypatch.setattr("time.sleep", lambda _s: None)
    client = _make_client_with_responses(
        tmp_path,
        [
            PadrioResponse(
                protocol="padrio/1.0",
                command_id="cmd-1",
                status=ExecutionStatus.ACCEPTED,
                details={"approval_id": "apr-123", "decision": "pending"},
            ),
            PadrioResponse(
                protocol="padrio/1.0",
                command_id="cmd-2",
                status=ExecutionStatus.COMPLETED,
                details={"approval_id": "apr-123", "decision": "pending"},
            ),
            PadrioResponse(
                protocol="padrio/1.0",
                command_id="cmd-3",
                status=ExecutionStatus.COMPLETED,
                details={"approval_id": "apr-123", "decision": "approved"},
            ),
        ],
    )

    res = client.request_approval("Delete old log", timeout_sec=10, poll_interval_sec=0.4)
    assert res["approved"] is True
    assert res["decision"] == "approved"
    assert res["approval_id"] == "apr-123"


def test_request_approval_fails_closed_on_deny_or_socket_error(monkeypatch, tmp_path):
    monkeypatch.setattr("time.sleep", lambda _s: None)
    client = _make_client_with_responses(
        tmp_path,
        [
            PadrioResponse(
                protocol="padrio/1.0",
                command_id="cmd-1",
                status=ExecutionStatus.ACCEPTED,
                details={"approval_id": "apr-999", "decision": "pending"},
            ),
            RuntimeError("Socket dropped"),
        ],
    )

    res = client.request_approval("Submit checkout", timeout_sec=10, poll_interval_sec=0.4)
    assert res["approved"] is False
    assert res["decision"] == "denied"


def test_set_status_and_mcp_tools(monkeypatch, tmp_path):
    client = _make_client_with_responses(
        tmp_path,
        [
            PadrioResponse(
                protocol="padrio/1.0",
                command_id="cmd-s1",
                status=ExecutionStatus.COMPLETED,
                details={"step_label": "Opening browser"},
            ),
            PadrioResponse(
                protocol="padrio/1.0",
                command_id="cmd-a1",
                status=ExecutionStatus.ACCEPTED,
                details={"approval_id": "apr-777", "decision": "pending"},
            ),
            PadrioResponse(
                protocol="padrio/1.0",
                command_id="cmd-a2",
                status=ExecutionStatus.COMPLETED,
                details={"approval_id": "apr-777", "decision": "denied"},
            ),
        ],
    )
    monkeypatch.setattr("time.sleep", lambda _s: None)
    monkeypatch.setattr("padrio.mcp_server.get_client", lambda: client)

    status_out = padrio_set_status(step_label="Opening browser", progress=0.5)
    assert status_out["status"] == "completed"
    assert status_out["details"]["step_label"] == "Opening browser"

    approval_out = padrio_request_approval(summary="Send email", action_preview="Click Send")
    assert approval_out["approved"] is False
    assert approval_out["decision"] == "denied"
