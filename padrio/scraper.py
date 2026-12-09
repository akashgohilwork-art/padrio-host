"""
Padrio Autonomous RPA & Scraping Engine
Extracts data from web applications and legacy desktop software using hardware HID primitives.
"""

import time
import re
import csv
import io
import json
import logging
from typing import List, Dict, Any, Optional, Callable
from padrio.client import PadrioClient
from padrio.models import ExecutionStatus

logger = logging.getLogger("padrio.scraper")

SECURITY_CHALLENGE_KEYWORDS = [
    "captcha",
    "recaptcha",
    "hcaptcha",
    "turnstile",
    "verify you are human",
    "security check",
    "are you a robot",
    "bot detection",
    "cloudflare challenge",
]


class SecurityChallengeEncountered(Exception):
    """Raised when an anti-bot challenge or CAPTCHA is detected, requiring human handoff."""
    pass


class ClipboardManager:
    """Manages Windows clipboard read, write, and change synchronization."""

    @staticmethod
    def get_text(retries: int = 5, retry_delay: float = 0.05) -> str:
        try:
            import win32clipboard
            import win32con
        except ImportError as exc:
            raise RuntimeError("Clipboard scraping requires pywin32 on Windows 10/11.") from exc
        for _ in range(retries):
            try:
                win32clipboard.OpenClipboard()
                try:
                    if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
                        return win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
                    elif win32clipboard.IsClipboardFormatAvailable(win32con.CF_TEXT):
                        raw = win32clipboard.GetClipboardData(win32con.CF_TEXT)
                        return raw.decode("utf-8", errors="replace")
                    return ""
                finally:
                    win32clipboard.CloseClipboard()
            except Exception:
                time.sleep(retry_delay)
        return ""

    @staticmethod
    def set_text(text: str) -> bool:
        try:
            import win32clipboard
            import win32con
            win32clipboard.OpenClipboard()
            try:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardText(text, win32con.CF_UNICODETEXT)
                return True
            finally:
                win32clipboard.CloseClipboard()
        except Exception as ex:
            logger.warning("Failed to set clipboard: %s", ex)
            return False

    @classmethod
    def wait_for_new_content(cls, previous_content: str, timeout: float = 2.0) -> str:
        deadline = time.time() + timeout
        while time.time() < deadline:
            current = cls.get_text()
            if current != previous_content and current.strip():
                return current
            time.sleep(0.05)
        return cls.get_text()


class PadrioScraper:
    """
    RPA Scraper driving applications via physical Bluetooth HID reports.
    Immune to OS-level injection hooks and DOM anti-scraping traps.
    """

    def __init__(self, client: Optional[PadrioClient] = None):
        self.client = client or PadrioClient()
        self.clipboard = ClipboardManager()

    def check_for_security_challenges(self, content: str) -> None:
        """Enforces ethical AI guidelines: aborts and alerts if CAPTCHA or human verification appears."""
        lower = content.lower()
        for kw in SECURITY_CHALLENGE_KEYWORDS:
            if kw in lower:
                logger.warning("Security challenge detected in application view: '%s'", kw)
                self.client.release_all()
                try:
                    from padrio.alerts import notify_security_challenge
                    notify_security_challenge(f"Keyword '{kw}' detected on screen")
                except Exception:
                    pass
                raise SecurityChallengeEncountered(
                    f"Target presented security gate/CAPTCHA: '{kw}'. "
                    f"Execution paused per AI safety policy. Please complete verification in visible window."
                )

    def copy_selection(self) -> str:
        """Dispatches genuine hardware Ctrl+C and reads clipboard data."""
        prev = self.clipboard.get_text()
        self.client.hotkey(["CTRL"], "C")
        new_text = self.clipboard.wait_for_new_content(prev, timeout=1.5)
        self.check_for_security_challenges(new_text)
        return new_text

    def select_all_and_copy(self) -> str:
        """Dispatches Ctrl+A followed by Ctrl+C and reads clipboard data."""
        prev = self.clipboard.get_text()
        self.client.hotkey(["CTRL"], "A")
        time.sleep(0.1)
        self.client.hotkey(["CTRL"], "C")
        new_text = self.clipboard.wait_for_new_content(prev, timeout=1.5)
        self.check_for_security_challenges(new_text)
        return new_text

    def parse_tabular_text(self, text: str) -> List[Dict[str, Any]]:
        """Parses TSV, CSV, or whitespace-delimited tabular clipboard data into structured dictionaries."""
        lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
        if not lines:
            return []

        # Detect delimiter (tab vs comma vs pipe)
        sample = lines[0]
        if "\t" in sample:
            delimiter = "\t"
        elif "," in sample:
            delimiter = ","
        elif "|" in sample:
            delimiter = "|"
        else:
            delimiter = None

        if delimiter:
            reader = csv.reader(lines, delimiter=delimiter)
            rows = list(reader)
            if not rows:
                return []
            header = [col.strip() for col in rows[0]]
            records = []
            for row in rows[1:]:
                record = {}
                for idx, col in enumerate(row):
                    key = header[idx] if idx < len(header) else f"col_{idx}"
                    record[key] = col.strip()
                if record:
                    records.append(record)
            return records
        else:
            # Fallback to whitespace splitting
            records = []
            header = re.split(r"\s{2,}", lines[0])
            for line in lines[1:]:
                parts = re.split(r"\s{2,}", line)
                record = {header[i] if i < len(header) else f"col_{i}": parts[i] for i in range(len(parts))}
                records.append(record)
            return records

    def scrape_paged_table(
        self,
        pages: int = 3,
        scroll_down_notches: int = 4,
        inter_page_delay: float = 1.0,
        custom_parser: Optional[Callable[[str], List[Dict[str, Any]]]] = None
    ) -> List[Dict[str, Any]]:
        """
        Autonomously scrapes a multi-page table by selecting, copying, parsing, and scrolling down.
        """
        all_records: List[Dict[str, Any]] = []
        parser = custom_parser or self.parse_tabular_text

        for page_idx in range(1, pages + 1):
            logger.info("Scraping page %d of %d...", page_idx, pages)
            raw = self.select_all_and_copy()
            page_records = parser(raw)
            logger.info("Extracted %d records from page %d", len(page_records), page_idx)
            all_records.extend(page_records)

            if page_idx < pages:
                # Scroll down using human kinematics
                self.client.mouse_scroll(amount=-scroll_down_notches)
                time.sleep(inter_page_delay)

        return all_records
