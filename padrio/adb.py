"""
ADB Integration and Device Management for Padrio
"""

import os
import subprocess
import re
import logging
from typing import List, Optional, Tuple, Dict

logger = logging.getLogger("padrio.adb")

DEFAULT_PORT = 8765


def resolve_adb_binary() -> str:
    """Finds modern Google Platform-Tools adb.exe to avoid legacy 2016 adb conflicts."""
    local_appdata = os.environ.get("LOCALAPPDATA", "")
    candidates = [
        os.path.join(local_appdata, "Android", "Sdk", "platform-tools", "adb.exe"),
        os.path.join(local_appdata, "Microsoft", "WinGet", "Packages", "Google.PlatformTools_Microsoft.Winget.Source_8wekyb3d8bbwe", "platform-tools", "adb.exe"),
    ]
    for c in candidates:
        if os.path.exists(c):
            return c
    return "adb"


class AdbDevice:
    def __init__(self, serial: str, state: str, model: str = "", product: str = ""):
        self.serial = serial
        self.state = state
        self.model = model
        self.product = product

    def __repr__(self) -> str:
        return f"AdbDevice(serial='{self.serial}', state='{self.state}', model='{self.model}')"


class AdbManager:
    def __init__(self, target_serial: Optional[str] = None, port: int = DEFAULT_PORT):
        env_serial = os.environ.get("PADRIO_DEVICE", "").strip()
        self.target_serial = (target_serial.strip() if target_serial else "") or env_serial or None
        self.port = port
        self.adb_bin = resolve_adb_binary()

    def run_adb(self, args: List[str], timeout: int = 10) -> Tuple[int, str, str]:
        cmd = [self.adb_bin] + args
        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False
            )
            return res.returncode, res.stdout, res.stderr
        except subprocess.TimeoutExpired:
            logger.error("ADB command timed out: %s", " ".join(cmd))
            return -1, "", "Command timed out"
        except FileNotFoundError:
            logger.error("ADB executable not found in PATH")
            return -1, "", "ADB not found"

    def list_devices(self) -> List[AdbDevice]:
        code, stdout, stderr = self.run_adb(["devices", "-l"])
        if code != 0:
            logger.warning("Failed to list ADB devices: %s", stderr)
            return []

        devices = []
        for line in stdout.strip().splitlines()[1:]:
            line = line.strip()
            if not line or line.startswith("*"):
                continue
            parts = line.split()
            if len(parts) >= 2:
                serial = parts[0]
                state = parts[1]
                model = ""
                product = ""
                for prop in parts[2:]:
                    if prop.startswith("model:"):
                        model = prop.split(":", 1)[1]
                    elif prop.startswith("product:"):
                        product = prop.split(":", 1)[1]
                devices.append(AdbDevice(serial, state, model, product))
        return devices

    def discover_target(self) -> Optional[AdbDevice]:
        devices = self.list_devices()
        if not devices:
            return None

        # 1. Check if explicit target (CLI flag or PADRIO_DEVICE) was specified
        if self.target_serial:
            for dev in devices:
                if (dev.serial == self.target_serial or self.target_serial in (dev.model, dev.product)) and dev.state == "device":
                    return dev

        # 2. Prefer USB-attached authorized devices over wireless TCP serials when no target was pinned
        authorized = [d for d in devices if d.state == "device"]
        if not authorized:
            return None
        usb_devices = [d for d in authorized if ":" not in d.serial]
        if usb_devices:
            return usb_devices[0]
        return authorized[0]

    def ensure_forward(self, video_port: int = 8080) -> bool:
        target = self.discover_target()
        if not target:
            logger.error("No authorized Android device found for ADB forwarding.")
            return False

        serial_args = ["-s", target.serial]
        code, stdout, _ = self.run_adb(serial_args + ["forward", "--list"])
        stdout_str = stdout if code == 0 else ""

        # 1. Forward command socket (e.g. 8765)
        expected_cmd = f"tcp:{self.port} tcp:{self.port}"
        if expected_cmd not in stdout_str:
            c1, _, err1 = self.run_adb(serial_args + ["forward", f"tcp:{self.port}", f"tcp:{self.port}"])
            if c1 == 0:
                logger.info("Successfully forwarded tcp:%d to target %s", self.port, target.serial)
            else:
                logger.error("Failed to forward port %d on %s: %s", self.port, target.serial, err1)
                return False

        # 2. Forward video stream socket (e.g. 8080)
        expected_vid = f"tcp:{video_port} tcp:{video_port}"
        if expected_vid not in stdout_str:
            c2, _, err2 = self.run_adb(serial_args + ["forward", f"tcp:{video_port}", f"tcp:{video_port}"])
            if c2 == 0:
                logger.info("Successfully forwarded tcp:%d (Camera MJPEG) to target %s", video_port, target.serial)
            else:
                logger.warning("Could not forward camera stream port %d: %s", video_port, err2)

        return True

    def remove_forward(self, video_port: int = 8080) -> None:
        target = self.discover_target()
        serial_args = ["-s", target.serial] if target else []
        self.run_adb(serial_args + ["forward", "--remove", f"tcp:{self.port}"])
        self.run_adb(serial_args + ["forward", "--remove", f"tcp:{video_port}"])
