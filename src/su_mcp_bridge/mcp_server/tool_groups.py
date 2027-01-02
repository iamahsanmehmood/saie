"""
mcp_server/tool_groups.py — The short tool list
===============================================

An AI reads the description of every listed tool before it does any work. The
short list (the default) shows the most used tools and a few groups. A group is
one tool that takes the name of an ``action`` and its values in ``args``; the
actions are the remaining tools, unchanged.

``[mcp] tools = "all"`` in ``saie.toml``, ``SAIE_MCP_TOOLS=all`` or
``saie-mcp --tools all`` lists every tool on its own instead. Every tool answers
to its own name in both cases.
"""

from __future__ import annotations

import inspect
import io
import json
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

try:
    from mcp.server.mcpserver import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError

    _READS_FD_0 = False
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer  # type: ignore[no-redef]
    from mcp.server.fastmcp.exceptions import ToolError  # type: ignore[no-redef]

    _READS_FD_0 = True  # library 1.x

from su_mcp_bridge.core.config import get_config
from su_mcp_bridge.core.logger import get_logger

log = get_logger(__name__)

TOOL_LISTS = ("short", "all")


@dataclass(frozen=True)
class Group:
    """One listed tool that stands for several: what it is for, and a hint per action."""

    about: str
    actions: dict[str, str]


# The hints hold what the names of the values do not say.
GROUPS: dict[str, Group] = {
    "sketchup_query": Group(
        "Read the model that is open in SketchUp. Changes nothing in it.",
        {
            "scene_summary": "short overview, call it first",
            "deep_scan": "all entities; page large models with limit 25-100; "
            "type_filter wall|slab|roof|primitive|component",
            "inspect_entity": "",
            "model_info": "path, units, counts",
            "find_entities_by_attribute": "value is compared as text",
            "get_entity_attribute": "without key: the whole dictionary",
            "list_entity_dictionaries": "",
            "get_selection": "",
            "get_camera": "",
            "verify_model": "expected_ids: list of ai_id",
            "verify_saved": 'saves a copy and compares it; expected e.g. {"definitions": '
            '{"Door": 2}, "materials": ["Oak"], "tags": [...], "bounds_mm": {"size": [x, y, z]}}',
            "detect_clashes": "file_check for the open model, same options",
            "generate_report": "format md|csv|json",
            "export_model_json": "large",
            "live_view_status": "",
            "ping": "is SketchUp reachable",
            "hello": "plugin version",
        },
    ),
    "sketchup_view": Group(
        "Camera, pictures, selection and visibility in the open SketchUp. Leaves the geometry "
        "alone. To look at the model yourself, use view_snapshot.",
        {
            "capture_view": "saves a picture; preset plan|iso|elev_n|elev_e|elev_s|elev_w; "
            "resolution low|med|high|ultra; style default|hidden_line|wireframe|shaded|"
            "shaded_tex|monochrome|xray; entity_id, ai_id or name frames one component",
            "capture_canonical": "plan, iso and 4 elevations",
            "capture_view_to_dir": "",
            "capture_hq_render": "",
            "generate_walkthrough": "video; preset orbit|flythrough|cinematic",
            "set_camera": "eye and target [x, y, z]; fov in degrees",
            "orbit_view": "degrees",
            "pan_view": "",
            "zoom_view": "below 1 zooms in",
            "zoom_extents": "",
            "zoom_selection": "",
            "select_entity": "mode add|replace|toggle",
            "deselect_entity": "",
            "clear_selection": "",
            "isolate_entity": "hides all others; without values: all but the selection",
            "show_all": "ends isolate_entity",
            "start_live_view": "gives a URL where the user can watch",
            "stop_live_view": "",
            "configure_live_view": "size and quality of view_snapshot and the live view",
        },
    ),
    "sketchup_edit": Group(
        "Change, open or save the model in the open SketchUp. ai_id is a name you choose for "
        "a new entity and use again to change it.",
        {
            "create_wall": "centerline [[x1, y1], [x2, y2]]",
            "modify_wall": "builds it again; cut its openings again afterwards",
            "delete_wall": "",
            "cut_openings": "all openings of a wall at once: openings [{ai_id, offset_mm (from "
            "the start of the wall), width_mm, height_mm, sill_mm, generate_frame: door|window}]",
            "cut_opening": "a single one",
            "modify_opening": "",
            "delete_opening": "",
            "create_slab": "polygon [[x, y], ...]; top_or_bottom top|bottom",
            "create_roof": "footprint [[x, y], ...]; kind flat|shed|gable|hip",
            "delete_roof": "",
            "place_component": "position_mm [x, y, z]; recipe door|window, or definition_path "
            "of a .skp; attached_to: ai_id of an opening",
            "delete_component": "",
            "build_live": "a file_build plan (stairs, any roof, any shape) as one component; the same "
            "name again replaces it",
            "create_primitive": "kind box|pyramid with dimensions {width_mm, depth_mm, height_mm}, "
            "cylinder|cone {radius_mm, height_mm}, sphere {radius_mm}; position_mm [x, y, z]",
            "create_dimension": "points [x, y, z]; offset_vector: how far the line stands off",
            "delete_entity": "anything with an ai_id",
            "upsert_material": 'color_hex "RRGGBB" without #; alpha 0-1',
            "assign_material": "target_ids [ai_id]",
            "upsert_layer": "a tag; color [r, g, b]",
            "assign_layer": "target_ids [ai_id]",
            "set_entity_attribute": "",
            "set_entity_attributes_bulk": "operations [{ai_id, dict_name, key, value}]",
            "batch_operations": 'one undo step; ops [{"method": "ops.wall.create", "params": {}}]',
            "undo": "",
            "clear_model": "",
            "new_file": "",
            "open_file": "",
            "save_file": "without path: where it is",
            "save_as": "",
        },
    ),
    "check": Group(
        "Check a .skp file without SketchUp. After file_build run file_check and file_walk (can a "
        "person use the stairs?). drawing_compare lays a model over a drawing and measures the fit: use it when you build from drawings. The others compare with public construction rules, advisory "
        'only; location such as "US", "Canada", "UK" or "Australia" picks the rules.',
        {
            "file_check": "objects that overlap, touch nothing, or hover above their support; "
            "tolerance_mm 5; ignore_tags [names]; max_results 50",
            "file_walk": "every stair: holes, walls in the way, headroom_mm 2000; ignore_tags "
            'e.g. doors; or own lines: walks [{"points": [[x, y], ...], "start_z": 0}]',
            "drawing_compare": "view top|front|back|left|right; cut_mm floor + 1200 for a plan; "
            'calibration {"points": [{"sheet": [x, y], "model": [u, v]}]} as in drawing_view',
            "check_rules_list": "the rules and their sources; system all|lgs|timber|concrete|"
            "masonry|openings|floor|roof|...; category all|spacing|size|clearance|bearing|...",
            "check_stud_spacing": "system lgs_wall (steel)|timber_wall|timber_wall_us",
            "check_opening_clearances": "headers, king studs, bearing; same systems; finds the "
            "openings itself, or openings [{name, min_mm: [x, y, z], max_mm: [x, y, z]}]",
            "check_framing_members": "stud sizes, joist and rafter spacing, mirrored parts; "
            "system lgs_wall|timber_wall|timber_wall_us|lgs_floor|timber_floor|lgs_roof|timber_roof",
            "check_concrete_elements": "slabs, footings, walls, rebar cover; exposure earth_cast|"
            "formed_exposed_large|formed_exposed_small|interior; wall_type reinforced|plain; "
            "slab_code irc|cmhc",
            "check_masonry_elements": "wall_type bearing_hollow|bearing_solid|"
            "nonbearing_exterior|nonbearing_interior",
        },
    ),
    "library": Group(
        "Find ready-made components and materials and bring them into .skp files, without "
        "SketchUp. asset_fetch downloads what asset_search finds.",
        {
            "library_index": "read a folder of .skp files; run it before library_search",
            "library_search": "query: words; sizes in mm",
            "asset_search": "free (CC0) models and materials online; source all|polyhaven|"
            "ambientcg; asset_type all|model|material|hdri",
            "file_import_mesh": "GLB, glTF or OBJ to .skp; input_units auto|mm|cm|m|in|ft; "
            "up_axis auto|y|z; format vff|classic",
        },
    ),
    "file_more": Group(
        "Less used file and project tools, without SketchUp.",
        {
            "file_edit": "changes parts of a .skp into a new file; edits e.g. "
            '[{"part": "Post 3", "move": [500, 0, 0]}], or move_to, turn {angle_deg}, rename, '
            "material, tag, delete",
            "file_provenance": "where a .skp file comes from: versions, dates, paths, GUIDs",
            "file_scrub": "removes such traces into a new file; without remove: contributor, "
            "paths, definition-load-times; remove replaces that list and also knows location, "
            "history, guids, plugin-dictionaries, warehouse, or all",
            "parse_dxf_plan": "walls of a DXF plan as ops for sketchup_edit batch_operations; "
            "scale_factor 1000 when drawn in metres (drawing_read reads any drawing)",
            "create_project": "folders for captures and reports",
            "list_all_projects": "",
            "set_active_project": "",
        },
    ),
}

GROUP_OF = {action: name for name, group in GROUPS.items() for action in group.actions}

_HOW = (
    'Give the name of an action and its values in args, e.g. {"action": "%s", "args": {...}}. '
    '"?" marks what can be left out, sizes and points are in mm. Action "help" with args '
    '{"action": "<name>"} explains one in full.'
)


def _signature(name: str, fn: Any) -> str:
    """``name(needed, optional?, optional=default)``, read from the function itself."""
    words = []
    for p in inspect.signature(fn).parameters.values():
        if p.default is p.empty:
            words.append(p.name)
        elif p.default is None or p.default == "" or p.default is False:
            words.append(f"{p.name}?")
        else:
            words.append(f"{p.name}={p.default}")
    return f"{name}({', '.join(words)})"


@contextmanager
def private_stdin() -> Iterator[None]:
    """Move the input of the server to a descriptor of its own; descriptor 0 reads nothing.

    A thread of the server waits on the input all the time. On Windows, loading a
    compiled module (numpy, shapely, ...) looks at descriptor 0 and then waits as well,
    for ever. Version 2 of the MCP library does the same as this.
    """
    before = sys.stdin
    own = os.dup(0)
    nothing = os.open(os.devnull, os.O_RDONLY)
    os.dup2(nothing, 0)
    os.close(nothing)
    sys.stdin = io.TextIOWrapper(os.fdopen(own, "rb", closefd=False), encoding="utf-8")
    try:
        yield
    finally:
        sys.stdin = before
        os.dup2(own, 0)


class SaieServer(MCPServer):
    """An MCP server that can list its tools in groups."""

    #: Overrides ``[mcp] tools`` of the configuration when set.
    tool_list: str | None = None

    def __init__(self, *args: Any, version: str, **kwargs: Any) -> None:
        if "version" in inspect.signature(MCPServer.__init__).parameters:
            super().__init__(*args, version=version, **kwargs)
        else:  # the older MCP library has no argument for it and would send its own version
            super().__init__(*args, **kwargs)
            self._mcp_server.version = version

    def tool(self, *args: Any, **kwargs: Any) -> Any:
        # Every tool replies with JSON text or a picture. Without this, the library also
        # sends that text a second time as {"result": "..."}, and a schema that says so.
        kwargs.setdefault("structured_output", False)
        return super().tool(*args, **kwargs)

    def add_groups(self) -> None:
        """Register the groups; call it when every tool is registered."""
        for name, group in GROUPS.items():
            lines = [group.about, _HOW % next(iter(group.actions)), "", "Actions:"]
            for action, hint in group.actions.items():
                tool = self._tool_manager.get_tool(action)
                if tool is None:
                    raise RuntimeError(f"group {name!r} names an unknown tool: {action!r}")
                lines.append(f"- {_signature(action, tool.fn)}" + (f": {hint}" if hint else ""))

            self.tool(name=name, description="\n".join(lines))(self._help_of(group))

    def _help_of(self, group: Group) -> Any:
        """The group as a function. Only "help" gets here, call_tool runs the actions."""

        async def answer(action: str, args: dict[str, Any] | None = None) -> str:
            asked = (args or {}).get("action") or (args or {}).get("name")
            if asked in group.actions:
                return self.explain(asked)
            return "\n\n".join(self.explain(name) for name in group.actions)

        return answer

    def shown(self) -> str:
        """``short`` or ``all``."""
        wanted = str(self.tool_list or get_config().mcp.tools).strip().lower()
        if wanted not in TOOL_LISTS:
            log.warning("Unknown tool list %r; use one of %s", wanted, ", ".join(TOOL_LISTS))
            return "short"
        return wanted

    async def run_stdio_async(self) -> None:
        if not _READS_FD_0:
            await super().run_stdio_async()
            return
        with private_stdin():
            await super().run_stdio_async()

    async def list_tools(self) -> Any:
        hidden = GROUPS if self.shown() == "all" else GROUP_OF
        return [t for t in await super().list_tools() if t.name not in hidden]

    async def call_tool(self, name: str, arguments: dict[str, Any], *rest: Any, **more: Any) -> Any:
        if name not in GROUPS:
            return await super().call_tool(name, arguments, *rest, **more)
        action, args = self._read(name, dict(arguments or {}))
        if action == "help":
            asked = {"action": "help", "args": args}
            return await super().call_tool(name, asked, *rest, **more)
        try:
            return await super().call_tool(action, args, *rest, **more)
        except ToolError as exc:
            cause = exc.__cause__
            if not isinstance(cause, ValidationError):
                raise
            wrong = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in cause.errors())
            raise ToolError(f"{action}: {wrong}\n\n{self.explain(action)}") from cause

    def _read(self, group: str, given: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        """The action and its values, or an error that says what to send instead."""
        action = given.pop("action", None)
        args = given.pop("args", None)
        if isinstance(args, str) and args.strip():
            try:
                args = json.loads(args)
            except ValueError as exc:
                raise ToolError(f"args is not valid JSON: {exc}") from exc
        if args and not isinstance(args, dict):
            raise ToolError('args has to be an object, e.g. {"ai_id": "W1"}')
        args = {**given, **(args or {})}  # values beside args are meant for the action too
        if action == "help":
            return action, args
        actions = GROUPS[group].actions
        if action not in actions:
            home = GROUP_OF.get(str(action))
            if home:
                raise ToolError(f"{action!r} is an action of {home}, not of {group}")
            if action is not None and self._tool_manager.get_tool(str(action)):
                raise ToolError(f"{action!r} is a tool of its own; call it directly")
            raise ToolError(f"{group} has no action {action!r}. Actions: {', '.join(actions)}")
        known = self._tool_manager.get_tool(action).parameters.get("properties", {})
        unknown = [key for key in args if key not in known]
        if unknown:
            raise ToolError(
                f"{action} does not take {', '.join(unknown)}\n\n{self.explain(action)}"
            )
        return action, args

    def explain(self, action: str) -> str:
        """The signature with types, and the full description of a tool."""
        tool = self._tool_manager.get_tool(action)
        given = ", ".join(str(p) for p in inspect.signature(tool.fn).parameters.values())
        return f"{action}({given})\n\n{inspect.cleandoc(tool.description or '')}".replace("'", "")
