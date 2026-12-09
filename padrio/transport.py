"""
Low-Level TCP Socket Transport for Padrio Protocol padrio/1.0
"""

import socket
import json
import logging
import time
from typing import Optional, Tuple
from padrio.models import PadrioCommand, PadrioResponse, ExecutionStatus
from padrio.adb import AdbManager

logger = logging.getLogger("padrio.transport")

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
DEFAULT_TIMEOUT = 10.0


class TransportError(Exception):
    pass


class ConnectionTimeoutError(TransportError):
    pass


class ProtocolError(TransportError):
    pass


class PadrioTransport:
    def __init__(
        self,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        timeout: float = DEFAULT_TIMEOUT,
        auto_forward_adb: bool = True,
        adb_manager: Optional[AdbManager] = None
    ):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.auto_forward_adb = auto_forward_adb
        self.adb = adb_manager or AdbManager(port=port)
        self._sock: Optional[socket.socket] = None
        self._buffer = ""

    def connect(self) -> None:
        if self._sock is not None:
            return

        if self.auto_forward_adb:
            self.adb.ensure_forward()

        try:
            sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
            sock.settimeout(self.timeout)
            # Enable TCP Keepalive
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            self._sock = sock
            self._buffer = ""
            logger.debug("Connected to Padrio daemon at %s:%d", self.host, self.port)
        except (ConnectionRefusedError, socket.timeout) as ex:
            if self.auto_forward_adb:
                logger.debug("Connection failed, retrying ADB forward and reconnection...")
                self.adb.ensure_forward()
                time.sleep(0.5)
                try:
                    sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
                    sock.settimeout(self.timeout)
                    self._sock = sock
                    self._buffer = ""
                    return
                except Exception as retry_ex:
                    raise ConnectionTimeoutError(f"Failed to connect to Padrio at {self.host}:{self.port}: {retry_ex}") from retry_ex
            raise ConnectionTimeoutError(f"Failed to connect to Padrio at {self.host}:{self.port}: {ex}") from ex
        except Exception as ex:
            raise TransportError(f"Socket error connecting to {self.host}:{self.port}: {ex}") from ex

    def disconnect(self) -> None:
        if self._sock:
            try:
                self._sock.shutdown(socket.SHUT_RDWR)
            except Exception:
                pass
            finally:
                self._sock.close()
                self._sock = None
                self._buffer = ""

    def __enter__(self) -> "PadrioTransport":
        self.connect()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.disconnect()

    def send_command(self, cmd: PadrioCommand) -> PadrioResponse:
        self.connect()
        assert self._sock is not None

        payload = cmd.model_dump_json(exclude_none=True) + "\n"
        try:
            self._sock.sendall(payload.encode("utf-8"))
        except (socket.error, BrokenPipeError) as ex:
            logger.warning("Socket broken while sending, reconnecting: %s", ex)
            self.disconnect()
            self.connect()
            self._sock.sendall(payload.encode("utf-8"))

        return self._read_response(cmd.command_id)

    def _read_response(self, expected_command_id: str) -> PadrioResponse:
        assert self._sock is not None
        deadline = time.time() + self.timeout

        while time.time() < deadline:
            if "\n" in self._buffer:
                line, self._buffer = self._buffer.split("\n", 1)
                line = line.strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                    resp = PadrioResponse.model_validate(data)
                    if resp.command_id == expected_command_id:
                        return resp
                    else:
                        logger.warning("Received out-of-order response: %s (expected %s)", resp.command_id, expected_command_id)
                except json.JSONDecodeError as ex:
                    raise ProtocolError(f"Received malformed JSON from Padrio daemon: {line}") from ex

            remaining = max(0.1, deadline - time.time())
            self._sock.settimeout(remaining)
            try:
                chunk = self._sock.recv(4096)
                if not chunk:
                    self.disconnect()
                    raise TransportError("Connection closed unexpectedly by Padrio daemon.")
                self._buffer += chunk.decode("utf-8", errors="replace")
            except socket.timeout:
                break

        # If timeout reached, return UNCERTAIN status receipt per AGENTS.md rule
        return PadrioResponse(
            protocol="padrio/1.0",
            command_id=expected_command_id,
            status=ExecutionStatus.UNCERTAIN,
            error=f"Command execution timed out after {self.timeout}s without daemon acknowledgement"
        )
