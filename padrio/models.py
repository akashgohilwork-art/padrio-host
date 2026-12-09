"""
Pydantic Models conforming to Padrio Protocol padrio/1.0
"""

from enum import Enum
from typing import Optional, List, Dict, Any
from uuid import uuid4
from pydantic import BaseModel, Field, ConfigDict


class ActionType(str, Enum):
    # Keyboard actions
    KEYBOARD_TYPE = "keyboard.type"
    KEYBOARD_PRESS = "keyboard.press"
    KEYBOARD_RELEASE = "keyboard.release"
    KEYBOARD_HOTKEY = "keyboard.hotkey"
    KEYBOARD_RELEASE_ALL = "keyboard.release_all"

    # Mouse actions
    MOUSE_MOVE = "mouse.move"
    MOUSE_MOVE_ABS = "mouse.move_abs"
    MOUSE_CLICK = "mouse.click"
    MOUSE_CLICK_ABS = "mouse.click_abs"
    MOUSE_DOWN = "mouse.down"
    MOUSE_UP = "mouse.up"
    MOUSE_SCROLL = "mouse.scroll"

    # Consumer / Media controls (Report ID 4)
    CONSUMER_PRESS = "consumer.press"

    # Execution control
    SEQUENCE_EXECUTE = "sequence.execute"
    EXECUTION_CANCEL = "execution.cancel"
    EXECUTION_STATUS = "execution.status"

    # System actions
    SYSTEM_STATUS = "system.status"
    SYSTEM_PING = "system.ping"
    SYSTEM_EMERGENCY_STOP = "system.emergency_stop"
    SYSTEM_SET_STATUS = "system.set_status"

    # Approval / Two-Factor Safety Key actions
    APPROVAL_REQUEST = "approval.request"
    APPROVAL_STATUS = "approval.status"

    # Bluetooth management actions
    BLUETOOTH_CONNECT = "bluetooth.connect"
    BLUETOOTH_DISCONNECT = "bluetooth.disconnect"
    BLUETOOTH_REGISTER = "bluetooth.register"


class ExecutionStatus(str, Enum):
    ACCEPTED = "accepted"
    QUEUED = "queued"
    EXECUTING = "executing"
    DISPATCHED = "dispatched"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    UNCERTAIN = "uncertain"


class CommandParameters(BaseModel):
    model_config = ConfigDict(extra="allow")

    # Keyboard parameters
    text: Optional[str] = None
    key: Optional[str] = None
    modifiers: Optional[List[str]] = None
    hold_duration_ms: Optional[int] = Field(default=None, ge=0)
    inter_key_delay_ms: Optional[int] = Field(default=None, ge=0)

    # Mouse parameters
    dx: Optional[int] = Field(default=None, ge=-127, le=127)
    dy: Optional[int] = Field(default=None, ge=-127, le=127)
    x: Optional[int] = Field(default=None, ge=0, le=32767)
    y: Optional[int] = Field(default=None, ge=0, le=32767)
    steps: Optional[int] = Field(default=None, ge=1)
    button: Optional[str] = Field(default=None, pattern="^(left|right|middle)$")
    click_count: Optional[int] = Field(default=None, ge=1, le=3)
    amount: Optional[int] = None
    horizontal: Optional[bool] = False

    # Execution / Sequence
    sequence: Optional[List[Dict[str, Any]]] = None
    abort_on_error: Optional[bool] = True

    # Bluetooth / Consumer parameters
    address: Optional[str] = None
    usage: Optional[str] = None

    # Approval / Status parameters
    summary: Optional[str] = None
    action_preview: Optional[str] = None
    tier: Optional[str] = None
    timeout_sec: Optional[int] = Field(default=None, ge=5, le=45)
    approval_id: Optional[str] = None
    step_label: Optional[str] = None
    progress: Optional[float] = Field(default=None, ge=0.0, le=1.0)


class PadrioCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")

    protocol: str = Field(default="padrio/1.0")
    session_id: Optional[str] = None
    command_id: str = Field(default_factory=lambda: f"cmd-{uuid4().hex[:12]}")
    action: ActionType
    parameters: Optional[CommandParameters] = Field(default_factory=CommandParameters)


class ResponseDetails(BaseModel):
    model_config = ConfigDict(extra="allow")

    characters_dispatched: Optional[int] = None
    execution_duration_ms: Optional[int] = None
    steps_completed: Optional[int] = None
    active_held_keys: Optional[int] = None
    connected_host: Optional[Any] = None
    bluetooth_state: Optional[str] = None
    server_running: Optional[bool] = None
    server_port: Optional[int] = None
    message: Optional[str] = None
    usage: Optional[str] = None
    usage_id: Optional[int] = None
    connected_host_os: Optional[str] = None
    connected_host_mac: Optional[str] = None
    hid_descriptor_version: Optional[int] = None
    paired_descriptor_version: Optional[int] = None
    is_pro: Optional[bool] = None
    flavor: Optional[str] = None
    supports_absolute_digitizer: Optional[bool] = None
    supports_consumer_control: Optional[bool] = None
    workspace_mode: Optional[str] = None
    mcp_enabled: Optional[bool] = None
    required_mode: Optional[str] = None


class PadrioResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    protocol: str = Field(default="padrio/1.0")
    command_id: str
    status: ExecutionStatus
    error: Optional[str] = None
    details: Optional[ResponseDetails] = None
