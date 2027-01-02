"""
mcp_server/server.py — MCP Server for the SU MCP Bridge
=============================================================

Exposes the SketchUp bridge operations as MCP tools that can be consumed
by Claude Desktop, Claude Code, Cursor, Cline, and other MCP clients.

Usage (stdio, for Claude Desktop / Claude Code):
    python -m su_mcp_bridge.mcp_server.server

Configuration in claude_desktop_config.json:
    {
      "mcpServers": {
        "sketchup": {
          "command": "python",
          "args": ["-m", "su_mcp_bridge.mcp_server.server"]
        }
      }
    }
"""

from __future__ import annotations

import base64
import json
import math
import os
import sys
from typing import Any

try:
    from mcp.server.mcpserver import Image as MCPImage
except ImportError:
    from mcp.server.fastmcp.utilities.types import Image as MCPImage  # type: ignore[no-redef]

# Ensure src/ is importable when run as a script.
_src = os.path.join(os.path.dirname(__file__), "..", "..")
if _src not in sys.path:
    sys.path.insert(0, os.path.abspath(_src))

from su_mcp_bridge import __version__  # noqa: E402
from su_mcp_bridge.core.config import get_config  # noqa: E402
from su_mcp_bridge.core.logger import get_logger  # noqa: E402
from su_mcp_bridge.mcp_server.tool_groups import SaieServer  # noqa: E402
from su_mcp_bridge.transport.ws_client import (  # noqa: E402
    BridgeConnectionError,
    BridgeError,
    BridgeTimeout,
    SketchUpWSClient,
    resolve_bridge_port,
)

log = get_logger(__name__)

# ---------------------------------------------------------------------------
# MCP Server instance
# ---------------------------------------------------------------------------

mcp = SaieServer(
    "SAIE — SketchUp Automation & Intelligence Engine",
    instructions=(
        "Control SketchUp 2025 for architectural modeling or inspect, build, and export "
        ".skp files directly on disk using file_* tools with no SketchUp running. "
        "MANDATORY PROJECT INTAKE (analyse first, ask once, then work): "
        "1) Before creating or modifying any model geometry, read everything the user gave "
        "(brief, drawings, .skp files, photos) with SAIE's read-only tools (drawing_read, "
        "file_info, file_tree, file_quantities, file_view, standards_lookup, etc.) and write a short Findings Sheet "
        "covering what each drawing/file shows, scales, construction system, project location "
        "and its standards (or Not Known — never guess), clear quantities/dimensions, and "
        "every gap or conflict. "
        "2) In the same single message, ask ALL open questions grouped by category "
        "(Location & Code, System & Sizes, Scope, Missing Dimensions, Conflicts), with a "
        "concrete proposed default on every question so the user can accept in one reply. "
        "Never start modelling before intake when gaps or conflicts exist, and never ask "
        "one question at a time. "
        "3) Once confirmed, work end-to-end without stopping for small things; visually inspect "
        "every .skp you build offline with file_view (e.g. iso_se, front, top with cut_z_mm), "
        "run file_check on all of it (without ignore_tags) and file_walk if it has a stair, "
        "and never call a model clean when a part was not checked; ask again only when something new and blocking appears, and explain why it blocks continuing. "
        "Before calling tools, read the relevant domain skill via MCP prompts or "
        "MCP resources (see AGENTS.md at the repo root for when to read each): "
        "'project-intake' (saie://skills/project-intake), "
        "'sketchup-modelling' (saie://skills/sketchup-modelling), "
        "'reading-drawings' (saie://skills/reading-drawings), "
        "'construction-basics' (saie://skills/construction-basics), "
        "'construction-systems' (saie://skills/construction-systems), "
        "'lgs-framing' (saie://skills/lgs-framing), and "
        "'takeoff-and-quantities' (saie://skills/takeoff-and-quantities). "
        "A tool these skills name that is not in your list is an action of a group tool "
        "(sketchup_query, sketchup_view, sketchup_edit, check, library, file_more): call the "
        "group with action = that name and args = its values. "
        "Create/modify/delete walls, openings, slabs, roofs, components, "
        "materials, and primitives. Capture views and query model state. "
        "Read/write BIM metadata attributes on any entity. "
        "All dimensions are in millimeters. Entity IDs are stable strings."
    ),
)

# ---------------------------------------------------------------------------
# Shared bridge client — lazy-connected singleton
# ---------------------------------------------------------------------------

_client: SketchUpWSClient | None = None


def _get_client() -> SketchUpWSClient:
    """Return the shared bridge client, connecting on first use."""
    global _client
    if _client is None:
        host = os.environ.get("SKETCHUP_HOST", "localhost")
        port = resolve_bridge_port()
        _client = SketchUpWSClient(host=host, port=port, timeout=30)
    if not _client.is_connected:
        _client.connect()
    return _client


_DIALOG_HINT = (
    "It may be waiting for an answer in a window of its own, such as 'Purge Unused?' when "
    "saving. Ask the user to look at SketchUp and answer it, then read the model again "
    "before you repeat the command: it may have run."
)


def _call(method: str, params: dict | None = None, timeout: float | None = None) -> Any:
    """Send a JSON-RPC request to the SketchUp bridge and return the result."""
    from su_mcp_bridge.transport.ws_client import SketchUpWSClient

    # Auto-scale timeout for batch calls based on the number of sub-ops.
    if timeout is None and method == "ops.batch":
        n_ops = len((params or {}).get("ops", []))
        timeout = SketchUpWSClient.batch_timeout(n_ops)
    try:
        client = _get_client()
    except BridgeConnectionError as e:
        return {
            "error": "Cannot connect to SketchUp: it is not open, or its SU MCP Bridge plugin is not running. "
            "Ask the user to open SketchUp 2025. Without SketchUp, use the file_* tools "
            "(file_build, file_view, file_check, ...), which work on .skp files.",
            "detail": str(e),
        }
    except BridgeTimeout as e:
        return {"error": f"SketchUp did not answer in time. {_DIALOG_HINT}", "detail": str(e)}
    except BridgeError as e:
        return {"error": str(e), "code": e.code}
    try:
        return client.send_request(method, params or {}, timeout=timeout)
    except BridgeConnectionError as e:
        return {"error": f"Lost the connection to SketchUp. {_DIALOG_HINT}", "detail": str(e)}
    except BridgeTimeout as e:
        return {"error": f"SketchUp did not answer in time. {_DIALOG_HINT}", "detail": str(e)}
    except BridgeError as e:
        return {"error": str(e), "code": e.code}


# ===========================================================================
# SYSTEM TOOLS
# ===========================================================================


@mcp.tool()
def ping() -> str:
    """Test connectivity to the SketchUp bridge. Returns pong if alive."""
    result = _call("ping")
    return json.dumps(result, indent=2)


@mcp.tool()
def hello() -> str:
    """Handshake with the SketchUp bridge. Returns plugin version and capabilities."""
    result = _call("hello", {"client_version": __version__})
    return json.dumps(result, indent=2)


@mcp.tool()
def capture_view(
    preset: str = "iso",
    resolution: str = "med",
    style: str = "default",
    entity_id: str | None = None,
    ai_id: str | None = None,
    name: str | None = None,
    isolate: bool = False,
) -> str:
    """Capture a screenshot of the SketchUp view. Optionally target a specific component.

    Args:
        preset: Camera preset: "plan", "iso", "elev_n", "elev_s", "elev_e", "elev_w" (default: "iso")
        resolution: "low", "med", "high", "ultra" (default: "med")
        style: Rendering style: "default", "hidden_line", "wireframe", "shaded", "shaded_tex", "monochrome", "xray"
        entity_id: Persistent ID of a specific component to focus on.
        ai_id: Custom AI ID of a specific component to focus on.
        name: Name of a specific component to focus on.
        isolate: If True, temporarily hides all other entities in the model to capture only the target.
    """
    params = {
        "preset": preset,
        "resolution": resolution,
        "style": style,
        "isolate": isolate,
    }
    if entity_id:
        params["entity_id"] = entity_id
    if ai_id:
        params["ai_id"] = ai_id
    if name:
        params["name"] = name

    result = _call("view.capture", params)
    return json.dumps(result, indent=2)


# ===========================================================================
# WALL TOOLS
# ===========================================================================


@mcp.tool()
def create_wall(
    ai_id: str,
    centerline: list[list[float]],
    thickness_mm: float = 150,
    height_mm: float = 2800,
    level: str = "GF",
) -> str:
    """Create a wall from two centerline points.

    Args:
        ai_id: Unique identifier for this wall (e.g. "W1", "W_SOUTH")
        centerline: Two points [[x1,y1],[x2,y2]] in millimeters
        thickness_mm: Wall thickness in mm (default 150)
        height_mm: Wall height in mm (default 2800)
        level: Level/layer name (default "GF")
    """
    result = _call(
        "ops.wall.create",
        {
            "ai_id": ai_id,
            "centerline": centerline,
            "thickness_mm": thickness_mm,
            "height_mm": height_mm,
            "level": level,
        },
    )
    return json.dumps(result, indent=2)


@mcp.tool()
def modify_wall(
    ai_id: str,
    centerline: list[list[float]],
    thickness_mm: float = 150,
    height_mm: float = 2800,
    level: str = "GF",
) -> str:
    """Modify an existing wall (delete + recreate). Re-cut openings after calling this.

    Args:
        ai_id: ID of the wall to modify
        centerline: New centerline [[x1,y1],[x2,y2]] in mm
        thickness_mm: New thickness in mm
        height_mm: New height in mm
        level: Level/layer name
    """
    result = _call(
        "ops.wall.modify",
        {
            "ai_id": ai_id,
            "centerline": centerline,
            "thickness_mm": thickness_mm,
            "height_mm": height_mm,
            "level": level,
        },
    )
    return json.dumps(result, indent=2)


@mcp.tool()
def delete_wall(ai_id: str) -> str:
    """Delete a wall by its ai_id.

    Args:
        ai_id: ID of the wall to delete
    """
    result = _call("ops.wall.delete", {"ai_id": ai_id})
    return json.dumps(result, indent=2)


# ===========================================================================
# OPENING TOOLS
# ===========================================================================


_VALID_GENERATE_FRAMES = frozenset({"door", "window"})
_BATCH_OPENING_KEYS = frozenset(
    {"ai_id", "offset_mm", "width_mm", "height_mm", "sill_mm", "generate_frame"}
)


@mcp.tool()
def cut_opening(
    ai_id: str,
    wall_id: str,
    offset_mm: float,
    width_mm: float,
    height_mm: float,
    sill_mm: float = 0,
    generate_frame: str | None = None,
) -> str:
    """Cut a door or window opening in an existing wall using boolean subtraction.

    For multiple openings on the same wall, prefer ``cut_openings`` so all openings
    are combined into a single boolean subtract via ``ops.opening.batch_cut``.

    Args:
        ai_id: Unique identifier for this opening (e.g. "DOOR_1")
        wall_id: ai_id of the wall to cut
        offset_mm: Distance from wall start along centerline (mm)
        width_mm: Opening width in mm
        height_mm: Opening height in mm
        sill_mm: Height above floor in mm (0 for doors, ~900 for windows)
        generate_frame: Optional frame geometry to build in the wall's local
            coordinate frame ("door" or "window"); omit or pass None for no frame.
    """
    params: dict[str, Any] = {
        "ai_id": ai_id,
        "wall_id": wall_id,
        "offset_mm": offset_mm,
        "width_mm": width_mm,
        "height_mm": height_mm,
        "sill_mm": sill_mm,
    }
    if generate_frame is not None and generate_frame != "":
        if generate_frame not in _VALID_GENERATE_FRAMES:
            return json.dumps(
                {"error": (f"generate_frame must be 'door' or 'window', got {generate_frame!r}.")},
                indent=2,
            )
        params["generate_frame"] = generate_frame
    result = _call("ops.opening.cut", params)
    return json.dumps(result, indent=2)


@mcp.tool()
def cut_openings(
    wall_id: str,
    openings: list[dict[str, Any]],
    tags: list[str] | None = None,
) -> str:
    """Cut multiple door/window openings on one wall in a single boolean subtract.

    Routes through ``ops.opening.batch_cut`` so all opening voids on ``wall_id``
    are merged into one combined cutter before subtracting once from the wall,
    avoiding the progressive geometry degradation of sequential cuts on one wall.

    Args:
        wall_id: ai_id of the target wall.
        openings: Non-empty list of opening spec dicts, each with:
            - ``offset_mm`` (float): Distance from wall start along centerline (mm)
            - ``width_mm`` (float): Opening width (mm, > 0)
            - ``height_mm`` (float): Opening height (mm, > 0)
            - ``sill_mm`` (float, optional): Sill height above floor (mm, default 0)
            - ``ai_id`` (str, optional): Unique opening identifier (e.g. "WIN_1")
            - ``generate_frame`` (str, optional): ``"door"`` or ``"window"`` to build
              an aligned frame in the wall's local coordinate space
        tags: Optional list of tag strings applied to the resulting wall.
    """
    if not isinstance(wall_id, str) or not wall_id.strip():
        return json.dumps(
            {"error": "wall_id is required and must be a non-empty string."}, indent=2
        )
    if not isinstance(openings, list) or not openings:
        return json.dumps(
            {"error": "openings must be a non-empty list of opening specs."}, indent=2
        )

    normalized_openings: list[dict[str, Any]] = []
    for idx, spec in enumerate(openings):
        if not isinstance(spec, dict):
            return json.dumps(
                {"error": f"openings[{idx}] must be an object/dict, got {type(spec).__name__}."},
                indent=2,
            )
        unknown = sorted(set(spec.keys()) - _BATCH_OPENING_KEYS)
        if unknown:
            return json.dumps(
                {"error": f"openings[{idx}] has unknown key(s): {', '.join(unknown)}."},
                indent=2,
            )

        out_spec: dict[str, Any] = {}
        if "ai_id" in spec and spec["ai_id"] is not None:
            if not isinstance(spec["ai_id"], str) or not spec["ai_id"].strip():
                return json.dumps(
                    {"error": f"openings[{idx}].ai_id must be a non-empty string."},
                    indent=2,
                )
            out_spec["ai_id"] = spec["ai_id"]

        for req_key in ("offset_mm", "width_mm", "height_mm"):
            if req_key not in spec:
                return json.dumps(
                    {"error": f"openings[{idx}].{req_key} is required."},
                    indent=2,
                )
            val = spec[req_key]
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
                return json.dumps(
                    {"error": f"openings[{idx}].{req_key} must be a finite number."},
                    indent=2,
                )
            fval = float(val)
            if req_key in ("width_mm", "height_mm") and fval <= 0:
                return json.dumps(
                    {"error": f"openings[{idx}].{req_key} must be > 0, got {fval}."},
                    indent=2,
                )
            out_spec[req_key] = fval

        sill_val = spec.get("sill_mm", 0)
        if (
            isinstance(sill_val, bool)
            or not isinstance(sill_val, (int, float))
            or not math.isfinite(sill_val)
        ):
            return json.dumps(
                {"error": f"openings[{idx}].sill_mm must be a finite number."},
                indent=2,
            )
        out_spec["sill_mm"] = float(sill_val)

        gen = spec.get("generate_frame")
        if gen is not None and gen != "":
            if not isinstance(gen, str) or gen not in _VALID_GENERATE_FRAMES:
                return json.dumps(
                    {
                        "error": (
                            f"openings[{idx}].generate_frame must be 'door' or 'window', "
                            f"got {gen!r}."
                        )
                    },
                    indent=2,
                )
            out_spec["generate_frame"] = gen

        normalized_openings.append(out_spec)

    params: dict[str, Any] = {"wall_id": wall_id, "openings": normalized_openings}
    if tags is not None:
        params["tags"] = tags
    result = _call("ops.opening.batch_cut", params)
    return json.dumps(result, indent=2)


@mcp.tool()
def modify_opening(
    ai_id: str,
    wall_id: str = "",
    offset_mm: float = 0,
    width_mm: float = 0,
    height_mm: float = 0,
    sill_mm: float = 0,
) -> str:
    """Modify an existing opening. Rebuilds the wall with updated opening params.

    Args:
        ai_id: ID of the opening to modify
        wall_id: Wall containing the opening (auto-detected if empty)
        offset_mm: New offset from wall start (mm)
        width_mm: New width (mm)
        height_mm: New height (mm)
        sill_mm: New sill height (mm)
    """
    params: dict[str, Any] = {"ai_id": ai_id}
    if wall_id:
        params["wall_id"] = wall_id
    if offset_mm:
        params["offset_mm"] = offset_mm
    if width_mm:
        params["width_mm"] = width_mm
    if height_mm:
        params["height_mm"] = height_mm
    if sill_mm:
        params["sill_mm"] = sill_mm
    result = _call("ops.opening.modify", params)
    return json.dumps(result, indent=2)


@mcp.tool()
def delete_opening(ai_id: str, wall_id: str = "") -> str:
    """Delete an opening. Rebuilds the wall without this opening.

    Args:
        ai_id: ID of the opening to delete
        wall_id: Wall containing the opening (auto-detected if empty)
    """
    params: dict[str, Any] = {"ai_id": ai_id}
    if wall_id:
        params["wall_id"] = wall_id
    result = _call("ops.opening.delete", params)
    return json.dumps(result, indent=2)


# ===========================================================================
# SLAB TOOLS
# ===========================================================================


@mcp.tool()
def create_slab(
    ai_id: str,
    polygon: list[list[float]],
    thickness_mm: float = 150,
    top_or_bottom: str = "bottom",
    base_z_mm: float = 0,
) -> str:
    """Create a floor or ceiling slab from a polygon outline.

    Args:
        ai_id: Unique identifier (e.g. "SLAB_GF")
        polygon: CCW outline points [[x,y],...] in mm, at least 3 points
        thickness_mm: Slab thickness (default 150)
        top_or_bottom: "top" or "bottom" relative to base_z
        base_z_mm: Base elevation in mm
    """
    result = _call(
        "ops.slab.create",
        {
            "ai_id": ai_id,
            "polygon": polygon,
            "thickness_mm": thickness_mm,
            "top_or_bottom": top_or_bottom,
            "base_z_mm": base_z_mm,
        },
    )
    return json.dumps(result, indent=2)


# ===========================================================================
# ROOF TOOLS
# ===========================================================================


@mcp.tool()
def create_roof(
    ai_id: str,
    footprint: list[list[float]],
    kind: str = "gable",
    pitch_deg: float = 30,
    ridge_height_mm: float = 0,
    eave_overhang_mm: float = 0,
    base_z_mm: float = 0,
) -> str:
    """Create a roof from a footprint polygon.

    Args:
        ai_id: Unique identifier (e.g. "ROOF_1")
        footprint: Polygon points [[x,y],...] in mm
        kind: "flat", "shed", "gable", or "hip"
        pitch_deg: Roof pitch in degrees (default 30)
        ridge_height_mm: Manual ridge height (0 = auto from pitch)
        eave_overhang_mm: Overhang beyond footprint
        base_z_mm: Base elevation (typically wall top)
    """
    result = _call(
        "ops.roof.create",
        {
            "ai_id": ai_id,
            "kind": kind,
            "footprint": footprint,
            "pitch_deg": pitch_deg,
            "ridge_height_mm": ridge_height_mm,
            "eave_overhang_mm": eave_overhang_mm,
            "base_z_mm": base_z_mm,
        },
    )
    return json.dumps(result, indent=2)


@mcp.tool()
def delete_roof(ai_id: str) -> str:
    """Delete a roof by its ai_id.

    Args:
        ai_id: ID of the roof to delete
    """
    result = _call("ops.roof.delete", {"ai_id": ai_id})
    return json.dumps(result, indent=2)


# ===========================================================================
# COMPONENT TOOLS
# ===========================================================================


@mcp.tool()
def place_component(
    ai_id: str,
    position_mm: list[float],
    recipe: str = "",
    definition_path: str = "",
    rotation_deg: float = 0,
    width_mm: float = 900,
    height_mm: float = 2100,
    thickness_mm: float = 40,
    attached_to: str = "",
) -> str:
    """Place a component (door, window, or .skp file).

    Args:
        ai_id: Unique identifier
        position_mm: Insertion point [x,y,z] in mm
        recipe: "door" or "window" for built-in geometry
        definition_path: Path to .skp file (alternative to recipe)
        rotation_deg: Rotation around Z axis
        width_mm: Width for recipe components
        height_mm: Height for recipe components
        thickness_mm: Thickness for recipe components
        attached_to: Opening ai_id to snap to
    """
    params: dict[str, Any] = {
        "ai_id": ai_id,
        "position_mm": position_mm,
        "rotation_deg": rotation_deg,
        "width_mm": width_mm,
        "height_mm": height_mm,
        "thickness_mm": thickness_mm,
    }
    if recipe:
        params["recipe"] = recipe
    if definition_path:
        params["definition_path"] = definition_path
    if attached_to:
        params["attached_to"] = attached_to
    result = _call("ops.component.place", params)
    return json.dumps(result, indent=2)


@mcp.tool()
def delete_component(ai_id: str) -> str:
    """Delete a component by its ai_id.

    Args:
        ai_id: ID of the component to delete
    """
    result = _call("ops.component.delete", {"ai_id": ai_id})
    return json.dumps(result, indent=2)


# ===========================================================================
# PRIMITIVE TOOLS
# ===========================================================================


@mcp.tool()
def create_primitive(
    ai_id: str,
    kind: str,
    dimensions: dict,
    position_mm: list[float] | None = None,
    rotation_deg: list[float] | None = None,
) -> str:
    """Create a geometric primitive (box, sphere, cylinder, cone, pyramid).

    Args:
        ai_id: Unique identifier
        kind: "box", "sphere", "cylinder", "cone", or "pyramid"
        dimensions: Kind-specific dims, e.g. {"width_mm":1000, "depth_mm":500, "height_mm":800}
        position_mm: Position [x,y,z] in mm (default origin)
        rotation_deg: Rotation [rx,ry,rz] in degrees (default [0,0,0])
    """
    transform: dict[str, Any] = {}
    if position_mm:
        transform["position_mm"] = position_mm
    if rotation_deg:
        transform["rotation_deg"] = rotation_deg
    result = _call(
        "ops.primitive.create",
        {
            "ai_id": ai_id,
            "kind": kind,
            "dimensions": dimensions,
            "transform": transform,
        },
    )
    return json.dumps(result, indent=2)


# ===========================================================================
# MATERIAL & LAYER TOOLS
# ===========================================================================


@mcp.tool()
def upsert_material(
    id: str,
    color_hex: str,
    alpha: float = 1.0,
) -> str:
    """Create or update a material.

    Args:
        id: Material identifier (e.g. "MAT_BRICK")
        color_hex: Color as "RRGGBB" hex string (no # prefix)
        alpha: Opacity 0.0-1.0 (default 1.0)
    """
    result = _call(
        "ops.material.upsert",
        {
            "id": id,
            "color_hex": color_hex,
            "alpha": alpha,
        },
    )
    return json.dumps(result, indent=2)


@mcp.tool()
def assign_material(material_id: str, target_ids: list[str]) -> str:
    """Assign a material to multiple entities.

    Args:
        material_id: ID of the material to assign
        target_ids: List of entity ai_ids to apply the material to
    """
    result = _call(
        "ops.material.assign",
        {
            "material_id": material_id,
            "target_ids": target_ids,
        },
    )
    return json.dumps(result, indent=2)


@mcp.tool()
def upsert_layer(
    id: str,
    color: list[int] | None = None,
    visible: bool = True,
) -> str:
    """Create or update a layer (tag).

    Args:
        id: Layer name/identifier
        color: Optional RGB color [r,g,b] 0-255
        visible: Whether the layer is visible (default True)
    """
    params: dict[str, Any] = {"id": id, "visible": visible}
    if color:
        params["color"] = color
    result = _call("ops.layer.upsert", params)
    return json.dumps(result, indent=2)


@mcp.tool()
def assign_layer(layer_id: str, target_ids: list[str]) -> str:
    """Assign entities to a layer.

    Args:
        layer_id: ID of the layer
        target_ids: List of entity ai_ids to assign
    """
    result = _call(
        "ops.layer.assign",
        {
            "layer_id": layer_id,
            "target_ids": target_ids,
        },
    )
    return json.dumps(result, indent=2)


# ===========================================================================
# BATCH & LIFECYCLE
# ===========================================================================


@mcp.tool()
def batch_operations(ops: list[dict]) -> str:
    """Execute multiple operations atomically in a single SketchUp undo step.

    Args:
        ops: List of operations, each with "method" and "params" keys.
             Example: [{"method": "ops.wall.create", "params": {...}}, ...]
    """
    result = _call("ops.batch", {"ops": ops})
    return json.dumps(result, indent=2)


@mcp.tool()
def clear_model() -> str:
    """Delete all entities from the active SketchUp model and reset the ai_id cache."""
    result = _call("ops.clear_model")
    return json.dumps(result, indent=2)


@mcp.tool()
def delete_entity(ai_id: str) -> str:
    """Delete any entity by its ai_id.

    Args:
        ai_id: ID of the entity to delete
    """
    result = _call("ops.delete", {"ai_id": ai_id})
    return json.dumps(result, indent=2)


# ===========================================================================
# QUERY TOOLS
# ===========================================================================


@mcp.tool()
def scene_summary() -> str:
    """Get a token-efficient summary of the model (~200 tokens).
    Returns entity counts, layers, materials, and bounds.
    Always call this first after connecting."""
    result = _call("query.scene_summary")
    return json.dumps(result, indent=2)


@mcp.tool()
def inspect_entity(ai_id: str) -> str:
    """Get full attributes of a single entity by ai_id.

    Args:
        ai_id: ID of the entity to inspect
    """
    result = _call("query.entity", {"ai_id": ai_id})
    return json.dumps(result, indent=2)


@mcp.tool()
def export_model_json() -> str:
    """Export the full model state as JSON. Expensive - use sparingly.
    Prefer scene_summary() or inspect_entity() for most queries."""
    result = _call("query.export_json")
    return json.dumps(result, indent=2)


@mcp.tool()
def verify_model(expected_ids: list[str]) -> str:
    """Verify that all expected ai_ids exist in the model.

    Args:
        expected_ids: List of ai_ids that should be present
    """
    result = _call("query.verify", {"expected_ids": expected_ids})
    return json.dumps(result, indent=2)


@mcp.tool()
def verify_saved(
    expected: dict[str, Any],
    tolerance_mm: float = 1.0,
) -> str:
    """Save a temporary .skp copy of the open SketchUp model and verify it with OpenSKP.

    Uses the live bridge (`lifecycle.save_copy`, backed by `model.save_copy`) to
    write a temporary `.skp` copy without altering the open document's path,
    title, or modified state, parses the saved bytes offline with OpenSKP, and
    compares against what you expect to have built: placed instance counts per
    definition, materials, tags, and world bounds within tolerance (plus
    optional counts, face areas, and solid counts/volumes). Deletes the
    temporary copy automatically.

    Requires a SketchUp Ruby plugin version that exposes `lifecycle.save_copy`;
    never falls back to `lifecycle.save_as`.

    Args:
        expected: Dict of expected model properties. Supported keys:
            - "definitions" (or "instance_counts_by_definition"):
              {definition_name: expected_placed_count} or [definition_name, ...]
            - "materials": [name, ...] or {name: [r, g, b] | {"rgb": ..., "opacity": ...}}
            - "tags": [name, ...] or {name: hidden_bool | {"hidden": ..., "rgb": ...}}
            - "bounds_mm": {"min": [x,y,z], "max": [x,y,z], "size": [x,y,z]} (any subset)
            - "counts": {"faces": N, "edges": N, "instances": N, "solids": N, ...}
            - "face_area_by_material_m2" / "face_area_by_tag_m2": {name: area_m2}
            - "solid_count": int, "total_solid_volume_m3": float
            - "strict_definitions" / "strict_materials" / "strict_tags": bool
            - "tolerance_mm" / "area_tolerance_m2" / "volume_tolerance_m3": float
        tolerance_mm: Max allowed per-axis error in mm for bounds_mm checks (default 1.0).
    """
    from su_mcp_bridge.core.file_mode import compare_saved_file
    from su_mcp_bridge.core.live_check import saved_copy

    if not isinstance(expected, dict) or not expected:
        return json.dumps(
            {
                "error": (
                    "expected must be a non-empty JSON object specifying at least one "
                    "check (e.g. definitions, materials, tags, bounds_mm, counts)."
                )
            },
            indent=2,
        )

    with saved_copy(_call) as (saved_path, error):
        if error is not None:
            return json.dumps(error, indent=2, ensure_ascii=False)
        result = compare_saved_file(saved_path, expected, tolerance_mm=tolerance_mm)

    result["verified_via"] = "bridge_save_copy_and_openskp"
    result["temp_copy_cleaned"] = True
    return json.dumps(result, indent=2, ensure_ascii=False)


# ===========================================================================
# VIEW & CAPTURE TOOLS
# ===========================================================================


@mcp.tool()
def capture_view_to_dir(
    preset: str = "iso",
    resolution: str = "med",
    save_dir: str = "",
) -> str:
    """Capture a screenshot and save it to a specific directory.

    Args:
        preset: Camera preset - "plan", "iso", "elev_n", "elev_e", "elev_s", "elev_w"
        resolution: "low" (512x384), "med" (1024x768), "high" (1920x1440)
        save_dir: Directory to save captures (default: active project captures dir)
    """
    params: dict[str, Any] = {"preset": preset, "resolution": resolution}
    if save_dir:
        params["save_dir"] = save_dir
    else:
        try:
            from su_mcp_bridge.core.project import get_active_project

            project = get_active_project()
            if project:
                params["project_captures_dir"] = str(project.captures_dir)
        except Exception:
            pass
    result = _call("view.capture", params)
    return json.dumps(result, indent=2)


@mcp.tool()
def capture_canonical(
    resolution: str = "med",
    save_dir: str = "",
) -> str:
    """Capture all 6 canonical views (plan, iso, 4 elevations) in one call.

    Args:
        resolution: "low", "med" (default), or "high"
        save_dir: Directory to save captures
    """
    params: dict[str, Any] = {"resolution": resolution}
    if save_dir:
        params["save_dir"] = save_dir
    else:
        try:
            from su_mcp_bridge.core.project import get_active_project

            project = get_active_project()
            if project:
                params["project_captures_dir"] = str(project.captures_dir)
        except Exception:
            pass
    result = _call("view.capture_canonical", params)
    return json.dumps(result, indent=2)


# ===========================================================================
# LIVE VIEW TOOLS — inline snapshots for AI, MJPEG stream for human observer
# ===========================================================================


@mcp.tool()
def view_snapshot(
    width: int = 800,
    height: int = 600,
    quality: int = 70,
    source: str = "window",
):
    """Capture the SketchUp view as an inline JPEG image returned directly to the model.

    Use this when you want to SEE what's currently in the SketchUp viewport —
    for example to verify the result of an action, sanity-check a build step,
    or inspect the model state. The image is returned inline so you read it
    immediately, with no file path or disk roundtrip.

    Args:
        width: image width in pixels (default 800) — only honoured by source='view'
        height: image height in pixels (default 600) — only honoured by source='view'
        quality: JPEG quality 1-100 (default 70, lower = smaller payload)
        source: "window" (default) captures the actual SketchUp window via Win32
                PrintWindow, INCLUDING axes, selection highlights, gizmos, and
                tool overlays — what the user actually sees. Captured at the
                window's native resolution. "view" uses view.write_image() for a
                clean offline render at exactly the requested dimensions — no
                axes/selection/overlays, ideal for high-resolution AI inspection
                of geometry alone.
    """
    result = _call(
        "view.snapshot",
        {
            "width": width,
            "height": height,
            "quality": quality,
            "source": source,
        },
    )
    if isinstance(result, dict) and result.get("error"):
        return json.dumps(result, indent=2)
    if not isinstance(result, dict) or not result.get("image_base64"):
        return json.dumps({"error": "snapshot returned no image", "raw": result}, indent=2)
    img_bytes = base64.b64decode(result["image_base64"])
    return MCPImage(data=img_bytes, format="jpeg")


@mcp.tool()
def start_live_view(fps: int = 5) -> str:
    """Start the HTTP MJPEG live-view server so a human can watch SketchUp in a browser.

    Returns a URL the user can open in any browser to watch the SketchUp
    canvas in real time while the AI is working. Independent of the AI's
    snapshot tools — the human gets a continuously refreshing view; the AI
    keeps using view_snapshot for its own inspection.

    Args:
        fps: target frame rate (1-30, default 5). Higher values stall SketchUp
             more often because view.write_image is synchronous on the main
             thread. 3-8 fps is a sensible range.
    """
    result = _call("view.stream.start", {"fps": max(1, min(30, fps))})
    return json.dumps(result, indent=2)


@mcp.tool()
def stop_live_view() -> str:
    """Stop the HTTP MJPEG live-view server and disconnect any browser clients."""
    return json.dumps(_call("view.stream.stop"), indent=2)


@mcp.tool()
def live_view_status() -> str:
    """Report HTTP MJPEG live-view server status (running, port, URL, client count, last-frame age)."""
    return json.dumps(_call("view.stream.status"), indent=2)


@mcp.tool()
def configure_live_view(
    width: int | None = None,
    height: int | None = None,
    quality: int | None = None,
    cache_ms: int | None = None,
) -> str:
    """Configure the default capture dimensions and quality used by view_snapshot and the MJPEG stream.

    Args:
        width: default frame width in pixels
        height: default frame height in pixels
        quality: default JPEG quality 1-100
        cache_ms: minimum ms between captures — multiple consumers within
                  this window share a single capture (default 100)
    """
    params: dict[str, Any] = {}
    if width is not None:
        params["width"] = width
    if height is not None:
        params["height"] = height
    if quality is not None:
        params["quality"] = quality
    if cache_ms is not None:
        params["cache_ms"] = cache_ms
    return json.dumps(_call("view.stream.configure", params), indent=2)


# ===========================================================================
# VIEW CONTROL — orbit / zoom / pan / camera / selection / isolation
# ===========================================================================


@mcp.tool()
def orbit_view(horizontal: float = 0.0, vertical: float = 0.0) -> str:
    """Orbit the camera around its current target point.

    Args:
        horizontal: degrees around the world Z axis (positive = clockwise from above)
        vertical:   degrees up/down around the camera's right axis
    """
    return json.dumps(
        _call("view.orbit", {"horizontal": horizontal, "vertical": vertical}),
        indent=2,
    )


@mcp.tool()
def zoom_view(factor: float = 1.0) -> str:
    """Zoom the view by a multiplicative factor.

    Args:
        factor: <1.0 zooms in (e.g. 0.5 doubles apparent size),
                >1.0 zooms out (e.g. 2.0 halves apparent size)
    """
    return json.dumps(_call("view.zoom", {"factor": factor}), indent=2)


@mcp.tool()
def zoom_extents() -> str:
    """Zoom out to fit all visible entities in the viewport."""
    return json.dumps(_call("view.zoom_extents"), indent=2)


@mcp.tool()
def zoom_selection() -> str:
    """Zoom to fit the current selection in the viewport."""
    return json.dumps(_call("view.zoom_selection"), indent=2)


@mcp.tool()
def pan_view(dx: float = 0.0, dy: float = 0.0, dz: float = 0.0) -> str:
    """Pan the camera by shifting eye + target by (dx, dy, dz) in world space.

    Args:
        dx, dy, dz: world-space offset in mm
    """
    return json.dumps(_call("view.pan", {"dx": dx, "dy": dy, "dz": dz}), indent=2)


@mcp.tool()
def set_camera(
    eye: list[float] | None = None,
    target: list[float] | None = None,
    up: list[float] | None = None,
    perspective: bool | None = None,
    fov: float | None = None,
) -> str:
    """Set the camera directly. All args optional — omitted fields keep current values,
    but a new eye or target without up gives a level view.

    Args:
        eye:    [x,y,z] camera position in mm
        target: [x,y,z] look-at point in mm
        up:     [x,y,z] up vector (default world Z; Y when looking straight up or down)
        perspective: True for perspective, False for parallel projection
        fov:    field-of-view in degrees (perspective only)
    """
    params: dict[str, Any] = {}
    if eye is not None:
        params["eye"] = eye
    if target is not None:
        params["target"] = target
    if up is not None:
        params["up"] = up
    if perspective is not None:
        params["perspective"] = perspective
    if fov is not None:
        params["fov"] = fov
    return json.dumps(_call("view.set_camera", params), indent=2)


@mcp.tool()
def get_camera() -> str:
    """Read the current camera state (eye, target, up, perspective, fov). Points in mm."""
    return json.dumps(_call("view.get_camera"), indent=2)


@mcp.tool()
def select_entity(
    ai_id: str | None = None,
    ai_ids: list[str] | None = None,
    persistent_id: str | None = None,
    persistent_ids: list[str] | None = None,
    name: str | None = None,
    mode: str = "add",
) -> str:
    """Add entities to the SketchUp selection (also highlights them in the view).

    Args:
        ai_id / ai_ids: one or many ai_id strings
        persistent_id / persistent_ids: one or many SketchUp persistent IDs
        name: entity name (used as a fallback lookup)
        mode: "add" (default), "replace" (clear first), or "toggle"
    """
    params: dict[str, Any] = {"mode": mode}
    if ai_id is not None:
        params["ai_id"] = ai_id
    if ai_ids is not None:
        params["ai_ids"] = ai_ids
    if persistent_id is not None:
        params["persistent_id"] = persistent_id
    if persistent_ids is not None:
        params["persistent_ids"] = persistent_ids
    if name is not None:
        params["name"] = name
    return json.dumps(_call("selection.select", params), indent=2)


@mcp.tool()
def deselect_entity(
    ai_id: str | None = None,
    ai_ids: list[str] | None = None,
    persistent_id: str | None = None,
    persistent_ids: list[str] | None = None,
) -> str:
    """Remove specified entities from the selection without clearing the rest."""
    params: dict[str, Any] = {}
    if ai_id is not None:
        params["ai_id"] = ai_id
    if ai_ids is not None:
        params["ai_ids"] = ai_ids
    if persistent_id is not None:
        params["persistent_id"] = persistent_id
    if persistent_ids is not None:
        params["persistent_ids"] = persistent_ids
    return json.dumps(_call("selection.deselect", params), indent=2)


@mcp.tool()
def clear_selection() -> str:
    """Clear the SketchUp selection (deselect everything)."""
    return json.dumps(_call("selection.clear"), indent=2)


@mcp.tool()
def get_selection() -> str:
    """Report what's currently selected — persistent_id, ai_id, type, name per item."""
    return json.dumps(_call("selection.info"), indent=2)


@mcp.tool()
def isolate_entity(
    ai_id: str | None = None,
    ai_ids: list[str] | None = None,
    persistent_id: str | None = None,
    persistent_ids: list[str] | None = None,
) -> str:
    """Hide everything except the named entities (or current selection if none given).

    Hide is undoable — use show_all (or undo) to restore. Useful for focusing
    the live view on a specific component while AI work proceeds.
    """
    params: dict[str, Any] = {}
    if ai_id is not None:
        params["ai_id"] = ai_id
    if ai_ids is not None:
        params["ai_ids"] = ai_ids
    if persistent_id is not None:
        params["persistent_id"] = persistent_id
    if persistent_ids is not None:
        params["persistent_ids"] = persistent_ids
    return json.dumps(_call("view.isolate", params), indent=2)


@mcp.tool()
def show_all() -> str:
    """Un-hide every hidden top-level entity (reverse of isolate_entity)."""
    return json.dumps(_call("view.unisolate"), indent=2)


# ===========================================================================
# DIMENSION TOOLS
# ===========================================================================


@mcp.tool()
def create_dimension(
    ai_id: str,
    start_pt: list[float],
    end_pt: list[float],
    offset_vector: list[float] | None = None,
) -> str:
    """Add a linear dimension to the model.

    Args:
        ai_id: Unique identifier
        start_pt: Start point [x,y,z] in mm
        end_pt: End point [x,y,z] in mm
        offset_vector: Offset direction [x,y,z] in mm (default [0,0,250])
    """
    params: dict[str, Any] = {
        "ai_id": ai_id,
        "start_pt": start_pt,
        "end_pt": end_pt,
    }
    if offset_vector:
        params["offset_vector"] = offset_vector
    result = _call("ops.dimension.create", params)
    return json.dumps(result, indent=2)


# ===========================================================================
# PARSER TOOLS
# ===========================================================================


@mcp.tool()
def parse_dxf_plan(
    filepath: str,
    layer_name: str = "",
    default_thickness_mm: float = 200.0,
    default_height_mm: float = 2500.0,
    scale_factor: float = 1.0,
) -> str:
    """Extract walls from a 2D DXF floorplan.

    Returns a list of wall creation dictionaries that can be fed into batch_operations.

    Args:
        filepath: Absolute path to the .dxf file
        layer_name: If specified, only extract from this layer (e.g. "WALLS")
        default_thickness_mm: Wall thickness to apply (default 200)
        default_height_mm: Wall height to apply (default 2500)
        scale_factor: Multiplier to convert DXF drawing units to mm (e.g., 1000 for meters)
    """
    try:
        from su_mcp_bridge.parser.dxf import parse_dxf_walls

        layer_arg = layer_name if layer_name else None
        walls = parse_dxf_walls(
            filepath=filepath,
            layer_name=layer_arg,
            default_thickness_mm=default_thickness_mm,
            default_height_mm=default_height_mm,
            scale_factor=scale_factor,
        )
        return json.dumps({"status": "parsed", "wall_count": len(walls), "walls": walls}, indent=2)
    except Exception as e:
        return json.dumps({"error": f"Failed to parse DXF: {e}"})


# ===========================================================================
# DEEP SCAN & REPORTING TOOLS
# ===========================================================================


@mcp.tool()
def deep_scan(
    limit: int | None = None,
    offset: int = 0,
    include_attrs: bool = False,
    type_filter: str | None = None,
) -> str:
    """Perform a comprehensive deep scan of the SketchUp model.

    Returns entities with full metadata: type, layer, material, bounds (mm),
    volume, face/edge counts, solid status, and attached specs.

    Use limit/offset to page through large models without overloading the
    WebSocket message. Use include_attrs to embed BIM dictionaries inline
    and avoid separate get_entity_attribute calls.

    Args:
        limit: Max entities to return (omit for all). Use 25–100 for large models.
        offset: Skip first N entities (for pagination, default 0).
        include_attrs: If True, embed all attribute dictionaries (except
            internal su_mcp_bridge) on each entity under "attrs". Eliminates
            N+1 attribute lookups. Default False.
        type_filter: Only return entities of this type — "wall", "slab",
            "roof", "primitive", "component", etc.
    """
    params: dict[str, Any] = {"offset": offset, "include_attrs": include_attrs}
    if limit is not None:
        params["limit"] = limit
    if type_filter:
        params["type_filter"] = type_filter
    result = _call("query.deep_scan", params)
    return json.dumps(result, indent=2)


@mcp.tool()
def generate_report(format: str = "md") -> str:
    """Generate a structured report from the current model state.

    Args:
        format: Output format - "md" (Markdown), "csv", or "json"
    """
    scan_data = _call("query.deep_scan")
    if isinstance(scan_data, dict) and scan_data.get("error"):
        return json.dumps(scan_data)

    from su_mcp_bridge.core.report import (
        generate_csv_inventory,
        generate_json_snapshot,
        generate_model_report,
    )

    try:
        if format == "csv":
            path = generate_csv_inventory(scan_data)
        elif format == "json":
            path = generate_json_snapshot(scan_data)
        else:
            path = generate_model_report(scan_data)
        return json.dumps({"status": "generated", "path": str(path), "format": format})
    except Exception as e:
        return json.dumps({"error": f"Report generation failed: {e}"})


# ===========================================================================
# EXECUTION TOOLS
# ===========================================================================


@mcp.tool()
def execute_ruby(code: str) -> str:
    """Execute raw arbitrary Ruby code directly inside the SketchUp environment.

    Disabled by default (opt-in). To enable it, set
    `[experimental] enable_raw_ruby_exec = true` in `saie.toml` or set the
    environment variable `SAIE_EXPERIMENTAL_ENABLE_RAW_RUBY_EXEC=true`.

    WARNING: Use this only when you need to perform complex operations,
    custom math, or access SketchUp Ruby API methods that are not exposed
    by the standard MCP tools.

    Args:
        code: A string containing valid SketchUp Ruby code.
    """
    if not get_config().experimental.enable_raw_ruby_exec:
        return json.dumps(
            {
                "error": (
                    "Raw Ruby execution is disabled by default. "
                    "To enable it, set [experimental] enable_raw_ruby_exec = true "
                    "in saie.toml or set SAIE_EXPERIMENTAL_ENABLE_RAW_RUBY_EXEC=true."
                )
            },
            indent=2,
        )
    result = _call("ops.execute_ruby", {"code": code})
    return json.dumps(result, indent=2)


# ===========================================================================
# LIFECYCLE TOOLS
# ===========================================================================


@mcp.tool()
def save_file(path: str = "") -> str:
    """Save the active SketchUp model.

    Args:
        path: Optional file path to save to. If empty, saves to current location.
    """
    params = {}
    if path:
        params["path"] = path
    else:
        # Auto-route to project model/ folder if active project
        try:
            from su_mcp_bridge.core.project import get_active_project

            project = get_active_project()
            if project:
                auto_path = str(project.model_dir / f"{project.name.replace(' ', '_')}.skp")
                params["path"] = auto_path
        except Exception:
            pass
    result = _call("lifecycle.save", params)
    return json.dumps(result, indent=2)


@mcp.tool()
def save_as(path: str) -> str:
    """Save the model to a new file path.

    Args:
        path: Absolute path for the new .skp file
    """
    result = _call("lifecycle.save_as", {"path": path})
    return json.dumps(result, indent=2)


@mcp.tool()
def new_file(discard_changes: bool = False) -> str:
    """Create a new empty SketchUp model. Refused while the open model has unsaved changes.

    Args:
        discard_changes: Lose those changes. Only when the user said so.
    """
    result = _call("lifecycle.new", {"discard_changes": discard_changes})
    return json.dumps(result, indent=2)


@mcp.tool()
def open_file(path: str, discard_changes: bool = False) -> str:
    """Open an existing .skp file in SketchUp. Refused while the open model has unsaved changes.

    Args:
        path: Absolute path to the .skp file
        discard_changes: Lose those changes. Only when the user said so.
    """
    result = _call("lifecycle.open", {"path": path, "discard_changes": discard_changes})
    return json.dumps(result, indent=2)


@mcp.tool()
def model_info() -> str:
    """Get detailed information about the current model (path, units, entity count, etc.)."""
    result = _call("lifecycle.model_info")
    return json.dumps(result, indent=2)


@mcp.tool()
def undo() -> str:
    """Undo the last operation in SketchUp via the declarative ops.undo handler."""
    result = _call("ops.undo")
    return json.dumps(result, indent=2)


# ===========================================================================
# PROJECT MANAGEMENT TOOLS
# ===========================================================================


@mcp.tool()
def create_project(name: str, base_dir: str = "") -> str:
    """Create a new project with a structured folder layout.

    Args:
        name: Human-readable project name (e.g. "My House")
        base_dir: Base directory for projects (default: ~/Documents/SU_MCP_Projects)
    """
    from su_mcp_bridge.core.project import create_project as _create

    try:
        ctx = _create(name, base_dir)
        return json.dumps({"status": "created", "project": ctx.to_dict()})
    except Exception as e:
        return json.dumps({"error": f"Failed to create project: {e}"})


@mcp.tool()
def list_all_projects(base_dir: str = "") -> str:
    """List all existing projects.

    Args:
        base_dir: Base directory to scan (default: ~/Documents/SU_MCP_Projects)
    """
    from su_mcp_bridge.core.project import list_projects

    projects = list_projects(base_dir)
    return json.dumps({"projects": projects, "total": len(projects)}, indent=2)


@mcp.tool()
def set_active_project(name: str, base_dir: str = "") -> str:
    """Open and set a project as the active context. All captures and reports
    will be auto-routed to this project's folders.

    Args:
        name: Project name (fuzzy matched against folder names)
        base_dir: Base directory (default: ~/Documents/SU_MCP_Projects)
    """
    from su_mcp_bridge.core.project import open_project

    ctx = open_project(name, base_dir)
    if ctx:
        return json.dumps({"status": "opened", "project": ctx.to_dict()})
    return json.dumps({"error": f"Project '{name}' not found"})


# ===========================================================================
# CLASH DETECTION TOOLS
# ===========================================================================


@mcp.tool()
def detect_clashes(
    tolerance_mm: float = 5.0,
    ignore_tags: list[str] | None = None,
    max_results: int = 50,
) -> str:
    """Find overlapping, floating and hovering objects in the open SketchUp model.

    Saves a temporary copy, leaves the open model as it is, and checks the copy like
    ``file_check``: every visible object counts, also those drawn by hand, and the real solids
    are compared, not their boxes. ``ai_ids`` gives the ``ai_id`` of the objects in the reply
    that have one. Only the status ``ok`` means that everything was checked and nothing was
    found.

    Args:
        tolerance_mm: Overlaps up to this depth and gaps up to this width are accepted.
        ignore_tags: Tags whose objects are not reported; ``ignored`` says what that hides.
        max_results: Longest list returned. The counts are always complete.
    """
    from su_mcp_bridge.core.live_check import detect_clashes as _detect_clashes

    result = _detect_clashes(_call, tolerance_mm, ignore_tags, max_results)
    return json.dumps(result, indent=2, ensure_ascii=False)


@mcp.tool()
def build_live(
    name: str,
    plan: dict[str, Any] | None = None,
    plan_path: str | None = None,
    position_mm: list[float] | None = None,
    rotation_deg: float | None = None,
    replace_changed: bool = False,
) -> str:
    """Build a ``file_build`` plan straight into the model that is open in SketchUp.

    Takes the same plan as ``file_build``: walls, stairs, railings, roofs, shapes and anything
    else. The result is one component with its parts, names, tags and materials, all editable in
    SketchUp, and one undo step. Call it again with the same ``name`` to put a new version in
    the same place, also when the user has moved or copied it. If somebody changed it by hand in
    between, nothing happens and the reply says so: ask the user before ``replace_changed``.

    Args:
        name: Name of the component, and its ai_id.
        plan: The plan, see docs/FILE_BUILD_SCHEMA.md (omit if using plan_path).
        plan_path: Path to a JSON plan file on disk (omit if using plan).
        position_mm: Where the plan's origin goes, [x, y, z]. Default: the model's origin, or
            where the earlier version is now.
        rotation_deg: Turn around the vertical axis.
        replace_changed: Replace it although it was changed by hand.
    """
    from su_mcp_bridge.core.live_build import build_live as _build_live

    result = _build_live(_call, name, plan, plan_path, position_mm, rotation_deg, replace_changed)
    return json.dumps(result, indent=2, ensure_ascii=False)


# ===========================================================================
# WALKTHROUGH & RENDER TOOLS
# ===========================================================================


@mcp.tool()
def generate_walkthrough(
    preset: str = "orbit",
    frames: int = 120,
    fps: int = 30,
    resolution: str = "med",
    save_dir: str = "",
) -> str:
    """Generate an automated camera walkthrough video of the model.

    Args:
        preset: Camera motion - "orbit" (360° aerial), "flythrough" (linear path), "cinematic" (smooth arc)
        frames: Number of frames to render (default 120)
        fps: Frames per second for video output (default 30)
        resolution: "low" (640x480), "med" (1280x720), "high" (1920x1080)
        save_dir: Directory for frames and video output
    """
    params: dict[str, Any] = {
        "preset": preset,
        "frames": frames,
        "fps": fps,
        "resolution": resolution,
    }
    if save_dir:
        params["save_dir"] = save_dir
    result = _call("view.walkthrough", params)
    return json.dumps(result, indent=2)


@mcp.tool()
def capture_hq_render(
    preset: str = "iso",
    resolution: str = "ultra",
    save_dir: str = "",
) -> str:
    """Capture a high-quality render of the model (3840x2880 ultra resolution).

    Args:
        preset: Camera preset - "plan", "iso", "elev_n", "elev_e", "elev_s", "elev_w"
        resolution: "low", "med", "high", or "ultra" (3840x2880, default)
        save_dir: Output directory
    """
    params: dict[str, Any] = {"preset": preset, "resolution": resolution}
    if save_dir:
        params["save_dir"] = save_dir
    else:
        # Auto-route HQ renders to project assets/ folder
        try:
            from su_mcp_bridge.core.project import get_active_project

            project = get_active_project()
            if project:
                params["save_dir"] = str(project.assets_dir)
        except Exception:
            pass
    result = _call("view.capture", params)
    return json.dumps(result, indent=2)


# ===========================================================================
# ATTRIBUTE DB TOOLS  (Phase 2 — Data Integration)
# ===========================================================================


@mcp.tool()
def get_entity_attribute(
    ai_id: str,
    dict_name: str,
    key: str | None = None,
) -> str:
    """Read one key (or a full dictionary) from an entity's attribute store.

    Args:
        ai_id: Entity identifier (e.g. "W1", "SLAB_GF")
        dict_name: Attribute dictionary name — use "bim" for structural data
        key: Specific key to read; omit to return the entire dictionary
    """
    params: dict[str, Any] = {"ai_id": ai_id, "dict_name": dict_name}
    if key:
        params["key"] = key
    result = _call("query.attr.get", params)
    return json.dumps(result, indent=2)


@mcp.tool()
def list_entity_dictionaries(ai_id: str) -> str:
    """List all attribute dictionary names present on an entity.

    Args:
        ai_id: Entity identifier (e.g. "W1")
    """
    result = _call("query.attr.list", {"ai_id": ai_id})
    return json.dumps(result, indent=2)


@mcp.tool()
def find_entities_by_attribute(
    dict_name: str,
    key: str,
    value: str | None = None,
    entity_type: str | None = None,
    limit: int | None = None,
    depth: int | None = None,
) -> str:
    """Scan all model entities and return those matching an attribute predicate.

    Useful for queries like "find all load-bearing walls" or "find all
    windows with fire_rating = 60min". Use limit on large models to cap
    scan time and return size.

    Args:
        dict_name: Attribute dictionary to search (e.g. "bim")
        key: Attribute key that must exist on the entity
        value: If provided, the key must equal this value (string comparison)
        entity_type: Optional filter — "wall", "slab", "roof", "primitive", etc.
        limit: Stop after N matches (early exit — faster on large models).
        depth: Max recursion depth into nested groups/components (default unlimited).
    """
    params: dict[str, Any] = {"dict_name": dict_name, "key": key}
    if value is not None:
        params["value"] = value
    if entity_type:
        params["type"] = entity_type
    if limit is not None:
        params["limit"] = limit
    if depth is not None:
        params["depth"] = depth
    result = _call("query.attr.find", params)
    return json.dumps(result, indent=2)


@mcp.tool()
def set_entity_attribute(
    ai_id: str,
    dict_name: str,
    key: str,
    value: str | float | bool,
) -> str:
    """Write one key into an attribute dictionary on an entity.

    Use dict_name="bim" to write BIM metadata (structural_role, fire_rating,
    ifc_class, cost_per_unit, etc.) as defined in docs/bim_metadata_schema.md.

    Args:
        ai_id: Target entity identifier
        dict_name: Attribute dictionary name (e.g. "bim")
        key: Attribute key (e.g. "structural_role")
        value: Value to store — string, number, or boolean
    """
    result = _call(
        "ops.attr.set",
        {
            "ai_id": ai_id,
            "dict_name": dict_name,
            "key": key,
            "value": value,
        },
    )
    return json.dumps(result, indent=2)


@mcp.tool()
def set_entity_attributes_bulk(operations: list[dict]) -> str:
    """Atomically write multiple attributes across multiple entities in one undo step.

    Each operation must have: ai_id, dict_name, key, value.
    All writes succeed or all are rolled back.

    Example operations:
        [
          {"ai_id": "W1", "dict_name": "bim", "key": "structural_role", "value": "load_bearing"},
          {"ai_id": "W2", "dict_name": "bim", "key": "structural_role", "value": "partition"},
          {"ai_id": "W1", "dict_name": "bim", "key": "fire_rating",     "value": "60min"}
        ]

    Args:
        operations: List of {ai_id, dict_name, key, value} dicts
    """
    result = _call("ops.attr.set_bulk", {"operations": operations})
    return json.dumps(result, indent=2)


# ===========================================================================
# FILE MODE TOOLS (offline .skp via OpenSKP)
# ===========================================================================


@mcp.tool()
def file_info(path: str) -> str:
    """Inspect a .skp file on disk without running SketchUp.

    Returns SketchUp version, file format (VFF/classic), units, entity counts
    (definitions, instances, faces, edges, materials, tags, scenes), world
    bounding box (mm and inches), tag/material/scene names, model-level attribute
    dictionaries, and in ``weight`` the triangles SketchUp has to draw, with every copy.

    Args:
        path: Path to a .skp file on disk.
    """
    from su_mcp_bridge.core.file_mode import file_info as _file_info

    return json.dumps(_file_info(path), indent=2, ensure_ascii=False)


@mcp.tool()
def file_tree(
    path: str,
    limit: int | None = 100,
    offset: int = 0,
    type_filter: str | None = None,
    max_depth: int | None = None,
    include_attrs: bool = False,
    include_matrices: bool = False,
) -> str:
    """Return the paged hierarchy of groups and component instances in a .skp file.

    Works offline without SketchUp. Returns summary totals and page info first.

    Args:
        path: Path to a .skp file on disk.
        limit: Max nodes per page (0 for all).
        offset: Skip the first N nodes.
        type_filter: Optional filter: "group" or "component".
        max_depth: Optional maximum nesting depth (0 = root-level instances only).
        include_attrs: Include instance/definition attribute dictionaries.
        include_matrices: Include 4x4 world/local matrices on every node.
    """
    from su_mcp_bridge.core.file_mode import file_tree as _file_tree

    result = _file_tree(
        path,
        limit=limit,
        offset=offset,
        type_filter=type_filter,
        max_depth=max_depth,
        include_attrs=include_attrs,
        include_matrices=include_matrices,
    )
    return json.dumps(result, indent=2, ensure_ascii=False)


@mcp.tool()
def file_inspect(
    path: str,
    target: str,
    kind: str = "auto",
) -> str:
    """Inspect one definition, placed instance, or the model root in a .skp file.

    Returns faces with exact areas, edges with exact lengths, materials used,
    attribute dictionaries, bounding box, solid status/volume, and child instances.
    Works offline on disk without SketchUp.

    Args:
        path: Path to a .skp file on disk.
        target: Instance path (e.g. "Assembly / Post_A"), instance name or GUID,
            definition name or GUID, or "root" for top-level loose geometry.
        kind: Lookup scope: "auto" (default), "instance", or "definition".
    """
    from su_mcp_bridge.core.file_mode import file_inspect as _file_inspect

    return json.dumps(_file_inspect(path, target=target, kind=kind), indent=2, ensure_ascii=False)


@mcp.tool()
def file_quantities(
    path: str,
    include_hidden: bool = True,
    limit: int | None = 100,
    offset: int = 0,
) -> str:
    """Compute builder takeoff totals from a .skp file on disk without SketchUp.

    Always returns full-model ``totals`` first, followed by paged rows for ``solid_volumes``
    and ``instance_counts_by_definition`` plus material/tag summaries.

    Args:
        path: Path to a .skp file on disk.
        include_hidden: Include hidden entities and hidden tags.
        limit: Max rows per table page (0 for all).
        offset: Starting row offset for paged tables.
    """
    from su_mcp_bridge.core.file_mode import file_quantities as _file_quantities

    return json.dumps(
        _file_quantities(path, include_hidden=include_hidden, limit=limit, offset=offset),
        indent=2,
        ensure_ascii=False,
    )


@mcp.tool()
def file_export(
    path: str,
    format: str,
    out_path: str = "",
    output_path: str = "",
    output_dir: str = "",
    units: str = "",
    textures: bool = False,
    instanced: bool = False,
    binary_stl: bool = True,
    binary_ply: bool = False,
    latitude: float | None = None,
    longitude: float | None = None,
    heading: float = 0.0,
    allow_large: bool = False,
) -> str:
    """Export a .skp file to GLB, OBJ, STL, PLY, IFC, DAE, KMZ, JSON, or DXF without SketchUp.

    GLB and OBJ have Y up, the others Z up; the reply names ``units`` and ``up_axis``. Never
    overwrites the input .skp file. Writes under the active project's exports/ folder by default
    (or under exports/ next to the .skp file when no project is active) unless out_path,
    output_path, or output_dir is specified.

    Args:
        path: Path to the source .skp file.
        format: Target format: "glb", "obj", "stl", "ply", "ifc", "dae", "kmz", "json", or "dxf".
        out_path: Optional destination file path (relative paths resolve under exports/; must differ from path).
        output_path: Alias for out_path.
        output_dir: Optional destination directory (filename uses the .skp stem).
        units: GLB "m" (default) or "mm"; STL and DXF "mm" (default), PLY "m" (default), or "in".
        textures: Embed textures in GLB export (default False).
        instanced: Keep repeated components shared in GLB: a smaller file, but without part names (default False).
        binary_stl: Write binary STL (True, default) or ASCII STL (False).
        binary_ply: Write binary PLY (True) or ASCII PLY (False, default).
        latitude: For KMZ: WGS84 degrees.
        longitude: For KMZ: WGS84 degrees.
        heading: For KMZ: degrees clockwise from true north.
        allow_large: Write it even when it will be over 100 MB.
    """
    from su_mcp_bridge.core.file_mode import file_export as _file_export

    result = _file_export(
        path,
        format=format,
        out_path=out_path,
        output_path=output_path,
        output_dir=output_dir,
        units=units,
        textures=textures,
        instanced=instanced,
        binary_stl=binary_stl,
        binary_ply=binary_ply,
        latitude=latitude,
        longitude=longitude,
        heading=heading,
        allow_large=allow_large,
    )
    return json.dumps(result, indent=2, ensure_ascii=False)


@mcp.tool()
def file_provenance(path: str) -> str:
    """Return OpenSKP's provenance report for a .skp file without SketchUp.

    Reports stored format, SketchUp save versions, GUIDs, timestamps, embedded
    file paths, geolocation, and plugin attribute dictionaries recorded in the file.

    Args:
        path: Path to a .skp file on disk.
    """
    from su_mcp_bridge.core.file_mode import file_provenance as _file_provenance

    return json.dumps(_file_provenance(path), indent=2, ensure_ascii=False)


@mcp.tool()
def file_compare(
    path_a: str,
    path_b: str,
    tolerance_mm: float = 0.01,
    area_tolerance_m2: float = 1e-5,
    max_results: int = 100,
) -> str:
    """What changed between two .skp files, by names and content (never internal IDs).

    "parts" names every placed part that was added, removed, moved, turned, renamed, hidden,
    or got another tag, material or attributes. Also definitions, materials, tags, scenes,
    areas and bounds. "not_compared" says what was not looked at.

    Args:
        path_a: The .skp file before.
        path_b: The .skp file after.
        tolerance_mm: For places and lengths.
        area_tolerance_m2: For face areas.
        max_results: Most parts listed per kind; the counts are complete.
    """
    from su_mcp_bridge.core.file_mode import file_compare as _file_compare

    result = _file_compare(
        path_a,
        path_b,
        tolerance_mm=tolerance_mm,
        area_tolerance_m2=area_tolerance_m2,
        max_results=max_results,
    )
    return json.dumps(result, indent=2, ensure_ascii=False)


@mcp.tool()
def file_edit(
    path: str,
    out_path: str,
    edits: list[dict[str, Any]],
    overwrite: bool = False,
    dry_run: bool = False,
) -> str:
    """Change parts of an existing .skp into a new file, without SketchUp.

    Everything else is copied as it is, and the new file is kept only when a comparison finds
    the wanted changes in it and no others. For files of SketchUp 2021 and later.

    Each edit names a ``part`` (its name, or its path from file_tree such as "Bay 1 / Post")
    and what to do with it, one or more of: ``move`` [x, y, z] by so many mm; ``move_to``
    [x, y, z] puts its origin there; ``turn`` {"angle_deg", "axis"?, "about"?}, by default
    around its middle and a vertical axis; ``rename``; ``material`` and ``tag``, by a name that
    is in the file (null takes them away); or ``delete``: true. All in the axes of the model.

    When a name fits several parts, nothing is changed and the answer lists them. Give the
    path, ``near`` [x, y, z], or ``all``: true. A part inside a component that is placed more
    than once changes in every copy, and needs ``in_all_copies``: true.

    Args:
        path: The .skp file to read. It is never changed.
        out_path: The new .skp file.
        edits: E.g. [{"part": "Post 3", "move": [500, 0, 0]}, {"part": "Shed", "delete": true}].
        overwrite: Replace out_path when it exists.
        dry_run: Do everything, comparison included, but keep no file.
    """
    from su_mcp_bridge.core.file_edit import file_edit as _file_edit

    result = _file_edit(path, out_path, edits, overwrite=overwrite, dry_run=dry_run)
    return json.dumps(result, indent=2, ensure_ascii=False)


@mcp.tool()
def file_scrub(
    path: str,
    out_path: str = "",
    dry_run: bool = False,
    remove: list[str] | str | None = None,
    keep: list[str] | str | None = None,
) -> str:
    """Scrub provenance metadata from a .skp file into a new output file without SketchUp.

    Wraps OpenSKP's ``scrub()`` API and strictly refuses to overwrite the input
    file (out_path must differ from path). Set ``dry_run=True`` to preview what
    would be removed without writing any file.

    Default scrubbed categories: ``contributor``, ``paths``, ``definition-load-times``.
    Optional categories (pass via ``remove`` or ``remove="all"``): ``location``,
    ``history``, ``guids``, ``plugin-dictionaries``, ``warehouse``.

    Args:
        path: Path to the source .skp file.
        out_path: Destination .skp file path (required when dry_run=False; must differ from path).
        dry_run: If True, inspect and report scrub actions without writing out_path.
        remove: Optional list of categories (or "all") to remove instead of defaults.
        keep: Optional list of categories to keep even when selected for removal.
    """
    from su_mcp_bridge.core.file_mode import file_scrub as _file_scrub

    result = _file_scrub(
        path,
        out_path=out_path,
        dry_run=dry_run,
        remove=remove,
        keep=keep,
    )
    return json.dumps(result, indent=2, ensure_ascii=False)


@mcp.tool()
def file_build(
    plan: dict[str, Any] | None = None,
    out_path: str = "",
    overwrite: bool = False,
    plan_path: str | None = None,
    dry_run: bool = False,
) -> str:
    """Write a new .skp file from a declarative JSON geometry plan without SketchUp.

    Supports building ``parts`` (a ``wall`` with
    ``path``, ``thickness``, ``height`` and ``openings`` of kind ``door``, ``window`` or
    ``opening``; a ``floor``; a ``roof`` of any form; a ``stair`` with ``direction`` and
    ``start`` or ``end``; a ``railing`` along a ``path``), ready-made ``shapes`` (``box``,
    ``extrude``, ``cylinder``, ``cone``, ``sphere``, ``revolve``, ``sweep``, and ``member`` for a beam, column or stud by
    ``section`` name such as ``IPE 200``),
    instance ``array`` (``linear``, ``grid``, ``radial``), textured materials, and
    ``dry_run=True`` validation without writing disk bytes. Never overwrites unless
    ``overwrite=True``, and reports any non-closed definitions, doubled faces, or
    duplicate coincident instances in ``warnings`` and ``geometry_check``, and the triangles
    SketchUp has to draw in ``weight``. See ``docs/FILE_BUILD_SCHEMA.md``.

    Args:
        plan: Inline JSON geometry plan dict (omit if using ``plan_path``).
        out_path: Destination ``.skp`` file path (optional when ``dry_run=True``).
        overwrite: Allow replacing an existing ``out_path`` (default False).
        plan_path: Path to a JSON geometry plan file on disk, better for large models (omit if using ``plan``).
        dry_run: Validate geometry, shapes, textures, and references without writing ``out_path``.
    """
    from su_mcp_bridge.core.file_mode import file_build as _file_build

    result = _file_build(
        plan=plan, out_path=out_path, overwrite=overwrite, plan_path=plan_path, dry_run=dry_run
    )
    return json.dumps(result, indent=2, ensure_ascii=False)


@mcp.tool()
def file_import_mesh(
    mesh_path: str,
    out_skp: str,
    input_units: str = "auto",
    up_axis: str = "auto",
    component_name: str = "",
    merge_coplanar: bool = True,
    coplanar_angle_deg: float = 0.5,
    soften_angle_deg: float = 20.0,
    center_bottom: bool = True,
    format: str = "vff",
    overwrite: bool = False,
    attributes: dict[str, dict[str, Any]] | None = None,
) -> str:
    """Import a GLB, glTF, or OBJ mesh into a single-component .skp file without SketchUp.

    Reads glTF 2.0 binary (``.glb``), glTF 2.0 JSON + external ``.bin`` (``.gltf``), or
    Wavefront OBJ (``.obj`` + optional ``.mtl``) meshes directly, scales coordinates to
    millimeters (reporting ``assumed_input_units`` and allowing explicit override), shifts
    the component origin to the bottom centre, merges coplanar same-material triangles into
    clean faces, softens/smooths shared edges whose dihedral angle is ``<= soften_angle_deg``,
    preserves material names and colours, and writes a single component ``.skp`` via OpenSKP's
    writer. Refuses unsupported glTF extensions/features (Draco/meshopt compression, skins,
    morph targets) with a clear error and never overwrites an existing file unless
    ``overwrite=True``.

    Args:
        mesh_path: Path to the source ``.glb``, ``.gltf``, or ``.obj`` file.
        out_skp: Destination ``.skp`` file path.
        input_units: Input coordinate units — ``"auto"`` (assumes ``"m"`` for GLB and OBJ),
            or explicit ``"mm"``, ``"cm"``, ``"m"``, ``"in"``, ``"ft"``.
        up_axis: Input vertical axis — ``"auto"`` (``"y"`` for GLB, ``"z"`` for OBJ),
            or explicit ``"y"`` or ``"z"``.
        component_name: Optional SketchUp component definition name (defaults to file stem).
        merge_coplanar: Merge coplanar same-material triangles into polygonal faces (default True).
        coplanar_angle_deg: Maximum normal angle (degrees) for coplanar merging (default 0.5).
        soften_angle_deg: Soften and smooth shared edges at or below this dihedral angle in
            degrees (default 20.0; pass 0.0 to keep all edges sharp).
        center_bottom: Place component origin at bottom centre of bounds (default True).
        format: Output ``.skp`` format — ``"vff"`` (SketchUp 2021+, default) or ``"classic"``.
        overwrite: Allow replacing an existing ``out_skp`` file (default False).
        attributes: Optional ``{dict_name: {key: value}}`` attributes written on the component.
    """
    from su_mcp_bridge.core.mesh_import import file_import_mesh as _file_import_mesh

    result = _file_import_mesh(
        mesh_path,
        out_skp,
        input_units=input_units,
        up_axis=up_axis,
        component_name=component_name,
        merge_coplanar=merge_coplanar,
        coplanar_angle_deg=coplanar_angle_deg,
        soften_angle_deg=soften_angle_deg,
        center_bottom=center_bottom,
        format=format,
        overwrite=overwrite,
        attributes=attributes,
    )
    return json.dumps(result, indent=2, ensure_ascii=False)


@mcp.tool()
def file_check(
    path: str,
    tolerance_mm: float = 5.0,
    ignore_tags: list[str] | None = None,
    max_results: int = 50,
) -> str:
    """Find overlapping and floating objects in a .skp file (no SketchUp). Use after file_build.

    - ``clashes``: two objects in the same space (a cupboard that stands in a wall), measured
      with cross-sections of the real solids, deepest first, with place, depth and tags. Thin
      steel that goes through another part counts, a frame drawn inside a solid wall does not.
    - ``floating``: objects that touch nothing which leads to the rest of the model (a car
      above the road), with the gap below them.
    - ``hovering``: walls and chimneys that stand on nothing, with the gap to what should carry
      them. A storey can hover while a stair still joins it to the rest.

    An object is a component up to 5 m wide with all its parts, or else a single body. Not every
    hit is a mistake: a post cast into a slab overlaps on purpose.

    Args:
        path: Path to a ``.skp`` file on disk.
        tolerance_mm: Overlaps up to this depth and gaps up to this width are accepted.
        ignore_tags: Tags whose objects are not reported; they still support others. ``ignored``
            says what that hides. Pass it on: the model is clean only when ``status`` is ``ok``.
        max_results: Longest list returned. The counts are always complete.
    """
    from su_mcp_bridge.core.file_check import file_check as _file_check

    result = _file_check(
        path, tolerance_mm=tolerance_mm, ignore_tags=ignore_tags, max_results=max_results
    )
    return json.dumps(result, indent=2, ensure_ascii=False)


@mcp.tool()
def file_walk(
    path: str,
    walks: list[dict[str, Any]] | None = None,
    headroom_mm: float = 2000.0,
    step_mm: float = 260.0,
    width_mm: float = 500.0,
    ignore_tags: list[str] | None = None,
    max_results: int = 50,
) -> str:
    """Can a person use the building? Walk every stair of a .skp file (no SketchUp).

    Finds the stairs from their level faces, whatever made them, and walks each one from the
    floor below to the floor above. Faults: ``no_floor`` (a hole, with the drop), ``blocked``
    (a wall in the way), ``low`` (too little headroom), ``uneven`` (unequal steps); each with its
    place and the object. Look at the list of stairs too: one that is missing was not walked.

    Args:
        path: Path to a ``.skp`` file on disk.
        walks: Your own lines instead, for example from the front door to every room:
            [{"name": "hall", "points": [[x, y], ...], "start_z": 0}] in mm.
        headroom_mm: Free height above the floor.
        step_mm: Highest step that is not a fault.
        width_mm: Free width along your own lines (``narrow``); not used for stairs.
        ignore_tags: Tags that are not there for the walk, such as closed doors. ``ignored`` says
            which faults they cause; pass it on.
        max_results: Most stairs or walks returned, those with faults first.
    """
    from su_mcp_bridge.core.file_walk import file_walk as _file_walk

    result = _file_walk(
        path,
        walks=walks,
        headroom_mm=headroom_mm,
        step_mm=step_mm,
        width_mm=width_mm,
        ignore_tags=ignore_tags,
        max_results=max_results,
    )
    return json.dumps(result, indent=2, ensure_ascii=False)


@mcp.tool()
def frame_check(
    path: str,
    frame_path: str | None = None,
    frame_tags: list[str] | None = None,
    wall_tags: list[str] | None = None,
    ignore_tags: list[str] | None = None,
    stud_gap_mm: float = 1300.0,
    tolerance_mm: float = 50.0,
    frame_offset_mm: list[float] | None = None,
    max_results: int = 50,
) -> str:
    """Does the timber or steel frame fit the building? Compare both, offline (no SketchUp).

    Lists walls without a frame, frame parts outside the walls or above the roof, openings
    without a header or with a part in them, and sheets over a stair opening. Geometry only:
    not whether a part is strong enough. Read ``not_checked`` and ``notes`` and pass them on.

    Args:
        path: The ``.skp`` file of the building, with the frame in it or not.
        frame_path: The ``.skp`` file of the frame, when it has its own.
        frame_tags: Tags of the frame, when no tag says frame, stud, joist, rafter or truss.
        wall_tags: Tags of the walls; without them found by the word wall, or by their shape.
        ignore_tags: Tags to leave out, such as concrete walls that need no frame.
        stud_gap_mm: Widest distance between studs; for a hall the distance of its posts.
        tolerance_mm: How far a part may stick out.
        frame_offset_mm: [x, y, z] to move the frame by, when the files have different origins.
        max_results: Longest list returned; the counts are complete.
    """
    from su_mcp_bridge.core.frame_check import frame_check as _frame_check

    result = _frame_check(
        path,
        frame_path,
        frame_tags=frame_tags,
        wall_tags=wall_tags,
        ignore_tags=ignore_tags,
        stud_gap_mm=stud_gap_mm,
        tolerance_mm=tolerance_mm,
        frame_offset_mm=frame_offset_mm,
        max_results=max_results,
    )
    return json.dumps(result, indent=2, ensure_ascii=False)


@mcp.tool()
def file_view(
    path: str,
    view: str = "",
    scene: str | None = None,
    eye_mm: list[float] | None = None,
    target_mm: list[float] | None = None,
    up: list[float] | None = None,
    fov: float | None = None,
    ortho_height_mm: float | None = None,
    focus: str | list[float] | dict[str, Any] | None = None,
    width: int = 1024,
    height: int = 768,
    out_path: str = "",
    target: str | None = None,
    tag: str | None = None,
    hide_tags: list[str] | None = None,
    include_hidden: bool = False,
    cut_z_mm: float | None = None,
    cut_plane: dict[str, Any] | None = None,
    show_edges: bool = True,
    textures: bool = True,
    show_dimensions: bool = True,
    background: str = "#f4f6f8",
    max_triangles: int = 1_000_000,
):
    """Render a picture of a .skp file (works without SketchUp).

    Shows standard parallel views, saved scenes, any camera (``eye_mm``, ``target_mm``), a zoom that
    keeps the surroundings (``focus``), isolated parts (``target``, ``tag``) and section cuts, with
    textures, transparency and edges. Returns the PNG and JSON with the exact model size in mm.

    Args:
        path: Path to the ``.skp`` file.
        view: ``"top"`` (or ``"plan"``), ``"bottom"``, ``"front"``, ``"back"``, ``"left"``,
            ``"right"``, or isometric from a corner: ``"iso_se"`` (or ``"iso"``), ``"iso_sw"``,
            ``"iso_ne"``, ``"iso_nw"``, from below with ``"_bottom"`` added. Default ``"iso_se"``
            when ``scene`` and ``eye_mm`` are empty too.
        scene: Name of a saved scene: its hidden tags and entities, and its camera unless ``view``
            or ``eye_mm`` is given.
        eye_mm: Camera point ``[x, y, z]``; perspective, or parallel with ``ortho_height_mm``.
        target_mm: Point to look at ``[x, y, z]`` (default: centre of ``focus`` or of the model).
        up: Camera up vector (default ``[0, 0, 1]``).
        fov: Vertical field of view in degrees, 1 to 175 (default 45, or that of the scene).
        ortho_height_mm: Height of the picture in mm for a parallel camera.
        focus: Zoom here and **keep the surrounding geometry visible**: a part, instance or
            definition name, a box ``[x0, y0, z0, x1, y1, z1]`` in mm, or
            ``{"min_mm": [...], "max_mm": [...]}``.
        width: Picture width in pixels (64 to 4096).
        height: Picture height in pixels (64 to 4096).
        out_path: Also save the picture as this ``.png`` file.
        target: Show only this part and zoom to it: instance path, name, GUID, definition name, or
            ``"root"``.
        tag: Show only this tag and zoom to it.
        hide_tags: Tags to leave out, e.g. ``["Roof", "Upper Floor"]``. An unknown name returns an
            error that lists the tags.
        include_hidden: Also show what is hidden in the model, but not what ``scene`` or
            ``hide_tags`` hides.
        cut_z_mm: Horizontal section cut at this height; what is below stays. Without a cut here, a
            ``scene`` shows its own.
        cut_plane: Any section plane: ``{"axis": "x"|"y"|"z", "value_mm": v, "keep":
            "below"|"above"}``, or ``{"normal": [nx, ny, nz], "offset_mm": d}`` or with
            ``"point_mm": [x, y, z]``, which keeps the side the normal points away from
            (``offset_mm`` is measured along the normal at length 1).
        show_edges: Draw the model edges.
        textures: Draw materials with their texture, at its real size and direction. ``False``: one
            colour per material.
        show_dimensions: Draw the model size, a scale bar (parallel views) and the axes.
        background: Background hex colour.
        max_triangles: Refuse larger models.
    """
    from su_mcp_bridge.core.file_view import file_view as _file_view

    result = _file_view(
        path,
        view=view or None,
        scene=scene,
        eye_mm=eye_mm,
        target_mm=target_mm,
        up=up,
        fov=fov,
        ortho_height_mm=ortho_height_mm,
        focus=focus,
        width=width,
        height=height,
        out_path=out_path,
        target=target,
        tag=tag,
        hide_tags=hide_tags,
        include_hidden=include_hidden,
        cut_z_mm=cut_z_mm,
        cut_plane=cut_plane,
        show_edges=show_edges,
        textures=textures,
        show_dimensions=show_dimensions,
        background=background,
        max_triangles=max_triangles,
        return_bytes=True,
    )
    if "error" in result:
        return json.dumps(result, indent=2, ensure_ascii=False)
    png_bytes = result.pop("png_bytes")
    return [
        MCPImage(data=png_bytes, format="png"),
        json.dumps(result, indent=2, ensure_ascii=False),
    ]


# ===========================================================================
# COMPONENT LIBRARY INDEX & SEARCH (offline via OpenSKP, works without SketchUp)
# ===========================================================================


@mcp.tool()
def library_index(
    folder: str,
    index_path: str = "",
    recursive: bool = True,
    thumbnails: bool = True,
) -> str:
    """Index all .skp files under a user-specified folder via OpenSKP without SketchUp.

    Reads every ``.skp`` file under ``folder`` and records name, file path,
    world bounds in mm, face count, definitions, tags, materials, where the
    origin sits relative to the bounds, and a small PNG thumbnail if an
    embedded VFF preview image is present.

    Unless ``index_path`` is given, both the JSON index
    (``<folder>/.saie_library_index.json``) and the thumbnail folder
    (``<folder>/.saie_library_thumbs/``) are written inside ``folder`` (when
    ``index_path`` is given, ``.saie_library_thumbs/`` is written next to
    ``index_path``). On disk, ``thumbnail.path`` is stored relative to the
    index file's directory so moving the library folder keeps references valid;
    returned entries also include ``thumbnail.abs_path`` (resolved against the
    index directory) — open ``thumbnail.abs_path`` directly when reading an
    image. A per-file cache key ``(path, size_bytes, mtime_ns)`` ensures
    subsequent runs only re-parse new or changed files. Never indexes any
    default directory.

    Args:
        folder: Path to a folder containing ``.skp`` files (required).
        index_path: Optional custom JSON index file path.
        recursive: Scan subdirectories recursively (default True).
        thumbnails: Extract small preview PNGs when present in VFF files (default True).
    """
    from su_mcp_bridge.core.library import library_index as _library_index

    result = _library_index(
        folder,
        index_path=index_path,
        recursive=recursive,
        thumbnails=thumbnails,
    )
    return json.dumps(result, indent=2, ensure_ascii=False)


@mcp.tool()
def library_search(
    query: str = "",
    folder: str = "",
    index_path: str = "",
    min_width_mm: float | None = None,
    max_width_mm: float | None = None,
    min_depth_mm: float | None = None,
    max_depth_mm: float | None = None,
    min_height_mm: float | None = None,
    max_height_mm: float | None = None,
    tag: str | None = None,
    material: str | None = None,
    limit: int = 50,
) -> str:
    """Search an indexed .skp component library without SketchUp.

    Matches all query words (case-insensitive) against component names,
    file names, definitions, tags, and materials, and supports width (X),
    depth (Y), and height (Z) size range filters in mm. Returned matches with
    thumbnails include both the portable relative ``thumbnail.path`` and the
    resolved ``thumbnail.abs_path`` (open ``thumbnail.abs_path`` directly). Run
    ``library_index`` on ``folder`` first; never searches a default directory.

    Args:
        query: Space-separated keywords to match against names, definitions, tags, materials.
        folder: Library folder containing ``.saie_library_index.json`` (or pass ``index_path``).
        index_path: Optional explicit path to a library index JSON file.
        min_width_mm: Minimum X size in mm.
        max_width_mm: Maximum X size in mm.
        min_depth_mm: Minimum Y size in mm.
        max_depth_mm: Maximum Y size in mm.
        min_height_mm: Minimum Z size in mm.
        max_height_mm: Maximum Z size in mm.
        tag: Optional tag substring filter.
        material: Optional material substring filter.
        limit: Maximum matches to return (default 50).
    """
    from su_mcp_bridge.core.library import library_search as _library_search

    result = _library_search(
        query=query,
        folder=folder,
        index_path=index_path,
        min_width_mm=min_width_mm,
        max_width_mm=max_width_mm,
        min_depth_mm=min_depth_mm,
        max_depth_mm=max_depth_mm,
        min_height_mm=min_height_mm,
        max_height_mm=max_height_mm,
        tag=tag,
        material=material,
        limit=limit,
    )
    return json.dumps(result, indent=2, ensure_ascii=False)


# ===========================================================================
# CC0 PUBLIC ASSET SEARCH & FETCH (Poly Haven & ambientCG APIs only)
# ===========================================================================


@mcp.tool()
def asset_search(
    query: str = "",
    source: str = "all",
    asset_type: str = "all",
    limit: int = 20,
) -> str:
    """Search CC0 public 3D models and PBR materials on Poly Haven and ambientCG.

    Uses only the official public REST JSON APIs of Poly Haven and ambientCG
    (never scrapes HTML). Strictly enforces a CC0 1.0 licence policy and refuses
    3D Warehouse or any non-allowlisted source. Works without SketchUp.

    Args:
        query: Search keywords (e.g. ``"chair"``, ``"oak wood"``, ``"brick"``).
        source: ``"all"`` (default), ``"polyhaven"``, or ``"ambientcg"``.
        asset_type: ``"all"`` (default), ``"model"``, ``"material"``, or ``"hdri"``.
        limit: Maximum number of results to return (1..100, default 20).
    """
    from su_mcp_bridge.core.asset_fetch import asset_search as _asset_search

    result = _asset_search(
        query=query,
        source=source,
        asset_type=asset_type,
        limit=limit,
    )
    return json.dumps(result, indent=2, ensure_ascii=False)


@mcp.tool()
def asset_fetch(
    asset_id: str,
    source: str,
    folder: str,
    resolution: str = "1k",
    file_format: str = "auto",
    convert_to_skp: bool = True,
    soften_angle_deg: float = 20.0,
    skp_format: str = "vff",
    max_mb: float = 500.0,
    overwrite: bool = False,
) -> str:
    """Download a CC0 asset from Poly Haven or ambientCG into a folder the user named.

    Refuses every other source (also 3D Warehouse) and every other licence. Writes ``manifest.json``
    with source, author and licence, and a ``.skp`` component of the mesh, or a 1000 x 1000 mm
    swatch of the material, which carries the same three in its ``saie_asset`` attributes.

    Args:
        asset_id: Exact ID from ``asset_search``, e.g. ``"ArmChair_01"`` or ``"Bricks113A"``.
        source: ``"polyhaven"`` or ``"ambientcg"``.
        folder: Destination folder given by the user; there is no default.
        resolution: ``"1k"``, ``"2k"``, ``"4k"``, ...
        file_format: ``"auto"``, ``"gltf"``, ``"jpg"``, ``"png"``, ...
        convert_to_skp: Also write the ``.skp``.
        soften_angle_deg: Edges flatter than this many degrees are softened.
        skp_format: ``"vff"`` (SketchUp 2021 and later) or ``"classic"``.
        max_mb: Largest download, also after unpacking.
        overwrite: Replace an asset that is already there.
    """
    from su_mcp_bridge.core.asset_fetch import asset_fetch as _asset_fetch

    result = _asset_fetch(
        asset_id=asset_id,
        source=source,
        folder=folder,
        resolution=resolution,
        file_format=file_format,
        convert_to_skp=convert_to_skp,
        soften_angle_deg=soften_angle_deg,
        skp_format=skp_format,
        max_mb=max_mb,
        overwrite=overwrite,
    )
    return json.dumps(result, indent=2, ensure_ascii=False)


# ===========================================================================
# CONSTRUCTION RULE CHECKS (Offline via OpenSKP — Checks & Vocabulary Only)
# ===========================================================================


@mcp.tool()
def standards_lookup(
    location: str | None = None,
    system: str = "all",
) -> str:
    """Look up building codes and residential/structural standards for a project location.

    Reads SAIE's bundled ``rules/jurisdictions.json`` table offline (works without SketchUp)
    for the USA (plus CA, FL, NY, TX), Canada (plus ON, BC, QC, AB), Australia (plus NSW,
    QLD, VIC, WA), New Zealand, the UK (England, Wales, Scotland, Northern Ireland), and
    the EU (Eurocodes framework plus Germany, France, Ireland). Reports the building code
    in force, residential and structural standards called up for LGS, timber, concrete,
    and masonry, whether each standard is free to read, official links, and which SAIE
    ``rules/*.json`` rows match that jurisdiction. Always reminds that local adoption and
    amendments vary and must be confirmed with the AHJ. Never guesses if location is omitted.

    Args:
        location: Country, state, province, or devolved nation (e.g. ``"US"``,
            ``"California"``, ``"Canada"``, ``"Ontario"``, ``"Australia"``,
            ``"New Zealand"``, ``"UK"``, ``"Scotland"``, ``"EU"``, ``"Germany"``).
            If omitted/empty, returns an explicit no-location notice instead of guessing.
        system: ``"all"`` (default), ``"lgs"``, ``"timber"``, ``"concrete"``, or ``"masonry"``.
    """
    from su_mcp_bridge.core.jurisdictions import standards_lookup as _standards_lookup

    result = _standards_lookup(location=location, system=system)
    return json.dumps(result, indent=2, ensure_ascii=False)


@mcp.tool()
def check_rules_list(
    system: str = "all",
    category: str = "all",
    location: str | None = None,
) -> str:
    """List SAIE's sourced public construction rule tables (``rules/*.json``).

    Returns every rule row with its limit, unit, jurisdiction, applicability condition,
    and free-to-read public source citation (AISI S230-19, AISI S240-20, HUD Residential
    Structural Design Guide 2017 Edition, CMHC Canadian Wood-Frame House Construction
    2014 Revised Edition, ICC 2021 IRC free read-only digital code, UK Approved Document A,
    and Australia NCC 2022 Housing Provisions). Works without SketchUp. Checks
    and vocabulary only; never generates framing or designs structure.

    Args:
        system: ``"all"`` (default), ``"lgs_wall"``, ``"timber_wall"``, ``"floor"``,
            ``"roof"``, ``"openings"``, ``"lgs"``, ``"timber"``, ``"concrete"``,
            ``"concrete_slab"``, ``"concrete_footing"``, ``"concrete_wall"``,
            ``"concrete_rebar"``, ``"masonry"``, ``"masonry_wall"``, or ``"masonry_openings"``.
        category: ``"all"`` (default), ``"spacing"``, ``"size"``, ``"clearance"``,
            ``"bearing"``, ``"alignment"``, ``"deflection"``, ``"presence"``, or ``"ratio"``.
        location: Optional country or state/province (e.g. ``"US"``, ``"Canada"``,
            ``"UK"``, ``"Australia"``) to filter rules to that jurisdiction. When omitted,
            reports ``location_specified: false`` instead of guessing.
    """
    from su_mcp_bridge.core.construction_checks import check_rules_list as _check_rules_list

    result = _check_rules_list(system=system, category=category, location=location)
    return json.dumps(result, indent=2, ensure_ascii=False)


@mcp.tool()
def check_stud_spacing(
    path: str,
    system: str = "lgs_wall",
    max_spacing_mm: float | None = None,
    wall_axis: str = "auto",
    tolerance_mm: float = 15.0,
    include_hidden: bool = False,
    location: str | None = None,
) -> str:
    """Check wall stud on-center spacing (and LGS height limit) on a ``.skp`` file offline.

    Reads the ``.skp`` file via OpenSKP (works without SketchUp), groups vertical wall studs
    by wall run, distinguishes built-up stud pairs and header-bridged opening bays from
    regular wall bays, and reports any bay exceeding the sourced rule limit as an
    advisory warning citing the public standard, edition, and section. Never modifies
    the file or generates framing.

    Args:
        path: Path to the ``.skp`` file on disk.
        system: ``"lgs_wall"`` (default, AISI S230-19 609.6 mm / 24 in),
            ``"timber_wall"`` (CMHC 2014 metric 600.0 mm, or HUD 609.6 mm when location is US),
            or ``"timber_wall_us"`` (HUD 2017 609.6 mm / 24 in).
        max_spacing_mm: Optional override for max stud spacing in mm (default: sourced rule limit).
        wall_axis: ``"auto"`` (default), ``"x"``, or ``"y"``.
        tolerance_mm: Comparison tolerance in mm (default 15.0).
        include_hidden: Include hidden framing instances (default False).
        location: Optional project location (e.g. ``"US"``, ``"Canada"``, ``"UK"``,
            ``"Australia"``, ``"New Zealand"``, ``"EU"``) to select jurisdiction-matching
            rule rows. When omitted, states no location was given instead of guessing.
    """
    from su_mcp_bridge.core.construction_checks import check_stud_spacing as _check_stud_spacing

    result = _check_stud_spacing(
        path=path,
        system=system,
        max_spacing_mm=max_spacing_mm,
        wall_axis=wall_axis,
        tolerance_mm=tolerance_mm,
        include_hidden=include_hidden,
        location=location,
    )
    return json.dumps(result, indent=2, ensure_ascii=False)


@mcp.tool()
def check_opening_clearances(
    path: str,
    system: str = "lgs_wall",
    openings: list[dict[str, Any]] | None = None,
    tolerance_mm: float = 1.0,
    include_hidden: bool = False,
    location: str | None = None,
) -> str:
    """Check rough-opening clearances, headers, king studs, and header end bearing offline.

    Reads a ``.skp`` file via OpenSKP (works without SketchUp) and inspects either the
    caller-supplied ``openings`` boxes or openings auto-detected from opening boxes and
    header/sill assemblies. Reports framing intrusions inside opening apertures, missing
    headers, missing flanking king studs, and undersized header end bearing as advisory
    warnings citing ``rules/openings_and_clearances.json`` (AISI S230-19, HUD 2017,
    CMHC 2014). Never modifies geometry or generates framing.

    Args:
        path: Path to the ``.skp`` file on disk.
        system: ``"lgs_wall"`` (default), ``"timber_wall"``, or ``"timber_wall_us"``.
        openings: Optional list of rough-opening box dicts in mm, each with either
            ``{name, x_min, x_max, y_min, y_max, z_min, z_max}`` or
            ``{name, min_mm: [x,y,z], max_mm: [x,y,z]}``. If omitted, auto-detects from model.
        tolerance_mm: Geometric intersection/bearing tolerance in mm (default 1.0).
        include_hidden: Include hidden framing instances (default False).
        location: Optional project location (e.g. ``"US"``, ``"Canada"``) to apply
            jurisdiction-matching rows. When omitted, states no location was given.
    """
    from su_mcp_bridge.core.construction_checks import (
        check_opening_clearances as _check_opening_clearances,
    )

    result = _check_opening_clearances(
        path=path,
        system=system,
        openings=openings,
        tolerance_mm=tolerance_mm,
        include_hidden=include_hidden,
        location=location,
    )
    return json.dumps(result, indent=2, ensure_ascii=False)


@mcp.tool()
def check_framing_members(
    path: str,
    system: str = "lgs_wall",
    tolerance_mm: float = 1.0,
    include_hidden: bool = False,
    location: str | None = None,
) -> str:
    """Check stud minimum cross-section sizes, floor/roof member spacings, and mirrored transforms.

    Reads a ``.skp`` file via OpenSKP (works without SketchUp) and reports any wall stud
    below sourced minimum cross-section dimensions, any floor joist or roof rafter/truss
    bay exceeding sourced spacing limits, and lists any negatively scaled (mirrored,
    ``det < 0``) framing instances. Advisory checks only; never generates framing.

    Args:
        path: Path to the ``.skp`` file on disk.
        system: ``"lgs_wall"`` (default), ``"timber_wall"``, ``"timber_wall_us"``,
            ``"lgs_floor"`` (or ``"floor"``), ``"timber_floor"``,
            ``"lgs_roof"`` (or ``"roof"``), or ``"timber_roof"``.
        tolerance_mm: Comparison tolerance in mm (default 1.0).
        include_hidden: Include hidden framing instances (default False).
        location: Optional project location (e.g. ``"US"``, ``"Canada"``) to apply
            jurisdiction-matching rows. When omitted, states no location was given.
    """
    from su_mcp_bridge.core.construction_checks import (
        check_framing_members as _check_framing_members,
    )

    result = _check_framing_members(
        path=path,
        system=system,
        tolerance_mm=tolerance_mm,
        include_hidden=include_hidden,
        location=location,
    )
    return json.dumps(result, indent=2, ensure_ascii=False)


@mcp.tool()
def check_concrete_elements(
    path: str,
    exposure: str = "formed_exposed_small",
    wall_type: str = "reinforced",
    slab_code: str | None = None,
    tolerance_mm: float = 1.0,
    include_hidden: bool = False,
    location: str | None = None,
) -> str:
    """Check modelled concrete slabs, footings, foundation walls, and rebar cover offline.

    Reads a ``.skp`` file via OpenSKP (works without SketchUp) and checks only what is
    physically modelled: slab minimum thickness, footing minimum width and depth,
    concrete foundation wall minimum thickness, and clear reinforcement cover when
    rebar/mesh solids are modelled inside concrete pours. Reports broken rule rows from
    ``rules/concrete.json`` as advisory warnings citing free-to-read public sources
    (ICC 2021 IRC, CMHC 2014, HUD 2017). Never modifies geometry or designs structure.

    Args:
        path: Path to the ``.skp`` file on disk.
        exposure: Rebar cover exposure condition when bars are modelled:
            ``"earth_cast"`` (75 mm), ``"formed_exposed_large"`` (50 mm),
            ``"formed_exposed_small"`` (38 mm, default), or ``"interior"`` (19 mm).
        wall_type: Concrete foundation wall type: ``"reinforced"`` (152 mm min, default)
            or ``"plain"`` (191 mm min).
        slab_code: Prescriptive slab/footing depth reference: ``"irc"`` (89 mm slab,
            152 mm footing) or ``"cmhc"`` (75 mm basement slab, 100 mm strip footing).
            When omitted, defaults to ``"cmhc"`` for Canada or ``"irc"`` otherwise.
        tolerance_mm: Comparison tolerance in mm (default 1.0).
        include_hidden: Include hidden concrete instances (default False).
        location: Optional project location (e.g. ``"US"``, ``"Canada"``) to apply
            jurisdiction-matching rows. When omitted, states no location was given.
    """
    from su_mcp_bridge.core.construction_checks import (
        check_concrete_elements as _check_concrete_elements,
    )

    result = _check_concrete_elements(
        path=path,
        exposure=exposure,
        wall_type=wall_type,
        slab_code=slab_code,
        tolerance_mm=tolerance_mm,
        include_hidden=include_hidden,
        location=location,
    )
    return json.dumps(result, indent=2, ensure_ascii=False)


@mcp.tool()
def check_masonry_elements(
    path: str,
    wall_type: str = "bearing_hollow",
    cavity: bool = False,
    tolerance_mm: float = 1.0,
    include_hidden: bool = False,
    location: str | None = None,
) -> str:
    """Check modelled masonry wall thickness, cavity leaves/gap, h/t ratio, and lintel bearing.

    Reads a ``.skp`` file via OpenSKP (works without SketchUp) and checks observable masonry
    geometry against ``rules/masonry.json`` (ICC 2021 IRC free read-only, UK Approved
    Document A, Australia NCC 2022 Housing Provisions): single-wythe or cavity leaf
    thickness, clear cavity width when parallel leaves are modelled, height-to-thickness
    slenderness ratio, and lintel end bearing when lintels and jambs are modelled.
    Advisory warnings only; never modifies geometry or designs masonry.

    Args:
        path: Path to the ``.skp`` file on disk.
        wall_type: ``"bearing_hollow"`` (default, h/t <= 18), ``"bearing_solid"`` (h/t <= 20),
            ``"nonbearing_exterior"`` (h/t <= 18), or ``"nonbearing_interior"`` (h/t <= 36).
        cavity: Treat unpaired masonry walls as cavity leaves (90 mm min) instead of
            single-wythe exterior CMU (203 mm nominal min). Parallel facing leaves are
            auto-paired regardless (default False).
        tolerance_mm: Comparison tolerance in mm (default 1.0).
        include_hidden: Include hidden masonry instances (default False).
        location: Optional project location (e.g. ``"US"``, ``"UK"``, ``"Australia"``)
            to apply jurisdiction-matching rows. When omitted, states no location was given.
    """
    from su_mcp_bridge.core.construction_checks import (
        check_masonry_elements as _check_masonry_elements,
    )

    result = _check_masonry_elements(
        path=path,
        wall_type=wall_type,
        cavity=cavity,
        tolerance_mm=tolerance_mm,
        include_hidden=include_hidden,
        location=location,
    )
    return json.dumps(result, indent=2, ensure_ascii=False)


@mcp.tool()
def drawing_read(
    path: str,
    pages: list[int] | None = None,
    include_vectors: bool = True,
    include_text_positions: bool = False,
    max_entities: int = 500,
) -> str:
    """Read a PDF or DXF architectural/structural drawing file offline (works without SketchUp).

    - **PDF**: per page the text, dimension strings, scale notes, title block (sheet number, title,
      project, scale, revision, date), sheet index, paper size and vector lines in mm of paper.
      ``is_likely_scanned: true`` means no text and no vectors: use drawing_view.
    - **DXF**: units, layouts, extents, layers, lines, polylines, dimensions (measured values and
      overrides), blocks and their placed copies with attributes, texts, title block, scale notes.

    Never changes files or makes geometry.

    Args:
        path: Path to a ``.pdf`` or ``.dxf`` file.
        pages: Page numbers from 1 (PDF only; default all pages).
        include_vectors: PDF only: the vector lines in mm.
        include_text_positions: PDF only: every text with position, height and angle in the
            same mm frame as the lines, e.g. to match a dimension to its line.
        max_entities: Longest list returned per category and page; total counts are always exact.
    """
    from su_mcp_bridge.core.drawing_read import drawing_read as _drawing_read

    result = _drawing_read(
        path=path,
        pages=pages,
        include_vectors=include_vectors,
        include_text_positions=include_text_positions,
        max_entities=max_entities,
    )
    return json.dumps(result, indent=2, ensure_ascii=False)


@mcp.tool()
def drawing_view(
    path: str,
    page: int = 1,
    region: list[float] | None = None,
    calibration: dict[str, Any] | None = None,
    width: int = 1400,
    grid: bool = True,
    lines: bool = False,
    min_line_mm: float = 5.0,
    max_lines: int = 200,
    out_path: str = "",
):
    """Look at a drawing sheet, also a scan, with a measured grid on it (PDF or picture).

    Start with a whole page, then zoom in with region until every dimension can be read. Positions
    are mm of paper from the top left corner. With calibration the grid shows mm of the building.

    Args:
        path: .pdf, .tif, .png or .jpg file.
        page: Page of the file, from 1.
        region: [left, top, right, bottom] in mm of paper; default the whole page.
        calibration: {"points": [{"sheet": [x, y], "model": [u, v]}, ...]}, points whose place in
            the building you know, such as grid crossings: 2 or, better, 3 to 6 far apart. One is
            enough with "scale": 100 (for 1:100).
        width: Width of the picture in pixels.
        grid: Draw the grid.
        lines: Also list the straight lines along the sheet with exact positions, longest first.
        min_line_mm: Shortest line listed, in mm of paper.
        max_lines: Longest list returned; line_count is always complete.
        out_path: Also save the picture as this .png file.
    """
    from su_mcp_bridge.core.drawing_view import drawing_view as _drawing_view

    result = _drawing_view(
        path,
        page=page,
        region=region,
        calibration=calibration,
        width=width,
        grid=grid,
        lines=lines,
        min_line_mm=min_line_mm,
        max_lines=max_lines,
        out_path=out_path,
    )
    return _picture_and_json(result)


@mcp.tool()
def drawing_compare(
    drawing: str,
    model: str,
    calibration: dict[str, Any],
    page: int = 1,
    view: str = "top",
    cut_mm: float | None = None,
    tags: list[str] | None = None,
    hide_tags: list[str] | None = None,
    region: list[float] | None = None,
    good_mm: float = 20.0,
    reach_mm: float = 150.0,
    min_edge_mm: float = 150.0,
    max_results: int = 30,
    width: int = 1600,
    out_path: str = "",
):
    """Lay a .skp model over a plan, section or elevation and measure how well it fits.

    Works with scans and CAD sheets. Returns the overlay picture, the share of edges that lie on
    a drawn line, and the edges that do not, with the move that would put them there.
    by_chance_percent says how much would match in a wrong place: trust only what is well above.
    not_in_model lists places with drawn lines that the model does not have (violet in the
    picture): a forgotten stair or wall, but also arrows and hatching. Look at each.

    Args:
        drawing: The sheet, as in drawing_view.
        model: Path to the .skp file.
        calibration: As in drawing_view. Model points are [x, y] for a plan, [x, z] for front and
            back, [y, z] for left and right.
        page: Page of the drawing.
        view: top (plan), front, back, left or right.
        cut_mm: Height of the cut for a plan (floor + 1200), or its place for a section. Without
            it the visible edges are compared, as in an elevation.
        tags: Compare only these tags, for example the walls. The rest still hides what is behind it.
            Then there is no not_in_model.
        hide_tags: Take these tags away, for example trees and furniture.
        region: Compare only this part of the sheet, [left, top, right, bottom] in mm of paper.
        good_mm: Shown green up to this distance, and listed under "off" beyond it.
        reach_mm: How far to look for a line.
        min_edge_mm: Shorter edges are left out.
        max_results: Longest list under "off" and "not_in_model".
        width: Width of the picture in pixels.
        out_path: Also save the picture as this .png file.
    """
    from su_mcp_bridge.core.drawing_compare import drawing_compare as _drawing_compare

    result = _drawing_compare(
        drawing,
        model,
        calibration,
        page=page,
        view=view,
        cut_mm=cut_mm,
        tags=tags,
        hide_tags=hide_tags,
        region=region,
        good_mm=good_mm,
        reach_mm=reach_mm,
        min_edge_mm=min_edge_mm,
        max_results=max_results,
        width=width,
        out_path=out_path,
    )
    return _picture_and_json(result)


def _picture_and_json(result: dict[str, Any]) -> Any:
    png = result.pop("png_bytes", None)
    text = json.dumps(result, indent=2, ensure_ascii=False)
    return text if png is None else [MCPImage(data=png, format="png"), text]


# ===========================================================================
# DOMAIN SKILLS — MCP PROMPTS & RESOURCES
# ===========================================================================


def _register_skill_prompts_and_resources() -> None:
    """Expose every Markdown skill under skills/<name>/SKILL.md as an MCP prompt and resource."""
    from su_mcp_bridge.core.skills import SkillDoc, SkillReference, discover_skills

    def _make_prompt_fn(doc: SkillDoc):
        def _skill_prompt() -> str:
            return doc.raw_text

        _skill_prompt.__name__ = f"skill_prompt_{doc.name.replace('-', '_')}"
        _skill_prompt.__doc__ = doc.description
        return _skill_prompt

    def _make_resource_fn(text: str, fn_name: str, desc: str):
        def _skill_resource() -> str:
            return text

        _skill_resource.__name__ = fn_name
        _skill_resource.__doc__ = desc
        return _skill_resource

    for skill in discover_skills():
        mcp.prompt(name=skill.name, description=skill.description)(_make_prompt_fn(skill))
        mcp.resource(
            skill.resource_uri,
            name=skill.name,
            description=skill.description,
            mime_type="text/markdown",
        )(
            _make_resource_fn(
                skill.raw_text,
                f"skill_resource_{skill.name.replace('-', '_')}",
                skill.description,
            )
        )
        for ref in skill.references:
            ref_doc: SkillReference = ref
            ref_desc = f"Companion reference for the {skill.name} skill ({ref_doc.filename})."
            mcp.resource(
                ref_doc.resource_uri,
                name=f"{skill.name}/{ref_doc.filename}",
                description=ref_desc,
                mime_type="text/markdown",
            )(
                _make_resource_fn(
                    ref_doc.raw_text,
                    f"skill_ref_{skill.name.replace('-', '_')}_{ref_doc.path.stem.replace('-', '_')}",
                    ref_desc,
                )
            )


mcp.add_groups()
_register_skill_prompts_and_resources()


# ===========================================================================
# Entry point
# ===========================================================================

if __name__ == "__main__":
    mcp.run(transport="stdio")
