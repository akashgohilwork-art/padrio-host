"""
Padrio Command Line Interface (CLI)
"""

import sys
import json
import click
from typing import List, Optional, Dict, Any, Tuple
from padrio.client import PadrioClient
from padrio.models import ExecutionStatus


def chunk_mouse_delta(dx: int, dy: int, max_step: int = 127) -> List[Tuple[int, int]]:
    """Split arbitrary relative (dx, dy) into HID int8-safe sequential chunks."""
    if dx == 0 and dy == 0:
        return [(0, 0)]
    chunks: List[Tuple[int, int]] = []
    rem_x, rem_y = dx, dy
    while rem_x != 0 or rem_y != 0:
        step_x = max(-max_step, min(max_step, rem_x))
        step_y = max(-max_step, min(max_step, rem_y))
        chunks.append((step_x, step_y))
        rem_x -= step_x
        rem_y -= step_y
    return chunks


def format_status(status: ExecutionStatus) -> str:
    if status == ExecutionStatus.COMPLETED:
        return click.style(status.value.upper(), fg="green", bold=True)
    elif status in (ExecutionStatus.DISPATCHED, ExecutionStatus.EXECUTING, ExecutionStatus.ACCEPTED):
        return click.style(status.value.upper(), fg="cyan")
    elif status == ExecutionStatus.UNCERTAIN:
        return click.style(status.value.upper(), fg="yellow", bold=True)
    else:
        return click.style(status.value.upper(), fg="red", bold=True)


def print_receipt(resp) -> None:
    click.echo(f"Command ID : {click.style(resp.command_id, fg='white', bold=True)}")
    click.echo(f"Status     : {format_status(resp.status)}")
    if resp.error:
        click.echo(f"Error      : {click.style(resp.error, fg='red')}")
    if resp.details:
        details_dict = resp.details.model_dump(exclude_none=True)
        if details_dict:
            click.echo(f"Details    : {json.dumps(details_dict, indent=2)}")


@click.group()
@click.option("--host", default="127.0.0.1", help="Padrio daemon IP/host (default: 127.0.0.1)")
@click.option("--port", default=8765, help="Padrio daemon port (default: 8765)")
@click.option("--timeout", default=10.0, help="Socket timeout in seconds (default: 10.0)")
@click.option("--no-hud", is_flag=True, default=False, help="Disable Windows Visual Control HUD alerts for this invocation")
@click.pass_context
def cli(ctx, host: str, port: int, timeout: float, no_hud: bool):
    """Padrio: The Universal Hands for AI Agents CLI"""
    import os
    from padrio.transport import PadrioTransport
    if no_hud:
        os.environ["PADRIO_HUD"] = "0"
    ctx.ensure_object(dict)
    transport = PadrioTransport(host=host, port=port, timeout=timeout)
    ctx.obj["client"] = PadrioClient(transport=transport)


@cli.command("status")
@click.pass_context
def status_cmd(ctx):
    """Query live system, Bluetooth, and daemon status."""
    client: PadrioClient = ctx.obj["client"]
    resp = client.status()
    print_receipt(resp)


@cli.command("ping")
@click.pass_context
def ping_cmd(ctx):
    """Ping the Padrio daemon to verify connectivity."""
    client: PadrioClient = ctx.obj["client"]
    resp = client.ping()
    print_receipt(resp)


@cli.command("type")
@click.argument("text")
@click.option("--delay", default=15, help="Inter-key delay in milliseconds (default: 15)")
@click.option("--human", is_flag=True, default=False, help="Enable biological human typing cadence (log-normal delay)")
@click.option("--wpm", default=60.0, type=float, help="Target typing speed in Words Per Minute when --human is active")
@click.pass_context
def type_cmd(ctx, text: str, delay: int, human: bool, wpm: float):
    """Type an ASCII text string on the host PC."""
    client: PadrioClient = ctx.obj["client"]
    if human:
        resp = client.type_human(text=text, target_wpm=wpm)
    else:
        resp = client.type_text(text=text, inter_key_delay_ms=delay)
    print_receipt(resp)


@cli.command("key")
@click.argument("key_name")
@click.option("--hold", default=50, help="Key hold duration in milliseconds (default: 50)")
@click.pass_context
def key_cmd(ctx, key_name: str, hold: int):
    """Press and release a single key (e.g. ENTER, ESCAPE, TAB, F1-F12)."""
    client: PadrioClient = ctx.obj["client"]
    resp = client.press_key(key=key_name, hold_duration_ms=hold)
    print_receipt(resp)


@cli.command("hotkey")
@click.argument("args", nargs=-1, required=True)
@click.pass_context
def hotkey_cmd(ctx, args: List[str]):
    """Execute a modifier hotkey combination (e.g. CTRL SHIFT S or ALT F4)."""
    if len(args) < 2:
        click.echo("Error: hotkey requires at least one modifier and a key (e.g., CTRL C or ALT F4).", err=True)
        sys.exit(1)
    modifiers = [arg.upper() for arg in args[:-1]]
    key = args[-1]
    client: PadrioClient = ctx.obj["client"]
    resp = client.hotkey(modifiers=modifiers, key=key)
    print_receipt(resp)


@cli.group("mouse")
def mouse_grp():
    """Mouse control commands (move, click, scroll, etc.)."""
    pass


@mouse_grp.command("move")
@click.argument("dx", type=int)
@click.argument("dy", type=int)
@click.option("--steps", default=20, help="Number of intermediate interpolation steps")
@click.option("--human", is_flag=True, default=False, help="Enable biological cubic Bézier curve trajectory")
@click.option("--deviation", default=0.25, type=float, help="Curvature deviation factor when --human is active")
@click.pass_context
def mouse_move_cmd(ctx, dx: int, dy: int, steps: int, human: bool, deviation: float):
    """Move the mouse pointer by relative (dx, dy)."""
    client: PadrioClient = ctx.obj["client"]
    if human:
        resp = client.mouse_move_human(dx=dx, dy=dy, steps=steps, deviation=deviation)
        print_receipt(resp)
    else:
        chunks = chunk_mouse_delta(dx, dy)
        if len(chunks) > 1:
            click.echo(f"Splitting ({dx}, {dy}) into {len(chunks)} HID-safe chunks (<=127 per packet).")
        resp = None
        per_chunk_steps = max(1, steps // len(chunks)) if len(chunks) > 1 else steps
        for chunk_dx, chunk_dy in chunks:
            resp = client.mouse_move(dx=chunk_dx, dy=chunk_dy, steps=per_chunk_steps)
            if resp.status in (ExecutionStatus.FAILED, ExecutionStatus.UNCERTAIN):
                break
        if resp is not None:
            print_receipt(resp)


@mouse_grp.command("click")
@click.argument("button", default="left", type=click.Choice(["left", "right", "middle"]))
@click.option("--count", default=1, type=click.IntRange(1, 3), help="Click count (1=single, 2=double)")
@click.option("--human", is_flag=True, default=False, help="Apply biological click dwell and post-delay timing")
@click.pass_context
def mouse_click_cmd(ctx, button: str, count: int, human: bool):
    """Perform a mouse button click at the current pointer location."""
    client: PadrioClient = ctx.obj["client"]
    if human:
        resp = client.mouse_click_human(button=button, click_count=count)
    else:
        resp = client.mouse_click(button=button, click_count=count)
    print_receipt(resp)


@mouse_grp.command("scroll")
@click.argument("direction", type=click.Choice(["up", "down", "left", "right"]))
@click.argument("amount", default=3, type=int)
@click.pass_context
def mouse_scroll_cmd(ctx, direction: str, amount: int):
    """Scroll mouse wheel in the specified direction."""
    client: PadrioClient = ctx.obj["client"]
    horizontal = direction in ("left", "right")
    signed_amount = amount if direction in ("up", "right") else -amount
    resp = client.mouse_scroll(amount=signed_amount, horizontal=horizontal)
    print_receipt(resp)


@cli.command("release-all")
@click.pass_context
def release_all_cmd(ctx):
    """Release all held keys, modifiers, and mouse buttons."""
    client: PadrioClient = ctx.obj["client"]
    resp = client.release_all()
    print_receipt(resp)


@cli.command("stop")
@click.pass_context
def stop_cmd(ctx):
    """Emergency Stop: immediately halt all actions and zero inputs."""
    client: PadrioClient = ctx.obj["client"]
    resp = client.emergency_stop()
    print_receipt(resp)


@cli.command("history")
@click.option("--limit", default=15, help="Number of recent records to display")
@click.pass_context
def history_cmd(ctx, limit: int):
    """View recent command execution history and receipts from SQLite audit store."""
    client: PadrioClient = ctx.obj["client"]
    records = client.db.get_recent(limit=limit)
    if not records:
        click.echo("No command history recorded yet.")
        return

    click.echo(f"{'TIMESTAMP':<22} | {'COMMAND ID':<18} | {'ACTION':<22} | {'STATUS':<12} | {'DUR(ms)':<8}")
    click.echo("-" * 90)
    for r in records:
        ts = r["created_at"][:19].replace("T", " ")
        status_styled = format_status(ExecutionStatus(r["status"]))
        dur = str(r["duration_ms"]) if r["duration_ms"] is not None else "-"
        click.echo(f"{ts:<22} | {r['command_id']:<18} | {r['action']:<22} | {status_styled:<20} | {dur:<8}")


# ==============================================================================
# Autonomous Scraper & RPA Commands
# ==============================================================================


@cli.group("scrape")
def scrape_grp():
    """Autonomous scraping and data extraction commands."""
    pass


@scrape_grp.command("text")
@click.pass_context
def scrape_text_cmd(ctx):
    """Select all text in active window (Ctrl+A), copy (Ctrl+C), and print."""
    from padrio.scraper import PadrioScraper
    client: PadrioClient = ctx.obj["client"]
    scraper = PadrioScraper(client=client)
    try:
        text = scraper.select_all_and_copy()
        click.echo(text)
    except Exception as ex:
        click.echo(f"Scraping error: {ex}", err=True)
        sys.exit(1)


@scrape_grp.command("table")
@click.option("--pages", default=1, help="Number of pages/scrolls to scrape (default: 1)")
@click.option("--output", default=None, help="Optional output JSON or CSV file path")
@click.pass_context
def scrape_table_cmd(ctx, pages: int, output: Optional[str]):
    """Scrape tabular records from active window using hardware HID navigation."""
    from padrio.scraper import PadrioScraper
    client: PadrioClient = ctx.obj["client"]
    scraper = PadrioScraper(client=client)
    try:
        records = scraper.scrape_paged_table(pages=pages)
        if output:
            if output.endswith(".csv"):
                import csv
                if records:
                    with open(output, "w", newline="", encoding="utf-8") as f:
                        writer = csv.DictWriter(f, fieldnames=records[0].keys())
                        writer.writeheader()
                        writer.writerows(records)
                    click.echo(f"Saved {len(records)} records to {output}")
            else:
                with open(output, "w", encoding="utf-8") as f:
                    json.dump(records, f, indent=2)
                click.echo(f"Saved {len(records)} records to {output}")
        else:
            click.echo(json.dumps(records, indent=2))
    except Exception as ex:
        click.echo(f"Scraping error: {ex}", err=True)
        sys.exit(1)


@cli.group("agent")
def agent_grp():
    """Autonomous desktop agent management."""
    pass


@agent_grp.command("active-window")
@click.pass_context
def active_window_cmd(ctx):
    """Inspect active foreground window title, PID, and dimensions."""
    from padrio.agent import AutonomousAgent
    agent = AutonomousAgent()
    win = agent.get_active_window()
    click.echo(json.dumps(win, indent=2))


@agent_grp.command("focus")
@click.argument("title")
@click.pass_context
def focus_window_cmd(ctx, title: str):
    """Find and focus target window by title substring."""
    from padrio.agent import AutonomousAgent
    agent = AutonomousAgent()
    success = agent.focus_window_by_title(title)
    if success:
        click.echo(f"Successfully activated window matching '{title}'")
    else:
        click.echo(f"Could not find or focus window matching '{title}'", err=True)
        sys.exit(1)


# ==============================================================================
# Vision CLI Subsystem
# ==============================================================================


@cli.group("vision")
def vision_grp():
    """Physical and digital screen observation engine."""
    pass


@vision_grp.command("status")
def vision_status_cmd():
    """Show live status of all vision sources (Phone Camera, Capture Card, Desktop)."""
    from padrio.vision import get_vision_manager
    vm = get_vision_manager()
    status = vm.get_status()
    click.echo(json.dumps(status, indent=2))


@vision_grp.command("capture")
@click.option("--output", "-o", default=None, help="File path to save the captured screen image")
@click.option("--mode", "-m", type=click.Choice(["full", "primary", "window", "roi"]), default=None, help="Capture mode (desktop)")
@click.option("--window", "-w", default=None, help="Target window title or HWND for window mode")
@click.option("--roi", default=None, help="Region of interest: left,top,width,height (e.g. 100,100,800,600)")
def vision_capture_cmd(
    output: Optional[str],
    mode: Optional[str],
    window: Optional[str],
    roi: Optional[str]
):
    """Capture a screen frame from the active vision source."""
    from padrio.vision import get_vision_manager
    vm = get_vision_manager()

    desktop_src: Any = vm.sources.get("desktop")
    if mode or window or roi:
        roi_tuple = None
        if roi:
            try:
                parts = [int(p.strip()) for p in roi.split(",")]
                if len(parts) == 4:
                    roi_tuple = (parts[0], parts[1], parts[2], parts[3])
            except Exception:
                pass
        target_mode = mode or ("window" if window else ("roi" if roi_tuple else "full"))
        desktop_src.set_target(mode=target_mode, window=window, roi=roi_tuple)
        frame = desktop_src.capture()
    else:
        frame = vm.capture_frame()

    if frame is None:
        click.echo(click.style("Failed to capture screen image.", fg="red"), err=True)
        sys.exit(1)

    saved = vm.save_screenshot(output_path=output, frame=frame)
    if saved:
        click.echo(click.style(f"Screen captured ({frame.width}x{frame.height}) and saved to: {saved}", fg="green", bold=True))
    else:
        click.echo(click.style("Failed to save screenshot.", fg="red"), err=True)
        sys.exit(1)


@vision_grp.command("windows")
def vision_windows_cmd():
    """List visible desktop application windows available for targeting."""
    from padrio.vision import list_desktop_windows
    wins = list_desktop_windows()
    if not wins:
        click.echo(click.style("No visible top-level desktop windows found.", fg="yellow"))
    else:
        click.echo(click.style(f"Found {len(wins)} visible desktop window(s):", fg="green", bold=True))
        for w in wins:
            click.echo(f"  • [{w['hwnd']}] \"{w['title'][:65]}\" ({w['width']}x{w['height']} at {w['left']},{w['top']})")


@vision_grp.command("list-devices")
@click.option("--max-devices", "-m", default=4, help="Maximum number of device indices to scan")
def vision_list_devices_cmd(max_devices: int):
    """Scan and list connected USB webcams and video capture devices."""
    from padrio.vision import list_uvc_devices
    click.echo(f"Scanning for UVC video capture devices (indices 0..{max_devices - 1})...")
    devices = list_uvc_devices(max_devices=max_devices)
    if not devices:
        click.echo(click.style("No UVC video devices detected.", fg="yellow"))
    else:
        click.echo(click.style(f"Found {len(devices)} available video device(s):", fg="green", bold=True))
        for dev in devices:
            w, h = dev["default_resolution"]
            click.echo(f"  • Device Index {dev['device_index']}: {w}x{h}")


@vision_grp.command("set-source")
@click.argument("source_name", type=click.Choice(["phone_camera", "capture_card", "webcam", "desktop", "auto"]))
def vision_set_source_cmd(source_name: str):
    """Set the active vision source (phone_camera, capture_card, webcam, desktop, auto)."""
    from padrio.vision import get_vision_manager
    vm = get_vision_manager()
    if vm.set_source(source_name):
        click.echo(click.style(f"Active vision source set to: {source_name}", fg="green"))
    else:
        click.echo(click.style(f"Failed to set vision source to {source_name}", fg="red"), err=True)
        sys.exit(1)


@vision_grp.command("calibrate")
@click.option("--auto", is_flag=True, default=True, help="Automatically detect monitor borders in camera view")
@click.option("--source", "-s", type=click.Choice(["webcam", "capture_card", "phone_camera"]), default="webcam", help="Optical source to calibrate")
def vision_calibrate_cmd(auto: bool, source: str):
    """Calibrate external webcam or optical camera perspective to straighten angled monitor view."""
    from padrio.vision import get_vision_manager
    vm = get_vision_manager()
    click.echo(f"Attempting monitor perspective calibration on '{source}'...")
    success = vm.calibrate_camera(auto=auto, source_name=source)
    if success:
        status = vm.sources[source].get_status()
        click.echo(click.style("Calibration successful!", fg="green", bold=True))
        click.echo(f"Corners: {json.dumps(status.get('corners'))}")
    else:
        click.echo(click.style("Auto-calibration could not detect monitor borders. Please ensure monitor is in frame with good contrast.", fg="yellow"))


@cli.command("media")
@click.argument("usage")
@click.pass_context
def media_cmd(ctx, usage: str):
    """Send a Consumer Control media/presenter key (PLAY_PAUSE, NEXT_TRACK, PREV_TRACK, MUTE, VOL_UP, VOL_DOWN)."""
    client: PadrioClient = ctx.obj["client"]
    resp = client.consumer_press(usage=usage)
    print_receipt(resp)


@cli.command("doctor")
@click.option("--serial", default=None, help="Explicit Android device serial or model hint")
@click.pass_context
def doctor_cmd(ctx, serial: Optional[str]):
    """Diagnose ADB binary, connected phone, :8765 bridge, Bluetooth HID link, and descriptor readiness."""
    from padrio.adb import AdbManager, resolve_adb_binary
    port = ctx.parent.params.get("port", 8765) if ctx.parent else 8765
    import shutil
    adb_path = resolve_adb_binary()
    click.echo(f"[1/4] ADB Binary : {adb_path}")
    mgr = AdbManager(target_serial=serial, port=port)
    devices = mgr.list_devices()
    if not devices:
        if adb_path == "adb" and shutil.which("adb") is None:
            click.echo(click.style("[1/4] ADB Missing: Install via 'winget install Google.PlatformTools' and ensure adb is on PATH.", fg="red"))
        else:
            click.echo(click.style("[2/4] Devices    : NONE (connect USB ADB or run adb connect <ip>:<port>)", fg="red"))
        sys.exit(1)
    click.echo(f"[2/4] Devices    : {len(devices)} found -> {', '.join(f'{d.serial}({d.state})' for d in devices)}")
    unauthorized = [d for d in devices if d.state == "unauthorized"]
    chosen = mgr.discover_target()
    if not chosen:
        if unauthorized:
            click.echo(click.style("[3/4] Forward    : Device unauthorized — tap 'Allow USB debugging' on your Android phone and retry.", fg="red"))
        else:
            click.echo(click.style("[3/4] Forward    : No authorized ADB device selected (check offline/USB cable).", fg="red"))
        sys.exit(1)
    fwd_ok = mgr.ensure_forward()
    click.echo(f"[3/4] Forward    : tcp:{port} -> {chosen.serial} ({'OK' if fwd_ok else 'FAILED'})")
    client: PadrioClient = ctx.obj["client"]
    ping_resp = client.ping()
    status_resp = client.status()
    click.echo(f"[4/4] Daemon     : ping={ping_resp.status.value}, status={status_resp.status.value}")
    if status_resp.details:
        if status_resp.details.mcp_enabled is False:
            mode_label = status_resp.details.workspace_mode or "REMOTE"
            click.echo(
                click.style(
                    f"[WARN] MCP Gate  : Locked in '{mode_label}' mode. Switch Workspace Mode -> 'AI Operator' in Padrio app to unlock :8765 execution.",
                    fg="yellow",
                    bold=True,
                )
            )
        click.echo(json.dumps(status_resp.details.model_dump(exclude_none=True), indent=2))


@cli.command("setup")
@click.option("--serial", default=None, help="Explicit Android device serial to bind in MCP config")
@click.option("--uvx", "use_uvx", is_flag=True, default=False, help="Emit portable uvx MCP config instead of local python path")
@click.pass_context
def setup_cmd(ctx, serial: Optional[str], use_uvx: bool):
    """Zero-config wizard: discover ADB, select device, verify bridge, and print Claude MCP JSON."""
    from padrio.adb import AdbManager
    port = ctx.parent.params.get("port", 8765) if ctx.parent else 8765
    mgr = AdbManager(target_serial=serial, port=port)
    all_devices = mgr.list_devices()
    unauthorized = [d for d in all_devices if d.state == "unauthorized"]
    if unauthorized and not any(d.state == "device" for d in all_devices):
        click.echo(click.style("Note: Found unauthorized ADB device — accept the 'Allow USB debugging' prompt on your phone.", fg="yellow", bold=True))
    devices = [d for d in all_devices if d.state == "device"]
    chosen_serial = serial
    if not chosen_serial:
        if len(devices) == 1:
            chosen_serial = devices[0].serial
        elif len(devices) > 1:
            click.echo("Multiple authorized Android devices found:")
            for idx, dev in enumerate(devices, start=1):
                click.echo(f"  {idx}. {dev.serial} ({dev.model or dev.product or 'Android'})")
            choice = click.prompt("Select device number", type=int, default=1)
            chosen_serial = devices[max(0, min(len(devices) - 1, choice - 1))].serial
        else:
            chosen_serial = ""

    if chosen_serial:
        AdbManager(target_serial=chosen_serial, port=port).ensure_forward()

    # Non-fatal :8765 readiness probe so users see immediately if Workspace Mode locks MCP
    try:
        from padrio.transport import PadrioTransport
        probe_host = ctx.parent.params.get("host", "127.0.0.1") if ctx.parent else "127.0.0.1"
        probe_client = PadrioClient(transport=PadrioTransport(host=probe_host, port=port, timeout=1.5))
        status_resp = probe_client.status()
        details = status_resp.details
        if details and details.mcp_enabled is False:
            mode_name = details.workspace_mode or "REMOTE/POWER"
            click.echo(
                click.style(
                    f"Warning: Phone Workspace Mode is '{mode_name}' (:8765 MCP gate locked). "
                    "Switch Workspace Mode to 'AI Operator' in the Padrio app before using MCP tools.",
                    fg="yellow",
                    bold=True,
                )
            )
        elif status_resp.status == ExecutionStatus.COMPLETED:
            click.echo(click.style(f"Bridge ready on 127.0.0.1:{port} (AI Operator enabled).", fg="green"))
    except Exception:
        click.echo(
            click.style(
                f"Note: Padrio app not reachable on 127.0.0.1:{port} yet. Open Padrio on phone and switch to AI Operator.",
                fg="yellow",
            )
        )

    mcp_entry = (
        {"command": "uvx", "args": ["padrio", "mcp"]}
        if use_uvx
        else {"command": sys.executable, "args": ["-m", "padrio.mcp_server"]}
    )
    config_snippet = {
        "mcpServers": {
            "padrio": {
                **mcp_entry,
                "env": {
                    "PADRIO_PORT": str(port),
                    **({"PADRIO_DEVICE": chosen_serial} if chosen_serial else {})
                }
            }
        }
    }
    click.echo(click.style("Copy into claude_desktop_config.json:", fg="green", bold=True))
    click.echo(json.dumps(config_snippet, indent=2))


@cli.command("mcp")
def mcp_cmd():
    """Run the Padrio Model Context Protocol (MCP) stdio server."""
    from padrio.mcp_server import main as mcp_main
    mcp_main()


@cli.command("hud")
@click.option("--hud-port", default=8766, help="Local UDP port to receive live CLI/agent HUD pulses (default: 8766)")
def hud_cmd(hud_port: int):
    """Launch persistent click-through Windows Visual Control HUD indicator (Ctrl+C to stop)."""
    from padrio.hud import run_standalone_hud_server
    click.echo(f"Padrio Visual HUD running on WinSta0\\Default (IPC UDP 127.0.0.1:{hud_port}). Press Ctrl+C to stop.")
    run_standalone_hud_server(port=hud_port)


if __name__ == "__main__":
    cli()
