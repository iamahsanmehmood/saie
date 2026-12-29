# Roadmap

The one list of work that is planned for SAIE. What SAIE cannot do today is in [LIMITATIONS.md](LIMITATIONS.md); what is done is in the [CHANGELOG](../CHANGELOG.md). Remove a line here when its pull request is merged.

## Tested in SketchUp 2025

A claim about the live mode is called tested only when it is listed here.

29 December 2026: `new_file`, `open_file`, `saie new`, `saie open`, `saie sketchup stop` and `restart` with unsaved changes, with and without `discard_changes`.

29 December 2026: `cut_openings` with door and window frames on walls in five directions (every frame fills its hole, measured in the saved file), `saie undo` on the command line, and `build_live` (a house with stair, railing and roof window; replacing it after it was moved, copied, changed by hand, saved and opened again).

26 December 2026 ([#53](https://github.com/iamahsanmehmood/saie/pull/53)): walls in both directions, on both axes and diagonal, doors and windows, several openings in one wall, changing and deleting an opening, one undo step per command, and saving.

## Known faults

- When the open model has unused materials or tags, SketchUp asks "Purge Unused?" as `save_file` and `save_as` save it, and the command does not answer before somebody has.

## New abilities, in this order

1. **Does the frame fit the building?** Compare a framing model with the walls and openings that it belongs to.
2. **A faster `file_check`** on large models, without losing a finding.
3. **One command for live tests** in SketchUp 2025, with a report and pictures, so that a claim about the live mode can be tried again at any time.

## Needed from OpenSKP

- **A public function to change placed parts** in a SketchUp 2021+ file: name, place, material and tag, and deleting a part together with its place in the drawing order, in scenes that hide it and in glue pairs. `file_edit` does this now with parts of OpenSKP that are not meant for others (`_vff_writer.tlv`, `scrub`), so a new OpenSKP version can break it.
- **The real id of Layer0.** `layers_by_id` lists it under 1 even when the file has another id for it. A file that refers to an id that is not there is refused by SketchUp as "Unexpected file format".

## Release

- **1.0.0**, the first published version. The steps are in [PUBLISHING.md](PUBLISHING.md).
