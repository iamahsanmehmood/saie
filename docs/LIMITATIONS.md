# Limitations

What SAIE cannot do today, and what to do instead. Work that is planned is in [ROADMAP.md](ROADMAP.md), and what was fixed is in the [CHANGELOG](../CHANGELOG.md).

## Live in SketchUp

- **Tested with SketchUp 2025 on Windows.** SketchUp 2024, SketchUp 2026 and the Mac have not been tested.
- **SketchUp can wait for an answer in a window of its own**, for example "Purge Unused?" when it saves a model with unused parts. SAIE cannot see or close that window, so a command seems to hang. Look at SketchUp, answer it, and read the model again before you repeat the command.
- **Openings that an older plugin cut cannot be changed or deleted.** The wall has no usable record of them. `modify_opening` says so and leaves the wall alone.
- **An opening needs a wall that is a closed solid.** Otherwise SketchUp cannot cut it, the reply is `Boolean subtract returned nil`, and the wall stays as it was. For several openings in one wall use `cut_openings`, which cuts once.
- **The simple live tools make simple shapes:** walls, openings, slabs, roofs and primitives. For stairs, railings, rounded walls and roofs with roof windows use `build_live`, which takes a whole `file_build` plan. Its scenes are left out, and it does not notice when a material got another colour by hand.
- **Built-in doors and windows are kept by name and size.** Once `Door 900 x 2100 x 40` is in the model, SketchUp uses it again, also when a newer SAIE would draw it better. Purge unused components to get the new one.
- **One program at a time.** While one MCP client or `saie` command is connected to SketchUp, a second one gets no answer.
- **Only on Windows:** `saie sketchup start|stop|restart` and `source="window"` in the live view. On a Mac the live view uses `source="view"` by itself.
- **No password on the bridge.** `[security].auth_token` in `saie.toml` has no effect yet. Both servers listen on `127.0.0.1` only, so other computers cannot reach them, but every program on this computer can.

## With files

- **`file_build` writes a new file.** To change a few parts of an existing one, use `file_edit`.
- **`file_edit` changes whole parts, not shapes.** It works on groups and components in files of SketchUp 2021 and later. It cannot push a wall longer, change loose faces, or bring in a new material, tag or component. A part with a text or dimension attached can be moved but not deleted. Do these in SketchUp.
- **`file_check` compares closed solids.** Bodies that are not closed are not checked for overlaps, and parts of one component are not checked against each other. The reply says how many were left out.
- **`file_walk` walks stairs and the lines that you give it.** It does not find the rooms by itself.
- **`frame_check` compares shapes, not strength.** It sees openings only where the wall is cut, and walls only as closed solids between 40 and 700 mm thick. A wall of brick or concrete needs no frame: leave its tag out with `ignore_tags`.
- **`check_*` compares sizes with published tables.** It does not calculate strength, and it does not replace an engineer or a building permit.
- **`file_view` draws a clear picture, not a photo.** For that, export a `glb` and render it in another program.

## The agent on the command line

- `saie agent` works only with SketchUp open, and it knows the live tools only, not the `file_*` tools. An MCP client gets both.
