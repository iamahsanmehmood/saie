"""
cli/sb.py — SketchUp Builder CLI
==================================

Entry point for the `sb` command-line tool.

Usage:
    sb status                          Show bridge + model status
    sb ping                            Test bridge connectivity
    sb clear                           Clear the SketchUp model
    sb summary                         Scene summary (token-efficient)
    sb scan                            Deep scan (full introspection)
    sb report [--format md|csv|json]   Generate a model report
    sb clash                           Run clash detection
    sb verify W1 W2 DOOR_1             Verify entity IDs exist
    sb capture [iso|plan|elev_*]       Capture a view
    sb capture-all                     Capture all 6 canonical views
    sb walkthrough [orbit|flythrough]  Generate walkthrough video
    sb render                          HQ isometric render
    sb save [path]                     Save the model
    sb new                             Create a new file
    sb open <path>                     Open a .skp file
    sb model-info                      Get model metadata
    sb project create|list|open|info   Project management
    sb file info|tree|inspect|quantities|export|provenance|compare|edit|scrub|build|import-mesh|view ...
                                       Offline .skp file mode (works without SketchUp)
    sb library index|search ...        Offline .skp component library index & search
    sb asset search|fetch ...          CC0 asset search & fetch (Poly Haven, ambientCG)
    sb check rules|stud-spacing|opening-clearances|framing-members|concrete|masonry ...
                                       Offline construction rule checks (works without SketchUp)
    sb agent "Build a house"           Start the AI agent with a prompt
    sb agent                           Start interactive agent REPL
    sb mcp                             Start the MCP server (stdio)
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
import time

# Ensure src/ is importable.
_src = os.path.join(os.path.dirname(__file__), "..", "..")
if _src not in sys.path:
    sys.path.insert(0, os.path.abspath(_src))


def _get_client():
    """Lazy-import and return a connected bridge client."""
    from su_mcp_bridge.transport.ws_client import SketchUpWSClient, resolve_bridge_port

    host = os.environ.get("SKETCHUP_HOST", "localhost")
    port = resolve_bridge_port()
    # Use a large timeout (600s) because cinematic walkthroughs or heavy renders can take minutes.
    client = SketchUpWSClient(host=host, port=port, timeout=600.0)
    client.connect()
    return client


def _add_check_options(parser) -> None:
    """The options that `saie clash` and `saie file check` share."""
    parser.add_argument(
        "--tolerance-mm",
        type=float,
        default=5.0,
        help="Accepted overlap depth and gap width in mm (default: 5)",
    )
    parser.add_argument(
        "--ignore-tag",
        action="append",
        default=[],
        help="Tag whose objects are not reported; the reply says what that hides (repeatable)",
    )
    parser.add_argument(
        "--max-results", type=int, default=50, help="Longest list shown (default: 50)"
    )
    parser.add_argument("--json", action="store_true", help="Output raw JSON")


def _print_frame_check(result: dict) -> None:
    compared = result["compared"]
    print(f"Building:  {result['building']}")
    print(f"Frame:     {result['frame']}")
    print(f"Status:    {result['status']}")
    print(
        f"Compared:  {compared['walls']} walls (found by {compared['walls_found_by']}), "
        f"{compared.get('openings', 0)} openings, {compared['frame_members']} frame parts"
    )
    for title, key, line in (
        (
            "Walls without a frame",
            "walls_without_frame",
            lambda w: f"{w['object']}: {w['without_frame_mm']} of {w['length_mm']} mm",
        ),
        (
            "Frame parts outside",
            "frame_outside",
            lambda p: f"{p['object']}: {p['kind']}, {p['distance_mm']} mm",
        ),
        (
            "Openings without a header",
            "openings_without_header",
            lambda o: f"{o['wall']}: {o['width_mm']} mm wide at {o['line'][0]}",
        ),
        (
            "Openings with a frame part in them",
            "openings_with_frame_in_them",
            lambda o: f"{o['wall']}: {', '.join(o['parts'])} at {o['line'][0]}",
        ),
        (
            "Covered floor openings",
            "covered_floor_openings",
            lambda c: f"{c['kind']} at {c['bounds_mm'][0]}: {', '.join(c['parts'])}",
        ),
    ):
        if result.get(f"{key}_count"):
            print(f"{title}: {result[f'{key}_count']}")
            for item in result[key]:
                print(f"  {line(item)}")
    for what, value in result.get("not_checked", {}).items():
        print(f"Not checked: {what.replace('_', ' ')}: {value}")
    for note in result.get("notes", []):
        print(f"Note:      {note}")


def _print_check(result: dict) -> None:
    """The result of `saie clash` and `saie file check` in words."""
    ai_ids = result.get("ai_ids", {})

    def name(path: str) -> str:
        return f"{path} [{ai_ids[path]}]" if path in ai_ids else path

    print(f"Status:    {result['status']}")
    print(f"Objects:   {result['objects_checked']}")
    print(f"Clashes:   {result['clash_count']}")
    for c in result["clashes"]:
        print(f"  {c['depth_mm']:>7} mm  {name(c['a'])}  <>  {name(c['b'])}")
    print(f"Floating:  {result['floating_count']}")
    for f in result["floating"]:
        gap = f"{f['gap_below_mm']} mm" if f["gap_below_mm"] is not None else "nothing below"
        more = f" and {f['object_count'] - 1} more" if f["object_count"] > 1 else ""
        print(f"  {gap:>10}  {name(f['objects'][0])}{more}")
    print(f"Hovering:  {result['hovering_count']}")
    for h in result["hovering"]:
        print(f"  {h['gap_mm']:>7} mm  {name(h['object'])}  above  {name(h['above'])}")
    for note in result.get("notes", []):
        print(f"Note:      {note}")


def _print_json(data):
    """Print JSON with UTF-8 encoding."""
    print(json.dumps(data, indent=2, ensure_ascii=False))


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def cmd_ping(_args):
    """Test bridge connectivity."""
    try:
        client = _get_client()
        t0 = time.time()
        result = client.send_request("ping")
        t1 = time.time()
        latency = round((t1 - t0) * 1000, 2)
        print(f"PONG  plugin_v{result.get('plugin_version', '?')} (latency: {latency}ms)")
        client.disconnect()
    except Exception as e:
        print(f"FAIL  {e}")
        sys.exit(1)


def cmd_status(_args):
    """Show bridge status + scene summary."""
    try:
        client = _get_client()
        hello = client.send_request("hello")
        summary = client.send_request("query.scene_summary")
        client.disconnect()

        print("Bridge:     connected")
        print(f"Plugin:     v{hello.get('plugin_version', '?')}")
        print(f"Protocol:   {hello.get('protocol_version', '?')}")
        print(f"Methods:    {len(hello.get('capabilities', []))}")
        print(f"Model:      '{summary.get('title', 'Untitled')}'")
        print(f"Entities:   {summary.get('ai_entity_total', 0)} AI-tracked")
        counts = summary.get("ai_entity_counts", {})
        if counts:
            parts = [f"{v} {k}{'s' if v != 1 else ''}" for k, v in counts.items()]
            print(f"            ({', '.join(parts)})")
        print(f"Layers:     {', '.join(summary.get('layer_names', []))}")
    except Exception as e:
        print(f"Bridge:     DISCONNECTED ({e})")
        sys.exit(1)


def cmd_clear(_args):
    """Clear the model."""
    client = _get_client()
    result = client.send_request("ops.clear_model")
    print(f"Model cleared: {result.get('status', 'ok')}")
    client.disconnect()


def cmd_summary(_args):
    """Scene summary."""
    client = _get_client()
    result = client.send_request("query.scene_summary")
    _print_json(result)
    client.disconnect()


def cmd_verify(args):
    """Verify entity IDs exist."""
    if not args.ids:
        print("Usage: sb verify W1 W2 DOOR_1 ...")
        sys.exit(1)
    client = _get_client()
    result = client.send_request("query.verify", {"expected_ids": args.ids})
    status = result.get("status", "?")
    found = result.get("found", [])
    missing = result.get("missing", [])
    orphans = result.get("orphans", [])
    print(f"Status: {status}")
    print(f"Found:  {len(found)}/{len(args.ids)}")
    if missing:
        print(f"MISSING: {', '.join(missing)}")
    if orphans:
        print(f"Orphans: {', '.join(orphans)}")
    client.disconnect()
    sys.exit(0 if status == "clean" else 1)


def cmd_capture(args):
    """Capture a view."""
    preset = args.preset or "iso"
    client = _get_client()
    params = {"preset": preset, "resolution": args.resolution or "med"}
    if args.save_dir:
        params["save_dir"] = args.save_dir
    else:
        from su_mcp_bridge.core.project import get_active_project

        project = get_active_project()
        if project:
            params["project_captures_dir"] = str(project.captures_dir)
    result = client.send_request("view.capture", params)
    if isinstance(result, dict) and result.get("error"):
        print(f"ERROR: {result['error']}")
        sys.exit(1)
    print(f"Captured {preset}: {result.get('path', '?')}")
    client.disconnect()


def cmd_capture_all(args):
    """Capture all 6 canonical views."""
    client = _get_client()
    params = {"resolution": args.resolution or "med"}
    if args.save_dir:
        params["save_dir"] = args.save_dir
    else:
        from su_mcp_bridge.core.project import get_active_project

        project = get_active_project()
        if project:
            params["project_captures_dir"] = str(project.captures_dir)
    result = client.send_request("view.capture_canonical", params)
    captures = result.get("captures", [])
    for c in captures:
        if isinstance(c, dict):
            print(f"  {c.get('preset', '?'):8s}  {c.get('path', '?')}")
    print(f"\n{len(captures)} views captured to {result.get('save_dir', '?')}")
    client.disconnect()


def cmd_agent(args):
    """Start the AI agent."""
    provider = (args.provider or "anthropic").lower()

    if provider == "ollama":
        from su_mcp_bridge.api_agent.ollama_agent import OllamaAgent

        model = args.model or "qwen2.5:7b"
        print(f"Using Ollama ({model}) — no API key needed")
        agent = OllamaAgent(model=model, verbose=True)
        failures = ()
    else:
        from su_mcp_bridge.api_agent.agent import AgentError, BuilderAgent

        failures = (AgentError,)
        try:
            agent = BuilderAgent(model=args.model, verbose=True)
            model = agent.model
            print(f"Using Anthropic ({model})")
        except OSError as e:
            print(f"ERROR: {e}")
            print("Tip: Use --provider ollama to use a local model instead.")
            sys.exit(1)

    if args.prompt:
        # Single-shot mode
        prompt = " ".join(args.prompt)
        try:
            agent.chat(prompt)
        except failures as e:
            print(f"ERROR: {e}", file=sys.stderr)
            sys.exit(1)
        finally:
            agent.disconnect()
    else:
        # Interactive REPL
        label = (
            f"Ollama/{args.model or 'qwen2.5:7b'}" if provider == "ollama" else f"Claude/{model}"
        )
        print(f"SketchUp AI Agent [{label}] (type 'quit' to exit)")
        print("-" * 40)
        try:
            while True:
                try:
                    user_input = input("\nYou> ").strip()
                except EOFError:
                    break
                if not user_input:
                    continue
                if user_input.lower() in ("quit", "exit", "q"):
                    break
                if user_input.lower() == "reset":
                    agent.reset()
                    print("[agent] Conversation reset.")
                    continue
                agent.chat(user_input)
        except failures as e:
            print(f"ERROR: {e}", file=sys.stderr)
            sys.exit(1)
        except KeyboardInterrupt:
            print("\n[agent] Interrupted.")
        finally:
            agent.disconnect()
            print("[agent] Disconnected.")


def cmd_mcp(_args):
    """Start the MCP server."""
    from su_mcp_bridge.mcp_server.server import mcp

    print("Starting MCP server (stdio)...", file=sys.stderr)
    mcp.run(transport="stdio")


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sb",
        description="SketchUp Builder CLI — control SketchUp from the terminal",
    )
    sub = parser.add_subparsers(dest="command")

    # ping
    sub.add_parser("ping", help="Test bridge connectivity")

    # status
    sub.add_parser("status", help="Bridge status + scene summary")

    # clear
    sub.add_parser("clear", help="Clear the SketchUp model")

    # summary
    sub.add_parser("summary", help="Scene summary (token-efficient)")

    # verify
    p_verify = sub.add_parser("verify", help="Verify entity IDs exist")
    p_verify.add_argument("ids", nargs="*", help="Entity ai_ids to verify")

    # capture
    p_cap = sub.add_parser("capture", help="Capture a view")
    p_cap.add_argument(
        "preset",
        nargs="?",
        default="iso",
        choices=["plan", "iso", "elev_n", "elev_e", "elev_s", "elev_w"],
    )
    p_cap.add_argument("--resolution", "-r", default="med", choices=["low", "med", "high"])
    p_cap.add_argument("--save-dir", "-d", default="")

    # capture-all
    p_capall = sub.add_parser("capture-all", help="Capture all 6 canonical views")
    p_capall.add_argument("--resolution", "-r", default="med", choices=["low", "med", "high"])
    p_capall.add_argument("--save-dir", "-d", default="")

    # agent
    p_agent = sub.add_parser("agent", help="Start the AI agent")
    p_agent.add_argument("prompt", nargs="*", help="Prompt (omit for interactive REPL)")
    p_agent.add_argument("--model", "-m", default=None)
    p_agent.add_argument(
        "--provider",
        "-p",
        default="anthropic",
        choices=["anthropic", "ollama"],
        help="LLM provider (default: anthropic, use ollama for local)",
    )

    # mcp
    sub.add_parser("mcp", help="Start the MCP server (stdio)")

    # scan
    sub.add_parser("scan", help="Deep scan the model (full introspection)")

    # report
    p_report = sub.add_parser("report", help="Generate a model report")
    p_report.add_argument("--format", "-f", default="md", choices=["md", "csv", "json"])
    p_report.add_argument("--output", "-o", default="", help="Output directory")

    # save
    p_save = sub.add_parser("save", help="Save the model")
    p_save.add_argument("path", nargs="?", default="", help="Optional save path")

    # new
    discard = "Lose the unsaved changes of the open model"
    p_new = sub.add_parser("new", help="Create a new SketchUp file")
    p_new.add_argument("--discard-changes", action="store_true", help=discard)

    # open
    p_open = sub.add_parser("open", help="Open a .skp file")
    p_open.add_argument("path", help="Path to .skp file")
    p_open.add_argument("--discard-changes", action="store_true", help=discard)

    # clash
    _add_check_options(
        sub.add_parser("clash", help="Overlapping, floating and hovering objects in the open model")
    )

    # project
    p_proj = sub.add_parser("project", help="Project management")
    p_proj.add_argument("action", choices=["create", "list", "open", "info"])
    p_proj.add_argument("name", nargs="*", help="Project name")

    # model-info
    sub.add_parser("model-info", help="Get model info")

    # walkthrough
    p_walk = sub.add_parser("walkthrough", help="Generate a walkthrough video")
    p_walk.add_argument(
        "preset", nargs="?", default="orbit", choices=["orbit", "flythrough", "cinematic"]
    )
    p_walk.add_argument("--frames", type=int, default=120)
    p_walk.add_argument("--fps", type=int, default=30)
    p_walk.add_argument("--resolution", "-r", default="med", choices=["low", "med", "high"])
    p_walk.add_argument("--save-dir", "-d", default="")

    # render
    p_rend = sub.add_parser("render", help="Capture a high-quality render (ultra resolution)")
    p_rend.add_argument(
        "preset",
        nargs="?",
        default="iso",
        choices=["plan", "iso", "elev_n", "elev_e", "elev_s", "elev_w"],
    )
    p_rend.add_argument("--save-dir", "-d", default="")
    p_rend.add_argument(
        "--style",
        "-s",
        choices=[
            "default",
            "hidden_line",
            "wireframe",
            "shaded",
            "shaded_tex",
            "monochrome",
            "xray",
        ],
        help="Apply a SketchUp rendering style",
    )

    # sketchup lifecycle
    p_su = sub.add_parser("sketchup", help="SketchUp lifecycle (start/stop/restart)")
    p_su.add_argument("action", choices=["start", "stop", "restart"])
    p_su.add_argument("--file", "-f", default="", help=".skp file to open on start")
    p_su.add_argument("--discard-changes", action="store_true", help=f"stop, restart: {discard}")

    # house
    p_house = sub.add_parser("house", help="Generate a house from a prompt or config")
    p_house.add_argument(
        "prompt", nargs="*", help="Natural language description (uses AI to parse)"
    )
    p_house.add_argument("--bedrooms", "-b", type=int, default=None, help="Number of bedrooms")
    p_house.add_argument("--bathrooms", type=int, default=None)
    p_house.add_argument("--garage", action="store_true", default=False)
    p_house.add_argument("--roof", choices=["hip", "gable", "flat", "shed"], default=None)
    p_house.add_argument("--style", choices=["modern", "classic", "minimal"], default=None)
    p_house.add_argument(
        "--model", "-m", default="gemma4:e2b", help="Ollama model for prompt parsing"
    )
    p_house.add_argument(
        "--render", action="store_true", default=False, help="Take ISO render after building"
    )

    # undo
    sub.add_parser("undo", help="Trigger SketchUp undo")

    # file (offline .skp file mode via OpenSKP — works without SketchUp)
    p_file = sub.add_parser(
        "file",
        help="Offline .skp inspection, takeoff, export, and provenance (works without SketchUp)",
    )
    file_sub = p_file.add_subparsers(dest="file_command")

    p_f_info = file_sub.add_parser("info", help="Show .skp version, units, counts, and bounds")
    p_f_info.add_argument("path", help="Path to .skp file")
    p_f_info.add_argument("--json", action="store_true", help="Output raw JSON")

    p_f_tree = file_sub.add_parser("tree", help="List hierarchy of groups and components")
    p_f_tree.add_argument("path", help="Path to .skp file")
    p_f_tree.add_argument("--limit", type=int, default=None, help="Max nodes to return")
    p_f_tree.add_argument("--offset", type=int, default=0, help="Skip first N nodes")
    p_f_tree.add_argument(
        "--type",
        dest="type_filter",
        choices=["group", "component"],
        default=None,
        help="Filter by node kind",
    )
    p_f_tree.add_argument("--max-depth", type=int, default=None, help="Max nesting depth")
    p_f_tree.add_argument(
        "--include-attrs",
        action="store_true",
        default=False,
        help="Include instance and definition attribute dictionaries",
    )
    p_f_tree.add_argument("--json", action="store_true", help="Output raw JSON")

    p_f_inspect = file_sub.add_parser(
        "inspect", help="Inspect one definition, instance, or 'root' in full"
    )
    p_f_inspect.add_argument("path", help="Path to .skp file")
    p_f_inspect.add_argument(
        "target", help="Instance path/name/GUID, definition name/GUID, or 'root'"
    )
    p_f_inspect.add_argument(
        "--kind",
        choices=["auto", "instance", "definition"],
        default="auto",
        help="Target lookup scope (default: auto)",
    )
    p_f_inspect.add_argument("--json", action="store_true", help="Output raw JSON")

    p_f_qty = file_sub.add_parser("quantities", help="Compute builder areas, lengths, and volumes")
    p_f_qty.add_argument("path", help="Path to .skp file")
    p_f_qty.add_argument(
        "--exclude-hidden",
        action="store_true",
        default=False,
        help="Exclude hidden instances, faces, edges, and hidden tags",
    )
    p_f_qty.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Max rows per paged table (0 or omit for all)",
    )
    p_f_qty.add_argument(
        "--offset",
        type=int,
        default=0,
        help="Starting row offset for paged tables (default: 0)",
    )
    p_f_qty.add_argument("--json", action="store_true", help="Output raw JSON")

    p_f_exp = file_sub.add_parser(
        "export", help="Export .skp to GLB, OBJ, STL, PLY, IFC, DAE, KMZ, JSON, or DXF"
    )
    p_f_exp.add_argument("path", help="Path to source .skp file")
    p_f_exp.add_argument(
        "--format",
        "-f",
        required=True,
        choices=["glb", "obj", "stl", "ply", "ifc", "dae", "kmz", "json", "dxf"],
        help="Target export format",
    )
    p_f_exp.add_argument("--output", "-o", default="", help="Destination output file path")
    p_f_exp.add_argument("--output-dir", "-d", default="", help="Destination output directory")
    p_f_exp.add_argument(
        "--units",
        choices=["m", "mm", "in"],
        default="",
        help="Units of GLB (default m), STL and DXF (mm), PLY (m); 'in' not for GLB",
    )
    p_f_exp.add_argument(
        "--textures",
        action="store_true",
        default=False,
        help="Embed textures in GLB export",
    )
    p_f_exp.add_argument(
        "--instanced",
        action="store_true",
        default=False,
        help="Preserve component instancing in GLB export",
    )
    p_f_exp.add_argument(
        "--ascii-stl",
        action="store_true",
        default=False,
        help="Write ASCII STL instead of binary STL",
    )
    p_f_exp.add_argument(
        "--binary-ply",
        action="store_true",
        default=False,
        help="Write binary PLY instead of ASCII PLY",
    )
    p_f_exp.add_argument("--latitude", type=float, default=None, help="KMZ latitude (degrees)")
    p_f_exp.add_argument("--longitude", type=float, default=None, help="KMZ longitude (degrees)")
    p_f_exp.add_argument("--heading", type=float, default=0.0, help="KMZ heading (degrees)")
    p_f_exp.add_argument(
        "--allow-large", action="store_true", help="Write the file even when it is over 100 MB"
    )
    p_f_exp.add_argument("--json", action="store_true", help="Output raw JSON")

    p_f_prov = file_sub.add_parser("provenance", help="Show OpenSKP file provenance report")
    p_f_prov.add_argument("path", help="Path to .skp file")
    p_f_prov.add_argument("--json", action="store_true", help="Output raw JSON")

    p_f_check = file_sub.add_parser("check", help="Find overlapping, floating and hovering objects")
    p_f_check.add_argument("path", help="Path to .skp file")
    _add_check_options(p_f_check)

    p_f_walk = file_sub.add_parser("walk", help="Walk every stair: holes, obstacles, headroom")
    p_f_walk.add_argument("path", help="Path to .skp file")
    p_f_walk.add_argument(
        "--line",
        action="append",
        default=[],
        metavar="Z:X,Y;X,Y",
        help="Walk this line instead: floor height, then points in mm (repeatable)",
    )
    p_f_walk.add_argument("--headroom-mm", type=float, default=2000.0, help="Default: 2000")
    p_f_walk.add_argument("--step-mm", type=float, default=260.0, help="Highest step (260)")
    p_f_walk.add_argument("--width-mm", type=float, default=500.0, help="Width of a line (500)")
    p_f_walk.add_argument(
        "--ignore-tag", action="append", default=[], help="Tag that is not there (repeatable)"
    )
    p_f_walk.add_argument("--max-results", type=int, default=50, help="Default: 50")
    p_f_walk.add_argument("--json", action="store_true", help="Output raw JSON")

    p_f_frame = file_sub.add_parser(
        "frame", help="Does the timber or steel frame fit the building?"
    )
    p_f_frame.add_argument("path", help="Path to the .skp file of the building")
    p_f_frame.add_argument(
        "frame_path", nargs="?", help=".skp file of the frame, if it has its own"
    )
    p_f_frame.add_argument("--frame-tag", action="append", help="Tag of the frame (repeatable)")
    p_f_frame.add_argument("--wall-tag", action="append", help="Tag of the walls (repeatable)")
    p_f_frame.add_argument("--ignore-tag", action="append", help="Tag to leave out (repeatable)")
    p_f_frame.add_argument(
        "--stud-gap-mm", type=float, default=1300.0, help="Widest gap between studs (1300)"
    )
    p_f_frame.add_argument(
        "--tolerance-mm", type=float, default=50.0, help="How far a part may stick out (50)"
    )
    p_f_frame.add_argument(
        "--frame-offset-mm", type=float, nargs=3, metavar=("X", "Y", "Z"), help="Move the frame"
    )
    p_f_frame.add_argument("--max-results", type=int, default=50, help="Default: 50")
    p_f_frame.add_argument("--json", action="store_true", help="Output raw JSON")

    p_f_cmp = file_sub.add_parser(
        "compare", help="Compare two .skp files by names and content (not internal IDs)"
    )
    p_f_cmp.add_argument("path_a", help="Path to baseline ('before') .skp file")
    p_f_cmp.add_argument("path_b", help="Path to updated ('after') .skp file")
    p_f_cmp.add_argument(
        "--tolerance-mm",
        type=float,
        default=0.01,
        help="Linear tolerance in mm for bounds and edge comparisons (default: 0.01)",
    )
    p_f_cmp.add_argument(
        "--area-tolerance-m2",
        type=float,
        default=1e-5,
        help="Area tolerance in m2 for face area comparisons (default: 1e-5)",
    )
    p_f_cmp.add_argument(
        "--max-results", type=int, default=100, help="Most parts listed per kind (default: 100)"
    )
    p_f_cmp.add_argument("--json", action="store_true", help="Output raw JSON")

    p_f_edit = file_sub.add_parser(
        "edit", help="Move, turn, rename, repaint, retag or delete parts, into a new .skp"
    )
    p_f_edit.add_argument("path", help="Path to source .skp file (never changed)")
    p_f_edit.add_argument("out_path", help="Path of the new .skp file")
    p_f_edit.add_argument(
        "edits",
        help='JSON file with a list such as [{"part": "Post 3", "move": [500, 0, 0]}], '
        "or - to read it from standard input",
    )
    p_f_edit.add_argument("--overwrite", action="store_true", help="Replace an existing out_path")
    p_f_edit.add_argument("--dry-run", action="store_true", help="Check only, keep no file")
    p_f_edit.add_argument("--json", action="store_true", help="Output raw JSON")

    p_f_scrub = file_sub.add_parser(
        "scrub", help="Scrub provenance metadata from a .skp into a new output file"
    )
    p_f_scrub.add_argument("path", help="Path to source .skp file")
    p_f_scrub.add_argument(
        "out_path",
        nargs="?",
        default="",
        help="Destination .skp path (required unless --dry-run; never overwrites input)",
    )
    p_f_scrub.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Preview what would be scrubbed without writing an output file",
    )
    p_f_scrub.add_argument(
        "--remove",
        nargs="+",
        default=None,
        help="Categories to remove (e.g. all, location, history, guids, plugin-dictionaries)",
    )
    p_f_scrub.add_argument(
        "--keep",
        nargs="+",
        default=None,
        help="Categories to keep even if selected for removal",
    )
    p_f_scrub.add_argument("--json", action="store_true", help="Output raw JSON")

    p_f_build = file_sub.add_parser(
        "build", help="Write a new .skp file from a declarative JSON geometry plan"
    )
    p_f_build.add_argument("plan", help="Path to JSON plan file (see docs/FILE_BUILD_SCHEMA.md)")
    p_f_build.add_argument(
        "out_path",
        nargs="?",
        default="",
        help="Destination .skp file path (optional when --dry-run is used)",
    )
    p_f_build.add_argument(
        "--overwrite",
        action="store_true",
        default=False,
        help="Allow overwriting an existing .skp file",
    )
    p_f_build.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Validate the plan (geometry, shapes, textures, references) without writing any file",
    )
    p_f_build.add_argument("--json", action="store_true", help="Output raw JSON")

    p_f_imp = file_sub.add_parser(
        "import-mesh", help="Import a GLB or OBJ mesh into a single-component .skp file"
    )
    p_f_imp.add_argument("mesh_path", help="Path to source .glb or .obj file")
    p_f_imp.add_argument("out_skp", help="Destination .skp file path")
    p_f_imp.add_argument(
        "--input-units",
        choices=["auto", "mm", "cm", "m", "in", "ft"],
        default="auto",
        help="Input coordinate units (default: auto, assumes meters)",
    )
    p_f_imp.add_argument(
        "--up-axis",
        choices=["auto", "y", "z"],
        default="auto",
        help="Input vertical axis (default: auto — 'y' for GLB, 'z' for OBJ)",
    )
    p_f_imp.add_argument(
        "--name",
        default="",
        help="Component definition name (default: input file stem)",
    )
    p_f_imp.add_argument(
        "--no-merge-coplanar",
        action="store_true",
        default=False,
        help="Keep individual triangles instead of merging coplanar faces",
    )
    p_f_imp.add_argument(
        "--coplanar-angle-deg",
        type=float,
        default=0.5,
        help="Max dihedral angle (degrees) for coplanar merging (default: 0.5)",
    )
    p_f_imp.add_argument(
        "--soften-angle-deg",
        type=float,
        default=20.0,
        help="Soften/smooth edges at or below this dihedral angle in degrees (default: 20.0)",
    )
    p_f_imp.add_argument(
        "--no-center-bottom",
        action="store_true",
        default=False,
        help="Keep original mesh origin instead of moving origin to bottom centre",
    )
    p_f_imp.add_argument(
        "--format",
        choices=["vff", "classic"],
        default="vff",
        help="Output .skp format (default: vff)",
    )
    p_f_imp.add_argument(
        "--overwrite",
        action="store_true",
        default=False,
        help="Allow overwriting an existing .skp file",
    )
    p_f_imp.add_argument("--json", action="store_true", help="Output raw JSON")

    p_f_view = file_sub.add_parser(
        "view", help="Render an offline PNG of a .skp file (parallel or perspective; no SketchUp)"
    )
    p_f_view.add_argument("path", help="Path to source .skp file")
    p_f_view.add_argument(
        "--view",
        default="",
        help=(
            "Parallel view preset: top, bottom, front, back, left, right, "
            "iso_se, iso_sw, iso_ne, iso_nw, iso_*_bottom "
            "(default: iso_se, or the saved camera of --scene / --eye)"
        ),
    )
    p_f_view.add_argument(
        "--scene",
        default=None,
        help="Saved SketchUp scene name (uses its hidden tags and real perspective/parallel camera unless --view or --eye is set)",
    )
    p_f_view.add_argument(
        "--eye",
        default=None,
        help="Custom camera eye point in mm as 'x,y,z' (perspective unless --ortho-height is set)",
    )
    p_f_view.add_argument(
        "--target-point",
        dest="target_point",
        default=None,
        help="Custom camera look-at point in mm as 'x,y,z' (defaults to --focus or model centre)",
    )
    p_f_view.add_argument(
        "--up",
        default=None,
        help="Optional camera up vector as 'ux,uy,uz' (default: 0,0,1)",
    )
    p_f_view.add_argument(
        "--fov",
        type=float,
        default=None,
        help="Vertical field of view in degrees (1..175; default 45 with --eye)",
    )
    p_f_view.add_argument(
        "--ortho-height",
        dest="ortho_height",
        type=float,
        default=None,
        help="Parallel viewport height in mm (renders in parallel projection instead of perspective)",
    )
    p_f_view.add_argument(
        "--focus",
        default=None,
        help="Zoom to a part/definition name or 'x0,y0,z0,x1,y1,z1' box in mm while keeping surrounding geometry visible",
    )
    p_f_view.add_argument(
        "--out",
        default="",
        help="Destination .png path (must end in .png and differ from input .skp; default: <stem>_<view_or_scene>.png)",
    )
    p_f_view.add_argument(
        "--width", type=int, default=1024, help="Image width in px (default: 1024)"
    )
    p_f_view.add_argument(
        "--height", type=int, default=768, help="Image height in px (default: 768)"
    )
    p_f_view.add_argument(
        "--target",
        default=None,
        help="Isolate (hide everything else) and zoom to instance/definition/root",
    )
    p_f_view.add_argument("--tag", default=None, help="Isolate and zoom to a real tag/layer")
    p_f_view.add_argument(
        "--hide-tag",
        dest="hide_tags",
        action="append",
        default=None,
        help="Exclude a real tag/layer from the view (repeatable or comma-separated)",
    )
    p_f_view.add_argument(
        "--include-hidden",
        action="store_true",
        default=False,
        help="Include hidden entities and hidden tags",
    )
    p_f_view.add_argument(
        "--cut-z",
        type=float,
        default=None,
        help="Horizontal section cut height in mm (keeps z <= cut-z)",
    )
    p_f_view.add_argument(
        "--cut-plane",
        default=None,
        help=(
            "General section plane as 'nx,ny,nz,offset_mm'. The normal (nx,ny,nz) is scaled "
            "to length 1 before testing unit_normal·p <= offset_mm, so offset_mm is the "
            "signed distance in mm along that unit normal (not divided by |n|)."
        ),
    )
    p_f_view.add_argument("--no-edges", action="store_true", default=False, help="Omit model edges")
    p_f_view.add_argument(
        "--no-textures",
        action="store_true",
        default=False,
        help="One colour per material instead of its texture",
    )
    p_f_view.add_argument(
        "--no-dimensions",
        action="store_true",
        default=False,
        help="Omit top dimension HUD bar and scale bar",
    )
    p_f_view.add_argument("--background", default="#f4f6f8", help="Background hex colour")
    p_f_view.add_argument(
        "--max-triangles",
        type=int,
        default=1_000_000,
        help="Max triangles before refusing oversized files (default: 1000000)",
    )
    p_f_view.add_argument("--json", action="store_true", help="Output raw JSON")

    p_lib = sub.add_parser(
        "library", help="Offline .skp component library index and search (works without SketchUp)"
    )
    lib_sub = p_lib.add_subparsers(dest="library_command")

    p_l_idx = lib_sub.add_parser("index", help="Index all .skp files under a user-specified folder")
    p_l_idx.add_argument("folder", help="Folder containing .skp files (never scans a default dir)")
    p_l_idx.add_argument("--index-path", default="", help="Custom JSON index file path")
    p_l_idx.add_argument(
        "--no-recursive",
        action="store_true",
        default=False,
        help="Only index top-level .skp files in folder",
    )
    p_l_idx.add_argument(
        "--no-thumbnails",
        action="store_true",
        default=False,
        help="Skip extracting embedded preview thumbnails",
    )
    p_l_idx.add_argument("--json", action="store_true", help="Output raw JSON")

    p_l_srch = lib_sub.add_parser(
        "search", help="Search an indexed .skp library by keywords and size ranges"
    )
    p_l_srch.add_argument("query", nargs="?", default="", help="Search keywords")
    p_l_srch.add_argument(
        "--folder",
        default="",
        help="Library folder containing .saie_library_index.json",
    )
    p_l_srch.add_argument("--index-path", default="", help="Explicit path to library index JSON")
    p_l_srch.add_argument("--min-width-mm", type=float, default=None, help="Minimum X width (mm)")
    p_l_srch.add_argument("--max-width-mm", type=float, default=None, help="Maximum X width (mm)")
    p_l_srch.add_argument("--min-depth-mm", type=float, default=None, help="Minimum Y depth (mm)")
    p_l_srch.add_argument("--max-depth-mm", type=float, default=None, help="Maximum Y depth (mm)")
    p_l_srch.add_argument("--min-height-mm", type=float, default=None, help="Minimum Z height (mm)")
    p_l_srch.add_argument("--max-height-mm", type=float, default=None, help="Maximum Z height (mm)")
    p_l_srch.add_argument("--tag", default=None, help="Filter by tag substring")
    p_l_srch.add_argument("--material", default=None, help="Filter by material substring")
    p_l_srch.add_argument("--limit", type=int, default=50, help="Max results (default 50)")
    p_l_srch.add_argument("--json", action="store_true", help="Output raw JSON")

    p_asset = sub.add_parser(
        "asset", help="Search and fetch CC0 assets from Poly Haven and ambientCG public APIs"
    )
    asset_sub = p_asset.add_subparsers(dest="asset_command")

    p_a_srch = asset_sub.add_parser("search", help="Search CC0 assets on Poly Haven and ambientCG")
    p_a_srch.add_argument("query", nargs="?", default="", help="Search keywords")
    p_a_srch.add_argument(
        "--source",
        default="all",
        help="CC0 source: all, polyhaven, or ambientcg (3D Warehouse is refused)",
    )
    p_a_srch.add_argument(
        "--type",
        dest="asset_type",
        choices=["all", "model", "material", "hdri"],
        default="all",
        help="Asset category filter (default: all)",
    )
    p_a_srch.add_argument("--limit", type=int, default=20, help="Max results (default 20)")
    p_a_srch.add_argument("--json", action="store_true", help="Output raw JSON")

    p_a_fetch = asset_sub.add_parser(
        "fetch", help="Download a CC0 asset into a user-specified folder with manifest & .skp"
    )
    p_a_fetch.add_argument("asset_id", help="Exact asset ID from 'saie asset search'")
    p_a_fetch.add_argument(
        "--source",
        required=True,
        help="CC0 source: polyhaven or ambientcg",
    )
    p_a_fetch.add_argument(
        "--folder",
        required=True,
        help="Destination folder path (required; no default directory)",
    )
    p_a_fetch.add_argument("--resolution", default="1k", help="Target resolution (default: 1k)")
    p_a_fetch.add_argument("--format", dest="file_format", default="auto", help="Preferred format")
    p_a_fetch.add_argument(
        "--no-skp",
        action="store_true",
        default=False,
        help="Skip converting downloaded mesh/material to a .skp component",
    )
    p_a_fetch.add_argument(
        "--soften-angle-deg",
        type=float,
        default=20.0,
        help="Soften/smooth angle (degrees) for imported meshes (default: 20.0)",
    )
    p_a_fetch.add_argument(
        "--skp-format",
        choices=["vff", "classic"],
        default="vff",
        help="Output .skp container format (default: vff)",
    )
    p_a_fetch.add_argument(
        "--max-mb",
        type=float,
        default=500.0,
        help="Maximum cumulative download / uncompressed ZIP size in MB (default: 500)",
    )
    p_a_fetch.add_argument(
        "--overwrite",
        action="store_true",
        default=False,
        help="Allow overwriting an existing downloaded asset",
    )
    p_a_fetch.add_argument("--json", action="store_true", help="Output raw JSON")

    p_chk = sub.add_parser(
        "check",
        help="Offline construction rule checks against sourced public tables (works without SketchUp)",
    )
    chk_sub = p_chk.add_subparsers(dest="check_command")

    p_c_std = chk_sub.add_parser(
        "standards",
        help="Look up building codes and structural standards for a country or state/province",
    )
    p_c_std.add_argument(
        "location",
        nargs="?",
        default="",
        help="Country or state/province (e.g. US, California, Canada, Ontario, Australia, NZ, UK, Scotland, EU)",
    )
    p_c_std.add_argument(
        "--system",
        default="all",
        help="System filter: all (default), lgs, timber, concrete, or masonry",
    )
    p_c_std.add_argument("--json", action="store_true", help="Output raw JSON")

    p_c_rules = chk_sub.add_parser("rules", help="List sourced construction rule tables")
    p_c_rules.add_argument(
        "--system",
        default="all",
        help="System filter: all, lgs_wall, timber_wall, floor, roof, openings, lgs, timber, concrete, masonry, etc.",
    )
    p_c_rules.add_argument(
        "--category",
        default="all",
        help="Category filter: all, spacing, size, clearance, bearing, alignment, deflection, presence, ratio",
    )
    p_c_rules.add_argument(
        "--location",
        default=None,
        help="Optional project location (e.g. US, Canada, UK, Australia) to filter by jurisdiction",
    )
    p_c_rules.add_argument("--json", action="store_true", help="Output raw JSON")

    p_c_stud = chk_sub.add_parser(
        "stud-spacing", help="Check wall stud on-center spacing (and LGS height limit) on a .skp"
    )
    p_c_stud.add_argument("path", help="Path to .skp file")
    p_c_stud.add_argument(
        "--system",
        default="lgs_wall",
        help="Wall system: lgs_wall (default), timber_wall, or timber_wall_us",
    )
    p_c_stud.add_argument(
        "--max-spacing-mm",
        type=float,
        default=None,
        help="Optional override for maximum stud spacing in mm",
    )
    p_c_stud.add_argument(
        "--wall-axis",
        choices=["auto", "x", "y"],
        default="auto",
        help="Wall run axis (default: auto)",
    )
    p_c_stud.add_argument(
        "--tolerance-mm",
        type=float,
        default=15.0,
        help="Spacing comparison tolerance in mm (default: 15.0)",
    )
    p_c_stud.add_argument(
        "--include-hidden",
        action="store_true",
        default=False,
        help="Include hidden framing instances",
    )
    p_c_stud.add_argument(
        "--location",
        default=None,
        help="Optional project location (e.g. US, Canada, UK, Australia, NZ, EU)",
    )
    p_c_stud.add_argument("--json", action="store_true", help="Output raw JSON")

    p_c_open = chk_sub.add_parser(
        "opening-clearances",
        help="Check rough opening clearances, headers, king studs, and header bearing on a .skp",
    )
    p_c_open.add_argument("path", help="Path to .skp file")
    p_c_open.add_argument(
        "--system",
        default="lgs_wall",
        help="Wall system: lgs_wall (default), timber_wall, or timber_wall_us",
    )
    p_c_open.add_argument(
        "--openings-json",
        default="",
        help="Optional path to a JSON file containing a list of rough-opening box dicts in mm",
    )
    p_c_open.add_argument(
        "--tolerance-mm",
        type=float,
        default=1.0,
        help="Intersection/bearing tolerance in mm (default: 1.0)",
    )
    p_c_open.add_argument(
        "--include-hidden",
        action="store_true",
        default=False,
        help="Include hidden framing instances",
    )
    p_c_open.add_argument(
        "--location",
        default=None,
        help="Optional project location (e.g. US, Canada, UK, Australia, NZ, EU)",
    )
    p_c_open.add_argument("--json", action="store_true", help="Output raw JSON")

    p_c_mem = chk_sub.add_parser(
        "framing-members",
        help="Check stud minimum sizes, floor/roof member spacings, and mirrored transforms",
    )
    p_c_mem.add_argument("path", help="Path to .skp file")
    p_c_mem.add_argument(
        "--system",
        default="lgs_wall",
        help="System: lgs_wall, timber_wall, timber_wall_us, lgs_floor, timber_floor, lgs_roof, timber_roof",
    )
    p_c_mem.add_argument(
        "--tolerance-mm",
        type=float,
        default=1.0,
        help="Comparison tolerance in mm (default: 1.0)",
    )
    p_c_mem.add_argument(
        "--include-hidden",
        action="store_true",
        default=False,
        help="Include hidden framing instances",
    )
    p_c_mem.add_argument(
        "--location",
        default=None,
        help="Optional project location (e.g. US, Canada, UK, Australia, NZ, EU)",
    )
    p_c_mem.add_argument("--json", action="store_true", help="Output raw JSON")

    p_c_conc = chk_sub.add_parser(
        "concrete",
        help="Check concrete slab thickness, footing sizes, wall thickness, and rebar cover on a .skp",
    )
    p_c_conc.add_argument("path", help="Path to .skp file")
    p_c_conc.add_argument(
        "--exposure",
        choices=["earth_cast", "formed_exposed_large", "formed_exposed_small", "interior"],
        default="formed_exposed_small",
        help="Rebar cover exposure when reinforcement is modelled (default: formed_exposed_small)",
    )
    p_c_conc.add_argument(
        "--wall-type",
        choices=["reinforced", "plain"],
        default="reinforced",
        help="Concrete foundation wall type (default: reinforced)",
    )
    p_c_conc.add_argument(
        "--slab-code",
        choices=["irc", "cmhc"],
        default=None,
        help="Prescriptive slab/footing depth code: irc or cmhc (auto-chosen from --location when omitted)",
    )
    p_c_conc.add_argument(
        "--tolerance-mm",
        type=float,
        default=1.0,
        help="Comparison tolerance in mm (default: 1.0)",
    )
    p_c_conc.add_argument(
        "--include-hidden",
        action="store_true",
        default=False,
        help="Include hidden instances",
    )
    p_c_conc.add_argument(
        "--location",
        default=None,
        help="Optional project location (e.g. US, Canada, UK, Australia, NZ, EU)",
    )
    p_c_conc.add_argument("--json", action="store_true", help="Output raw JSON")

    p_c_mas = chk_sub.add_parser(
        "masonry",
        help="Check masonry wall thickness, cavity leaves/gap, h/t ratio, and lintel bearing on a .skp",
    )
    p_c_mas.add_argument("path", help="Path to .skp file")
    p_c_mas.add_argument(
        "--wall-type",
        choices=[
            "bearing_solid",
            "bearing_hollow",
            "nonbearing_exterior",
            "nonbearing_interior",
        ],
        default="bearing_hollow",
        help="Masonry wall category for h/t slenderness check (default: bearing_hollow)",
    )
    p_c_mas.add_argument(
        "--cavity",
        action="store_true",
        default=False,
        help="Treat unpaired masonry walls as cavity leaves (90 mm min)",
    )
    p_c_mas.add_argument(
        "--tolerance-mm",
        type=float,
        default=1.0,
        help="Comparison tolerance in mm (default: 1.0)",
    )
    p_c_mas.add_argument(
        "--include-hidden",
        action="store_true",
        default=False,
        help="Include hidden instances",
    )
    p_c_mas.add_argument(
        "--location",
        default=None,
        help="Optional project location (e.g. US, Canada, UK, Australia, NZ, EU)",
    )
    p_c_mas.add_argument("--json", action="store_true", help="Output raw JSON")

    p_drw = sub.add_parser(
        "drawing",
        help="Offline PDF and DXF drawing file reader (works without SketchUp)",
    )
    drw_sub = p_drw.add_subparsers(dest="drawing_command")

    p_d_read = drw_sub.add_parser(
        "read",
        help="Read text, dimensions, title blocks, sheet index, layers, and vectors from PDF/DXF",
    )
    p_d_read.add_argument("path", help="Path to .pdf or .dxf drawing file")
    p_d_read.add_argument(
        "--pages",
        default="",
        help="PDF only: comma-separated 1-based page numbers (e.g. 1,2,3)",
    )
    p_d_read.add_argument(
        "--text-positions",
        action="store_true",
        default=False,
        help="PDF only: also return every text with its position in mm",
    )
    p_d_read.add_argument(
        "--no-vectors",
        action="store_true",
        default=False,
        help="PDF only: skip extracting vector line segments",
    )
    p_d_read.add_argument(
        "--max-entities",
        type=int,
        default=500,
        help="Cap on returned entity arrays per category/page (default: 500)",
    )
    p_d_read.add_argument("--json", action="store_true", help="Output raw JSON")

    p_d_view = drw_sub.add_parser("view", help="Save a part of a sheet as PNG with a measured grid")
    p_d_view.add_argument("path", help="Path to a PDF or picture of a drawing")
    p_d_view.add_argument("--out", required=True, help="PNG file to write")
    p_d_view.add_argument("--lines", action="store_true", help="Also list the straight lines")
    p_d_comp = drw_sub.add_parser("compare", help="Measure how well a model fits a drawing")
    p_d_comp.add_argument("path", help="Path to a PDF or picture of a drawing")
    p_d_comp.add_argument("model", help="Path to the .skp file")
    p_d_comp.add_argument("--out", default="", help="PNG file to write with the overlay")
    p_d_comp.add_argument("--view", default="top", help="top, front, back, left or right")
    p_d_comp.add_argument("--cut-mm", type=float, help="Height of a plan cut, place of a section")
    p_d_comp.add_argument("--tag", action="append", default=[], help="Compare only this tag")
    p_d_comp.add_argument("--hide-tag", action="append", default=[], help="Leave out this tag")
    p_d_comp.add_argument("--good-mm", type=float, default=20.0, help="Accepted distance")
    for p_d in (p_d_view, p_d_comp):
        p_d.add_argument("--page", type=int, default=1, help="Page of the file (default: 1)")
        p_d.add_argument("--region", help="left,top,right,bottom in mm of paper")
        p_d.add_argument("--width", type=int, default=1600, help="Picture width in pixels")
        p_d.add_argument(
            "--calibration",
            required=p_d is p_d_comp,
            help="JSON text or file: {points: [{sheet: [x, y], model: [u, v]}], scale}",
        )
        p_d.add_argument("--json", action="store_true", help="Output raw JSON")

    return parser


def cmd_scan(_args):
    """Deep scan the model."""
    client = _get_client()
    result = client.send_request("query.deep_scan")
    summary = result.get("summary", {})
    entities = result.get("entities", [])
    result.get("definitions", [])

    print("Deep Scan Complete")
    print(f"  Entities:    {summary.get('total_entities', 0)}")
    print(f"  Faces:       {summary.get('total_faces', 0)}")
    print(f"  Edges:       {summary.get('total_edges', 0)}")
    print(f"  Solids:      {summary.get('solids_count', 0)}")
    print(f"  Non-Solids:  {summary.get('non_solids_count', 0)}")
    print(f"  Definitions: {summary.get('definitions_count', 0)}")
    print()

    if entities:
        print(f"  {'AI ID':<20s} {'Type':<12s} {'Layer':<10s} {'Material':<15s} {'Solid':<6s}")
        print(f"  {'-' * 20} {'-' * 12} {'-' * 10} {'-' * 15} {'-' * 6}")
        for e in entities:
            solid = "Yes" if e.get("is_solid") else "No"
            print(
                f"  {e.get('ai_id', '?'):<20s} {e.get('type', '?'):<12s} {e.get('layer', '-'):<10s} {e.get('material', '-') or '-':<15s} {solid:<6s}"
            )
    client.disconnect()


def cmd_report(args):
    """Generate a report."""
    fmt = args.format or "md"
    client = _get_client()
    scan_data = client.send_request("query.deep_scan")
    client.disconnect()

    from su_mcp_bridge.core.report import (
        generate_csv_inventory,
        generate_json_snapshot,
        generate_model_report,
    )

    if fmt == "csv":
        path = generate_csv_inventory(scan_data, args.output or "")
    elif fmt == "json":
        path = generate_json_snapshot(scan_data, args.output or "")
    else:
        path = generate_model_report(scan_data, args.output or "")
    print(f"Report generated: {path}")


def cmd_save(args):
    """Save the model."""
    client = _get_client()
    params = {}
    if args.path:
        params["path"] = args.path
    else:
        from su_mcp_bridge.core.project import get_active_project

        project = get_active_project()
        if project:
            auto_path = str(project.model_dir / f"{project.name.replace(' ', '_')}.skp")
            params["path"] = auto_path
    result = client.send_request("lifecycle.save", params)
    print(f"Save: {result.get('status', '?')} -> {result.get('path', '?')}")
    client.disconnect()


def _replace_model(args, method, params):
    """Send a command that closes the open model. Exit code 1 when the plugin refuses it."""
    from su_mcp_bridge.transport.ws_client import BridgeError

    client = _get_client()
    try:
        result = client.send_request(method, {**params, "discard_changes": args.discard_changes})
    except BridgeError as exc:
        result = {"error": str(exc)}
    finally:
        client.disconnect()
    if result.get("error"):
        _refused(result["error"])
    return result


def _refused(error):
    """Print why the open model was left alone, and how to go on from the command line."""
    print(f"ERROR: {error}", file=sys.stderr)
    if "discard_changes" in str(error):
        print("Use saie save [file], or this command with --discard-changes.", file=sys.stderr)
    sys.exit(1)


def cmd_new(args):
    """Create a new file."""
    result = _replace_model(args, "lifecycle.new", {})
    print(f"New file: {result.get('status', '?')}")


def cmd_open(args):
    """Open a file."""
    result = _replace_model(args, "lifecycle.open", {"path": args.path})
    print(f"Open: {result.get('status', '?')} -> {result.get('path', '?')}")


def cmd_clash(args):
    """Find overlapping, floating and hovering objects in the open model."""
    from su_mcp_bridge.core.live_check import detect_clashes

    client = _get_client()
    try:
        result = detect_clashes(
            client.send_request, args.tolerance_mm, args.ignore_tag, args.max_results
        )
    finally:
        client.disconnect()
    _emit_file_result(result, args.json)
    if not args.json:
        _print_check(result)


def cmd_project(args):
    """Project management."""
    from su_mcp_bridge.core.project import (
        create_project,
        get_active_project,
        list_projects,
        open_project,
    )

    action = args.action
    if action == "create":
        if not args.name:
            print("Usage: sb project create <name>")
            sys.exit(1)
        ctx = create_project(" ".join(args.name))
        print(f"Project created: {ctx.root}")
    elif action == "list":
        projects = list_projects()
        if not projects:
            print("No projects found.")
        else:
            for p in projects:
                print(f"  {p['name']:<30s} {p.get('created', '')[:10]}")
    elif action == "open":
        if not args.name:
            print("Usage: sb project open <name>")
            sys.exit(1)
        ctx = open_project(" ".join(args.name))
        if ctx:
            print(f"Project opened: {ctx.root}")
        else:
            print(f"Project not found: {' '.join(args.name)}")
    elif action == "info":
        ctx = get_active_project()
        if ctx:
            print(f"Active project: {ctx.name}")
            print(f"  Root: {ctx.root}")
            print(f"  Created: {ctx.created}")
        else:
            print("No active project.")
    else:
        print("Usage: sb project [create|list|open|info] [name]")


def cmd_model_info(_args):
    """Get model info."""
    client = _get_client()
    result = client.send_request("lifecycle.model_info")
    client.disconnect()
    for k, v in result.items():
        print(f"  {k:<25s} {v}")


def cmd_walkthrough(args):
    """Generate a walkthrough video."""
    preset = args.preset or "orbit"
    client = _get_client()
    params = {
        "preset": preset,
        "frames": args.frames,
        "fps": args.fps,
        "resolution": args.resolution or "med",
    }
    if args.save_dir:
        params["save_dir"] = args.save_dir
    else:
        from su_mcp_bridge.core.project import get_active_project

        project = get_active_project()
        if project:
            import os

            # Use project assets dir, but append /walkthrough/preset
            save_dir = os.path.join(str(project.assets_dir), f"walkthrough_{preset}")
            os.makedirs(save_dir, exist_ok=True)
            params["save_dir"] = save_dir

    print(f"Generating {preset} walkthrough ({args.frames} frames)...")
    result = client.send_request("view.walkthrough", params)
    client.disconnect()
    if result.get("error"):
        print(f"ERROR: {result['error']}")
    else:
        print(f"Walkthrough complete: {result.get('save_dir', '?')}")
        if result.get("mp4"):
            print(f"Video: {result['mp4']}")
        else:
            print("Frames saved (no FFmpeg found for MP4 stitching)")


def cmd_render(args):
    """Capture a high-quality render."""
    preset = args.preset or "iso"
    client = _get_client()
    params = {"preset": preset, "resolution": "ultra"}
    if args.style:
        params["style"] = args.style
    if args.save_dir:
        params["save_dir"] = args.save_dir
    else:
        from su_mcp_bridge.core.project import get_active_project

        project = get_active_project()
        if project:
            params["project_assets_dir"] = str(project.assets_dir)
    print(f"Capturing ultra-HQ {preset} render (3840x2880) with style {args.style or 'default'}...")
    result = client.send_request("view.capture", params)
    client.disconnect()
    if result.get("error"):
        print(f"ERROR: {result['error']}")
    else:
        print(f"Render saved: {result.get('path', '?')}")


def cmd_sketchup(args):
    """SketchUp lifecycle management."""
    from su_mcp_bridge.core.lifecycle import (
        SketchUpNotFound,
        bridge_is_up,
        close_sketchup,
        restart_sketchup,
        start_sketchup,
    )

    def say_when_not_ready():
        if bridge_is_up():
            return
        print(
            "ERROR: SketchUp was started, but its SAIE plugin does not answer yet. SketchUp may be "
            "waiting in a window of its own: choose a template in its Welcome window, or answer its "
            "question about the file. Then try: saie ping",
            file=sys.stderr,
        )
        sys.exit(1)

    action = args.action
    if action in ("start", "restart") and not args.file:
        print("SketchUp opens its Welcome window. Choose a template there; SAIE waits for it.")
    if action == "start":
        filepath = args.file or ""
        print("Starting SketchUp...")
        try:
            proc = start_sketchup(filepath, wait_for_bridge=True)
        except SketchUpNotFound as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            sys.exit(1)
        say_when_not_ready()
        print(f"SketchUp started (PID {proc.pid})")
    elif action == "stop":
        print("Stopping SketchUp...")
        result = close_sketchup(args.discard_changes)
        if result.get("error"):
            _refused(result["error"])
        print(f"Result: {result.get('status', '?')}")
    elif action == "restart":
        filepath = args.file or ""
        print("Restarting SketchUp...")
        try:
            result = restart_sketchup(filepath, discard_changes=args.discard_changes)
        except SketchUpNotFound as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            sys.exit(1)
        closed = result.get("close_result", {})
        if closed.get("error"):
            _refused(closed["error"])
        print(f"Close: {closed.get('status', '?')}")
        say_when_not_ready()
        print(f"Restarted: {result.get('restarted', False)}")


def cmd_undo(_args):
    """Undo the last operation in SketchUp via ops.undo."""
    client = _get_client()
    try:
        result = client.send_request("ops.undo")
    finally:
        client.disconnect()
    if isinstance(result, dict) and result.get("error"):
        print(f"ERROR: {result['error']}", file=sys.stderr)
        sys.exit(1)
    status = result.get("status", "undone") if isinstance(result, dict) else "undone"
    print(f"Undo: {status}")


def cmd_house(args):
    """Generate a house from natural language or direct config."""
    config = {}

    # If direct flags are provided, use them
    if args.bedrooms is not None:
        config["bedrooms"] = args.bedrooms
    if args.bathrooms is not None:
        config["bathrooms"] = args.bathrooms
    if args.garage:
        config["has_garage"] = True
    if args.roof:
        config["roof_kind"] = args.roof
    if args.style:
        config["style"] = args.style

    # If a prompt is provided (and no direct flags), use Ollama to parse intent
    if args.prompt and not config:
        prompt_text = " ".join(args.prompt)
        print(f'Parsing: "{prompt_text}"')
        print(f"Using {args.model} for intent parsing...")
        config = _parse_house_prompt(prompt_text, args.model)
        print(f"Parsed config: {json.dumps(config, indent=2)}")
    elif not config:
        # Default: 2 bedroom house
        config = {"bedrooms": 2}

    # Build
    client = _get_client()
    from su_mcp_bridge.core.house_generator import HouseGenerator

    gen = HouseGenerator(client)
    gen.build(config)

    # Optional render
    if args.render:
        print("Taking ISO render...")
        params = {"preset": "iso", "resolution": "high"}
        from su_mcp_bridge.core.project import get_active_project

        project = get_active_project()
        if project:
            params["project_assets_dir"] = str(project.assets_dir)
        render_result = client.send_request("view.capture", params)
        print(f"Render saved: {render_result.get('path', '?')}")

    client.disconnect()


def _parse_house_prompt(prompt: str, model: str) -> dict:
    """Use a small Ollama model to extract house config from natural language."""
    try:
        from openai import OpenAI

        ollama_host = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
        client = OpenAI(base_url=f"{ollama_host}/v1", api_key="ollama")

        response = client.chat.completions.create(
            model=model,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Extract house parameters from the user's description. "
                        "Return ONLY a JSON object with these optional keys: "
                        "bedrooms (int 1-5), bathrooms (int 1-3), "
                        "has_garage (bool), has_porch (bool), "
                        "roof_kind (hip/gable/flat/shed), "
                        "style (modern/classic/minimal). "
                        "Return ONLY valid JSON, no markdown, no explanation."
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            temperature=0.1,
        )

        text = response.choices[0].message.content.strip()
        # Strip markdown code fences if present
        if text.startswith("```"):
            text = text.split("\n", 1)[1] if "\n" in text else text[3:]
            if text.endswith("```"):
                text = text[:-3]
            text = text.strip()

        return json.loads(text)
    except Exception as e:
        print(f"  [warning] AI parsing failed ({e}), using defaults")
        return {"bedrooms": 2}


def _emit_file_result(result: dict, as_json: bool) -> None:
    """Exit non-zero on error, or emit JSON if requested."""
    if isinstance(result, dict) and result.get("error"):
        if as_json:
            _print_json(result)
        else:
            print(f"ERROR: {result['error']}", file=sys.stderr)
        sys.exit(1)
    if as_json:
        _print_json(result)


def _print_part_changes(parts):
    """One line for every part that was added, removed or changed."""
    for sign, kind in (("+", "added"), ("-", "removed"), ("~", "changed")):
        for part in parts.get(kind, []):
            name = part["name"] or f"({part['definition']})"
            inside = f" in {part['inside']}" if part["inside"] else ""
            what = "; ".join(
                f"{field}: {part['before'][field]} -> {part['after'][field]}"
                for field in part.get("changed_fields", [])
            )
            print(f"  {sign} {name}{inside} at {part['position_mm']}  {what}".rstrip())


def _read_edits(source):
    """The list of edits from a JSON file or standard input, or an error."""
    try:
        text = (
            sys.stdin.read()
            if source == "-"
            else pathlib.Path(source).read_text(encoding="utf-8-sig")
        )
        return json.loads(text), None
    except (OSError, ValueError) as exc:
        return None, {"error": f"Cannot read the edits from {source}: {exc}"}


def cmd_file(args):
    """Offline .skp file mode commands via OpenSKP (works without SketchUp)."""
    from su_mcp_bridge.core.file_mode import (
        file_build,
        file_compare,
        file_export,
        file_info,
        file_inspect,
        file_provenance,
        file_quantities,
        file_scrub,
        file_tree,
    )
    from su_mcp_bridge.core.file_view import file_view
    from su_mcp_bridge.core.mesh_import import file_import_mesh

    subcmd = getattr(args, "file_command", None)
    if not subcmd:
        print(
            "Usage: saie file <info|tree|inspect|quantities|export|provenance|compare|edit|scrub|build|import-mesh|view> ...",
            file=sys.stderr,
        )
        sys.exit(1)

    as_json = bool(getattr(args, "json", False))

    if subcmd == "info":
        result = file_info(args.path)
        _emit_file_result(result, as_json)
        if as_json:
            return
        counts = result["counts"]
        print(f"File:       {result['path']}")
        print(f"Format:     {result['format']} (SketchUp {result['sketchup_version']})")
        print(f"Units:      {result['units']} (internal: {result['internal_units']})")
        print(
            f"Counts:     {counts['definitions']} definitions "
            f"({counts['component_definitions']} components, {counts['group_definitions']} groups), "
            f"{counts['instances']} placed instances, "
            f"{counts['faces']} faces, {counts['edges']} edges"
        )
        print(
            f"To draw:    {result['weight']['triangles_with_copies']:,} triangles with all copies"
        )
        print(
            f"Library:    {counts['materials']} materials, "
            f"{counts['tags']} tags, {counts['scenes']} scenes"
        )
        bounds = result.get("bounds_mm")
        if bounds:
            print(f"Bounds mm:  min={bounds['min']}  max={bounds['max']}  size={bounds['size']}")
        if result.get("attribute_dictionaries"):
            print(f"Model dicts: {', '.join(sorted(result['attribute_dictionaries']))}")
        for w in result["warnings"]:
            print(f"Warning: {w}")
        return

    if subcmd == "tree":
        result = file_tree(
            args.path,
            limit=args.limit,
            offset=args.offset,
            type_filter=args.type_filter,
            max_depth=args.max_depth,
            include_attrs=args.include_attrs,
        )
        _emit_file_result(result, as_json)
        if as_json:
            return
        page = result["page"]
        print(
            f"Tree: {page['returned']}/{page['total']} nodes "
            f"(offset={page['offset']}, has_more={page['has_more']})"
        )
        for node in result["nodes"]:
            indent = "  " * node["depth"]
            c = node["counts"]
            pos = node["transform"]["position_mm"]
            print(
                f"{indent}[{node['kind']}] {node['name']} (def={node['definition_name']}, "
                f"tag={node['tag']}, faces={c['faces']}, edges={c['edges']}, "
                f"pos_mm={pos})"
            )
        return

    if subcmd == "inspect":
        result = file_inspect(args.path, target=args.target, kind=args.kind)
        _emit_file_result(result, as_json)
        if as_json:
            return
        c = result["counts"]
        t = result["totals"]
        print(
            f"Target:     {result['name']} ({result['match_type']}/{result['kind']}, "
            f"space={result['coordinate_space']})"
        )
        print(f"Definition: {result['definition_name']}")
        print(
            f"Geometry:   {c['faces']} faces ({t['face_area_m2']} m2), "
            f"{c['edges']} edges ({t['edge_length_m']} m), {c['children']} children"
        )
        if result["is_solid"]:
            print(f"Solid:      Yes (volume={result['volume_m3']} m3)")
        else:
            print("Solid:      No")
        if result["materials"]:
            print(f"Materials:  {', '.join(m['name'] for m in result['materials'])}")
        return

    if subcmd == "quantities":
        result = file_quantities(
            args.path,
            include_hidden=not args.exclude_hidden,
            limit=args.limit,
            offset=args.offset,
        )
        _emit_file_result(result, as_json)
        if as_json:
            return
        t = result["totals"]
        print(f"File:       {result['path']}")
        print(f"Faces:      {t['face_count']} ({t['total_face_area_m2']} m2)")
        print(f"Edges:      {t['edge_count']} ({t['total_edge_length_m']} m)")
        print(f"Instances:  {t['total_instances']}")
        print(f"Solids:     {t['solid_count']} ({t['total_solid_volume_m3']} m3)")
        if result["face_area_by_material"]:
            print("\nFace area by material:")
            for name, rec in result["face_area_by_material"].items():
                print(f"  {name:<24s} {rec['face_count']:>6d} faces  {rec['area_m2']:>12.6f} m2")
        if result["face_area_by_tag"]:
            print("\nFace area by tag:")
            for name, rec in result["face_area_by_tag"].items():
                print(f"  {name:<24s} {rec['face_count']:>6d} faces  {rec['area_m2']:>12.6f} m2")
        if result["edge_length_by_tag"]:
            print("\nEdge length by tag:")
            for name, rec in result["edge_length_by_tag"].items():
                print(f"  {name:<24s} {rec['edge_count']:>6d} edges  {rec['length_m']:>12.6f} m")
        if result["instance_counts_by_definition"]:
            print("\nInstance counts by definition:")
            for name, rec in result["instance_counts_by_definition"].items():
                print(f"  {name:<24s} {rec['count']:>6d} ({rec['kind']})")
        if result["solid_volumes"]:
            print("\nSolid volumes:")
            for s in result["solid_volumes"]:
                print(f"  {s['path']:<32s} {s['volume_m3']:>12.6f} m3")
        return

    if subcmd == "export":
        result = file_export(
            args.path,
            format=args.format,
            out_path=args.output,
            output_dir=args.output_dir,
            units=args.units,
            textures=args.textures,
            instanced=args.instanced,
            binary_stl=not args.ascii_stl,
            binary_ply=args.binary_ply,
            latitude=args.latitude,
            longitude=args.longitude,
            heading=args.heading,
            allow_large=args.allow_large,
        )
        _emit_file_result(result, as_json)
        if as_json:
            return
        print(
            f"Exported {result['format'].upper()}: {result['output_path']} "
            f"({result['size_bytes']} bytes)"
        )
        if result.get("up_axis"):
            print(f"  units: {result['units']}, {result['up_axis']} up")
        for sc in result.get("sidecar_files", []):
            print(f"  sidecar: {sc}")
        return

    if subcmd == "provenance":
        result = file_provenance(args.path)
        _emit_file_result(result, as_json)
        if as_json:
            return
        print(f"File:     {result.get('file', args.path)}")
        print(
            f"Format:   {result.get('format', '?')} (SketchUp {result.get('sketchup_version', '?')})"
        )
        print(f"GUID:     {result.get('file_guid', '')}")
        print(f"Items:    {len(result.get('items', []))}")
        for item in result.get("items", []):
            src = item.get("source", {})
            print(f"  [{item.get('kind')}] {item.get('value')}  ({src.get('record', '')})")
        return

    if subcmd == "check":
        from su_mcp_bridge.core.file_check import file_check

        result = file_check(
            args.path,
            tolerance_mm=args.tolerance_mm,
            ignore_tags=args.ignore_tag,
            max_results=args.max_results,
        )
        _emit_file_result(result, as_json)
        if as_json:
            return
        print(f"File:      {result['path']}")
        _print_check(result)
        return

    if subcmd == "walk":
        from su_mcp_bridge.core.file_walk import file_walk

        walks = []
        for text in args.line:
            try:
                level, points = text.split(":")
                line = [[float(v) for v in p.split(",")] for p in points.split(";")]
                walks.append({"name": text, "points": line, "start_z": float(level)})
            except ValueError:
                _emit_file_result({"error": f"--line {text!r}: expected Z:X,Y;X,Y"}, as_json)
                return
        result = file_walk(
            args.path,
            walks=walks or None,
            headroom_mm=args.headroom_mm,
            step_mm=args.step_mm,
            width_mm=args.width_mm,
            ignore_tags=args.ignore_tag,
            max_results=args.max_results,
        )
        _emit_file_result(result, as_json)
        if as_json:
            return
        what = result["checked"]
        print(f"File:      {result['path']}")
        print(f"Status:    {result['status']}")
        print(
            f"{what.capitalize() + ':':<10} {result['count']}, {result['with_faults']} with faults"
        )
        for s in result[what]:
            room = s["least_headroom"]
            room = f"headroom {room['headroom_mm']} mm" if room else "open above"
            steps = f"{s['rises']} rises, " if "rises" in s else ""
            print(f"  {'FAULT' if s['faults'] else 'ok':<6} {s['name']}  ({steps}{room})")
            for f in s["faults"]:
                spot = f" at {f['from']}" if "from" in f else ""
                by = f": {f['object']}" if f["object"] else ""
                more = [f"{k} {v}" for k, v in f.items() if k.endswith("_mm") and v is not None]
                print(f"           {f['kind']}{spot}{by}  {', '.join(more)}")
        for note in result.get("notes", []):
            print(f"Note:      {note}")
        return

    if subcmd == "frame":
        from su_mcp_bridge.core.frame_check import frame_check

        result = frame_check(
            args.path,
            args.frame_path,
            frame_tags=args.frame_tag,
            wall_tags=args.wall_tag,
            ignore_tags=args.ignore_tag,
            stud_gap_mm=args.stud_gap_mm,
            tolerance_mm=args.tolerance_mm,
            frame_offset_mm=args.frame_offset_mm,
            max_results=args.max_results,
        )
        _emit_file_result(result, as_json)
        if as_json:
            return
        _print_frame_check(result)
        return

    if subcmd == "compare":
        result = file_compare(
            args.path_a,
            args.path_b,
            tolerance_mm=args.tolerance_mm,
            area_tolerance_m2=args.area_tolerance_m2,
            max_results=args.max_results,
        )
        _emit_file_result(result, as_json)
        if as_json:
            return
        s = result["summary"]
        print(f"File A:     {result['path_a']}")
        print(f"File B:     {result['path_b']}")
        print(f"Identical:  {'Yes' if result['identical'] else 'No'}")
        parts = result["parts"]
        print(
            f"Parts:      +{parts['added_count']} / -{parts['removed_count']} / "
            f"~{parts['changed_count']} ({parts['unchanged_count']} unchanged)"
        )
        _print_part_changes(parts)
        if parts.get("note"):
            print(f"  {parts['note']}")
        for name in result["outside_groups"]:
            print(f"Outside groups: other {name}")
        for name in s["model_changes"]:
            print(f"Model:      other {name}")
        if s["scene_changes"] or result["scenes"]["order_changed"]:
            print(f"Scenes:     {json.dumps(result['scenes'], ensure_ascii=False)}")
        print(
            f"Definitions: +{s['definitions_added']} / -{s['definitions_removed']} / "
            f"~{s['definitions_changed']}"
        )
        print(f"Instances:  {s['instance_count_changes']} definition count change(s)")
        print(
            f"Materials:  +{s['materials_added']} / -{s['materials_removed']} / "
            f"~{s['materials_changed']}"
        )
        print(f"Tags:       +{s['tags_added']} / -{s['tags_removed']} / ~{s['tags_changed']}")
        print(
            f"Face area:  {result['face_area_by_material']['total_before_m2']} -> "
            f"{result['face_area_by_material']['total_after_m2']} m2 "
            f"(delta {result['face_area_by_material']['total_delta_m2']:+.6f} m2)"
        )
        print(f"Bounds:     {'Changed' if s['bounds_changed'] else 'Unchanged'}")
        print(f"Not compared: {'; '.join(result['not_compared'])}")
        return

    if subcmd == "edit":
        from su_mcp_bridge.core.file_edit import file_edit

        edits, result = _read_edits(args.edits)
        if result is None:
            result = file_edit(
                args.path, args.out_path, edits, overwrite=args.overwrite, dry_run=args.dry_run
            )
            if "overwrite=True" in result.get("error", ""):
                result["error"] = result["error"].replace("overwrite=True", "--overwrite")
        _emit_file_result(result, as_json)
        if as_json:
            return
        print(f"File:       {result['out_path'] or '(dry run, no file kept)'}")
        print(f"Parts:      {result['parts_changed']} changed, {result['parts_deleted']} deleted")
        _print_part_changes(result["changes"])
        print(f"Everything else: {result['everything_else']}")
        print(f"            {result['not_compared']}")
        for note in result.get("notes", []):
            print(f"Note:       {note}")
        return

    if subcmd == "scrub":
        result = file_scrub(
            args.path,
            out_path=args.out_path,
            dry_run=args.dry_run,
            remove=args.remove,
            keep=args.keep,
        )
        _emit_file_result(result, as_json)
        if as_json:
            return
        print(f"Status:     {result.get('status', '?')}")
        print(f"Source:     {result.get('source_path', args.path)}")
        if result.get("dry_run"):
            print("Output:     (dry run — no file written)")
        else:
            print(
                f"Output:     {result.get('output_path', '')} "
                f"({result.get('output_size_bytes', 0)} bytes)"
            )
        print(f"Categories: {', '.join(result.get('categories', []))}")
        print(
            f"Items:      removed={result.get('removed_count', 0)}, "
            f"kept={result.get('kept_count', 0)}, "
            f"not_removed={result.get('not_removed_count', 0)}"
        )
        for item in result.get("removed", []):
            src = item.get("source", {})
            print(f"  - [{item.get('kind')}] {item.get('value')}  ({src.get('record', '')})")
        return

    if subcmd == "build":
        if not args.dry_run and not (args.out_path or "").strip():
            _emit_file_result(
                {"error": "out_path is required unless --dry-run is passed."},
                as_json,
            )
            return
        result = file_build(
            out_path=args.out_path,
            overwrite=args.overwrite,
            plan_path=args.plan,
            dry_run=args.dry_run,
        )
        if "error" in result and "overwrite=True" in result["error"]:
            result = {
                **result,
                "error": result["error"].replace("overwrite=True", "--overwrite"),
            }
        if not as_json and len(result.get("validation_errors", [])) > 1:
            problems = result["validation_errors"]
            result = {
                "error": f"Invalid build plan ({len(problems)} error(s)):\n  "
                + "\n  ".join(problems)
            }
        _emit_file_result(result, as_json)
        if as_json:
            return
        c = result["counts"]
        if result.get("dry_run"):
            print(
                f"Dry-run valid ({result['format'].upper()}, units={result['units']}): {args.plan}"
            )
        else:
            print(
                f"Built {result['format'].upper()} .skp: {result['output_path']} "
                f"({result['size_bytes']} bytes, units={result['units']})"
            )
        print(
            f"Counts: {c['definitions']} definitions, {c['total_instances']} placed instances "
            f"({c['root_instances']} root), {c['total_faces']} faces, "
            f"{c['materials']} materials, {c['tags']} tags, {c['scenes']} scenes"
        )
        print(f"To draw: {result['weight']['triangles_with_copies']:,} triangles with all copies")
        for note in result.get("notes", []):
            print(f"Note: {note}")
        for w in result.get("warnings", []):
            print(f"Warning: {w}")
        return

    if subcmd == "import-mesh":
        result = file_import_mesh(
            args.mesh_path,
            args.out_skp,
            input_units=args.input_units,
            up_axis=args.up_axis,
            component_name=args.name,
            merge_coplanar=not args.no_merge_coplanar,
            coplanar_angle_deg=args.coplanar_angle_deg,
            soften_angle_deg=args.soften_angle_deg,
            center_bottom=not args.no_center_bottom,
            format=args.format,
            overwrite=args.overwrite,
        )
        _emit_file_result(result, as_json)
        if as_json:
            return
        c = result["counts"]
        b = result["bounds_mm"]
        print(
            f"Imported {result['source_format'].upper()} -> {result['format'].upper()} .skp: "
            f"{result['output_path']} ({result['size_bytes']} bytes)"
        )
        print(
            f"Component: {result['component_name']}  "
            f"(units={result['input_units_used']}, assumed={result['assumed_input_units']}, "
            f"up={result['up_axis_used']}, origin={result['origin_placement']})"
        )
        print(
            f"Geometry:  {c['input_triangles']} tris -> {c['output_faces']} faces, "
            f"{c['softened_edges']} softened edges, {c['materials']} materials"
        )
        print(f"Bounds mm: min={b['min']}  max={b['max']}  size={b['size']}")
        return

    if subcmd == "view":
        cut_plane_dict = None
        if args.cut_plane:
            parts = [p.strip() for p in str(args.cut_plane).split(",")]
            if len(parts) != 4:
                _emit_file_result(
                    {
                        "error": "--cut-plane must be 'nx,ny,nz,offset_mm' (4 comma-separated numbers)."
                    },
                    as_json,
                )
            try:
                nx, ny, nz, off = (float(x) for x in parts)
            except ValueError:
                _emit_file_result(
                    {"error": "--cut-plane values must be numeric ('nx,ny,nz,offset_mm')."},
                    as_json,
                )
                return
            cut_plane_dict = {"normal": [nx, ny, nz], "offset_mm": off}

        out_png = args.out
        if not out_png:
            src_p = pathlib.Path(args.path).expanduser().resolve()
            if args.view:
                suffix_raw = str(args.view)
            elif args.scene:
                suffix_raw = str(args.scene)
            elif args.eye:
                suffix_raw = "custom"
            else:
                suffix_raw = "iso_se"
            safe_suffix = "_".join(
                "".join(ch if ch.isalnum() else " " for ch in suffix_raw.lower()).split()
            )
            out_png = str(src_p.parent / f"{src_p.stem}_{safe_suffix or 'view'}.png")

        result = file_view(
            args.path,
            view=args.view or None,
            scene=args.scene,
            eye_mm=args.eye,
            target_mm=args.target_point,
            up=args.up,
            fov=args.fov,
            ortho_height_mm=args.ortho_height,
            focus=args.focus,
            width=args.width,
            height=args.height,
            out_path=out_png,
            target=args.target,
            tag=args.tag,
            hide_tags=args.hide_tags,
            include_hidden=args.include_hidden,
            cut_z_mm=args.cut_z,
            cut_plane=cut_plane_dict,
            show_edges=not args.no_edges,
            textures=not args.no_textures,
            show_dimensions=not args.no_dimensions,
            background=args.background,
            max_triangles=args.max_triangles,
        )
        _emit_file_result(result, as_json)
        if as_json:
            return
        d = result["overall_dimensions_mm"]
        c = result["counts"]
        scene_note = f" [scene: {result['scene']}]" if result.get("scene") else ""
        print(
            f"Rendered {result['view']}{scene_note} ({result['width']}x{result['height']}) -> "
            f"{result['out_path']} ({result['size_bytes']} bytes, {result['render_ms']} ms)"
        )
        print(f"Dimensions: W {d['width_mm']} x D {d['depth_mm']} x H {d['height_mm']} mm")
        print(
            f"Geometry:   {c['triangles']} tris ({c['opaque_triangles']} opaque, "
            f"{c['transparent_triangles']} transparent), {c['edges']} edges"
            + (f", {c['cut_edges']} cut edges" if c["cut_edges"] else "")
        )
        return


def cmd_library(args):
    """Offline .skp component library index and search (works without SketchUp)."""
    from su_mcp_bridge.core.library import library_index, library_search

    subcmd = getattr(args, "library_command", None)
    if not subcmd:
        print("Usage: saie library <index|search> ...", file=sys.stderr)
        sys.exit(1)

    as_json = bool(getattr(args, "json", False))

    if subcmd == "index":
        result = library_index(
            args.folder,
            index_path=args.index_path,
            recursive=not args.no_recursive,
            thumbnails=not args.no_thumbnails,
        )
        _emit_file_result(result, as_json)
        if as_json:
            return
        print(f"Folder:   {result['folder']}")
        print(f"Index:    {result['index_path']}")
        print(
            f"Files:    {result['total_files']} total "
            f"(indexed={result['indexed_count']}, cached={result['cached_count']}, "
            f"removed={result['removed_count']}, errors={result['error_count']})"
        )
        return

    if subcmd == "search":
        result = library_search(
            query=args.query,
            folder=args.folder,
            index_path=args.index_path,
            min_width_mm=args.min_width_mm,
            max_width_mm=args.max_width_mm,
            min_depth_mm=args.min_depth_mm,
            max_depth_mm=args.max_depth_mm,
            min_height_mm=args.min_height_mm,
            max_height_mm=args.max_height_mm,
            tag=args.tag,
            material=args.material,
            limit=args.limit,
        )
        _emit_file_result(result, as_json)
        if as_json:
            return
        print(
            f"Matches: {result['returned']}/{result['total_matches']} "
            f"(indexed={result['total_indexed']}, query={result['query']!r})"
        )
        for m in result["matches"]:
            sz = (m.get("bounds_mm") or {}).get("size")
            orig = (m.get("origin_relative_to_bounds") or {}).get("summary", "?")
            print(
                f"  - {m['name']} ({m['rel_path']})  "
                f"size_mm={sz}  origin={orig}  faces={m['face_count']}  "
                f"tags={m['tags']}  materials={m['materials']}"
            )
        return


def cmd_asset(args):
    """CC0 public asset search & fetch (Poly Haven and ambientCG only)."""
    from su_mcp_bridge.core.asset_fetch import asset_fetch, asset_search

    subcmd = getattr(args, "asset_command", None)
    if not subcmd:
        print("Usage: saie asset <search|fetch> ...", file=sys.stderr)
        sys.exit(1)

    as_json = bool(getattr(args, "json", False))

    if subcmd == "search":
        result = asset_search(
            query=args.query,
            source=args.source,
            asset_type=args.asset_type,
            limit=args.limit,
        )
        _emit_file_result(result, as_json)
        if as_json:
            return
        print(
            f"Results: {result['returned']}  "
            f"(source={result['source']}, type={result['asset_type']}, licence={result['licence_policy']})"
        )
        for item in result["results"]:
            print(
                f"  - [{item['source']}/{item['asset_type']}] {item['asset_id']} — {item['name']} "
                f"(by {item['author']}, {item['licence']})  {item['source_url']}"
            )
        return

    if subcmd == "fetch":
        result = asset_fetch(
            asset_id=args.asset_id,
            source=args.source,
            folder=args.folder,
            resolution=args.resolution,
            file_format=args.file_format,
            convert_to_skp=not args.no_skp,
            soften_angle_deg=args.soften_angle_deg,
            skp_format=args.skp_format,
            max_mb=args.max_mb,
            overwrite=args.overwrite,
        )
        _emit_file_result(result, as_json)
        if as_json:
            return
        print(
            f"Fetched {result['source']}:{result['asset_id']} ({result['name']}) "
            f"[{result['licence']} by {result['author']}]"
        )
        print(f"  Source:   {result['source_url']}")
        print(f"  Folder:   {result['asset_dir']}")
        print(f"  Manifest: {result['manifest_path']}")
        if result.get("skp_path"):
            print(f"  SKP:      {result['skp_path']}")
        return


def cmd_check(args):
    """Offline construction rule checks against sourced public standards."""
    from su_mcp_bridge.core.construction_checks import (
        check_concrete_elements,
        check_framing_members,
        check_masonry_elements,
        check_opening_clearances,
        check_rules_list,
        check_stud_spacing,
    )
    from su_mcp_bridge.core.jurisdictions import standards_lookup

    subcmd = getattr(args, "check_command", None)
    if not subcmd:
        print(
            "Usage: saie check <standards|rules|stud-spacing|opening-clearances|framing-members|concrete|masonry> ...",
            file=sys.stderr,
        )
        sys.exit(1)

    as_json = bool(getattr(args, "json", False))

    if subcmd == "standards":
        result = standards_lookup(location=args.location or None, system=args.system)
        _emit_file_result(result, as_json)
        if as_json:
            return
        if not result.get("matched"):
            print(result.get("message", "No project location specified."))
            print(f"Note: {result.get('local_amendments_warning', '')}")
            return
        label = (
            f"{result['subdivision']}, {result['country']}"
            if result.get("subdivision")
            else result["country"]
        )
        code_info = result["building_code_in_force"]
        print(f"Jurisdiction: {result['jurisdiction_code']} ({label})")
        print(f"Building Code: {code_info['name']} — {code_info['edition']}")
        print(
            f"  Free to read: {'yes' if code_info['free_to_read'] else 'no'}  ({code_info['url']})"
        )
        for sys_name, groups in result["standards"].items():
            print(f"  [{sys_name.upper()}]")
            for tier in ("residential", "structural"):
                for std in groups.get(tier, []):
                    access = "free" if std["free_to_read"] else "paid"
                    print(f"    - ({tier}, {access}) {std['standard']} [{std['edition']}]")
        print(f"SAIE bundled rules: {result['saie_bundled_rule_count']}")
        print(f"Warning: {result['local_amendments_warning']}")
        return

    if subcmd == "rules":
        result = check_rules_list(
            system=args.system, category=args.category, location=args.location
        )
        _emit_file_result(result, as_json)
        if as_json:
            return
        print(
            f"Rules: {result['returned']}/{result['total_rules']} "
            f"(tables={', '.join(result['tables_loaded'])})"
        )
        if result.get("location_notice"):
            print(f"Notice: {result['location_notice']}")
        for r in result["rules"]:
            jur = ",".join(r.get("jurisdiction", []))
            print(
                f"  - [{r['rule_id']}] ({r['system']}/{r['category']}, {jur}) "
                f"{r['parameter']} {r['comparison']} {r['value']} {r['unit']} "
                f"— {r['edition']}, {r['section']}"
            )
        return

    if subcmd == "stud-spacing":
        result = check_stud_spacing(
            args.path,
            system=args.system,
            max_spacing_mm=args.max_spacing_mm,
            wall_axis=args.wall_axis,
            tolerance_mm=args.tolerance_mm,
            include_hidden=args.include_hidden,
            location=args.location,
        )
        _emit_file_result(result, as_json)
        if as_json:
            return
        ss = result["spacing_summary"]
        print(
            f"Stud spacing ({result['system']}): {result['status']} — "
            f"{result['stud_count']} studs across {result['walls_analyzed']} wall run(s), "
            f"{ss['regular_bay_count']} regular bay(s) "
            f"(max={ss['max_mm']} mm, limit={ss['limit_mm']} mm), "
            f"{result['warnings_count']} warning(s)"
        )
        if result.get("location_notice"):
            print(f"Notice: {result['location_notice']}")
        for w in result["warnings"]:
            print(f"  WARNING [{w['rule_id']}]: {w['message']} ({w['edition']}, {w['section']})")
        return

    if subcmd == "opening-clearances":
        openings_data = None
        if args.openings_json:
            try:
                openings_data = json.loads(
                    pathlib.Path(args.openings_json).read_text(encoding="utf-8")
                )
            except Exception as exc:
                _emit_file_result(
                    {"error": f"Failed to read openings JSON {args.openings_json!r}: {exc}"},
                    as_json,
                )
        result = check_opening_clearances(
            args.path,
            system=args.system,
            openings=openings_data,
            tolerance_mm=args.tolerance_mm,
            include_hidden=args.include_hidden,
            location=args.location,
        )
        _emit_file_result(result, as_json)
        if as_json:
            return
        print(
            f"Opening clearances ({result['system']}): {result['status']} — "
            f"{result['openings_checked']} opening(s) checked, "
            f"{result['warnings_count']} warning(s)"
        )
        if result.get("location_notice"):
            print(f"Notice: {result['location_notice']}")
        for w in result["warnings"]:
            print(f"  WARNING [{w['rule_id']}]: {w['message']} ({w['edition']}, {w['section']})")
        return

    if subcmd == "framing-members":
        result = check_framing_members(
            args.path,
            system=args.system,
            tolerance_mm=args.tolerance_mm,
            include_hidden=args.include_hidden,
            location=args.location,
        )
        _emit_file_result(result, as_json)
        if as_json:
            return
        print(
            f"Framing members ({result['system']}): {result['status']} — "
            f"{result['members_checked']} member(s) checked, "
            f"{result['warnings_count']} warning(s)"
        )
        if result.get("location_notice"):
            print(f"Notice: {result['location_notice']}")
        if result.get("mirrored_instances"):
            print(f"  Mirrored instances (det < 0): {', '.join(result['mirrored_instances'])}")
        for w in result["warnings"]:
            print(f"  WARNING [{w['rule_id']}]: {w['message']} ({w['edition']}, {w['section']})")
        return

    if subcmd == "concrete":
        result = check_concrete_elements(
            args.path,
            exposure=args.exposure,
            wall_type=args.wall_type,
            slab_code=args.slab_code,
            tolerance_mm=args.tolerance_mm,
            include_hidden=args.include_hidden,
            location=args.location,
        )
        _emit_file_result(result, as_json)
        if as_json:
            return
        c = result["counts"]
        print(
            f"Concrete ({result['options']['wall_type']}/{result['options']['slab_code']}): "
            f"{result['status']} — {c['slabs']} slab(s), {c['footings']} footing(s), "
            f"{c['concrete_walls']} wall(s), {c['rebar_elements']} rebar element(s), "
            f"{result['warnings_count']} warning(s)"
        )
        if result.get("location_notice"):
            print(f"Notice: {result['location_notice']}")
        for w in result["warnings"]:
            print(f"  WARNING [{w['rule_id']}]: {w['message']} ({w['edition']}, {w['section']})")
        return

    if subcmd == "masonry":
        result = check_masonry_elements(
            args.path,
            wall_type=args.wall_type,
            cavity=args.cavity,
            tolerance_mm=args.tolerance_mm,
            include_hidden=args.include_hidden,
            location=args.location,
        )
        _emit_file_result(result, as_json)
        if as_json:
            return
        c = result["counts"]
        print(
            f"Masonry ({result['options']['wall_type']}): {result['status']} — "
            f"{c['masonry_walls']} wall(s), {c['cavity_pairs']} cavity pair(s), "
            f"{c['lintels']} lintel(s), {c['bond_beams']} bond beam(s), "
            f"{result['warnings_count']} warning(s)"
        )
        if result.get("location_notice"):
            print(f"Notice: {result['location_notice']}")
        for w in result["warnings"]:
            print(f"  WARNING [{w['rule_id']}]: {w['message']} ({w['edition']}, {w['section']})")
        return


def _cmd_drawing_picture(args, as_json: bool) -> None:
    from su_mcp_bridge.core.drawing_compare import drawing_compare
    from su_mcp_bridge.core.drawing_view import drawing_view

    try:
        calibration = args.calibration
        if calibration:
            if not calibration.lstrip().startswith("{"):
                calibration = pathlib.Path(calibration).read_text(encoding="utf-8")
            calibration = json.loads(calibration)
        region = [float(v) for v in args.region.split(",")] if args.region else None
    except (OSError, ValueError) as exc:
        _emit_file_result({"error": f"Invalid --calibration or --region: {exc}"}, as_json)
        return
    common = {"page": args.page, "region": region, "width": args.width, "out_path": args.out}
    if args.drawing_command == "view":
        result = drawing_view(
            args.path, calibration=calibration or None, lines=args.lines, **common
        )
    else:
        result = drawing_compare(
            args.path,
            args.model,
            calibration,
            view=args.view,
            cut_mm=args.cut_mm,
            tags=args.tag or None,
            hide_tags=args.hide_tag or None,
            good_mm=args.good_mm,
            **common,
        )
    result.pop("png_bytes", None)
    _emit_file_result(result, as_json)
    if as_json:
        return
    if args.drawing_command == "view":
        w, h = result["sheet_mm"]
        print(f"Sheet:     {w:g} x {h:g} mm, page {result['page']}")
        for line in result.get("lines", []):
            print(f"  {line['direction']}  {line['from']}  {line['to']}")
    else:
        shares = result["within_mm_percent"]
        print(f"View:      {result['view']}, {result['edge_length_m']} m of edges")
        chance = result["by_chance_percent"]["on_a_line"]
        print(f"On a line: {result['on_a_line_percent']}% (by chance {chance}%)")
        print("Within:    " + ", ".join(f"{k} mm {v}%" for k, v in shares.items()))
        print(f"No line:   {result['no_line_percent']}%")
        if "not_in_model" in result:
            share, count = result["not_in_model_percent"], result["not_in_model_count"]
            print(f"Missing:   {share}% of the drawn lines are not in the model, {count} places")
            for place in result["not_in_model"]:
                print(f"  {place['length_m']:>6} m  {place['from']}  to  {place['to']}")
    if "out_path" in result:
        print(f"Picture:   {result['out_path']}")


def cmd_drawing(args):
    """Offline PDF and DXF drawing file reader (works without SketchUp)."""
    from su_mcp_bridge.core.drawing_read import drawing_read

    subcmd = getattr(args, "drawing_command", None)
    if not subcmd:
        print(
            "Usage: saie drawing read <path> [--pages 1,2] [--no-vectors] [--text-positions] [--json]\n"
            "       saie drawing view <path> --out <png>\n"
            "       saie drawing compare <path> <model.skp> --calibration <json>",
            file=sys.stderr,
        )
        sys.exit(1)

    as_json = bool(getattr(args, "json", False))
    if subcmd in ("view", "compare"):
        _cmd_drawing_picture(args, as_json)
        return
    if subcmd == "read":
        pages_list: list[int] | None = None
        if args.pages:
            try:
                pages_list = [int(tok.strip()) for tok in args.pages.split(",") if tok.strip()]
            except ValueError:
                _emit_file_result(
                    {
                        "error": f"Invalid --pages value {args.pages!r}; expected comma-separated integers."
                    },
                    as_json,
                )
        result = drawing_read(
            args.path,
            pages=pages_list,
            include_vectors=not args.no_vectors,
            include_text_positions=args.text_positions,
            max_entities=args.max_entities,
        )
        _emit_file_result(result, as_json)
        if as_json:
            return
        if result["format"] == "pdf":
            print(
                f"PDF Drawing: {result['path']} — {result['pages_read']}/{result['page_count']} page(s), "
                f"{len(result['all_dimension_strings'])} dimension string(s), "
                f"{result['total_vector_lines']} vector line(s)"
            )
            for s in result["sheet_index"]:
                print(
                    f"  Page {s['page']}: {s.get('sheet_number') or '?'} — "
                    f"{s.get('sheet_title') or '(untitled)'} (scale={s.get('scale') or '?'})"
                )
        else:
            c = result["counts"]
            print(
                f"DXF Drawing: {result['path']} ({result['dxf_version']}, units={result['units']}) — "
                f"{c['layers']} layers, {c['lines']} lines, {c['polylines']} polylines, "
                f"{c['dimensions']} dims, {c['block_inserts']} inserts, {c['texts']} texts"
            )
        return


DISPATCH = {
    "ping": cmd_ping,
    "status": cmd_status,
    "clear": cmd_clear,
    "summary": cmd_summary,
    "verify": cmd_verify,
    "capture": cmd_capture,
    "capture-all": cmd_capture_all,
    "agent": cmd_agent,
    "mcp": cmd_mcp,
    "scan": cmd_scan,
    "report": cmd_report,
    "save": cmd_save,
    "new": cmd_new,
    "open": cmd_open,
    "clash": cmd_clash,
    "project": cmd_project,
    "model-info": cmd_model_info,
    "walkthrough": cmd_walkthrough,
    "render": cmd_render,
    "sketchup": cmd_sketchup,
    "undo": cmd_undo,
    "house": cmd_house,
    "file": cmd_file,
    "library": cmd_library,
    "asset": cmd_asset,
    "check": cmd_check,
    "drawing": cmd_drawing,
}


def main():
    parser = build_parser()
    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(0)

    handler = DISPATCH.get(args.command)
    if handler:
        from su_mcp_bridge.transport.ws_client import BridgeVersionError

        try:
            handler(args)
        except BridgeVersionError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            sys.exit(1)
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
