# Roadmap

The one list of work that is planned for SAIE. What SAIE cannot do today is in [LIMITATIONS.md](LIMITATIONS.md); what is done is in the [CHANGELOG](../CHANGELOG.md). Remove a line here when its pull request is merged.

## To test again in SketchUp 2025

These were fixed or reported, but have not been tried in a real SketchUp since. Until then they are not called fixed.

- `generate_frame` in `cut_opening` and `cut_openings`: the frame stands in the hole, on walls in every direction.
- `clear_model` on a very large model. During early development SketchUp froze or the connection broke. Until it is tested, start a new model instead.
- `saie undo` on the command line. (The tool `undo` was tested on 26 December 2026.)

Tested on 26 December 2026 ([#53](https://github.com/iamahsanmehmood/saie/pull/53)): walls in both directions, on both axes and diagonal, doors and windows, several openings in one wall, changing and deleting an opening, one undo step per command, and saving.

## New abilities, in this order

1. **The strong builder inside SketchUp.** One live tool that takes the same plan as `file_build` and puts the result into the open model as one undo step: editable, with names and tags, and able to replace its earlier version.
2. **Change an existing `.skp`** into a new file: move, delete, rename, and change material and tag, with the proof from `file_compare`.
3. **Does the frame fit the building?** Compare a framing model with the walls and openings that it belongs to.
4. **A faster `file_check`** on large models, without losing a finding.
5. **One command for live tests** in SketchUp 2025, with a report and pictures, so that a claim about the live mode can be tried again at any time.

## Release

- **1.0.0**, the first published version. The steps are in [PUBLISHING.md](PUBLISHING.md).
