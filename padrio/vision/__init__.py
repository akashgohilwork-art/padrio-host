"""
Padrio Vision Subsystem
Provides unified, multi-source visual observation for autonomous AI agents.
Supports:
1. Phone Camera (Optical $0 vision with 4-point perspective warping)
2. Hardware Capture Card (HDMI-to-USB UVC capture with zero host footprint)
3. Desktop Screen (Local fallback for development and testing)
"""

from padrio.vision.base import VisionSource, FrameData
from padrio.vision.perspective import PerspectiveCalibrator
from padrio.vision.camera_stream import PhoneCameraVisionSource
from padrio.vision.capture_card import CaptureCardVisionSource, WebcamVisionSource, list_uvc_devices
from padrio.vision.desktop import (
    DesktopVisionSource,
    list_desktop_windows,
    find_window_by_title,
    check_session_state,
    screen_to_digitizer_coords,
    detect_blackout,
    ensure_dpi_awareness
)
from padrio.vision.manager import VisionManager, get_vision_manager

__all__ = [
    "VisionSource",
    "FrameData",
    "PerspectiveCalibrator",
    "PhoneCameraVisionSource",
    "CaptureCardVisionSource",
    "WebcamVisionSource",
    "list_uvc_devices",
    "DesktopVisionSource",
    "list_desktop_windows",
    "find_window_by_title",
    "check_session_state",
    "screen_to_digitizer_coords",
    "detect_blackout",
    "ensure_dpi_awareness",
    "VisionManager",
    "get_vision_manager",
]
