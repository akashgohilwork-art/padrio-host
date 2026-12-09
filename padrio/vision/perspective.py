"""
Perspective Calibration and Homography Warping for Padrio Vision
Allows angled camera views of a computer monitor to be straightened into
a clean, flat, rectangular coordinate space matching native desktop dimensions.
"""

import os
import json
import logging
from typing import List, Tuple, Optional, Dict, Any
import numpy as np

from padrio.vision.base import require_cv2

logger = logging.getLogger("padrio.vision.perspective")


class PerspectiveCalibrator:
    """
    Manages 4-point perspective transformation between camera space and monitor space.
    Corners order: [top_left, top_right, bottom_right, bottom_left]
    """

    def __init__(
        self,
        corners: Optional[List[Tuple[float, float]]] = None,
        target_resolution: Tuple[int, int] = (1920, 1080),
        calibration_file: Optional[str] = None
    ):
        self.corners: Optional[np.ndarray] = None
        self.target_resolution = target_resolution
        self.calibration_file = calibration_file or os.path.expanduser("~/.padrio_camera_calibration.json")
        self.matrix: Optional[np.ndarray] = None
        self.inverse_matrix: Optional[np.ndarray] = None

        if corners and len(corners) == 4:
            self.set_corners(corners)
        elif os.path.exists(self.calibration_file):
            self.load()

    @property
    def is_calibrated(self) -> bool:
        return self.corners is not None and self.matrix is not None

    def set_corners(self, corners: List[Tuple[float, float]]) -> None:
        """
        Sets the 4 corner points of the monitor in the camera image.
        Corners must be ordered: [top-left, top-right, bottom-right, bottom-left].
        """
        if len(corners) != 4:
            raise ValueError("Exactly 4 corner points are required: [TL, TR, BR, BL]")

        self.corners = np.array(corners, dtype=np.float32)
        self._compute_matrices()
        logger.info("Perspective calibration set with corners: %s", corners)

    def _compute_matrices(self) -> None:
        """Computes forward (camera->screen) and inverse (screen->camera) homography matrices."""
        if self.corners is None:
            return

        w, h = self.target_resolution
        dst_pts = np.array([
            [0, 0],
            [w - 1, 0],
            [w - 1, h - 1],
            [0, h - 1]
        ], dtype=np.float32)

        self.matrix = require_cv2().getPerspectiveTransform(self.corners, dst_pts)
        self.inverse_matrix = require_cv2().getPerspectiveTransform(dst_pts, self.corners)

    def warp(self, image: np.ndarray, apply_clahe: bool = True) -> np.ndarray:
        """
        Warps an angled camera frame into a flattened rectangular monitor view.
        Optionally applies Contrast Limited Adaptive Histogram Equalization (CLAHE)
        to neutralize monitor glare.
        """
        if not self.is_calibrated or self.matrix is None:
            return image

        cv2 = require_cv2()
        w, h = self.target_resolution
        warped = cv2.warpPerspective(image, self.matrix, (w, h), flags=cv2.INTER_LINEAR)

        if apply_clahe:
            # Enhance text contrast and mitigate screen glare in LAB color space
            lab = cv2.cvtColor(warped, cv2.COLOR_RGB2LAB)
            l, a, b = cv2.split(lab)
            clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
            l = clahe.apply(l)
            lab = cv2.merge((l, a, b))
            warped = cv2.cvtColor(lab, cv2.COLOR_LAB2RGB)

        return warped

    def camera_to_screen(self, u: float, v: float) -> Tuple[float, float]:
        """
        Transforms a pixel coordinate (u, v) in camera frame to normalized screen coordinates (x, y) [0.0, 1.0].
        """
        if self.matrix is None:
            return 0.0, 0.0

        cv2 = require_cv2()
        pt = np.array([[[u, v]]], dtype=np.float32)
        transformed = cv2.perspectiveTransform(pt, self.matrix)[0][0]
        norm_x = float(np.clip(transformed[0] / self.target_resolution[0], 0.0, 1.0))
        norm_y = float(np.clip(transformed[1] / self.target_resolution[1], 0.0, 1.0))
        return norm_x, norm_y

    def screen_to_camera(self, norm_x: float, norm_y: float) -> Tuple[float, float]:
        """
        Transforms a normalized screen coordinate [0.0, 1.0] back to camera pixel coordinates (u, v).
        """
        if self.inverse_matrix is None:
            return 0.0, 0.0

        cv2 = require_cv2()
        target_x = norm_x * self.target_resolution[0]
        target_y = norm_y * self.target_resolution[1]
        pt = np.array([[[target_x, target_y]]], dtype=np.float32)
        transformed = cv2.perspectiveTransform(pt, self.inverse_matrix)[0][0]
        return float(transformed[0]), float(transformed[1])

    def auto_detect_corners(self, image: np.ndarray) -> Optional[List[Tuple[float, float]]]:
        """
        Attempts to automatically detect monitor borders from a camera frame
        using edge detection and contour polygon approximation.
        """
        cv2 = require_cv2()
        gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
        blurred = cv2.GaussianBlur(gray, (5, 5), 0)
        edges = cv2.Canny(blurred, 50, 150)

        contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not contours:
            return None

        # Sort contours by area descending
        sorted_contours = sorted(contours, key=cv2.contourArea, reverse=True)
        img_area = image.shape[0] * image.shape[1]

        for cnt in sorted_contours[:5]:
            peri = cv2.arcLength(cnt, True)
            approx = cv2.approxPolyDP(cnt, 0.02 * peri, True)

            # Check if contour is a 4-point polygon with reasonable area (>15% of frame)
            if len(approx) == 4 and cv2.contourArea(approx) > (img_area * 0.15):
                pts = approx.reshape(4, 2)
                ordered_pts = self._order_points(pts)
                corners = [(float(pt[0]), float(pt[1])) for pt in ordered_pts]
                self.set_corners(corners)
                self.save()
                return corners

        return None

    @staticmethod
    def _order_points(pts: np.ndarray) -> np.ndarray:
        """
        Orders points as: [top-left, top-right, bottom-right, bottom-left].
        """
        rect = np.zeros((4, 2), dtype=np.float32)
        s = pts.sum(axis=1)
        rect[0] = pts[np.argmin(s)]      # Top-left has smallest sum
        rect[2] = pts[np.argmax(s)]      # Bottom-right has largest sum

        diff = np.diff(pts, axis=1)
        rect[1] = pts[np.argmin(diff)]   # Top-right has smallest difference
        rect[3] = pts[np.argmax(diff)]   # Bottom-left has largest difference
        return rect

    def save(self, file_path: Optional[str] = None) -> bool:
        """Saves current corner calibration to JSON file."""
        target_path = file_path or self.calibration_file
        if self.corners is None:
            return False

        try:
            data = {
                "corners": self.corners.tolist(),
                "target_resolution": list(self.target_resolution)
            }
            with open(target_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            logger.info("Saved camera calibration to %s", target_path)
            return True
        except Exception as ex:
            logger.error("Failed to save calibration: %s", ex)
            return False

    def load(self, file_path: Optional[str] = None) -> bool:
        """Loads corner calibration from JSON file."""
        target_path = file_path or self.calibration_file
        if not os.path.exists(target_path):
            return False

        try:
            with open(target_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            corners = [tuple(p) for p in data["corners"]]
            res = tuple(data.get("target_resolution", (1920, 1080)))
            self.target_resolution = (int(res[0]), int(res[1]))
            self.set_corners(corners)
            logger.info("Loaded camera calibration from %s", target_path)
            return True
        except Exception as ex:
            logger.warning("Could not load calibration file: %s", ex)
            return False
