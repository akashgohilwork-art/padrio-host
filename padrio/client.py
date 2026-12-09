"""
High-Level Padrio Client for Python Applications and AI Agents
"""

import time
import logging
from typing import List, Dict, Any, Optional
from padrio.models import (
    PadrioCommand,
    PadrioResponse,
    ActionType,
    ExecutionStatus,
    CommandParameters,
)
from padrio.transport import PadrioTransport
from padrio.database import HistoryDatabase

logger = logging.getLogger("padrio.client")


class PadrioClient:
    def __init__(
        self,
        transport: Optional[PadrioTransport] = None,
        db: Optional[HistoryDatabase] = None,
        session_id: Optional[str] = None,
        hud=None,
    ):
        self.transport = transport or PadrioTransport()
        self.db = db or HistoryDatabase()
        self.session_id = session_id or "default-session"
        self.hud = hud

    def execute(self, cmd: PadrioCommand) -> PadrioResponse:
        cmd.session_id = self.session_id
        self.db.record_command(cmd)

        try:
            from padrio.hud import get_hud_manager
            hud_mgr = self.hud or get_hud_manager()
            hud_mgr.notify_command(cmd)
        except Exception:
            pass

        t0 = time.perf_counter()
        try:
            resp = self.transport.send_command(cmd)
        except Exception as ex:
            resp = PadrioResponse(
                protocol="padrio/1.0",
                command_id=cmd.command_id,
                status=ExecutionStatus.FAILED,
                error=str(ex)
            )

        duration_ms = int((time.perf_counter() - t0) * 1000)
        self.db.update_receipt(resp, duration_ms=duration_ms)
        return resp

    # --- System & Status ---

    def status(self) -> PadrioResponse:
        cmd = PadrioCommand(action=ActionType.SYSTEM_STATUS)
        return self.execute(cmd)

    def ping(self) -> PadrioResponse:
        cmd = PadrioCommand(action=ActionType.SYSTEM_PING)
        return self.execute(cmd)

    def emergency_stop(self) -> PadrioResponse:
        cmd = PadrioCommand(action=ActionType.SYSTEM_EMERGENCY_STOP)
        return self.execute(cmd)

    def set_status(self, step_label: str, progress: Optional[float] = None) -> PadrioResponse:
        clamped_progress = max(0.0, min(1.0, float(progress))) if progress is not None else None
        params = CommandParameters(step_label=step_label, progress=clamped_progress)
        cmd = PadrioCommand(action=ActionType.SYSTEM_SET_STATUS, parameters=params)
        return self.execute(cmd)

    def request_approval(
        self,
        summary: str,
        action_preview: str = "",
        tier: str = "level_3",
        timeout_sec: int = 45,
        poll_interval_sec: float = 0.4,
    ) -> Dict[str, Any]:
        clamped_timeout = max(5, min(45, int(timeout_sec)))
        req_params = CommandParameters(
            summary=summary,
            action_preview=action_preview,
            tier=tier,
            timeout_sec=clamped_timeout,
        )
        req_cmd = PadrioCommand(action=ActionType.APPROVAL_REQUEST, parameters=req_params)
        init_resp = self.execute(req_cmd)
        if init_resp.status in (ExecutionStatus.FAILED, ExecutionStatus.CANCELLED):
            return {
                "decision": "denied",
                "approved": False,
                "error": init_resp.error or "Approval request rejected by phone bridge.",
            }

        details_dict = init_resp.details.model_dump() if init_resp.details else {}
        approval_id = details_dict.get("approval_id") or ""
        if not approval_id:
            return {
                "decision": "expired",
                "approved": False,
                "error": "Phone bridge did not return an approval_id.",
            }

        deadline = time.monotonic() + clamped_timeout + 2.0
        while time.monotonic() < deadline:
            time.sleep(max(0.05, poll_interval_sec))
            status_cmd = PadrioCommand(
                action=ActionType.APPROVAL_STATUS,
                parameters=CommandParameters(approval_id=approval_id),
            )
            status_resp = self.execute(status_cmd)
            if status_resp.status == ExecutionStatus.FAILED:
                # Fail closed on socket error or mode switch
                return {
                    "approval_id": approval_id,
                    "decision": "denied",
                    "approved": False,
                    "error": status_resp.error or "Approval poll failed; failing closed.",
                }
            status_dict = status_resp.details.model_dump() if status_resp.details else {}
            decision = status_dict.get("decision") or "expired"
            if decision in ("approved", "denied", "expired"):
                return {
                    "approval_id": approval_id,
                    "decision": decision,
                    "approved": decision == "approved",
                }

        return {
            "approval_id": approval_id,
            "decision": "expired",
            "approved": False,
            "error": "Timed out waiting for phone or watch confirmation.",
        }

    # --- Keyboard ---

    def type_text(self, text: str, inter_key_delay_ms: int = 15) -> PadrioResponse:
        params = CommandParameters(text=text, inter_key_delay_ms=inter_key_delay_ms)
        cmd = PadrioCommand(action=ActionType.KEYBOARD_TYPE, parameters=params)
        return self.execute(cmd)

    def press_key(self, key: str, hold_duration_ms: int = 50) -> PadrioResponse:
        params = CommandParameters(key=key, hold_duration_ms=hold_duration_ms)
        cmd = PadrioCommand(action=ActionType.KEYBOARD_PRESS, parameters=params)
        return self.execute(cmd)

    def hotkey(self, modifiers: List[str], key: str) -> PadrioResponse:
        params = CommandParameters(modifiers=modifiers, key=key)
        cmd = PadrioCommand(action=ActionType.KEYBOARD_HOTKEY, parameters=params)
        return self.execute(cmd)

    def release_all(self) -> PadrioResponse:
        cmd = PadrioCommand(action=ActionType.KEYBOARD_RELEASE_ALL)
        return self.execute(cmd)

    # --- Mouse ---

    def mouse_move(self, dx: int, dy: int, steps: int = 1) -> PadrioResponse:
        params = CommandParameters(dx=dx, dy=dy, steps=steps)
        cmd = PadrioCommand(action=ActionType.MOUSE_MOVE, parameters=params)
        return self.execute(cmd)

    def mouse_click(self, button: str = "left", click_count: int = 1) -> PadrioResponse:
        params = CommandParameters(button=button, click_count=click_count)
        cmd = PadrioCommand(action=ActionType.MOUSE_CLICK, parameters=params)
        return self.execute(cmd)

    def mouse_down(self, button: str = "left") -> PadrioResponse:
        params = CommandParameters(button=button)
        cmd = PadrioCommand(action=ActionType.MOUSE_DOWN, parameters=params)
        return self.execute(cmd)

    def mouse_up(self, button: str = "left") -> PadrioResponse:
        params = CommandParameters(button=button)
        cmd = PadrioCommand(action=ActionType.MOUSE_UP, parameters=params)
        return self.execute(cmd)

    def mouse_scroll(self, amount: int, horizontal: bool = False) -> PadrioResponse:
        params = CommandParameters(amount=amount, horizontal=horizontal)
        cmd = PadrioCommand(action=ActionType.MOUSE_SCROLL, parameters=params)
        return self.execute(cmd)

    def mouse_move_abs(self, x: int, y: int) -> PadrioResponse:
        """
        Moves pointer directly to absolute screen coordinates (0..32767).
        Eliminates non-linear mouse acceleration and hunting loops.
        """
        params = CommandParameters(x=x, y=y)
        cmd = PadrioCommand(action=ActionType.MOUSE_MOVE_ABS, parameters=params)
        return self.execute(cmd)

    def mouse_click_abs(self, x: int, y: int, button: str = "left", click_count: int = 1) -> PadrioResponse:
        """
        Performs a single-shot click at absolute screen coordinates (0..32767).
        """
        params = CommandParameters(x=x, y=y, button=button, click_count=click_count)
        cmd = PadrioCommand(action=ActionType.MOUSE_CLICK_ABS, parameters=params)
        return self.execute(cmd)

    # --- Kinematic & Anti-Detection Methods ---

    def type_human(self, text: str, target_wpm: float = 60.0) -> PadrioResponse:
        """
        Types text with biological human cadence (log-normal flight times and variable dwell times).
        """
        from padrio.kinematics import get_human_keystroke_cadence
        cadence = get_human_keystroke_cadence(text, target_wpm=target_wpm)
        seq = []
        for char, hold_ms, delay_ms in cadence:
            seq.append({
                "action": ActionType.KEYBOARD_TYPE.value,
                "parameters": {
                    "text": char,
                    "inter_key_delay_ms": delay_ms
                }
            })
        return self.execute_sequence(seq)

    def mouse_move_human(self, dx: int, dy: int, steps: int = 20, deviation: float = 0.25) -> PadrioResponse:
        """
        Moves the mouse pointer following a biological cubic Bézier curve with subtle tremor.
        """
        from padrio.kinematics import generate_bezier_mouse_path
        path = generate_bezier_mouse_path(dx, dy, steps=steps, deviation=deviation)
        seq = []
        for step_dx, step_dy in path:
            seq.append({
                "action": ActionType.MOUSE_MOVE.value,
                "parameters": {
                    "dx": step_dx,
                    "dy": step_dy,
                    "steps": 1
                }
            })
        return self.execute_sequence(seq)

    def mouse_click_human(self, button: str = "left", click_count: int = 1) -> PadrioResponse:
        """
        Performs mouse clicks with biological human down-up dwell timing.
        """
        from padrio.kinematics import get_human_click_params
        params_list = get_human_click_params(click_count)
        seq = []
        for hold_ms, post_delay_ms in params_list:
            seq.append({
                "action": ActionType.MOUSE_DOWN.value,
                "parameters": {"button": button}
            })
            seq.append({
                "action": ActionType.MOUSE_UP.value,
                "parameters": {"button": button}
            })
        return self.execute_sequence(seq)

    # --- Sequences ---

    def execute_sequence(self, sequence: List[Dict[str, Any]], abort_on_error: bool = True) -> PadrioResponse:
        params = CommandParameters(sequence=sequence, abort_on_error=abort_on_error)
        cmd = PadrioCommand(action=ActionType.SEQUENCE_EXECUTE, parameters=params)
        return self.execute(cmd)

    # --- Bluetooth Profile Management ---

    def bluetooth_connect(self, address: str) -> PadrioResponse:
        params = CommandParameters(address=address)
        cmd = PadrioCommand(action=ActionType.BLUETOOTH_CONNECT, parameters=params)
        return self.execute(cmd)

    def bluetooth_disconnect(self) -> PadrioResponse:
        cmd = PadrioCommand(action=ActionType.BLUETOOTH_DISCONNECT)
        return self.execute(cmd)

    def bluetooth_register(self) -> PadrioResponse:
        cmd = PadrioCommand(action=ActionType.BLUETOOTH_REGISTER)
        return self.execute(cmd)

    # --- Consumer / Media Controls (Report ID 4) ---

    def consumer_press(self, usage: str) -> PadrioResponse:
        params = CommandParameters(usage=usage)
        cmd = PadrioCommand(action=ActionType.CONSUMER_PRESS, parameters=params)
        return self.execute(cmd)
