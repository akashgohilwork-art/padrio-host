"""
Hardware Video Capture Card & External UVC Webcam Vision Sources for Padrio
Supports:
1. Physical HDMI-to-USB capture dongles (pixel-perfect digital output).
2. External USB UVC webcams / clip-on monitor cameras with MJPG 1080p negotiation,
   hotplug recovery, and optional 4-corner perspective calibration.
"""

import os
import logging
from typing import Optional, Dict, Any, Tuple, List
import numpy as np

from padrio.vision.base import VisionSource, FrameData, require_cv2
from padrio.vision.perspective import PerspectiveCalibrator

logger = logging.getLogger("padrio.vision.capture_card")


def list_uvc_devices(max_devices: int = 4) -> List[Dict[str, Any]]:
    """
    Scans and enumerates available UVC video capture devices (webcams, HDMI capture cards).
    Verifies both openability and whether the device produces an active frame.
    """
    cv2 = require_cv2()
    devices = []
    for idx in range(max_devices):
        cap = None
        try:
            # On Windows, try cv2.CAP_DSHOW for fast DirectShow probing
            cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW)
            if not cap.isOpened():
                cap.release()
                cap = cv2.VideoCapture(idx)

            if cap.isOpened():
                w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
                h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
                ret, frame = cap.read()
                devices.append({
                    "device_index": idx,
                    "available": True,
                    "frame_readable": bool(ret and frame is not None),
                    "default_resolution": [w, h]
                })
        except Exception as ex:
            logger.debug("Failed probing device index %d: %s", idx, ex)
        finally:
            if cap is not None:
                try:
                    cap.release()
                except Exception:
                    pass
    return devices


class CaptureCardVisionSource(VisionSource):
    """
    Ingests video from a physical HDMI-to-USB capture device or UVC stream.
    Uses standard USB Video Class (UVC) drivers with MJPG negotiation and reconnect recovery.
    """

    def __init__(
        self,
        device_index: Optional[int] = None,
        calibrator: Optional[PerspectiveCalibrator] = None,
        target_resolution: Tuple[int, int] = (1920, 1080)
    ):
        env_idx = os.environ.get("PADRIO_CAPTURE_CARD_INDEX")
        self.device_index = int(env_idx) if env_idx is not None else (device_index if device_index is not None else 0)
        self.calibrator = calibrator
        self.target_resolution = target_resolution
        self._cap: Optional[Any] = None

    @property
    def name(self) -> str:
        return "capture_card"

    def _ensure_connected(self) -> bool:
        if self._cap is not None and self._cap.isOpened():
            return True

        logger.info("Connecting to UVC video device at device index %d ...", self.device_index)
        try:
            cv2 = require_cv2()
            # On Windows, try cv2.CAP_DSHOW (DirectShow) for fast UVC initialization
            self._cap = cv2.VideoCapture(self.device_index, cv2.CAP_DSHOW)
            if not self._cap.isOpened():
                self._cap = cv2.VideoCapture(self.device_index)

            if self._cap.isOpened():
                # Request MJPG FourCC BEFORE 1080p dimensions to avoid USB2 YUY2 5fps bottlenecks
                try:
                    mjpg = cv2.VideoWriter_fourcc(*"MJPG")
                    self._cap.set(cv2.CAP_PROP_FOURCC, mjpg)
                except Exception:
                    pass

                req_w, req_h = self.target_resolution
                self._cap.set(cv2.CAP_PROP_FRAME_WIDTH, req_w)
                self._cap.set(cv2.CAP_PROP_FRAME_HEIGHT, req_h)
                self._cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

                # Optional manual exposure / autofocus overrides for steady monitor legibility
                exp_env = os.environ.get("PADRIO_WEBCAM_EXPOSURE")
                if exp_env is not None:
                    try:
                        self._cap.set(cv2.CAP_PROP_EXPOSURE, float(exp_env))
                    except Exception:
                        pass

                af_env = os.environ.get("PADRIO_WEBCAM_AUTOFOCUS")
                if af_env is not None:
                    try:
                        self._cap.set(cv2.CAP_PROP_AUTOFOCUS, float(af_env))
                    except Exception:
                        pass

                return True
        except Exception as ex:
            logger.warning("Error opening UVC device index %d: %s", self.device_index, ex)
            self._cap = None

        return False

    def _read_fresh_frame_rgb(self) -> Optional[np.ndarray]:
        """Grabs freshest frame with automatic single-retry reconnect on stale UVC handle."""
        for attempt in range(2):
            if not self._ensure_connected() or self._cap is None:
                return None

            # Discard stale buffered frame before reading latest frame
            self._cap.grab()
            ret, frame_bgr = self._cap.read()
            if ret and frame_bgr is not None:
                return require_cv2().cvtColor(frame_bgr, require_cv2().COLOR_BGR2RGB)

            logger.warning(
                "UVC read failed on device %d (attempt %d/2); releasing handle for recovery.",
                self.device_index,
                attempt + 1
            )
            self.release()

        return None

    def is_available(self) -> bool:
        if not self._ensure_connected():
            return False
        ret = self._cap.grab() if self._cap else False
        return bool(ret)

    def capture(self) -> Optional[FrameData]:
        frame_rgb = self._read_fresh_frame_rgb()
        if frame_rgb is None:
            logger.error("UVC device at index %d failed to deliver frame.", self.device_index)
            return None

        raw_h, raw_w = frame_rgb.shape[:2]
        if self.calibrator is not None and self.calibrator.is_calibrated:
            processed_frame = self.calibrator.warp(frame_rgb)
        else:
            processed_frame = frame_rgb

        h, w = processed_frame.shape[:2]
        return FrameData(
            image_np=processed_frame,
            width=w,
            height=h,
            source_name=self.name,
            metadata={
                "device_index": self.device_index,
                "resolution": (w, h),
                "raw_resolution": (raw_w, raw_h),
                "is_calibrated": bool(self.calibrator and self.calibrator.is_calibrated),
                "is_hardware_isolated": True
            }
        )

    def calibrate(
        self,
        corners: Optional[List[Tuple[float, float]]] = None,
        auto: bool = False
    ) -> bool:
        """
        Calibrates 4-corner perspective warp for angled physical cameras.
        """
        if self.calibrator is None:
            self.calibrator = PerspectiveCalibrator(
                target_resolution=self.target_resolution,
                calibration_file=os.path.expanduser(f"~/.padrio_{self.name}_calibration.json")
            )

        if corners and len(corners) == 4:
            self.calibrator.set_corners(corners)
            self.calibrator.save()
            return True

        if auto:
            frame_rgb = self._read_fresh_frame_rgb()
            if frame_rgb is not None:
                res = self.calibrator.auto_detect_corners(frame_rgb)
                return res is not None

        return False

    def get_status(self) -> Dict[str, Any]:
        connected = self._cap is not None and self._cap.isOpened()
        width = 0
        height = 0
        if connected and self._cap:
            cv2 = require_cv2()
            width = int(self._cap.get(cv2.CAP_PROP_FRAME_WIDTH))
            height = int(self._cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        status: Dict[str, Any] = {
            "source": self.name,
            "device_index": self.device_index,
            "connected": connected,
            "width": width,
            "height": height,
        }
        if self.calibrator is not None:
            status["is_calibrated"] = self.calibrator.is_calibrated
            status["corners"] = (
                self.calibrator.corners.tolist() if self.calibrator.corners is not None else None
            )
        return status

    def release(self) -> None:
        if self._cap is not None:
            try:
                self._cap.release()
            except Exception:
                pass
            self._cap = None


class WebcamVisionSource(CaptureCardVisionSource):
    """
    Ingests video from an external USB webcam, clip-on monitor camera, or tripod camera.
    Includes persistent 4-corner perspective calibration (~/.padrio_webcam_calibration.json)
    to rectify angled monitor feeds without native phone camera usage.
    """

    def __init__(
        self,
        device_index: Optional[int] = None,
        calibrator: Optional[PerspectiveCalibrator] = None,
        target_resolution: Tuple[int, int] = (1920, 1080)
    ):
        env_idx = os.environ.get("PADRIO_WEBCAM_INDEX") or os.environ.get("PADRIO_CAPTURE_CARD_INDEX")
        idx = int(env_idx) if env_idx is not None else (device_index if device_index is not None else 0)
        webcam_calibrator = calibrator or PerspectiveCalibrator(
            target_resolution=target_resolution,
            calibration_file=os.path.expanduser("~/.padrio_webcam_calibration.json")
        )
        super().__init__(
            device_index=idx,
            calibrator=webcam_calibrator,
            target_resolution=target_resolution
        )

    @property
    def name(self) -> str:
        return "webcam"
