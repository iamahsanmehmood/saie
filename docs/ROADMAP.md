# Roadmap

The one list of work that is planned for SAIE. What SAIE cannot do today is in [LIMITATIONS.md](LIMITATIONS.md); what is done is in the [CHANGELOG](../CHANGELOG.md). Remove a line here when its pull request is merged.

## Tested in SketchUp 2025

A claim about the live mode is called tested only when it is listed here.

29 December 2026: `new_file`, `open_file`, `saie new`, `saie open`, `saie sketchup stop` and `restart` with unsaved changes, with and without `discard_changes`.

29 December 2026: `cut_openings` with door and window frames on walls in five directions (every frame fills its hole, measured in the saved file), and `saie undo` on the command line.

26 December 2026 ([#53](https://github.com/iamahsanmehmood/saie/pull/53)): walls in both directions, on both axes and diagonal, doors and windows, several openings in one wall, changing and deleting an opening, one undo step per command, and saving.

## Known faults

- When the open model has unused materials or tags, SketchUp asks "Purge Unused?" as `save_file` and `save_as` save it, and the command does not answer before somebody has.

## New abilities, in this order

1. **The strong builder inside SketchUp.** One live tool that takes the same plan as `file_build` and puts the result into the open model as one undo step: editable, with names and tags, and able to replace its earlier version.
2. **Change an existing `.skp`** into a new file: move, delete, rename, and change material and tag, with the proof from `file_compare`.
3. **Does the frame fit the building?** Compare a framing model with the walls and openings that it belongs to.
4. **A faster `file_check`** on large models, without losing a finding.
5. **One command for live tests** in SketchUp 2025, with a report and pictures, so that a claim about the live mode can be tried again at any time.

## Release

- **1.0.0**, the first published version. The steps are in [PUBLISHING.md](PUBLISHING.md).
