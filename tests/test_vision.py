"""
Tests for Padrio Vision Subsystem (Phone Camera, Capture Card, and Desktop Fallback)
"""

import os
import tempfile
import pytest
import numpy as np
from PIL import Image

from padrio.vision.base import FrameData
from padrio.vision.perspective import PerspectiveCalibrator
from padrio.vision.desktop import DesktopVisionSource
from padrio.vision.manager import VisionManager


def test_frame_data_serialization():
    # Create synthetic RGB image (100x100)
    img_np = np.zeros((100, 100, 3), dtype=np.uint8)
    img_np[:, :] = [255, 0, 0]  # Red square

    frame = FrameData(
        image_np=img_np,
        width=100,
        height=100,
        source_name="test_source"
    )

    pil_img = frame.to_pil()
    assert isinstance(pil_img, Image.Image)
    assert pil_img.size == (100, 100)

    b64 = frame.to_base64_jpeg()
    assert isinstance(b64, str)
    assert len(b64) > 50

    with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tmp:
        tmp_path = tmp.name

    try:
        saved_path = frame.save(tmp_path)
        assert os.path.exists(saved_path)
        assert os.path.getsize(saved_path) > 0
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


def test_perspective_calibrator():
    calibrator = PerspectiveCalibrator(target_resolution=(1920, 1080))
    assert not calibrator.is_calibrated

    # Set 4 corners
    corners = [(100.0, 100.0), (900.0, 120.0), (920.0, 600.0), (80.0, 580.0)]
    calibrator.set_corners(corners)
    assert calibrator.is_calibrated
    assert calibrator.matrix is not None
    assert calibrator.inverse_matrix is not None

    # Test coordinate mapping: center of corners should map to roughly (0.5, 0.5)
    center_u = (100.0 + 900.0 + 920.0 + 80.0) / 4.0
    center_v = (100.0 + 120.0 + 600.0 + 580.0) / 4.0

    norm_x, norm_y = calibrator.camera_to_screen(center_u, center_v)
    assert 0.45 <= norm_x <= 0.55
    assert 0.45 <= norm_y <= 0.55

    # Inverse mapping check
    u, v = calibrator.screen_to_camera(norm_x, norm_y)
    assert abs(u - center_u) < 5.0
    assert abs(v - center_v) < 5.0


def test_desktop_vision_source():
    src = DesktopVisionSource()
    assert src.is_available()
    assert src.name == "desktop"

    # Full virtual desktop grab
    frame_full = src.capture_full()
    assert frame_full is not None
    assert frame_full.width > 0
    assert frame_full.height > 0
    assert frame_full.source_name == "desktop"

    # Primary monitor grab
    frame_pri = src.capture_primary()
    assert frame_pri is not None
    assert frame_pri.width > 0
    assert frame_pri.height > 0

    # ROI grab (e.g. 100x100 at 0, 0)
    frame_roi = src.capture_roi(0, 0, 100, 100)
    assert frame_roi is not None
    assert frame_roi.width == 100
    assert frame_roi.height == 100


def test_desktop_helpers():
    from padrio.vision import (
        list_desktop_windows,
        check_session_state,
        screen_to_digitizer_coords,
        detect_blackout
    )

    # 1. Session state probe
    state = check_session_state()
    assert "status" in state
    assert "is_interactive" in state

    # 2. Window list
    wins = list_desktop_windows()
    assert isinstance(wins, list)
    # Each window should have proper dict keys
    for w in wins[:3]:
        assert "hwnd" in w
        assert "title" in w
        assert "width" in w

    # 3. Blackout detection
    black_img = np.zeros((50, 50, 3), dtype=np.uint8)
    assert detect_blackout(black_img) is True

    white_img = np.ones((50, 50, 3), dtype=np.uint8) * 255
    assert detect_blackout(white_img) is False

    # 4. Coordinate translation to digitizer
    from padrio.vision.base import FrameData
    test_frame = FrameData(
        image_np=white_img,
        width=50,
        height=50,
        source_name="desktop",
        metadata={"bounds": (0, 0, 50, 50)}
    )
    norm_x, norm_y = screen_to_digitizer_coords(25, 25, test_frame)
    assert 0.0 <= norm_x <= 1.0
    assert 0.0 <= norm_y <= 1.0


def test_vision_manager():
    vm = VisionManager(preferred_source="desktop")
    assert vm.preferred_source == "desktop"

    active = vm.get_active_source()
    assert active.name == "desktop"

    status = vm.get_status()
    assert status["active_source"] == "desktop"
    assert "sources" in status
    assert "webcam" in status["sources"]
    assert "capture_card" in status["sources"]

    # Test setting source to webcam
    assert vm.set_source("webcam")
    assert vm.preferred_source == "webcam"

    # Reset to desktop
    assert vm.set_source("desktop")

    frame = vm.capture_frame()
    assert frame is not None
    assert frame.width > 0

    with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tmp:
        tmp_path = tmp.name

    try:
        saved = vm.save_screenshot(tmp_path)
        assert os.path.samefile(saved, tmp_path)
        assert os.path.exists(tmp_path)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


def test_webcam_vision_source_metadata():
    from padrio.vision import WebcamVisionSource
    with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tmp:
        cal_path = tmp.name

    try:
        calibrator = PerspectiveCalibrator(calibration_file=cal_path)
        cam = WebcamVisionSource(device_index=99, calibrator=calibrator)
        assert cam.name == "webcam"
        assert cam.device_index == 99

        # Explicit 4-corner calibration should work on external webcam
        corners = [(10.0, 10.0), (630.0, 10.0), (630.0, 470.0), (10.0, 470.0)]
        assert cam.calibrate(corners=corners) is True
        status = cam.get_status()
        assert status["source"] == "webcam"
        assert status["device_index"] == 99
        assert status["is_calibrated"] is True
        assert status["corners"] is not None
    finally:
        if os.path.exists(cal_path):
            os.remove(cal_path)


def test_uvc_reconnect_recovery_and_auto_priority(monkeypatch):
    from unittest.mock import MagicMock
    from padrio.vision import CaptureCardVisionSource

    # Mock stale capture returning failure once, then clean BGR frame after release + reconnect
    mock_cap_bad = MagicMock()
    mock_cap_bad.isOpened.return_value = True
    mock_cap_bad.grab.return_value = True
    mock_cap_bad.read.return_value = (False, None)

    valid_bgr = np.full((120, 160, 3), 200, dtype=np.uint8)
    mock_cap_good = MagicMock()
    mock_cap_good.isOpened.return_value = True
    mock_cap_good.grab.return_value = True
    mock_cap_good.read.return_value = (True, valid_bgr)

    created_caps = [mock_cap_bad, mock_cap_good]
    monkeypatch.setattr("cv2.VideoCapture", lambda *args, **kwargs: created_caps.pop(0))

    src = CaptureCardVisionSource(device_index=1)
    frame = src.capture()
    assert frame is not None
    assert frame.width == 160
    assert frame.height == 120
    assert mock_cap_bad.release.called

    # Verify auto priority checks capture_card -> webcam -> desktop (skipping phone_camera)
    vm = VisionManager(preferred_source="auto")
    vm.sources["capture_card"].is_available = lambda: False
    vm.sources["webcam"].is_available = lambda: True
    vm.sources["phone_camera"].is_available = lambda: True
    assert vm.get_active_source().name == "webcam"

    vm.sources["webcam"].is_available = lambda: False
    assert vm.get_active_source().name == "desktop"
