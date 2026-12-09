"""
SQLite Audit and Command History Store for Padrio
"""

import sqlite3
import json
from pathlib import Path
from datetime import datetime, timezone
from typing import List, Dict, Any, Optional
from padrio.models import PadrioCommand, PadrioResponse


DEFAULT_DB_PATH = Path.home() / ".padrio" / "history.db"


class HistoryDatabase:
    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = db_path or DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _init_db(self) -> None:
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS command_audit (
                    command_id TEXT PRIMARY KEY,
                    session_id TEXT,
                    action TEXT NOT NULL,
                    parameters_json TEXT,
                    created_at TEXT NOT NULL,
                    status TEXT NOT NULL,
                    error TEXT,
                    details_json TEXT,
                    completed_at TEXT,
                    duration_ms INTEGER
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_audit_created ON command_audit(created_at DESC)
            """)
            conn.commit()
        finally:
            conn.close()

    def record_command(self, cmd: PadrioCommand) -> None:
        now = datetime.now(timezone.utc).isoformat()
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.execute("""
                INSERT OR REPLACE INTO command_audit (
                    command_id, session_id, action, parameters_json, created_at, status
                ) VALUES (?, ?, ?, ?, ?, ?)
            """, (
                cmd.command_id,
                cmd.session_id,
                cmd.action.value,
                json.dumps(cmd.parameters.model_dump() if cmd.parameters else {}),
                now,
                "queued"
            ))
            conn.commit()
        finally:
            conn.close()

    def update_receipt(self, resp: PadrioResponse, duration_ms: Optional[int] = None) -> None:
        now = datetime.now(timezone.utc).isoformat()
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.execute("""
                UPDATE command_audit
                SET status = ?,
                    error = ?,
                    details_json = ?,
                    completed_at = ?,
                    duration_ms = ?
                WHERE command_id = ?
            """, (
                resp.status.value,
                resp.error,
                json.dumps(resp.details.model_dump() if resp.details else {}),
                now,
                duration_ms,
                resp.command_id
            ))
            conn.commit()
        finally:
            conn.close()

    def get_recent(self, limit: int = 20) -> List[Dict[str, Any]]:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        try:
            cursor = conn.execute("""
                SELECT command_id, session_id, action, parameters_json, created_at,
                       status, error, details_json, duration_ms
                FROM command_audit
                ORDER BY created_at DESC
                LIMIT ?
            """, (limit,))
            rows = cursor.fetchall()
            return [dict(row) for row in rows]
        finally:
            conn.close()
