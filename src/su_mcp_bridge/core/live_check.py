"""Checks of the open SketchUp model, made on a temporary saved copy.

``model.save_copy`` leaves the path, the title and the modified state of the open document alone.
The copy is read with OpenSKP and deleted again.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from su_mcp_bridge.transport.ws_client import BridgeError

# Sends one request to the plugin: method, parameters
Send = Callable[[str, dict[str, Any]], Any]


def _old_plugin(message: str, code: int | None) -> bool:
    text = message.lower()
    return code == -32601 or "method not found" in text or "unknown method" in text


def _save_copy(send: Send, path: str) -> dict[str, Any] | None:
    """Save a copy of the open model to *path*. Returns an error, or None."""
    try:
        reply = send("lifecycle.save_copy", {"path": path})
    except BridgeError as exc:
        reply = {"error": str(exc), "code": exc.code}
    if isinstance(reply, dict) and reply.get("error"):
        message, code = str(reply["error"]), reply.get("code")
        if not _old_plugin(message, code):
            return reply
        return {
            "error": (
                "The installed SketchUp Ruby plugin does not support 'lifecycle.save_copy'. "
                "Update the SAIE Ruby plugin (for example with scripts/install_plugin.ps1 or "
                "scripts/install_plugin.sh) and restart SketchUp. Nothing was checked, and "
                "lifecycle.save_as is not used instead, so your open document path is never "
                "altered."
            ),
            "code": code if code is not None else -32601,
            "bridge_error": message,
        }
    if not isinstance(reply, dict) or reply.get("status") != "saved":
        return {
            "error": "Failed to save temporary .skp copy through the SketchUp bridge.",
            "save_result": reply,
        }
    if not os.path.isfile(path):
        return {
            "error": f"Bridge reported save succeeded, but file was not found at {path}",
            "save_result": reply,
        }
    return None


@contextmanager
def saved_copy(send: Send) -> Iterator[tuple[str, dict[str, Any] | None]]:
    """A temporary copy of the open model: its path, and an error if it could not be saved."""
    with tempfile.TemporaryDirectory(prefix="saie_live_") as folder:
        path = os.path.join(folder, "copy.skp")
        yield path, _save_copy(send, path)


def detect_clashes(
    send: Send,
    tolerance_mm: float = 5.0,
    ignore_tags: list[str] | None = None,
    max_results: int = 50,
) -> dict[str, Any]:
    """:func:`file_check` for the model that is open in SketchUp, with the same result."""
    from su_mcp_bridge.core.file_check import file_check

    with saved_copy(send) as (path, error):
        if error is not None:
            return error
        result = file_check(
            path, tolerance_mm=tolerance_mm, ignore_tags=ignore_tags, max_results=max_results
        )
    # The copy is gone, so its path would only mislead
    result.pop("path", None)
    return {**result, "checked_via": "bridge_save_copy_and_openskp"}
