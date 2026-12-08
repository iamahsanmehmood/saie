# SAIE Pipeline Limitations & Known Issues

This document tracks known limitations and caveats observed in the current Beta release of SAIE on SketchUp 2025.

### 1. SketchUp Version Coverage
SAIE was developed and tested on **SketchUp 2025**. **SketchUp 2026 has not been tested yet** (and SketchUp 2024 is untested).

### 2. Model Clearing Crashes (`ops.clear_model`)
Sending `ops.clear_model` (`clear_model` / `saie clear`) over the WebSocket connection when the model is very large or complex can occasionally cause SketchUp to freeze or drop the connection (`[WinError 10054] An existing connection was forcibly closed`).
**Workaround:** Avoid programmatic clearing on very heavy scenes; start from a clean model or restart SketchUp manually (on Windows, `saie sketchup restart` is also available).

### 3. Component Definition Caching
SketchUp caches `ComponentDefinition` objects by name. If a component recipe is created with the *same name* but *different geometry*, SketchUp reuses the cached definition.
**Mitigation:** Built-in recipes in `ops/component.rb` encode dimensions and a version prefix (`AI_RECIPE_V3_<recipe>_<w>x<h>x<t>`) in the definition name.

### 4. ~~Lack of Native "Glue-to-Face" over API~~ (Mitigated in `ops.opening.cut`)
Previously, cutting a hole via `ops.opening.cut` and placing a separate frame via `ops.component.place` caused coordinate misalignment.
`ops.opening.cut` and `ops.opening.batch_cut` now accept an optional `generate_frame` parameter (`"door"` or `"window"`), building the frame in the wall's own local coordinate transform. *(Note: the MCP `cut_opening` tool does not expose `generate_frame` yet; pass it via `batch_operations` or raw JSON-RPC if needed.)*

### 5. WebSocket Port Discovery Across Multiple Instances
If multiple SketchUp instances are open (or a previous instance exited abnormally), `WSTransport` falls back across `9876..9885` and writes the last bound port to `~/.su_mcp_port`. `saie-mcp` defaults to `SKETCHUP_PORT=9876`, which may differ from `~/.su_mcp_port`.
**Workaround:** Set `SKETCHUP_PORT=<port>` explicitly (or pass `port=<port>` to `SketchUpWSClient`) and close orphaned SketchUp instances.

### 6. Sequential Boolean Subtract Reliability (Known SketchUp Limitation)
SketchUp's `group.subtract(other_group)` boolean operation requires clean manifold solids. After the first boolean subtract modifies a wall group, subsequent sequential `ops.opening.cut` calls on the **same wall** may produce:
- Silent failures (no hole is cut)
- Corrupted geometry (torn faces, non-manifold edges)
- `"Boolean subtract returned nil"` errors

**Current Status:** A single opening cut on a wall works reliably; multiple sequential cuts on the same wall degrade progressively. `ops/opening.rb` includes an `ops.opening.batch_cut` RPC handler that combines multiple cutters into a single subtract, though the `cut_opening` MCP tool still cuts one opening at a time.

### 7. Platform-Specific Helpers & Minor CLI Gaps
- **`saie sketchup start|stop|restart`** (`core/lifecycle.py`) uses Windows `winreg` and is Windows-only.
- **`source="window"` live capture** (`ops/win_capture.rb`) uses Win32 `user32.dll` / `gdi32.dll` and is Windows-only; on macOS, `Ops::Stream` automatically falls back to `source="view"` (`view.write_image`).
- **`saie undo`** (`cli/sb.py`) currently sends RPC method `"eval"`, which is not registered in `ruby_plugin/su_mcp_bridge/main.rb`.
- **`[security].auth_token`** in `saie.toml` is reserved and not enforced yet; both Ruby servers bind `127.0.0.1` only.
