"""
Unit tests for SQLite audit store
"""

import tempfile
from pathlib import Path
from padrio.models import PadrioCommand, PadrioResponse, ActionType, ExecutionStatus, ResponseDetails
from padrio.database import HistoryDatabase


def test_record_and_update():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test_history.db"
        db = HistoryDatabase(db_path=db_path)

        cmd = PadrioCommand(
            command_id="cmd-db-test-1",
            session_id="session-42",
            action=ActionType.SYSTEM_PING
        )
        db.record_command(cmd)

        recent = db.get_recent(limit=5)
        assert len(recent) == 1
        assert recent[0]["command_id"] == "cmd-db-test-1"
        assert recent[0]["status"] == "queued"

        resp = PadrioResponse(
            command_id="cmd-db-test-1",
            status=ExecutionStatus.COMPLETED,
            details=ResponseDetails(message="pong")
        )
        db.update_receipt(resp, duration_ms=12)

        updated = db.get_recent(limit=5)
        assert len(updated) == 1
        assert updated[0]["status"] == "completed"
        assert updated[0]["duration_ms"] == 12
        assert "pong" in updated[0]["details_json"]
