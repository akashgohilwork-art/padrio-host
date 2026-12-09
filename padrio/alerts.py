"""
Padrio Windows Alert & Notification System.
Dispatches native Windows 11 Toast notifications, system chimes, and visual alerts for AI Agent actions,
security challenges (CAPTCHAs), connection events, and task completions.
"""

import sys
import base64
import logging
import subprocess
from enum import Enum
from typing import Optional

logger = logging.getLogger("padrio.alerts")

try:
    import winsound
    HAS_WINSOUND = True
except ImportError:
    HAS_WINSOUND = False


class AlertSeverity(str, Enum):
    INFO = "info"
    SUCCESS = "success"
    WARNING = "warning"
    CRITICAL = "critical"
    SECURITY = "security"


def play_chime(severity: AlertSeverity = AlertSeverity.INFO):
    """Plays an appropriate Windows system sound based on alert severity."""
    if not HAS_WINSOUND or sys.platform != "win32":
        return
    try:
        if severity in (AlertSeverity.SECURITY, AlertSeverity.CRITICAL):
            winsound.MessageBeep(winsound.MB_ICONHAND)
        elif severity == AlertSeverity.WARNING:
            winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
        else:
            winsound.MessageBeep(winsound.MB_OK)
    except Exception as ex:
        logger.debug(f"Failed to play system sound: {ex}")


def send_windows_toast(title: str, message: str, severity: AlertSeverity = AlertSeverity.INFO, sound: bool = True) -> bool:
    """
    Emits a native Windows 10/11 Toast Notification via WinRT XML API.
    Uses non-blocking asynchronous execution so agent workflows are never stalled.
    """
    if sound:
        play_chime(severity)

    if sys.platform != "win32":
        logger.info(f"[{severity.value.upper()}] {title}: {message}")
        return True

    # Sanitize inputs for XML text nodes
    clean_title = title.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    clean_message = message.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")

    ps_code = f"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$template = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$textNodes = $template.GetElementsByTagName('text')
$textNodes.Item(0).AppendChild($template.CreateTextNode('{clean_title}')) | Out-Null
$textNodes.Item(1).AppendChild($template.CreateTextNode('{clean_message}')) | Out-Null
$toast = [Windows.UI.Notifications.ToastNotification]::new($template)
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('Padrio Execution Engine').Show($toast)
"""

    try:
        encoded = base64.b64encode(ps_code.encode("utf-16le")).decode("ascii")
        subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        )
        return True
    except Exception as ex:
        logger.warning(f"Could not dispatch Windows toast notification: {ex}")
        print(f"\n[PADRIO ALERT - {severity.value.upper()}] {title}: {message}\n", file=sys.stderr)
        return False


def notify_security_challenge(challenge_text: str = "CAPTCHA / Verification Required"):
    """
    High-priority alert triggered when an autonomous scraping or RPA agent encounters a bot challenge.
    Prompts human user to take over the screen.
    """
    title = "Padrio Security Gate: Human Action Needed!"
    message = f"Encountered: {challenge_text}. Autonomous execution paused. Please solve on screen."
    return send_windows_toast(title, message, severity=AlertSeverity.SECURITY, sound=True)


def notify_task_complete(task_name: str, records_scraped: int = 0):
    """Alert dispatched upon successful completion of a batch automation or scraping run."""
    title = f"Padrio: {task_name} Finished"
    msg = f"Successfully processed {records_scraped} items via hardware HID."
    return send_windows_toast(title, msg, severity=AlertSeverity.SUCCESS, sound=True)


def notify_connection_event(connected: bool, host_or_device: str):
    """Alert dispatched when Bluetooth HID connection changes."""
    title = "Padrio Hardware Link"
    msg = f"Bluetooth HID {'CONNECTED to ' + host_or_device if connected else 'DISCONNECTED from ' + host_or_device}."
    sev = AlertSeverity.INFO if connected else AlertSeverity.WARNING
    return send_windows_toast(title, msg, severity=sev, sound=True)


_LAST_SESSION_TOAST_TS: float = 0.0


def notify_session_control(
    action_summary: str = "AI Agent controlling desktop via Bluetooth HID",
    cooldown_sec: float = 30.0,
    sound: bool = True,
) -> bool:
    """
    Dispatches a throttled Windows notification when HID automation starts,
    avoiding toast spam during burst inputs.
    """
    import time
    global _LAST_SESSION_TOAST_TS
    now = time.monotonic()
    if _LAST_SESSION_TOAST_TS > 0.0 and (now - _LAST_SESSION_TOAST_TS) < cooldown_sec:
        return False
    _LAST_SESSION_TOAST_TS = now
    return send_windows_toast(
        title="Padrio Control Active",
        message=action_summary,
        severity=AlertSeverity.INFO,
        sound=sound,
    )
