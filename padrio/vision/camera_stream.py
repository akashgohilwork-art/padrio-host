"""
Phone Camera Vision Source for Padrio
Captures monitor visual feed from an external smartphone camera,
applies 4-point homography calibration to rectify desk angles,
and delivers clean rectangular desktop frames to AI agents.
"""

import os
import time
import logging
from typing import Optional, Dict, Any, List, Tuple
import numpy as np

from padrio.vision.base import VisionSource, FrameData, require_cv2
from padrio.vision.perspective import PerspectiveCalibrator

logger = logging.getLogger("padrio.vision.camera")


class PhoneCameraVisionSource(VisionSource):
    """
    Ingests video from a smartphone camera pointed at the target monitor.
    Connects via HTTP MJPEG, RTSP, or local forwarded port (e.g. 127.0.0.1:8080/video).
    """

    def __init__(
        self,
        stream_url: Optional[str] = None,
        calibrator: Optional[PerspectiveCalibrator] = None,
        target_resolution: Tuple[int, int] = (1920, 1080)
    ):
        self.stream_url = stream_url or os.environ.get("PADRIO_CAMERA_URL", "http://127.0.0.1:8080/video")
        self.calibrator = calibrator or PerspectiveCalibrator(target_resolution=target_resolution)
        self.target_resolution = target_resolution
        self._cap: Optional[Any] = None
        self._last_frame: Optional[FrameData] = None

    @property
    def name(self) -> str:
        return "phone_camera"

    def _ensure_connected(self) -> bool:
        if self._cap is not None and self._cap.isOpened():
            return True

        logger.info("Opening camera stream from %s ...", self.stream_url)
        try:
            cv2 = require_cv2()
            # Check if stream_url is an integer (local camera device index)
            if self.stream_url.isdigit():
                self._cap = cv2.VideoCapture(int(self.stream_url))
            else:
                self._cap = cv2.VideoCapture(self.stream_url)

            # Set buffer size to 1 to reduce stream latency
            self._cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            return self._cap.isOpened()
        except Exception as ex:
            logger.warning("Could not connect to camera stream: %s", ex)
            self._cap = None
            return False

    def _capture_snapshot_http(self) -> Optional[np.ndarray]:
        """
        Dual-path fallback: Attempts to fetch a direct single-shot JPEG frame from /snapshot
        """
        try:
            import urllib.request
            snapshot_url = self.stream_url.replace("/video", "/snapshot")
            if not snapshot_url.endswith("/snapshot"):
                snapshot_url = snapshot_url.rstrip("/") + "/snapshot"
            with urllib.request.urlopen(snapshot_url, timeout=2.5) as resp:
                data = resp.read()
                arr = np.frombuffer(data, dtype=np.uint8)
                cv2 = require_cv2()
                frame_bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
                if frame_bgr is not None:
                    return cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        except Exception as e:
            logger.debug("HTTP snapshot fallback failed: %s", e)
        return None

    def is_available(self) -> bool:
        if self._ensure_connected():
            ret = self._cap.grab() if self._cap else False
            if ret:
                return True
        # Try HTTP snapshot endpoint probe
        try:
            import urllib.request
            snapshot_url = self.stream_url.replace("/video", "/snapshot")
            with urllib.request.urlopen(snapshot_url, timeout=1.0) as resp:
                return resp.status == 200
        except Exception:
            return False

    def capture(self) -> Optional[FrameData]:
        """
        Captures a frame, rectifies monitor perspective, and returns a FrameData object.
        """
        frame_rgb: Optional[np.ndarray] = None

        if self._ensure_connected() and self._cap is not None:
            # Discard stale buffer frame to ensure latest real-time image
            self._cap.grab()
            ret, frame_bgr = self._cap.read()
            if ret and frame_bgr is not None:
                cv2 = require_cv2()
                frame_rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)

        if frame_rgb is None:
            # Fallback to direct HTTP snapshot
            frame_rgb = self._capture_snapshot_http()

        if frame_rgb is None:
            logger.error("Camera frame capture failed on %s (both MJPEG and snapshot paths)", self.stream_url)
            return None

        # Apply perspective calibration warp
        if self.calibrator.is_calibrated:
            processed_frame = self.calibrator.warp(frame_rgb)
        else:
            # Attempt auto-detection if not yet calibrated
            detected = self.calibrator.auto_detect_corners(frame_rgb)
            if detected:
                logger.info("Auto-detected monitor corners on first frame: %s", detected)
                processed_frame = self.calibrator.warp(frame_rgb)
            else:
                processed_frame = frame_rgb

        h, w = processed_frame.shape[:2]
        frame_data = FrameData(
            image_np=processed_frame,
            width=w,
            height=h,
            source_name=self.name,
            metadata={
                "stream_url": self.stream_url,
                "is_calibrated": self.calibrator.is_calibrated,
                "raw_resolution": (frame_bgr.shape[1], frame_bgr.shape[0]),
            }
        )
        self._last_frame = frame_data
        return frame_data

    def calibrate(self, corners: Optional[List[Tuple[float, float]]] = None, auto: bool = False) -> bool:
        """
        Calibrates the camera perspective.
        If corners is provided, uses those explicit coordinates.
        If auto is True, grabs current frame and attempts contour detection.
        """
        if corners and len(corners) == 4:
            self.calibrator.set_corners(corners)
            self.calibrator.save()
            return True

        if auto and self._ensure_connected():
            ret, frame_bgr = self._cap.read()
            if ret and frame_bgr is not None:
                cv2 = require_cv2()
                frame_rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
                res = self.calibrator.auto_detect_corners(frame_rgb)
                return res is not None

        return False

    def get_status(self) -> Dict[str, Any]:
        return {
            "source": self.name,
            "stream_url": self.stream_url,
            "connected": self._cap is not None and self._cap.isOpened(),
            "is_calibrated": self.calibrator.is_calibrated,
            "corners": self.calibrator.corners.tolist() if self.calibrator.corners is not None else None,
            "target_resolution": list(self.target_resolution)
        }

    def release(self) -> None:
        if self._cap is not None:
            try:
                self._cap.release()
            except Exception:
                pass
            self._cap = None
