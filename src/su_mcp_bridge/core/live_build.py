"""Build a ``file_build`` plan into the model that is open in SketchUp."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Callable
from typing import Any

from su_mcp_bridge.transport.ws_client import BridgeError

METHOD = "ops.live_build.put"

# Sends one request to the plugin: method, parameters
Send = Callable[[str, dict[str, Any]], Any]


def build_live(
    send: Send,
    name: str,
    plan: dict[str, Any] | None = None,
    plan_path: str | None = None,
    position_mm: list[float] | None = None,
    rotation_deg: float | None = None,
    replace_changed: bool = False,
) -> dict[str, Any]:
    """Write *plan* to a temporary file and let the plugin put it into the open model."""
    from su_mcp_bridge.core.file_mode import file_build

    if not name.strip():
        return {"error": "name is required: the build is found again and replaced by it."}
    if position_mm is not None and len(position_mm) != 3:
        return {"error": "position_mm needs three numbers: [x, y, z]."}
    params: dict[str, Any] = {"name": name.strip(), "replace_changed": replace_changed}
    if position_mm is not None:
        params["position_mm"] = position_mm
    if rotation_deg is not None:
        params["rotation_deg"] = rotation_deg
    with tempfile.TemporaryDirectory(prefix="saie_live_", ignore_cleanup_errors=True) as folder:
        path = os.path.join(folder, "build.skp")
        built = file_build(plan=plan, out_path=path, plan_path=plan_path)
        if built.get("error"):
            return {**built, "model": "Nothing was sent to SketchUp."}
        try:
            reply = send(METHOD, {**params, "path": path})
        except BridgeError as exc:
            reply = {"error": str(exc), "code": exc.code}
        if isinstance(reply, dict) and reply.get("code") == -32601:
            reply = {
                "error": "The SAIE plugin in SketchUp is older than this tool. Run "
                "scripts/install_plugin.ps1 (Windows) or scripts/install_plugin.sh (macOS), then "
                "open SketchUp again. The model is unchanged."
            }
    if not isinstance(reply, dict) or reply.get("error"):
        return reply if isinstance(reply, dict) else {"error": f"Unexpected reply: {reply!r}"}
    # The file is gone, so what is said about it would only mislead
    about_file = ("output_path", "size_bytes", "status", "format")
    notes = list(built.get("notes") or [])
    if _has_scenes(plan, plan_path):
        notes.append("The scenes of the plan were not added: they work only in a file.")
    for was, now in (reply.get("renamed_materials") or {}).items():
        notes.append(f"The model already has another material '{was}', so this one is '{now}'.")
    rest = {k: v for k, v in built.items() if k not in about_file and k != "notes"}
    return {**rest, **reply, **({"notes": notes} if notes else {})}


def _has_scenes(plan: dict[str, Any] | None, plan_path: str | None) -> bool:
    if plan is None and plan_path:
        import json
        import pathlib

        plan = json.loads(pathlib.Path(plan_path).read_text(encoding="utf-8"))
    return bool((plan or {}).get("scenes"))
