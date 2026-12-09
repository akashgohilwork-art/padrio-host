"""
Desktop Screen Vision Source for Padrio
High-performance, DPI-aware, multi-monitor desktop observation engine.
Supports full virtual desktop, primary monitor, window-specific, and ROI captures
with MSS acceleration, GDI fallback, and session lock protection.
"""

import os
import logging
import ctypes
import ctypes.wintypes as wintypes
from typing import Optional, Dict, Any, List, Tuple, Union
from pathlib import Path
import numpy as np
from PIL import Image, ImageGrab, ImageDraw

from padrio.vision.base import VisionSource, FrameData

logger = logging.getLogger("padrio.vision.desktop")

# Windows API Constants
DWMWA_EXTENDED_FRAME_BOUNDS = 9
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
ES_CONTINUOUS = 0x80000000
ES_DISPLAY_REQUIRED = 0x00000002
ES_SYSTEM_REQUIRED = 0x00000001


def ensure_dpi_awareness() -> None:
    """Configures the current process to be Per-Monitor DPI Aware V2."""
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass


def ensure_default_desktop() -> bool:
    """
    Attaches calling thread to the default interactive desktop station (WinSta0\\Default).
    Mitigates Anti-Pattern 7 (Desktop Station Isolation in Agent Subprocesses).
    """
    try:
        user32 = ctypes.windll.user32
        h_desk = user32.OpenDesktopW("Default", 0, False, 0x10000000)
        if h_desk:
            user32.SetThreadDesktop(h_desk)
            return True
    except Exception as ex:
        logger.debug("Failed attaching to default desktop: %s", ex)
    return False


def prevent_display_sleep() -> None:
    """Prevents display and system idle timeout during active automation sequences."""
    try:
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_DISPLAY_REQUIRED | ES_SYSTEM_REQUIRED)
    except Exception:
        pass


def check_session_state() -> Dict[str, Any]:
    """
    Probes Windows session state to detect lock screen, screensaver, or Secure Desktop.
    Uses OpenInputDesktop and GetUserObjectInformation to inspect the active desktop surface.
    Returns status dict with 'active', 'locked', 'screensaver', or 'secure_desktop'.
    """
    try:
        user32 = ctypes.windll.user32

        # 1. Probe the active input desktop
        h_input = user32.OpenInputDesktop(0, False, 0x10000000)
        if not h_input:
            # When UAC Secure Desktop is active or workstation is locked with no access
            return {
                "status": "secure_desktop_or_locked",
                "is_interactive": False,
                "desktop_name": "Unknown/Restricted",
                "message": "Unable to open active input desktop. Windows may be at a UAC elevation prompt or Lock Screen."
            }

        buff = ctypes.create_unicode_buffer(256)
        needed = ctypes.c_ulong(0)
        user32.GetUserObjectInformationW(h_input, 2, buff, 256, ctypes.byref(needed))  # UOI_NAME = 2
        active_desk_name = buff.value
        user32.CloseDesktop(h_input)

        if active_desk_name == "Winlogon":
            return {
                "status": "locked",
                "is_interactive": False,
                "desktop_name": "Winlogon",
                "message": "Windows is on the Lock Screen / Sign-in screen. Unlock to continue automation."
            }
        elif active_desk_name == "Screen-saver":
            return {
                "status": "screensaver",
                "is_interactive": False,
                "desktop_name": "Screen-saver",
                "message": "Windows screensaver is active."
            }
        elif active_desk_name != "Default":
            return {
                "status": "isolated_desktop",
                "is_interactive": False,
                "desktop_name": active_desk_name,
                "message": f"Active input desktop is '{active_desk_name}', not interactive 'Default'."
            }

        # 2. Desktop is 'Default' - query foreground window
        fg_hwnd = user32.GetForegroundWindow()
        if not fg_hwnd:
            return {
                "status": "active",
                "is_interactive": True,
                "desktop_name": "Default",
                "foreground_hwnd": 0,
                "message": "Desktop is active but no foreground window has input focus."
            }

        length = user32.GetWindowTextLengthW(fg_hwnd)
        buff = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(fg_hwnd, buff, length + 1)
        fg_title = buff.value

        return {
            "status": "active",
            "is_interactive": True,
            "desktop_name": "Default",
            "foreground_hwnd": fg_hwnd,
            "foreground_title": fg_title
        }
    except Exception as ex:
        return {
            "status": "unknown",
            "is_interactive": True,
            "message": str(ex)
        }


def get_window_bounds(hwnd: int) -> Optional[Tuple[int, int, int, int]]:
    """
    Retrieves the exact visual bounding box (left, top, right, bottom) of an HWND
    using DwmGetWindowAttribute (DWMWA_EXTENDED_FRAME_BOUNDS) to exclude invisible drop shadows.
    """
    try:
        rect = wintypes.RECT()
        res = ctypes.windll.dwmapi.DwmGetWindowAttribute(
            hwnd,
            DWMWA_EXTENDED_FRAME_BOUNDS,
            ctypes.byref(rect),
            ctypes.sizeof(rect)
        )
        if res == 0:
            return (rect.left, rect.top, rect.right, rect.bottom)
    except Exception:
        pass

    # Fallback to standard GetWindowRect
    try:
        rect = wintypes.RECT()
        if ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return (rect.left, rect.top, rect.right, rect.bottom)
    except Exception:
        pass

    return None


def list_desktop_windows() -> List[Dict[str, Any]]:
    """
    Enumerates visible, titled top-level windows on the interactive desktop.
    Returns list of dicts with hwnd, title, left, top, width, height.
    """
    ensure_default_desktop()
    windows = []
    user32 = ctypes.windll.user32

    def enum_handler(hwnd: int, _):
        if not user32.IsWindowVisible(hwnd):
            return True

        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True

        buff = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buff, length + 1)
        title = buff.value.strip()

        # Filter out system utility frames and Padrio Visual HUD overlays
        if not title or title in ("Windows Input Experience", "Program Manager") or title.startswith("Padrio Visual HUD"):
            return True
        try:
            ex_style = user32.GetWindowLongW(hwnd, -20)  # GWL_EXSTYLE
            if ex_style & 0x00000080:  # WS_EX_TOOLWINDOW
                return True
        except Exception:
            pass

        bounds = get_window_bounds(hwnd)
        if not bounds:
            return True

        left, top, right, bottom = bounds
        w = right - left
        h = bottom - top

        if w > 30 and h > 30:
            windows.append({
                "hwnd": hwnd,
                "title": title,
                "left": left,
                "top": top,
                "width": w,
                "height": h
            })
        return True

    try:
        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
        user32.EnumWindows(WNDENUMPROC(enum_handler), 0)
    except Exception as ex:
        logger.warning("Error enumerating windows: %s", ex)

    return windows


def find_window_by_title(query: str) -> Optional[int]:
    """Finds the first visible window whose title contains query (case-insensitive)."""
    wins = list_desktop_windows()
    query_lower = query.lower()
    for w in wins:
        if query_lower in w["title"].lower():
            return w["hwnd"]
    return None


def detect_blackout(rgb_np: np.ndarray) -> bool:
    """
    Heuristic check to detect if captured frame is completely blank / black.
    Triggers when >99.5% of pixels are (0, 0, 0), indicating display sleep or DRM blackout.
    """
    if rgb_np is None or rgb_np.size == 0:
        return True
    # Fast check: mean luminance across sample
    sample = rgb_np[::10, ::10]
    return float(np.mean(sample)) < 0.5


class DesktopVisionSource(VisionSource):
    """
    Captures the local desktop screen directly via Windows OS APIs.
    Supports MSS high-speed capture with Pillow ImageGrab fallback.
    """

    def __init__(self, mode: str = "full"):
        """
        Mode can be:
        - 'full': All screens / virtual desktop canvas.
        - 'primary': Primary display monitor only.
        - 'window': Targeted application window (set via target_window).
        - 'roi': Region of interest (set via target_roi).
        """
        ensure_dpi_awareness()
        self.mode = mode
        self.target_window: Optional[Union[str, int]] = None
        self.target_roi: Optional[Tuple[int, int, int, int]] = None  # (left, top, width, height)

    @property
    def name(self) -> str:
        return "desktop"

    def is_available(self) -> bool:
        return True

    def set_target(
        self,
        mode: str = "full",
        window: Optional[Union[str, int]] = None,
        roi: Optional[Tuple[int, int, int, int]] = None
    ) -> None:
        """Sets the capture targeting mode and parameters."""
        self.mode = mode
        self.target_window = window
        self.target_roi = roi

    def capture(self) -> Optional[FrameData]:
        """Dispatches capture based on the configured mode."""
        if self.mode == "window" and self.target_window is not None:
            return self.capture_window(self.target_window)
        elif self.mode == "roi" and self.target_roi is not None:
            x, y, w, h = self.target_roi
            return self.capture_roi(x, y, w, h)
        elif self.mode == "primary":
            return self.capture_primary()
        return self.capture_full()

    def capture_full(self) -> Optional[FrameData]:
        """Captures the full virtual desktop spanning all connected monitors."""
        ensure_default_desktop()
        prevent_display_sleep()

        # 1. High-Speed MSS Grab
        try:
            import mss
            with mss.MSS() as sct:
                monitor = sct.monitors[0]  # Monitor 0 is full virtual canvas
                sct_img = sct.grab(monitor)
                bgra_np = np.array(sct_img)
                rgb_np = bgra_np[:, :, [2, 1, 0]]  # BGRA -> RGB
                h, w = rgb_np.shape[:2]

                is_blackout = detect_blackout(rgb_np)
                meta: Dict[str, Any] = {
                    "mode": "full",
                    "bounds": (monitor["left"], monitor["top"], monitor["width"], monitor["height"]),
                    "is_blackout": is_blackout,
                    "backend": "mss"
                }
                if is_blackout:
                    meta["blackout_warning"] = (
                        "Frame is >99.5% blank/black. Display may be asleep, workstation locked, "
                        "or window is protected by SetWindowDisplayAffinity(WDA_MONITOR). "
                        "Escalate to Plan 2 (Hardware HDMI Capture Card) if window is DRM/affinity-protected."
                    )
                return FrameData(
                    image_np=rgb_np,
                    width=w,
                    height=h,
                    source_name=self.name,
                    metadata=meta
                )
        except Exception as ex:
            logger.debug("MSS capture failed, falling back to Pillow: %s", ex)

        # 2. Pillow ImageGrab Fallback
        try:
            pil_img = ImageGrab.grab(all_screens=True)
            rgb_np = np.array(pil_img)
            h, w = rgb_np.shape[:2]
            return FrameData(
                image_np=rgb_np,
                width=w,
                height=h,
                source_name=self.name,
                metadata={"mode": "full", "backend": "pillow"}
            )
        except Exception as ex:
            logger.warning("Pillow capture failed: %s", ex)

        # 3. Headless Fallback
        return self._generate_headless_fallback()

    def capture_primary(self) -> Optional[FrameData]:
        """Captures only the primary display monitor."""
        ensure_default_desktop()
        prevent_display_sleep()

        try:
            import mss
            with mss.MSS() as sct:
                # Monitor 1 is the primary monitor in MSS
                mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
                sct_img = sct.grab(mon)
                bgra_np = np.array(sct_img)
                rgb_np = bgra_np[:, :, [2, 1, 0]]
                h, w = rgb_np.shape[:2]
                return FrameData(
                    image_np=rgb_np,
                    width=w,
                    height=h,
                    source_name=self.name,
                    metadata={
                        "mode": "primary",
                        "bounds": (mon["left"], mon["top"], mon["width"], mon["height"]),
                        "backend": "mss"
                    }
                )
        except Exception:
            pass

        try:
            pil_img = ImageGrab.grab(all_screens=False)
            rgb_np = np.array(pil_img)
            h, w = rgb_np.shape[:2]
            return FrameData(
                image_np=rgb_np,
                width=w,
                height=h,
                source_name=self.name,
                metadata={"mode": "primary", "backend": "pillow"}
            )
        except Exception:
            return self._generate_headless_fallback()

    def capture_window(self, title_or_hwnd: Union[str, int], activate: bool = False) -> Optional[FrameData]:
        """
        Captures a specific application window by title or HWND.
        Provides a compact, token-efficient screenshot centered strictly on the target window.
        """
        ensure_default_desktop()
        prevent_display_sleep()

        hwnd = title_or_hwnd if isinstance(title_or_hwnd, int) else find_window_by_title(title_or_hwnd)
        if not hwnd:
            logger.warning("Target window '%s' not found for capture.", title_or_hwnd)
            return None

        # Optionally bring window to foreground
        if activate:
            try:
                ctypes.windll.user32.SetForegroundWindow(hwnd)
            except Exception:
                pass

        bounds = get_window_bounds(hwnd)
        if not bounds:
            logger.warning("Could not determine window bounds for HWND %d.", hwnd)
            return None

        left, top, right, bottom = bounds
        w = right - left
        h = bottom - top

        if w <= 0 or h <= 0:
            logger.warning("Window has invalid dimensions: %dx%d.", w, h)
            return None

        return self.capture_roi(left, top, w, h, target_window_hwnd=hwnd)

    def capture_roi(
        self,
        x: int,
        y: int,
        width: int,
        height: int,
        target_window_hwnd: Optional[int] = None
    ) -> Optional[FrameData]:
        """
        Captures a specified rectangular Region of Interest (ROI) on the desktop.
        """
        ensure_default_desktop()
        prevent_display_sleep()

        # Try MSS with custom bbox
        try:
            import mss
            with mss.MSS() as sct:
                bbox = {"left": x, "top": y, "width": width, "height": height}
                sct_img = sct.grab(bbox)
                bgra_np = np.array(sct_img)
                rgb_np = bgra_np[:, :, [2, 1, 0]]
                h, w = rgb_np.shape[:2]
                is_blackout = detect_blackout(rgb_np)
                roi_meta: Dict[str, Any] = {
                    "mode": "roi" if not target_window_hwnd else "window",
                    "bounds": (x, y, width, height),
                    "hwnd": target_window_hwnd,
                    "is_blackout": is_blackout,
                    "backend": "mss"
                }
                if is_blackout:
                    roi_meta["blackout_warning"] = (
                        "Target region/window is >99.5% black. If this is a protected application, "
                        "it may be enforcing SetWindowDisplayAffinity(WDA_MONITOR). "
                        "Escalate to Plan 2 (Hardware HDMI Capture Card) if window is DRM/affinity-protected."
                    )
                return FrameData(
                    image_np=rgb_np,
                    width=w,
                    height=h,
                    source_name=self.name,
                    metadata=roi_meta
                )
        except Exception as ex:
            logger.debug("MSS ROI grab failed, falling back to Pillow: %s", ex)

        # Fallback to Pillow bbox
        try:
            bbox = (x, y, x + width, y + height)
            pil_img = ImageGrab.grab(bbox=bbox, all_screens=True)
            rgb_np = np.array(pil_img)
            h, w = rgb_np.shape[:2]
            return FrameData(
                image_np=rgb_np,
                width=w,
                height=h,
                source_name=self.name,
                metadata={
                    "mode": "roi" if not target_window_hwnd else "window",
                    "bounds": (x, y, width, height),
                    "hwnd": target_window_hwnd,
                    "backend": "pillow"
                }
            )
        except Exception:
            return self._generate_headless_fallback()

    def _generate_headless_fallback(self) -> FrameData:
        """Generates synthetic canvas when running in headless environments."""
        w, h = 1920, 1080
        fallback_img = Image.new("RGB", (w, h), color=(30, 30, 35))
        draw = ImageDraw.Draw(fallback_img)
        draw.rectangle([(50, 50), (w - 50, h - 50)], outline=(100, 100, 120), width=3)
        draw.text((100, 100), "Padrio Headless Desktop Fallback Canvas", fill=(200, 200, 200))
        draw.text((100, 130), "Connect an external phone camera or USB capture card for physical vision.", fill=(150, 150, 150))

        rgb_np = np.array(fallback_img)
        return FrameData(
            image_np=rgb_np,
            width=w,
            height=h,
            source_name=self.name,
            metadata={"is_local_host": True, "headless_fallback": True}
        )

    def get_status(self) -> Dict[str, Any]:
        session = check_session_state()
        return {
            "source": self.name,
            "connected": True,
            "mode": self.mode,
            "session_state": session.get("status"),
            "foreground_window": session.get("foreground_title"),
            "backend": "mss_with_gdi_fallback"
        }


def screen_to_digitizer_coords(
    pixel_x: int,
    pixel_y: int,
    frame: FrameData
) -> Tuple[float, float]:
    """
    Translates pixel coordinate (pixel_x, pixel_y) within a captured frame
    into normalized (0.0 to 1.0) desktop coordinates for padrio_click_at.
    Handles window-relative, ROI, and full-screen coordinate spaces.
    """
    ensure_default_desktop()
    ensure_dpi_awareness()
    user32 = ctypes.windll.user32

    # Virtual desktop full canvas dimensions
    v_left = user32.GetSystemMetrics(76)   # SM_XVIRTUALSCREEN
    v_top = user32.GetSystemMetrics(77)    # SM_YVIRTUALSCREEN
    v_width = user32.GetSystemMetrics(78)  # SM_CXVIRTUALSCREEN
    v_height = user32.GetSystemMetrics(79) # SM_CYVIRTUALSCREEN

    if v_width <= 0:
        v_width = 1920
    if v_height <= 0:
        v_height = 1080

    bounds = frame.metadata.get("bounds")
    if bounds:
        bx, by, bw, bh = bounds
        abs_x = bx + pixel_x
        abs_y = by + pixel_y
    else:
        abs_x = pixel_x
        abs_y = pixel_y

    norm_x = max(0.0, min(1.0, (abs_x - v_left) / float(v_width)))
    norm_y = max(0.0, min(1.0, (abs_y - v_top) / float(v_height)))

    return (norm_x, norm_y)
