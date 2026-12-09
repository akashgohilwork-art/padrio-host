"""
Padrio Vision Base Definitions
Defines the abstract interface for vision sources and common frame data structures.
"""

import time
import io
import base64
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional, Dict, Any, Tuple
from PIL import Image
import numpy as np


def require_cv2():
    """Lazily import OpenCV so Desktop vision works without padrio[vision] installed."""
    try:
        import cv2
        return cv2
    except ImportError as exc:
        raise RuntimeError(
            "OpenCV is required for camera/capture-card vision. "
            'Install with: pip install "padrio[vision]"'
        ) from exc


@dataclass
class FrameData:
    """Represents a single captured visual frame."""
    image_np: np.ndarray  # RGB numpy array (H, W, 3)
    width: int
    height: int
    timestamp: float = field(default_factory=time.time)
    source_name: str = "unknown"
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_pil(self) -> Image.Image:
        """Converts frame to PIL Image."""
        return Image.fromarray(self.image_np)

    def to_base64_jpeg(self, quality: int = 85) -> str:
        """Encodes frame as a base64 JPEG string for LLM vision ingestion."""
        pil_img = self.to_pil()
        buffered = io.BytesIO()
        pil_img.save(buffered, format="JPEG", quality=quality)
        return base64.b64encode(buffered.getvalue()).decode("utf-8")

    def save(self, file_path: str, quality: int = 85, max_width: Optional[int] = None) -> str:
        """Saves frame to disk, optionally downscaling width cleanly to reduce vision token size."""
        pil_img = self.to_pil()
        if max_width and pil_img.width > max_width:
            scale = max_width / float(pil_img.width)
            target_height = max(1, int(round(pil_img.height * scale)))
            resample = getattr(Image, "Resampling", Image).LANCZOS
            pil_img = pil_img.resize((max_width, target_height), resample=resample)
        pil_img.save(file_path, quality=quality)
        return file_path


class VisionSource(ABC):
    """Abstract base class for vision ingestion sources."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Name of this vision source (e.g. 'phone_camera', 'capture_card', 'desktop')."""
        pass

    @abstractmethod
    def is_available(self) -> bool:
        """Returns True if the vision hardware or stream is accessible."""
        pass

    @abstractmethod
    def capture(self) -> Optional[FrameData]:
        """Captures a single frame from the vision source."""
        pass

    @abstractmethod
    def get_status(self) -> Dict[str, Any]:
        """Returns diagnostic status of the vision source."""
        pass

    def release(self) -> None:
        """Releases underlying hardware or stream resources."""
        pass
