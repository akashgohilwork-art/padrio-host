import subprocess
from unittest.mock import MagicMock, patch

from padrio.adb import AdbDevice, AdbManager


def test_list_devices_parses_models_products_and_states():
    mgr = AdbManager()
    sample_output = (
        "List of devices attached\n"
        "* daemon started successfully\n"
        "e6090f4e               device product:dumpling model:ONEPLUS_A5010 device:OnePlus5T transport_id:2\n"
        "192.168.0.111:5555     offline\n"
    )
    with patch.object(mgr, "run_adb", return_value=(0, sample_output, "")):
        devices = mgr.list_devices()

    assert len(devices) == 2
    assert devices[0].serial == "e6090f4e"
    assert devices[0].state == "device"
    assert devices[0].model == "ONEPLUS_A5010"
    assert devices[0].product == "dumpling"
    assert devices[1].state == "offline"


def test_discover_target_prioritizes_explicit_env_and_usb(monkeypatch):
    monkeypatch.delenv("PADRIO_DEVICE", raising=False)
    mgr = AdbManager(target_serial="192.168.0.111:5555")
    devs = [
        AdbDevice("usb-phone-1", "device", model="Pixel_9", product="tokay"),
        AdbDevice("192.168.0.111:5555", "device"),
    ]
    with patch.object(mgr, "list_devices", return_value=devs):
        chosen = mgr.discover_target()
    assert chosen is not None
    assert chosen.serial == "192.168.0.111:5555"

    # PADRIO_DEVICE env var selects target without hardcoded serial lists
    monkeypatch.setenv("PADRIO_DEVICE", "tokay")
    mgr_env = AdbManager()
    with patch.object(mgr_env, "list_devices", return_value=devs):
        chosen_env = mgr_env.discover_target()
    assert chosen_env is not None
    assert chosen_env.serial == "usb-phone-1"

    # Without explicit target, USB device takes priority over TCP ADB device
    monkeypatch.delenv("PADRIO_DEVICE", raising=False)
    mgr_auto = AdbManager()
    mixed = [AdbDevice("10.0.0.5:5555", "device"), AdbDevice("usb-generic", "device")]
    with patch.object(mgr_auto, "list_devices", return_value=mixed):
        chosen_auto = mgr_auto.discover_target()
    assert chosen_auto is not None
    assert chosen_auto.serial == "usb-generic"


def test_ensure_forward_sets_cmd_and_video_ports_when_missing():
    mgr = AdbManager(target_serial="e6090f4e", port=8765)
    target = AdbDevice("e6090f4e", "device")

    with patch.object(mgr, "discover_target", return_value=target), \
         patch.object(mgr, "run_adb", side_effect=[
             (0, "", ""),   # forward --list
             (0, "", ""),   # forward tcp:8765
             (0, "", ""),   # forward tcp:8080
         ]) as mock_run:
        ok = mgr.ensure_forward(video_port=8080)

    assert ok is True
    assert mock_run.call_count == 3


def test_run_adb_handles_timeout_and_missing_binary():
    mgr = AdbManager()
    with patch("subprocess.run", side_effect=subprocess.TimeoutExpired(cmd="adb", timeout=1)):
        code, _, err = mgr.run_adb(["devices"], timeout=1)
    assert code == -1
    assert "timed out" in err.lower()

    with patch("subprocess.run", side_effect=FileNotFoundError("no adb")):
        code2, _, err2 = mgr.run_adb(["devices"])
    assert code2 == -1
    assert "not found" in err2.lower()
