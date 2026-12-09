# Padrio Host Package (`padrio`)

**Padrio: The Universal Hands for AI Agents**  
Python Host Library, CLI, and Model Context Protocol (MCP) Server for Windows 11.

---

## 1. Overview

The `padrio` Python package acts as the bridge between host-side AI agents (such as Claude Code, Claude Desktop, Hermes Agent) and the Padrio Android execution engine. It communicates over an ADB-forwarded loopback TCP connection (`127.0.0.1:8765`), serializing structured JSON commands conforming to protocol `padrio/1.0`.

---

## 2. Installation & Setup

### Prerequisites
- Windows 10 or Windows 11 (64-bit) — *required for desktop window, clipboard, and Vision features*
- Python 3.10+ (or `uv` for zero-install `uvx padrio mcp`)
- Android Debug Bridge (`adb` on `PATH` — e.g. `winget install Google.PlatformTools`)
- Android 9+ device with **Padrio** installed, Bluetooth paired to your PC, USB/Wireless debugging enabled, and **Workspace Mode -> AI Operator** active.

### Recommended Installation (`uvx` or `pip`)
```powershell
# Zero-install MCP server execution (recommended for Claude / Cursor)
uvx padrio mcp

# Or install globally / into a venv
pip install padrio

# Optional: add OpenCV support for USB UVC webcams & HDMI capture cards
pip install "padrio[vision]"

# Run first-time setup wizard & diagnostics
padrio setup --uvx
padrio doctor
```

### Local Contributor Setup (From Source)
```powershell
cd host
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

---

## 3. Command Line Interface (CLI)

The package provides the `padrio` command:

```powershell
# Query status of Android daemon & Bluetooth link
padrio status

# Ping daemon
padrio ping

# Type text (uniform delay or biological human cadence)
padrio type "Hello from Padrio!"
padrio type --human --wpm 65 "Hello from Padrio!"

# Press individual keys
padrio key ENTER
padrio key TAB
padrio key ESCAPE

# Trigger hotkey combinations
padrio hotkey CTRL SHIFT S
padrio hotkey ALT F4

# Move mouse relative (dx, dy)
padrio mouse move 100 50
padrio mouse move --human -- 120 -60

# Click mouse button
padrio mouse click left
padrio mouse click right --count 1

# Scroll mouse wheel
padrio mouse scroll down 5
padrio mouse scroll up 3

# Window management & scraping
padrio agent active-window
padrio agent focus "Chrome"
padrio scrape text
padrio scrape table --pages 2 --output data.csv

# Vision & External UVC Webcam commands
padrio vision status
padrio vision list-devices
padrio vision set-source webcam
padrio vision calibrate --auto --source webcam
padrio vision windows
padrio vision capture --mode window --window "Chrome"

# Emergency recovery
padrio release-all
padrio stop

# View execution audit history from local SQLite store
padrio history --limit 20
```

---

## 4. Model Context Protocol (MCP) Integration

### Claude Code / Claude Desktop Configuration

Run `padrio setup --uvx` (or paste into `%APPDATA%\Claude\claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "padrio": {
      "command": "uvx",
      "args": ["padrio", "mcp"],
      "env": {
        "PADRIO_PORT": "8765"
      }
    }
  }
}
```

If using a local `pip install padrio` virtual environment, set `"command"` to `padrio-mcp` (or `python` with `"-m", "padrio.mcp_server"`).

### Optional Vision Environment Variables
- `PADRIO_VISION_SOURCE`: `auto` (`capture_card -> webcam -> desktop`), `webcam`, `capture_card`, `desktop`, or `phone_camera`.
- `PADRIO_WEBCAM_INDEX` / `PADRIO_CAPTURE_CARD_INDEX`: UVC camera device index (discover via `padrio vision list-devices`).
- `PADRIO_WEBCAM_EXPOSURE` / `PADRIO_WEBCAM_AUTOFOCUS`: Optional DirectShow UVC camera exposure and autofocus overrides.

### Exposed MCP Tools (25 Tools)
1. `padrio_status`: Query live ecosystem & Bluetooth state.
2. `padrio_type_text`: Type ASCII text string (with optional biological `human_like` cadence).
3. `padrio_press_key`: Strike a single named key.
4. `padrio_hotkey`: Multi-modifier hotkey combinations.
5. `padrio_mouse_move`: Relative cursor displacement (optional cubic Bézier trajectory).
6. `padrio_mouse_click`: Click at current cursor position.
7. `padrio_mouse_scroll`: Vertical and horizontal scrolling.
8. `padrio_execute_sequence`: Serialized atomic multi-action sequence.
9. `padrio_release_all`: Clear all depressed keys and buttons.
10. `padrio_emergency_stop`: Abort all actions and zero inputs.
11. `padrio_get_active_window`: Inspect foreground window title, PID, and bounds.
12. `padrio_focus_window`: Bring a target application window to the foreground.
13. `padrio_scrape_selection`: Copy current selection via hardware `Ctrl+C`.
14. `padrio_scrape_all_text`: Select all (`Ctrl+A`), copy (`Ctrl+C`), and extract text.
15. `padrio_capture_screen`: Capture from active vision source (`full`, `primary`, `window`, or `roi` mode).
16. `padrio_get_desktop_windows`: List visible top-level desktop windows (titles, HWNDs, bounds).
17. `padrio_capture_desktop_window`: Capture a specific application window via DWM bounds.
18. `padrio_get_vision_status`: Telemetry across all configured vision sources.
19. `padrio_list_vision_devices`: Enumerate connected USB UVC webcams & HDMI capture cards.
20. `padrio_set_vision_source`: Switch active vision source (`webcam`, `capture_card`, `desktop`, `phone_camera`, `auto`).
21. `padrio_calibrate_camera`: Run 4-corner perspective calibration on `webcam`, `capture_card`, or `phone_camera`.
22. `padrio_click_at`: Single-shot click using Absolute Digitizer (`Report ID 3`) normalized or window-relative coordinates.
23. `padrio_request_approval`: Send out-of-band confirmation prompt to Android phone and Wear OS watch before Level 2/3 actions.
24. `padrio_set_status`: Update ephemeral live AI step banner on the phone companion.
25. `padrio_media_control`: Dispatch Bluetooth HID Consumer Control (`Report ID 4`) media/volume/brightness keys.

### Exposed MCP Resources
- `padrio://status`: Live status JSON.
- `padrio://history`: Local SQLite audit records JSON.

---

## 5. License

Licensed under the **Apache License 2.0**.
