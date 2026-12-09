"""
Autonomous RPA & Computer Use Agent for Padrio
Executes automated desktop workflows and data extraction using the Observe-Action-Verify (OAV) loop.
"""

import time
import json
import logging
import ctypes
from typing import List, Dict, Any, Optional
from padrio.client import PadrioClient
from padrio.scraper import PadrioScraper, SecurityChallengeEncountered
from padrio.models import ExecutionStatus
from padrio.vision import get_vision_manager, VisionManager, FrameData

logger = logging.getLogger("padrio.agent")


def ensure_default_desktop():
    """
    Ensures the calling thread is attached to the interactive user desktop ('Default' on 'WinSta0').
    In sandbox or agent process trees, threads may inherit an isolated desktop, preventing
    standard window enumeration and foreground observation of interactive applications.
    """
    try:
        user32 = ctypes.windll.user32
        h_desk = user32.OpenDesktopW("Default", 0, False, 0x10000000)
        if h_desk:
            user32.SetThreadDesktop(h_desk)
    except Exception as ex:
        logger.debug("Failed to attach to Default desktop: %s", ex)


class TargetWindowNotFoundError(Exception):
    pass


class AutonomousAgent:
    """
    Autonomous Computer-Use Agent driving Windows desktop applications
    and web browsers through genuine Bluetooth HID hardware.
    """

    def __init__(
        self,
        client: Optional[PadrioClient] = None,
        vision: Optional[VisionManager] = None,
        session_name: str = "autonomous-rpa"
    ):
        ensure_default_desktop()
        self.client = client or PadrioClient(session_id=session_name)
        self.scraper = PadrioScraper(client=self.client)
        self.vision = vision or get_vision_manager()
        self.session_name = session_name
        self.is_running = False

    # --- Step 1: Observe Screen & Window State ---

    def observe_screen(self, output_path: Optional[str] = None) -> Dict[str, Any]:
        """
        Captures a live visual observation of the target screen using the active vision source
        (Phone Camera with perspective warp, Hardware Capture Card, or Desktop Fallback).
        """
        frame = self.vision.capture_frame()
        if frame is None:
            return {"error": "Failed to capture visual frame from vision source."}

        saved_path = self.vision.save_screenshot(output_path=output_path)
        return {
            "screenshot_path": saved_path,
            "width": frame.width,
            "height": frame.height,
            "source": frame.source_name,
            "timestamp": frame.timestamp,
            "metadata": frame.metadata
        }

    def get_active_window(self) -> Dict[str, Any]:
        """Returns metadata of the current foreground window."""
        try:
            import win32gui
            import win32process
        except ImportError as exc:
            raise RuntimeError("Windows desktop window queries require pywin32 on Windows 10/11.") from exc
        ensure_default_desktop()
        hwnd = win32gui.GetForegroundWindow()
        title = win32gui.GetWindowText(hwnd)
        rect = win32gui.GetWindowRect(hwnd) if hwnd else (0, 0, 0, 0)
        _, pid = win32process.GetWindowThreadProcessId(hwnd) if hwnd else (0, 0)
        return {
            "hwnd": hwnd,
            "title": title,
            "rect": {
                "left": rect[0],
                "top": rect[1],
                "right": rect[2],
                "bottom": rect[3],
                "width": rect[2] - rect[0],
                "height": rect[3] - rect[1]
            },
            "pid": pid
        }

    def focus_window_by_title(self, title_substring: str, timeout: float = 3.0) -> bool:
        """Finds and activates a window whose title matches title_substring."""
        try:
            import win32gui
        except ImportError as exc:
            raise RuntimeError("Windows desktop window focus requires pywin32 on Windows 10/11.") from exc
        ensure_default_desktop()
        target_hwnd = None

        def enum_cb(hwnd, extra):
            nonlocal target_hwnd
            if win32gui.IsWindowVisible(hwnd):
                txt = win32gui.GetWindowText(hwnd)
                if title_substring.lower() in txt.lower():
                    target_hwnd = hwnd

        win32gui.EnumWindows(enum_cb, None)
        if not target_hwnd:
            logger.warning("Window matching '%s' not found.", title_substring)
            return False

        try:
            if win32gui.IsIconic(target_hwnd):
                win32gui.ShowWindow(target_hwnd, 9)  # SW_RESTORE
                time.sleep(0.15)
            try:
                win32gui.SetForegroundWindow(target_hwnd)
            except Exception as ex:
                logger.debug("SetForegroundWindow rejected (%s); trying SwitchToThisWindow", ex)
                ctypes.windll.user32.SwitchToThisWindow(target_hwnd, True)
            time.sleep(0.25)
            return win32gui.GetForegroundWindow() == target_hwnd
        except Exception as ex:
            logger.warning("Could not set foreground window: %s", ex)
            return False

    # --- Steps 2-7: Closed-Loop Automation Primitives ---

    def enter_text_field(self, text: str, clear_existing: bool = True, wpm: float = 65.0) -> bool:
        """
        Humanized text entry into the active input field.
        """
        try:
            if clear_existing:
                # Select all and delete
                self.client.hotkey(["CTRL"], "A")
                time.sleep(0.05)
                self.client.press_key("BACKSPACE")
                time.sleep(0.05)

            resp = self.client.type_human(text=text, target_wpm=wpm)
            return resp.status == ExecutionStatus.COMPLETED
        except Exception as ex:
            logger.error("Failed to enter text: %s", ex)
            self.client.release_all()
            return False

    def click_and_type(self, target_dx: int, target_dy: int, text: str) -> bool:
        """
        Moves pointer along a biological Bézier curve, clicks, and types text with human cadence.
        """
        try:
            # 1. Move mouse using human kinematics
            move_resp = self.client.mouse_move_human(dx=target_dx, dy=target_dy)
            if move_resp.status != ExecutionStatus.COMPLETED:
                logger.warning("Mouse move uncertain: %s", move_resp.error)

            time.sleep(0.1)

            # 2. Click with human dwell duration
            self.client.mouse_click_human(button="left")
            time.sleep(0.15)

            # 3. Type text with biological cadence
            type_resp = self.client.type_human(text=text)
            return type_resp.status == ExecutionStatus.COMPLETED
        finally:
            self.client.release_all()

    def scrape_active_window_data(self, pages: int = 1) -> List[Dict[str, Any]]:
        """
        Extracts tabular records from the active desktop software or browser page.
        """
        try:
            active = self.get_active_window()
            logger.info("Scraping data from active window: '%s'", active["title"])
            return self.scraper.scrape_paged_table(pages=pages)
        except SecurityChallengeEncountered as sce:
            logger.critical("AUTOMATION HALTED: %s", sce)
            self.client.release_all()
            raise
        except Exception as ex:
            logger.error("Scraping error: %s", ex)
            self.client.release_all()
            return []
