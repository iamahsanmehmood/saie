# Architecture — SAIE (SketchUp Automation & Intelligence Engine)

## System Overview

SAIE separates AI reasoning from SketchUp geometry execution using a **declarative JSON-RPC contract**: an AI client or CLI invokes structured operations over MCP or WebSocket, Python validates and prepares geometry/batches, and a Ruby extension inside SketchUp 2025 executes SketchUp Ruby API calls.

> Note: The canonical user-facing package and commands are `saie` and `saie-mcp`; the internal Python implementation (`su_mcp_bridge`), Ruby plugin folder (`su_mcp_bridge`), and legacy CLI aliases (`sb`, `sketchup-mcp`) remain stable for backward compatibility.

```
┌─────────────────────────────────────────────────────────┐
│  AI / User Layer (MCP Clients, Claude, Ollama, CLI)     │
│    ↓ MCP stdio/HTTP or direct CLI                       │
├─────────────────────────────────────────────────────────┤
│  Python Layer (src/saie/ + src/su_mcp_bridge/)          │
│  ├── saie/         — Public re-exports + saie-mcp CLI   │
│  ├── mcp_server/   — MCP server (99 registered tools)   │
│  ├── cli/          — saie / sb CLI (28 subcommands)     │
│  ├── api_agent/    — Standalone Claude + Ollama loops   │
│  ├── core/         — Config, model, diff, apply, geom,  │
│  │                   clash, reports, projects, validate,│
│  │                   file_mode, mesh_import, library,   │
│  │                   asset_fetch, drawing_read,         │
│  │                   jurisdictions, construction_checks │
│  ├── transport/    — Persistent WebSocket JSON-RPC      │
│  └── parser/       — DXF floorplan wall extractor       │
│    ↓ JSON-RPC 2.0 over WebSocket (ws://127.0.0.1:9876)  │
├─────────────────────────────────────────────────────────┤
│  Ruby Layer (ruby_plugin/su_mcp_bridge/)                │
│  ├── main.rb          — Server + 68 JSON-RPC handlers   │
│  ├── config.rb        — saie.toml loader                │
│  ├── envelope.rb      — JSON-RPC 2.0 envelope helpers   │
│  ├── transport.rb     — WebSocket server (127.0.0.1)    │
│  ├── stream_server.rb — HTTP MJPEG server (127.0.0.1)   │
│  ├── ai_id.rb         — Entity tracker (ai_id → entity) │
│  ├── dashboard.rb     — HtmlDialog UI                   │
│  ├── logger.rb        — Ring-buffer logger              │
│  └── ops/             — Operation handlers              │
│    ↓ SketchUp Ruby API                                  │
├─────────────────────────────────────────────────────────┤
│  SketchUp 2025                                          │
└─────────────────────────────────────────────────────────┘
```

## JSON-RPC Method Registry (Protocol `2`, 67 methods)

All 68 methods registered in `build_handlers` (`ruby_plugin/su_mcp_bridge/main.rb`):

### System (2)
| Method | Handler | Description |
|---|---|---|
| `ping` | `Server#handle_ping` | Connectivity test |
| `hello` | `Server#handle_hello` | Handshake; returns `protocol_version`, `plugin_version`, `capabilities` |

### Walls & Openings (7)
| Method | Handler | Description |
|---|---|---|
| `ops.wall.create` | `Ops::Wall.create` | Create/upsert wall from centerline |
| `ops.wall.modify` | `Ops::Wall.modify` | Erase and recreate wall |
| `ops.wall.delete` | `Ops::Wall.delete` | Delete wall by `ai_id` |
| `ops.opening.cut` | `Ops::Opening.cut` | Boolean-subtract door/window opening (optional `generate_frame`) |
| `ops.opening.batch_cut` | `Ops::Opening.batch_cut` | Cut multiple openings on one wall in a single boolean subtract |
| `ops.opening.modify` | `Ops::Opening.modify` | Rebuild wall and re-cut updated openings |
| `ops.opening.delete` | `Ops::Opening.delete` | Rebuild wall without the deleted opening |

### Slabs, Roofs, Primitives & Dimensions (6)
| Method | Handler | Description |
|---|---|---|
| `ops.slab.create` | `Ops::Slab.create` | Floor/ceiling slab from polygon |
| `ops.slab.delete` | `Ops::Slab.delete` | Delete slab by `ai_id` |
| `ops.roof.create` | `Ops::Roof.create` | Roof (`flat`, `shed`, `gable`, `hip`) |
| `ops.roof.delete` | `Ops::Roof.delete` | Delete roof by `ai_id` |
| `ops.primitive.create` | `Ops::PrimitiveOps.create` | `box`, `cylinder`, `sphere`, `cone`, `pyramid`, `text` |
| `ops.dimension.create` | `Ops::Dimension.create` | Linear dimension (points in mm) |

### Components, Materials & Layers (8)
| Method | Handler | Description |
|---|---|---|
| `ops.component.place` | `Ops::Component.place` | Place `.skp` definition or built-in `door`/`window` recipe |
| `ops.component.delete` | `Ops::Component.delete` | Delete component instance |
| `ops.live_build.put` | `Ops::LiveBuild.put` | Put a `.skp` file in as one component, or replace its earlier version |
| `ops.material.upsert` | `Ops::Material.upsert` | Create/update material |
| `ops.material.assign` | `Ops::Material.assign` | Assign material to entities |
| `ops.layer.upsert` | `Ops::Layer.upsert` | Create/update layer (tag) |
| `ops.layer.assign` | `Ops::Layer.assign` | Assign entities to layer |
| `ops.delete` | `Ops::Query.delete` | Generic delete by `ai_id` |
| `ops.set_material` | `Ops::Query.set_material` | Legacy single-entity hex color assign |

### Batch, Raw Execution & Lifecycle (11)
| Method | Handler | Description |
|---|---|---|
| `ops.batch` | `Server#handle_batch` | Multi-op batch (`atomic` or `best_effort`) |
| `ops.clear_model` | `Ops::Capture.clear_model` | Delete all entities and reset `AI_ID` cache |
| `ops.undo` | `Ops::Lifecycle.undo` | Undo last SketchUp operation (`Sketchup.undo`) |
| `ops.execute_ruby` | `Ops::Execute.run_ruby` | Opt-in raw Ruby eval (disabled by default via `enable_raw_ruby_exec = false`) |
| `lifecycle.save` | `Ops::Lifecycle.save` | Save model |
| `lifecycle.save_as` | `Ops::Lifecycle.save_as` | Save to new path |
| `lifecycle.save_copy` | `Ops::Lifecycle.save_copy` | Save copy via `model.save_copy` without altering active document state |
| `lifecycle.new` | `Ops::Lifecycle.new_file` | New empty model |
| `lifecycle.open` | `Ops::Lifecycle.open_file` | Open `.skp` file |
| `lifecycle.close` | `Ops::Lifecycle.close` | Close SketchUp |
| `lifecycle.model_info` | `Ops::Lifecycle.model_info` | Model metadata |

### Queries & Attribute DB (12)
| Method | Handler | Description |
|---|---|---|
| `query.scene_summary` | `Ops::Query.scene_summary` | Compact model digest |
| `query.export_json` | `Ops::Query.export_json` | Tracked entity state dump |
| `query.deep_scan` | `Ops::Query.deep_scan` | Paginated introspection + optional inline attrs |
| `query.entity` | `Ops::Query.entity` | Single entity details |
| `query.verify` | `Ops::Query.verify` | Verify expected `ai_id`s exist |
| `query.cache_stats` | `AI_ID.stats` | Cache statistics |
| `query.attr.get` | `Ops::Attr.get` | Read key or full attribute dictionary |
| `query.attr.list` | `Ops::Attr.list` | List attribute dictionary names on an entity |
| `query.attr.find` | `Ops::Attr.find` | Search entities by attribute predicate |
| `ops.attr.set` | `Ops::Attr.set` | Write one attribute key |
| `ops.attr.set_bulk` | `Ops::Attr.set_bulk` | Atomic bulk attribute write |

### Captures, Live View, View Control & Animation (21)
| Method | Handler | Description |
|---|---|---|
| `view.capture` | `Ops::Capture.take` | Single screenshot (with optional target/isolate/style) |
| `view.capture_canonical` | `Ops::Capture.canonical` | All 6 canonical views |
| `view.walkthrough` | `Ops::Animation.walkthrough` | Multi-frame animation (`orbit`, `flythrough`, `cinematic`) |
| `view.snapshot` | `Ops::Stream.snapshot` | Inline base64 JPEG snapshot |
| `view.stream.start` | `StreamServer#start` | Start HTTP MJPEG server |
| `view.stream.stop` | `StreamServer#stop` | Stop HTTP MJPEG server |
| `view.stream.status` | `StreamServer` / `Ops::Stream.status` | Stream status |
| `view.stream.configure` | `Ops::Stream.configure` | Configure width/height/quality/cache_ms/source |
| `view.orbit` | `Ops::ViewControl.orbit` | Orbit camera |
| `view.zoom` | `Ops::ViewControl.zoom` | Zoom camera by factor |
| `view.zoom_extents` | `Ops::ViewControl.zoom_extents` | Zoom to fit all visible geometry |
| `view.zoom_selection` | `Ops::ViewControl.zoom_selection` | Zoom to current selection |
| `view.pan` | `Ops::ViewControl.pan` | Pan camera |
| `view.set_camera` | `Ops::ViewControl.set_camera` | Set camera directly |
| `view.get_camera` | `Ops::ViewControl.get_camera` | Read camera state |
| `view.isolate` | `Ops::ViewControl.isolate` | Hide all other root entities |
| `view.unisolate` | `Ops::ViewControl.unisolate` | Unhide hidden root entities |
| `selection.select` | `Ops::ViewControl.select` | Add/replace/toggle selection |
| `selection.deselect` | `Ops::ViewControl.deselect` | Remove from selection |
| `selection.clear` | `Ops::ViewControl.clear_selection` | Clear selection |
| `selection.info` | `Ops::ViewControl.selection_info` | List selected entities |

## Entity Lifecycle

```
Create (e.g. ops.wall.create)
  → ai_id stored in SketchUp attribute dictionary ("su_mcp_bridge")
  → AI_ID cache updated
  → Entity tracked with type and reconstruction spec (e.g. wall_spec)

Modify (ops.wall.modify)
  → Old wall group erased and evicted from cache
  → New wall created with same ai_id
  → Caller re-cuts openings on the rebuilt wall (ops.opening.modify re-cuts automatically)

Delete (ops.delete / ops.wall.delete / ...)
  → Entity erased from model
  → AI_ID cache evicted

Verify (query.verify)
  → Compares expected ai_ids vs active entities and stored openings_spec
  → Reports found, missing, and orphans
```

## Wall Joining Algorithm (`core/geometry.py`)

1. **Endpoint extraction**: Each wall contributes 2 endpoints.
2. **Junction classification**: Coincident endpoints (within 1 mm) are grouped and classified as `end`, `L`, `T`, or `cross`.
3. **Through-wall selection**: Longest wall at each junction is kept as the through wall.
4. **Pullback calculation**: Abutting walls are pulled back by `(thickness / 2) / sin(θ)`.
5. **Acute angle clamping**: Angles `< 30°` are clamped to avoid extreme pullbacks (`< 10°` uses `thickness / 2`; `10°–30°` caps at `1.5 × thickness`).
6. **Max pullback**: Never exceeds 90% of wall length.

## Clash Detection (`core/live_check.py`, `core/file_check.py`)

`detect_clashes` and `file_check` are one check. The live one asks the plugin for a copy of the open model (`lifecycle.save_copy`, which leaves the path, the title and the modified state alone), reads the copy with OpenSKP and deletes it.

1. Collect all visible objects, whether SAIE made them or not: a component up to 5 m wide with all its parts, or else a single body.
2. Find the pairs whose boxes meet, then compare cross-sections of the real solids.
3. Report overlaps deeper than `tolerance_mm`, groups of objects that touch nothing which leads to the rest, and walls that hover.
4. The status is `ok` only when everything was checked and nothing was found.
