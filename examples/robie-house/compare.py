"""Lay the model over the scanned drawings and measure the fit, without SketchUp.

python examples/robie-house/compare.py robie-house-habs-il-1005-sheets-1-14.pdf
python examples/robie-house/compare.py <pdf> --only main-floor --pictures out
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from su_mcp_bridge.core.drawing_compare import drawing_compare

HERE = Path(__file__).parent
# Drawn differently on the sheets, or not drawn at all.
HIDDEN = ["Glass pattern", "Furniture", "Lamps", "Grilles", "Surroundings"]


def main() -> None:
    """Compare the model with every calibrated drawing and print one line for each."""
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("pdf", help="sheets 1 to 14 as PDF, see README.md")
    parser.add_argument("--only", help="one drawing, for example main-floor")
    parser.add_argument("--pictures", type=Path, help="folder for the overlay pictures")
    args = parser.parse_args()

    drawings = json.loads((HERE / "calibrations.json").read_text(encoding="utf-8"))
    if args.only and args.only not in drawings:
        parser.error(f"--only takes one of: {', '.join(drawings)}")
    if args.pictures:
        args.pictures.mkdir(parents=True, exist_ok=True)

    print(f"{'drawing':20}{'within 50 mm':>14}{'by chance':>12}")
    for name, drawing in drawings.items():
        if args.only not in (None, name):
            continue
        is_plan = drawing["cut_mm"] is not None
        result = drawing_compare(
            args.pdf,
            str(HERE / "robie-house.skp"),
            {"points": drawing["points"]},
            page=drawing["page"],
            view=drawing["view"],
            cut_mm=drawing["cut_mm"],
            region=drawing["region"],
            good_mm=50,
            # The plans draw the doors open, the model has them closed.
            hide_tags=[*HIDDEN, "Doors"] if is_plan else HIDDEN,
            out_path=str(args.pictures / f"{name}.png") if args.pictures else None,
        )
        if result.get("error"):
            raise SystemExit(f"{name}: {result['error']}")
        fit, chance = result["within_mm_percent"]["50"], result["by_chance_percent"]["50"]
        print(f"{name:20}{fit:>12.0f} %{chance:>10.0f} %", flush=True)


if __name__ == "__main__":
    main()
