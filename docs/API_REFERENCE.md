# API Reference — JSON-RPC 2.0 Methods

Reference for all **67** JSON-RPC 2.0 methods registered in `ruby_plugin/su_mcp_bridge/main.rb`.

- **Transport:** WebSocket `ws://127.0.0.1:9876` (port fallback `9876..9885`, written to `~/.su_mcp_port`)
- **Protocol:** JSON-RPC 2.0 (`PROTOCOL_VERSION = 2`, `PLUGIN_VERSION = "1.0.0"`)

## Request Envelope

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "protocol_version": 2,
  "method": "ops.wall.create",
  "params": {
    "ai_id": "W1",
    "centerline": [[0, 0], [5000, 0]],
    "thickness_mm": 200,
    "height_mm": 2800
  }
}
```

**`protocol_version`** counts up when a command changes its meaning, for example its units. The plugin runs a command only when the number is the same as its own; otherwise it answers with error `-32005` and the way to update, and the model stays as it is. `ping` and `hello` work with any number. The Python package compares the number with `hello` on every new connection, before it sends anything else.

| Protocol | What changed |
|---|---|
| `"1.0"` | First version. Some tools used inches. |
| `2` | Millimetres everywhere. |

## Response Envelope

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "result": {
    "ai_id": "W1",
    "guid": "...",
    "status": "created",
    "bounds": { "min": [0, -100, 0], "max": [5000, 100, 2800] }
  }
}
```

> **Error convention:** Recoverable domain errors (missing entity, invalid params, disabled raw Ruby) are returned inside `result` as `{"error": "..."}`. Protocol errors (JSON parse error, unknown method, unhandled Ruby exception) use the JSON-RPC `error` object (`code`, `message`, optional `data`).

---

## System Methods (2)

| Method | Params | Returns |
|---|---|---|
| `ping` | — | `{pong, time, plugin_version}` |
| `hello` | `client_version?` | `{protocol_version, plugin_version, capabilities[]}` |

## Wall & Opening Methods (7)

| Method | Params | Returns |
|---|---|---|
| `ops.wall.create` | `ai_id?, centerline, thickness_mm, height_mm, level?, tags?` | `{ai_id, guid, status, bounds}` |
| `ops.wall.modify` | `ai_id, centerline, thickness_mm, height_mm, level?, tags?` | `{ai_id, guid, status, bounds}` |
| `ops.wall.delete` | `ai_id` | `{ai_id, status}` |
| `ops.opening.cut` | `ai_id?, wall_id, offset_mm, width_mm, height_mm, sill_mm?, generate_frame?, tags?` | `{ai_id, wall_id, result_guid, status}` |
| `ops.opening.batch_cut` | `wall_id, openings[], tags?` | `{wall_id, openings[], status, count}` |
| `ops.opening.modify` | `ai_id, wall_id?, offset_mm?, width_mm?, height_mm?, sill_mm?` | `{ai_id, wall_id, status}` |
| `ops.opening.delete` | `ai_id, wall_id?` | `{ai_id, wall_id, status}` |

## Slabs, Roofs, Primitives & Dimensions (6)

| Method | Params | Returns |
|---|---|---|
| `ops.slab.create` | `ai_id?, polygon, thickness_mm?, base_z_mm?, top_or_bottom?, tags?` | `{ai_id, guid, status}` |
| `ops.slab.delete` | `ai_id` | `{ai_id, status}` |
| `ops.roof.create` | `ai_id?, footprint, kind?, pitch_deg?, ridge_height_mm?, eave_overhang_mm?, base_z_mm?, tags?` | `{ai_id, guid, kind, status}` |
| `ops.roof.delete` | `ai_id` | `{ai_id, status}` |
| `ops.primitive.create` | `ai_id?, kind, dimensions, transform?, text?, tags?` | `{ai_id, guid, kind, status}` |
| `ops.dimension.create` | `ai_id?, start_pt, end_pt, offset_vector?` *(all in mm)* | `{ai_id, entity_id, status}` |

## Components, Materials & Layers (8)

| Method | Params | Returns |
|---|---|---|
| `ops.component.place` | `ai_id?, position_mm?, recipe?, definition_path?, rotation_deg?, scale?, width_mm?, height_mm?, thickness_mm?, attached_to?, tags?` | `{ai_id, guid, definition, status}` |
| `ops.component.delete` | `ai_id` | `{ai_id, status}` |
| `ops.live_build.put` | `name, path, position_mm?, rotation_deg?, replace_changed?` | `{status, name, copies, definition, renamed_materials?}` |
| `ops.material.upsert` | `id, color_hex, alpha?` | `{id, status, rgb}` |
| `ops.material.assign` | `material_id, target_ids[]` | `{applied[], missing[], status}` |
| `ops.layer.upsert` | `id (or name), color?, visible?` | `{id, status}` |
| `ops.layer.assign` | `layer_id, target_ids[]` | `{applied[], status}` |
| `ops.delete` | `ai_id` | `{ai_id, status}` |
| `ops.set_material` | `ai_id, color_hex` *(legacy helper)* | `{ai_id, material, status}` |

## Batch, Clear, Undo & Raw Execution (4)

| Method | Params | Returns |
|---|---|---|
| `ops.batch` | `ops[], mode? ("atomic" \| "best_effort")` | `result[]` |
| `ops.clear_model` | — | `{status}` |
| `ops.undo` | — | `{status}` *(calls `Sketchup.undo`)* |
| `ops.execute_ruby` | `code` *(opt-in: disabled by default via `enable_raw_ruby_exec = false`)* | `{success, result}` or `{success: false, error}` |

## Lifecycle Methods (7)

| Method | Params | Returns |
|---|---|---|
| `lifecycle.save` | `path?` | `{status, path}` |
| `lifecycle.save_as` | `path` | `{status, path}` |
| `lifecycle.save_copy` | `path` | `{status, path}` *(writes a copy via `model.save_copy` without changing the active document path, title, or modified state)* |
| `lifecycle.new` | `discard_changes?` | `{status}`, or `{status: "unsaved_changes", path, error}` and nothing done |
| `lifecycle.open` | `path`, `discard_changes?` | `{status, path}`, with `unsaved_changes` when it is `already_open`; refused like `lifecycle.new` |
| `lifecycle.close` | `discard_changes?` | `{status}`; refused like `lifecycle.new` |
| `lifecycle.model_info` | — | `{title, path, modified, description, geo_location, units, entity_count, component_definitions, materials_count, layers_count}` |

## Query & Attribute DB Methods (12)

| Method | Params | Returns |
|---|---|---|
| `query.scene_summary` | — | `{title, modified, bounds, ai_entity_counts, ai_entity_total, raw_entity_count, layer_names, material_names}` |
| `query.export_json` | — | `{entities[], total, type_counts}` |
| `query.deep_scan` | `limit?, offset?, include_attrs?, type_filter?` | `{definitions[], entities[], summary{}, page{}}` |
| `query.entity` | `ai_id` | `{ai_id, guid, type, layer, bounds, wall_spec, openings_spec, roof_spec, component_spec}` |
| `query.verify` | `expected_ids[]` | `{found[], missing[], orphans[], divergences, status}` |
| `query.cache_stats` | — | `{total_tracked, purged_orphans, ...}` |
| `query.attr.get` | `ai_id, dict_name, key?` | `{ai_id, dict_name, key?, value? \| data?}` |
| `query.attr.list` | `ai_id` | `{ai_id, dictionaries[]}` |
| `query.attr.find` | `dict_name, key, value?, type?, limit?, depth?` | `{matches[], count, limit_applied}` |
| `ops.attr.set` | `ai_id, dict_name, key, value` | `{ai_id, dict_name, key, value, status}` |
| `ops.attr.set_bulk` | `operations[]` | `{results[], count, status}` |

## Captures, Live View, View Control & Animation (21)

| Method | Params | Returns |
|---|---|---|
| `view.capture` | `preset?, resolution?, width?, height?, style?, save_dir?, entity_id?, ai_id?, name?, isolate?, annotated?` | `{preset, path, scene_at_view, width, height, resolution, status}` |
| `view.capture_canonical` | `resolution?, width?, height?, save_dir?` | `{captures[], save_dir, status}` |
| `view.walkthrough` | `preset?, frames?, fps?, resolution?, save_dir?, orbit_height_mm?, start_pt?, end_pt?` | `{preset, frames, fps, save_dir, mp4, resolution, status}` |
| `view.snapshot` | `width?, height?, quality?, source?, force?` | `{image_base64, mime, width, height, source, bytes, timestamp}` |
| `view.stream.start` | `fps?` | `{status, port, url, stream_url, fps}` |
| `view.stream.stop` | — | `{status, port?}` |
| `view.stream.status` | — | `{running, port, url?, stream_url?, fps?, clients?, width, height, quality, cache_ms, source, win_capture_available, last_frame_bytes, last_frame_age_ms}` |
| `view.stream.configure` | `width?, height?, quality?, cache_ms?, source?` | `Ops::Stream.status` dict |
| `view.orbit` | `horizontal?, vertical?` | `{status, eye, target}` |
| `view.zoom` | `factor?` | `{status, factor}` |
| `view.zoom_extents` | — | `{status}` |
| `view.zoom_selection` | — | `{status, count}` |
| `view.pan` | `dx?, dy?, dz?` *(mm)* | `{status, delta}` |
| `view.set_camera` | `eye?, target?, up?, perspective?, fov?` *(points in mm)* | `{status, eye, target, up}` |
| `view.get_camera` | — | `{eye, target, up, perspective, fov}` *(points in mm)* |
| `view.isolate` | `ai_id?, ai_ids?, persistent_id?, persistent_ids?, name?` | `{status, isolated, hidden_count}` |
| `view.unisolate` | — | `{status, shown_count}` |
| `selection.select` | `ai_id?, ai_ids?, persistent_id?, persistent_ids?, name?, mode?` | `{status, mode, count}` |
| `selection.deselect` | `ai_id?, ai_ids?, persistent_id?, persistent_ids?` | `{status, count}` |
| `selection.clear` | — | `{status, count}` |
| `selection.info` | — | `{count, items[]}` |

---

## Protocol Error Codes (`envelope.rb`)

| Code | Constant | Meaning |
|---|---|---|
| `-32700` | `PARSE_ERROR` | JSON parse failure |
| `-32600` | `INVALID_REQUEST` | Malformed JSON-RPC envelope |
| `-32601` | `METHOD_NOT_FOUND` | No handler registered for `method` |
| `-32602` | `INVALID_PARAMS` | Invalid params |
| `-32603` | `INTERNAL_ERROR` | Unhandled Ruby exception |
| `-32000`..`-32004` | `APP_ERROR`..`BUSY` | Reserved application error constants |
