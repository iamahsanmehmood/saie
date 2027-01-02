"""core/lifecycle.py — SketchUp application lifecycle control.

Start, stop, and restart SketchUp from Python. Also provides
file operations (save, open, new) via the bridge RPC.
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import Any

from .logger import get_logger

winreg: Any
try:
    import winreg
except ImportError:  # only on Windows
    winreg = None

log = get_logger(__name__)

# The versions that are looked for, best first
_VERSIONS = ("2025", "2024")


class SketchUpNotFound(RuntimeError):
    """SketchUp.exe is in none of the places that were looked in."""


def _registry_folders(version: str) -> list[Path]:
    """The install folders that Windows has on record for a SketchUp version."""
    if winreg is None:
        return []
    found = []
    base = rf"SOFTWARE\SketchUp\SketchUp {version}"
    # The installer of 2025 writes a key InstallLocation with the folder as its default value
    for name, value in ((base, "InstallDir"), (rf"{base}\InstallLocation", "")):
        try:
            access = winreg.KEY_READ | winreg.KEY_WOW64_64KEY
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, name, 0, access) as key:
                folder = winreg.QueryValueEx(key, value)[0]
        except OSError:
            continue
        if folder:
            found.append(Path(str(folder)))
    return found


def _places(versions: tuple[str, ...] = _VERSIONS) -> list[Path]:
    """Every path where SketchUp.exe can be, in the order in which they are looked at."""
    roots = [
        os.environ.get("PROGRAMFILES") or r"C:\Program Files",
        os.environ.get("PROGRAMFILES(X86)") or r"C:\Program Files (x86)",
    ]
    places = []
    for version in versions:
        folders = _registry_folders(version)
        folders += [Path(root) / "SketchUp" / f"SketchUp {version}" for root in roots]
        for folder in folders:
            # SketchUp 2025 is one folder deeper than the versions before it
            places += [folder / "SketchUp" / "SketchUp.exe", folder / "SketchUp.exe"]
    return list(dict.fromkeys(places))


def installed_sketchup(version: str) -> Path | None:
    """SketchUp.exe of one version, or None when that version is not installed."""
    return next((place for place in _places((version,)) if place.is_file()), None)


def find_sketchup_exe() -> Path:
    """The path of SketchUp.exe: ``SKETCHUP_EXE`` if it is set, else the automatic search.

    Raises :class:`SketchUpNotFound`, which names the places that were looked in.
    """
    own = os.environ.get("SKETCHUP_EXE", "").strip().strip('"')
    if own:
        if Path(own).is_file():
            log.info(f"Found SketchUp via SKETCHUP_EXE env: {own}")
            return Path(own)
        raise SketchUpNotFound(
            f"SKETCHUP_EXE is set to {own}, but there is no such file. Correct it, or remove it "
            "to search in the usual places."
        )
    places = _places()
    for place in places:
        if place.is_file():
            log.info(f"Found SketchUp: {place}")
            return place
    raise SketchUpNotFound(
        "Could not find SketchUp. Looked in:\n"
        + "\n".join(f"  {place}" for place in places)
        + "\nSet SKETCHUP_EXE to the full path of SketchUp.exe if it is somewhere else."
    )


def _set_active_port(port: int):
    port_file = Path.home() / ".su_mcp_port"
    with open(port_file, "w") as f:
        f.write(str(port))


def _find_sketchup_with_model(filepath: str) -> int | None:
    """Scan ports 9876-9885 to find if a SketchUp instance already has this model open."""
    import os

    from su_mcp_bridge.transport.ws_client import SketchUpWSClient

    abs_path = os.path.abspath(filepath).lower()
    for port in range(9876, 9886):
        try:
            # Short timeout since we just want to know if it's there
            with SketchUpWSClient(port=port, timeout=1.0) as client:
                res = client.send_request("lifecycle.model_info")
                if res and isinstance(res, dict):
                    open_path = res.get("path")
                    if open_path and os.path.abspath(open_path).lower() == abs_path:
                        return port
        except Exception:
            continue
    return None


def start_sketchup(filepath: str = "", wait_for_bridge: bool = True, timeout: int = 60) -> Any:
    """Launch SketchUp, optionally opening a file.

    Without a file SketchUp shows its Welcome window, and the bridge starts only when somebody
    has chosen a template there. Ask :func:`bridge_is_up` afterwards.

    Args:
        filepath: Path to .skp file to open (optional)
        wait_for_bridge: If True, wait for the WebSocket bridge to become available
        timeout: Seconds to wait for bridge connection

    Returns:
        The subprocess.Popen object. Raises SketchUpNotFound if there is no SketchUp.exe.
    """
    exe = find_sketchup_exe()

    if filepath and Path(filepath).exists():
        found_port = _find_sketchup_with_model(filepath)
        if found_port:
            log.info(
                f"Model already open in SketchUp (port {found_port}). Switching active context."
            )
            _set_active_port(found_port)

            class ExistingProc:
                pid = "existing"

            return ExistingProc()

    cmd = [str(exe)]
    if filepath and Path(filepath).exists():
        cmd.append(filepath)

    log.info(f"Starting SketchUp: {' '.join(cmd)}")
    proc = subprocess.Popen(cmd)

    if wait_for_bridge:
        _wait_for_bridge_connection(timeout)

    return proc


def bridge_is_up() -> bool:
    """True when the plugin answers in an open SketchUp."""
    return _wait_for_bridge_connection(timeout=1)


def _wait_for_bridge_connection(timeout: int = 60) -> bool:
    """Poll until the WebSocket bridge accepts connections."""
    from su_mcp_bridge.transport.ws_client import (
        BridgeConnectionError,
        SketchUpWSClient,
        resolve_bridge_port,
    )

    host = os.environ.get("SKETCHUP_HOST", "localhost")
    port = resolve_bridge_port()

    start = time.time()
    while time.time() - start < timeout:
        try:
            client = SketchUpWSClient(host=host, port=port, timeout=5)
            client.connect()
            client.disconnect()
            log.info("Bridge connection established")
            return True
        except BridgeConnectionError:
            time.sleep(1)

    log.warning(f"Bridge did not become available within {timeout}s")
    return False


def close_sketchup(discard_changes: bool = False) -> dict:
    """Ask SketchUp to close.

    With unsaved changes SketchUp stays open and the answer has an ``error``, unless
    ``discard_changes`` gives them up.
    """
    from su_mcp_bridge.transport.ws_client import (
        BridgeConnectionError,
        SketchUpWSClient,
        resolve_bridge_port,
    )

    host = os.environ.get("SKETCHUP_HOST", "localhost")
    port = resolve_bridge_port()

    try:
        client = SketchUpWSClient(host=host, port=port, timeout=10)
        client.connect()
        try:
            return client.send_request("lifecycle.close", {"discard_changes": discard_changes})
        finally:
            client.disconnect()
    except BridgeConnectionError as e:
        return {"status": "not_running", "detail": str(e)}
    except Exception as e:
        log.error(f"Failed to close SketchUp: {e}")
        return {"error": str(e)}


def restart_sketchup(filepath: str = "", timeout: int = 60, discard_changes: bool = False) -> dict:
    """Close SketchUp, wait until it is gone, then start it again.

    When it does not close, nothing is started and ``restarted`` is False.
    """
    find_sketchup_exe()  # Do not close what cannot be started again
    close_result = close_sketchup(discard_changes)
    if close_result.get("error"):
        return {"close_result": close_result, "restarted": False}
    if close_result.get("status") != "not_running":
        end = time.time() + 30
        while bridge_is_up():
            if time.time() > end:
                error = "SketchUp did not close. It may be waiting for an answer in a window."
                return {"close_result": {"error": error}, "restarted": False}
            time.sleep(1)
        time.sleep(2)  # The plugin stops answering a moment before SketchUp is gone
    start_sketchup(filepath, wait_for_bridge=True, timeout=timeout)
    return {"close_result": close_result, "restarted": True}
