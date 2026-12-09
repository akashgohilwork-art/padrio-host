"""
Padrio Unified Vision Manager
Orchestrates multi-source vision ingestion (Phone Camera, Hardware Capture Card, Desktop Fallback).
Provides a seamless, pluggable visual perception interface for AI Agents.
"""

import os
import time
import logging
from typing import Optional, Dict, Any, List, Tuple
from pathlib import Path

from padrio.vision.base import VisionSource, FrameData
from padrio.vision.camera_stream import PhoneCameraVisionSource
from padrio.vision.capture_card import CaptureCardVisionSource, WebcamVisionSource
from padrio.vision.desktop import DesktopVisionSource

logger = logging.getLogger("padrio.vision.manager")


class VisionManager:
    """
    Unified manager for vision ingestion.
    Defaults to local DPI-aware desktop capture ('desktop') unless configured via
    PADRIO_VISION_SOURCE ('auto', 'capture_card', 'webcam', 'phone_camera').
    """

    def __init__(self, preferred_source: Optional[str] = None):
        self.preferred_source = preferred_source or os.environ.get("PADRIO_VISION_SOURCE", "desktop")
        self.sources: Dict[str, VisionSource] = {
            "desktop": DesktopVisionSource(),
            "capture_card": CaptureCardVisionSource(),
            "webcam": WebcamVisionSource(),
            "phone_camera": PhoneCameraVisionSource()
        }
        self.screenshots_dir = Path.home() / ".padrio" / "screenshots"
        self.screenshots_dir.mkdir(parents=True, exist_ok=True)
        self._active_source_name: Optional[str] = None

    def get_active_source(self) -> VisionSource:
        """
        Resolves and returns the currently active vision source based on availability.
        """
        # If explicitly requested a specific source:
        if self.preferred_source in self.sources:
            return self.sources[self.preferred_source]

        # Auto-selection logic (External USB / HDMI hardware first, desktop fast-path fallback):
        # 1. Prefer Capture Card if hardware dongle is active
        try:
            if self.sources["capture_card"].is_available():
                self._active_source_name = "capture_card"
                return self.sources["capture_card"]
        except Exception:
            pass

        # 2. Prefer External USB Webcam if accessible
        try:
            if self.sources["webcam"].is_available():
                self._active_source_name = "webcam"
                return self.sources["webcam"]
        except Exception:
            pass

        # 3. Default to Desktop capture fallback
        self._active_source_name = "desktop"
        return self.sources["desktop"]

    def set_source(self, source_name: str) -> bool:
        """Explicitly selects an active vision source."""
        if source_name not in self.sources and source_name != "auto":
            logger.error("Unknown vision source: %s. Valid: %s, auto", source_name, list(self.sources.keys()))
            return False
        self.preferred_source = source_name
        self._active_source_name = source_name if source_name != "auto" else None
        logger.info("Vision source set to: %s", source_name)
        return True

    def capture_frame(self) -> Optional[FrameData]:
        """Captures a frame from the active vision source."""
        source = self.get_active_source()
        frame = source.capture()
        if frame is None and source.name != "desktop":
            logger.warning("Primary source '%s' failed to capture. Falling back to desktop.", source.name)
            frame = self.sources["desktop"].capture()
        return frame

    def capture_window(self, title_or_hwnd: Any) -> Optional[FrameData]:
        """Captures a specific window using the desktop vision engine."""
        desktop: Any = self.sources["desktop"]
        if hasattr(desktop, "capture_window"):
            return desktop.capture_window(title_or_hwnd)
        return None

    def save_screenshot(
        self,
        output_path: Optional[str] = None,
        frame: Optional[FrameData] = None,
        quality: int = 85,
        max_width: Optional[int] = None,
    ) -> Optional[str]:
        """
        Captures the screen (or uses provided frame) and saves it as a JPEG/PNG image.
        Returns the absolute path of the saved screenshot.
        """
        target_frame = frame if frame is not None else self.capture_frame()
        if target_frame is None:
            logger.error("Failed to capture frame for screenshot.")
            return None

        if not output_path:
            timestamp_str = time.strftime("%Y%m%d_%H%M%S")
            target_path = self.screenshots_dir / f"screenshot_{timestamp_str}.jpg"
        else:
            target_path = Path(output_path)
            target_path.parent.mkdir(parents=True, exist_ok=True)

        target_frame.save(str(target_path), quality=quality, max_width=max_width)
        logger.info("Saved screen observation to %s", target_path)
        return str(target_path.resolve())

    def calibrate_camera(
        self,
        corners: Optional[List[Tuple[float, float]]] = None,
        auto: bool = False,
        source_name: Optional[str] = None
    ) -> bool:
        """
        Calibrates 4-corner perspective on an optical vision source ('webcam', 'capture_card', or 'phone_camera').
        Defaults to the active optical source or 'webcam'.
        """
        target_name = source_name
        if target_name not in ("webcam", "capture_card", "phone_camera"):
            target_name = self.preferred_source if self.preferred_source in ("webcam", "capture_card", "phone_camera") else "webcam"

        cam_source: Any = self.sources[target_name]
        if hasattr(cam_source, "calibrate"):
            return bool(cam_source.calibrate(corners=corners, auto=auto))
        return False

    def get_status(self) -> Dict[str, Any]:
        """Returns comprehensive diagnostic telemetry across all vision sources."""
        active = self.get_active_source()
        return {
            "preferred_source": self.preferred_source,
            "active_source": active.name,
            "sources": {
                name: src.get_status() for name, src in self.sources.items()
            }
        }

    def release_all(self) -> None:
        """Closes and releases all vision hardware streams."""
        for src in self.sources.values():
            src.release()


_GLOBAL_VISION_MANAGER: Optional[VisionManager] = None


def get_vision_manager() -> VisionManager:
    """Returns singleton VisionManager instance."""
    global _GLOBAL_VISION_MANAGER
    if _GLOBAL_VISION_MANAGER is None:
        _GLOBAL_VISION_MANAGER = VisionManager()
    return _GLOBAL_VISION_MANAGER
