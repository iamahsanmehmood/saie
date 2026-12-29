# Project System

SAIE includes a per-project folder management system (`src/su_mcp_bridge/core/project.py`) for organizing models, captures, reports, scan snapshots, and rendered assets.

## Quick Start (works without SketchUp)

```bash
# Create a project (also sets it active via ~/.su_mcp_active_project)
saie project create "My House"

# List all projects
saie project list

# Switch active project
saie project open "My House"

# Show active project
saie project info
```

*(Legacy alias `sb project ...` works identically.)*

## Folder Structure

`create_project("My House")` creates:

```text
~/Documents/SU_MCP_Projects/
└── My_House_YYYY-MM-DD/
    ├── project.json              # Metadata (name, created, updated)
    ├── model/                    # SketchUp .skp files
    ├── captures/                 # View captures
    ├── reports/                  # Markdown & CSV reports
    ├── data/                     # JSON snapshots
    │   └── scan_history/         # Timestamped scan snapshots (via Python API)
    └── assets/                   # HQ renders and walkthrough frames/videos
```

## `project.json`

```json
{
  "name": "My House",
  "updated": "2026-12-08T12:00:00.000000",
  "created": "2026-12-08T12:00:00.000000"
}
```

## Auto-routing

When a project is active:

- **`saie report` / `generate_report`** (when `output_dir` is omitted) → `reports/` for `.md` and `.csv`, `data/` for `.json`
- **`saie capture` / `saie capture-all` / `capture_view_to_dir` / `capture_canonical`** (when `save_dir` is omitted) → `captures/`
- **`saie render` / `capture_hq_render` / `saie walkthrough`** (when `save_dir` is omitted) → `assets/`
- **`saie save` / `save_file`** (when `path` is omitted) → `model/<Project_Name>.skp`
- **`saie file export` / `file_export`** (when `output_path` and `output_dir` are omitted) → `exports/<stem>.<format>` (created automatically)

*(Note: `saie scan` prints to stdout and does not write files; use `ProjectContext.save_snapshot()` in Python to save snapshots to `data/scan_history/`.)*

## Python API

```python
from su_mcp_bridge.core.project import create_project, open_project, get_active_project

# Create
ctx = create_project("My House")
print(ctx.reports_dir)

# Save artifacts
ctx.save_report("# Report", "model_report.md")
ctx.save_capture("iso", "/path/to/capture.png")
ctx.save_snapshot({"entities": []}, label="initial")

# Switch & inspect
ctx = open_project("My House")
active = get_active_project()
```

`core/project.py` also provides the file-locked `Project` class (`Project.create`, `Project.open`) for `BuildingModel` versioning (`building.json`, `history/building_versions/`, `snapshots/`, `logs/memory.md`).

## MCP Tools

| Tool | Description |
|---|---|
| `create_project(name, base_dir="")` | Create new project and set it active |
| `list_all_projects(base_dir="")` | List all projects in `base_dir` |
| `set_active_project(name, base_dir="")` | Open and activate an existing project |

## Default Location

Projects are stored in `~/Documents/SU_MCP_Projects/` by default (`_DEFAULT_BASE` in `core/project.py`). Pass `base_dir` on Python/MCP calls to override.
