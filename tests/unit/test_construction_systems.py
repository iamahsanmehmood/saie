"""tests/unit/test_construction_systems.py — Tests for rule tables and offline check_* tools.

Covers:
1. Rule table schema & provenance audit across every ``rules/*.json`` file (every row
   must cite a verified public standard, edition, and section; zero unsourced numbers).
2. Passing and failing ``.skp`` framing models (LGS wall, eval LGS wall panel,
   timber wall with short and >3000 mm openings, multi-wall L-corner, timber floor,
   LGS roof, and mirrored instances) created with OpenSKP / ``file_build``.
3. Error handling for missing, non-``.skp``, damaged files, and invalid parameters.
4. Real offline MCP stdio invocation (dead ``SKETCHUP_PORT``) and CLI ``saie check``
   subcommands.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import pathlib
import socket
import subprocess
import sys
from typing import Any

import openskp
import pytest

from su_mcp_bridge.core.construction_checks import (
    REQUIRED_RULE_FIELDS,
    check_concrete_elements,
    check_framing_members,
    check_masonry_elements,
    check_opening_clearances,
    check_rules_list,
    check_stud_spacing,
    get_rules_dir,
    load_rule_tables,
)
from su_mcp_bridge.core.file_mode import file_build

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]


def _unused_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _box_faces(dx: float, dy: float, dz: float) -> list[dict[str, Any]]:
    return [
        {"points": [[0.0, 0.0, 0.0], [0.0, dy, 0.0], [dx, dy, 0.0], [dx, 0.0, 0.0]]},
        {"points": [[0.0, 0.0, dz], [dx, 0.0, dz], [dx, dy, dz], [0.0, dy, dz]]},
        {"points": [[0.0, 0.0, 0.0], [dx, 0.0, 0.0], [dx, 0.0, dz], [0.0, 0.0, dz]]},
        {"points": [[0.0, dy, 0.0], [0.0, dy, dz], [dx, dy, dz], [dx, dy, 0.0]]},
        {"points": [[0.0, 0.0, 0.0], [0.0, 0.0, dz], [0.0, dy, dz], [0.0, dy, 0.0]]},
        {"points": [[dx, 0.0, 0.0], [dx, dy, 0.0], [dx, dy, dz], [dx, 0.0, dz]]},
    ]


def _build_plan_skp(plan: dict[str, Any], out_path: pathlib.Path) -> pathlib.Path:
    res = file_build(plan, str(out_path), overwrite=True)
    assert "error" not in res, f"file_build failed: {res}"
    return out_path


def _assert_all_warnings_sourced(warnings: list[dict[str, Any]]) -> None:
    for w in warnings:
        assert w["severity"] == "warning"
        assert isinstance(w["rule_id"], str) and w["rule_id"]
        assert isinstance(w["source"], str) and w["source"]
        assert isinstance(w["edition"], str) and w["edition"]
        assert isinstance(w["section"], str) and w["section"]
        assert isinstance(w["message"], str) and w["message"]


# ---------------------------------------------------------------------------
# 1. Rule table schema, provenance & check_rules_list
# ---------------------------------------------------------------------------


def test_rule_tables_exist_and_every_row_has_public_source():
    rules_dir = get_rules_dir()
    assert rules_dir == REPO_ROOT / "rules"

    rules, tables = load_rule_tables(rules_dir)
    assert set(tables) == {
        "concrete.json",
        "lgs_framing.json",
        "masonry.json",
        "openings_and_clearances.json",
        "timber_framing.json",
    }
    assert len(rules) >= 50

    allowed_sources = (
        "AISI S230",
        "AISI S240",
        "HUD",
        "CMHC",
        "ICC — 2021 International Residential Code",
        "UK Building Regulations — Approved Document A",
        "ABCB — National Construction Code (NCC) 2022",
    )
    paid_standards = ("ACI 318", "ACI 332", "TMS 402", "AS 3600", "AS 3700", "AS 2870", "CSA A23.3")
    seen_ids: set[str] = set()
    for row in rules:
        for field in REQUIRED_RULE_FIELDS:
            assert field in row, f"Row missing {field}: {row}"
        assert row["rule_id"] not in seen_ids
        seen_ids.add(row["rule_id"])
        assert isinstance(row["value"], (int, float)) and math.isfinite(row["value"])
        assert any(row["source"].startswith(prefix) for prefix in allowed_sources), (
            f"Unexpected source on {row['rule_id']}: {row['source']!r}"
        )
        for paid in paid_standards:
            assert paid not in row["source"], f"Paid standard cited on {row['rule_id']}"
        assert row.get("url", "").startswith("https://")


def test_check_rules_list_filters_and_errors():
    all_res = check_rules_list()
    assert all_res["status"] == "ok"
    assert all_res["returned"] == all_res["total_rules"]
    assert all_res["returned"] >= 50

    lgs_wall = check_rules_list(system="lgs_wall", category="spacing")
    assert lgs_wall["status"] == "ok"
    assert [r["rule_id"] for r in lgs_wall["rules"]] == ["LGS-WALL-SPACING-MAX"]

    timber_bearing = check_rules_list(system="timber", category="bearing")
    assert timber_bearing["status"] == "ok"
    ids = {r["rule_id"] for r in timber_bearing["rules"]}
    assert "TIMBER-FLOOR-JOIST-BEARING-MIN" in ids
    assert "OPENING-TIMBER-LINTEL-BEARING-SHORT" in ids
    assert "OPENING-TIMBER-LINTEL-BEARING-LONG" in ids

    conc = check_rules_list(system="concrete")
    assert conc["status"] == "ok" and conc["returned"] >= 14
    assert all(r["material_system"] == "concrete" for r in conc["rules"])

    mas = check_rules_list(system="masonry", category="ratio")
    assert mas["status"] == "ok" and mas["returned"] == 3

    bad_sys = check_rules_list(system="adobe")
    assert "error" in bad_sys
    bad_cat = check_rules_list(category="fire")
    assert "error" in bad_cat


# ---------------------------------------------------------------------------
# 2. Valid LGS wall, eval LGS panel, valid Timber wall & multi-wall room
# ---------------------------------------------------------------------------


def _valid_lgs_wall_plan() -> dict[str, Any]:
    """4200 x 90 x 2700 mm AISI-compliant LGS wall with door + window (45 x 90 mm studs)."""
    return {
        "units": "mm",
        "format": "vff",
        "tags": [
            {"name": "Tracks"},
            {"name": "Studs"},
            {"name": "Headers_Sills"},
            {"name": "Cripples"},
            {"name": "Noggins"},
        ],
        "definitions": [
            {"name": "Track_4200", "faces": _box_faces(4200.0, 90.0, 40.0)},
            {"name": "Stud_Full_45x90", "faces": _box_faces(45.0, 90.0, 2620.0)},
            {"name": "Stud_Jack_45x90", "faces": _box_faces(45.0, 90.0, 2060.0)},
            {"name": "Header_Door_990", "faces": _box_faces(990.0, 90.0, 140.0)},
            {"name": "Header_Win_1290", "faces": _box_faces(1290.0, 90.0, 140.0)},
            {"name": "Sill_Win_1200", "faces": _box_faces(1200.0, 90.0, 40.0)},
            {"name": "Cripple_Head", "faces": _box_faces(45.0, 90.0, 420.0)},
            {"name": "Cripple_Sill", "faces": _box_faces(45.0, 90.0, 820.0)},
            {"name": "Noggin_510", "faces": _box_faces(510.0, 90.0, 40.0)},
        ],
        "instances": [
            {
                "definition": "Track_4200",
                "name": "TopTrack",
                "translation": [0, 0, 2660],
                "tag": "Tracks",
            },
            # Regular left bay: X=0..600 (c/c 600 mm)
            {
                "definition": "Stud_Full_45x90",
                "name": "Stud_End_L",
                "translation": [0, 0, 40],
                "tag": "Studs",
            },
            {
                "definition": "Stud_Full_45x90",
                "name": "King_Door_L",
                "translation": [555, 0, 40],
                "tag": "Studs",
            },
            {
                "definition": "Stud_Jack_45x90",
                "name": "Jack_Door_L",
                "translation": [600, 0, 40],
                "tag": "Studs",
            },
            # Door opening clear span X=[645, 1545] (900 mm), Z=[0, 2100]
            {
                "definition": "Stud_Jack_45x90",
                "name": "Jack_Door_R",
                "translation": [1545, 0, 40],
                "tag": "Studs",
            },
            {
                "definition": "Stud_Full_45x90",
                "name": "King_Door_R",
                "translation": [1590, 0, 40],
                "tag": "Studs",
            },
            {
                "definition": "Header_Door_990",
                "name": "Header_Door",
                "translation": [600, 0, 2100],
                "tag": "Headers_Sills",
            },
            {
                "definition": "Cripple_Head",
                "name": "Cripple_Door_1",
                "translation": [1072.5, 0, 2240],
                "tag": "Cripples",
            },
            # Mid regular bay: King_Door_R (center 1612.5) -> King_Win_L (center 2177.5) = 565 mm <= 609.6
            {
                "definition": "Stud_Full_45x90",
                "name": "King_Win_L",
                "translation": [2155, 0, 40],
                "tag": "Studs",
            },
            {
                "definition": "Stud_Jack_45x90",
                "name": "Jack_Win_L",
                "translation": [2200, 0, 40],
                "tag": "Studs",
            },
            # Window clear span X=[2245, 3445] (1200 mm), Z=[900, 2100]
            {
                "definition": "Stud_Jack_45x90",
                "name": "Jack_Win_R",
                "translation": [3445, 0, 40],
                "tag": "Studs",
            },
            {
                "definition": "Stud_Full_45x90",
                "name": "King_Win_R",
                "translation": [3490, 0, 40],
                "tag": "Studs",
            },
            {
                "definition": "Header_Win_1290",
                "name": "Header_Window",
                "translation": [2200, 0, 2100],
                "tag": "Headers_Sills",
            },
            {
                "definition": "Sill_Win_1200",
                "name": "Sill_Window",
                "translation": [2245, 0, 860],
                "tag": "Headers_Sills",
            },
            {
                "definition": "Cripple_Head",
                "name": "Cripple_Win_H1",
                "translation": [2822.5, 0, 2240],
                "tag": "Cripples",
            },
            {
                "definition": "Cripple_Sill",
                "name": "Cripple_Win_S1",
                "translation": [2822.5, 0, 40],
                "tag": "Cripples",
            },
            # Right bay: King_Win_R (3512.5) -> Stud_End_R (4177.5)? Add field stud at 3840 -> 350 mm & 337.5 mm
            {
                "definition": "Stud_Full_45x90",
                "name": "Stud_Field_R",
                "translation": [3840, 0, 40],
                "tag": "Studs",
            },
            {
                "definition": "Stud_Full_45x90",
                "name": "Stud_End_R",
                "translation": [4155, 0, 40],
                "tag": "Studs",
            },
            # Clean noggin outside openings
            {
                "definition": "Noggin_510",
                "name": "Noggin_Bay_1",
                "translation": [45, 0, 1300],
                "tag": "Noggins",
            },
        ],
    }


def test_valid_lgs_wall_passes_all_checks_with_zero_warnings(tmp_path: pathlib.Path):
    skp = _build_plan_skp(_valid_lgs_wall_plan(), tmp_path / "valid_lgs_wall.skp")

    sp = check_stud_spacing(str(skp), system="lgs_wall")
    assert sp["status"] == "ok", sp
    assert sp["warnings_count"] == 0
    assert sp["walls_analyzed"] == 1
    assert sp["stud_count"] == 11
    bay_types = [b["bay_type"] for b in sp["walls"][0]["bays"]]
    assert "opening_span" in bay_types
    assert "built_up_pair" in bay_types
    assert "regular_bay" in bay_types

    op = check_opening_clearances(str(skp), system="lgs_wall")
    assert op["status"] == "ok", op
    assert op["warnings_count"] == 0
    assert op["openings_checked"] == 2
    for entry in op["openings"]:
        assert entry["support_mode"] == "top_bearing_on_jacks"
        assert entry["left_bearing_mm"] == 45.0
        assert entry["right_bearing_mm"] == 45.0
        assert entry["intruders"] == []

    fm = check_framing_members(str(skp), system="lgs_wall")
    assert fm["status"] == "ok", fm
    assert fm["warnings_count"] == 0
    assert fm["members_checked"] == 11
    assert fm["mirrored_instances"] == []


def test_eval_lgs_wall_panel_reference_plan(tmp_path: pathlib.Path):
    """Existing evals/lgs_wall_panel reference plan passes spacing & opening checks cleanly."""
    plan = json.loads(
        (REPO_ROOT / "evals" / "lgs_wall_panel" / "reference_plan.json").read_text(encoding="utf-8")
    )
    skp = _build_plan_skp(plan, tmp_path / "eval_lgs_panel.skp")

    sp = check_stud_spacing(str(skp), system="lgs_wall")
    assert sp["status"] == "ok", sp
    assert sp["warnings_count"] == 0
    assert sp["stud_count"] == 8

    op = check_opening_clearances(str(skp), system="lgs_wall")
    assert op["status"] == "ok", op
    assert op["warnings_count"] == 0
    assert op["openings_checked"] == 2
    assert all(o["support_mode"] == "between_jamb_clip_or_flange" for o in op["openings"])

    # Metric 40 mm flange vs AISI S230-19 41.3 mm (S162) triggers sourced flange warnings
    fm = check_framing_members(str(skp), system="lgs_wall")
    assert fm["status"] == "warnings"
    assert fm["warnings_count"] == 8
    assert all(w["rule_id"] == "LGS-WALL-STUD-FLANGE-MIN" for w in fm["warnings"])
    _assert_all_warnings_sourced(fm["warnings"])


def _valid_timber_wall_plan() -> dict[str, Any]:
    """Timber wall (38 x 89 mm studs @ 400 mm o.c.) with 900 mm door (38 mm bearing)
    and 3200 mm wide window (>3000 mm, 76 mm doubled jack bearing)."""
    return {
        "units": "mm",
        "format": "vff",
        "tags": [{"name": "Plates"}, {"name": "Studs"}, {"name": "Headers_Sills"}],
        "definitions": [
            {"name": "TopPlate_6400", "faces": _box_faces(6400.0, 89.0, 76.0)},
            {"name": "TimberStud_38x89", "faces": _box_faces(38.0, 89.0, 2400.0)},
            {"name": "TimberJack_38x89", "faces": _box_faces(38.0, 89.0, 2062.0)},
            {"name": "Lintel_Door_976", "faces": _box_faces(976.0, 89.0, 184.0)},
            {"name": "Lintel_Wide_3352", "faces": _box_faces(3352.0, 89.0, 235.0)},
            {"name": "Sill_Wide_3200", "faces": _box_faces(3200.0, 89.0, 38.0)},
        ],
        "instances": [
            {
                "definition": "TopPlate_6400",
                "name": "DoubleTopPlate",
                "translation": [0, 0, 2438],
                "tag": "Plates",
            },
            # Regular bays at 400 mm o.c. before door
            {
                "definition": "TimberStud_38x89",
                "name": "Stud_0",
                "translation": [0, 0, 38],
                "tag": "Studs",
            },
            {
                "definition": "TimberStud_38x89",
                "name": "Stud_400",
                "translation": [400, 0, 38],
                "tag": "Studs",
            },
            {
                "definition": "TimberStud_38x89",
                "name": "King_Door_L",
                "translation": [762, 0, 38],
                "tag": "Studs",
            },
            {
                "definition": "TimberJack_38x89",
                "name": "Jack_Door_L",
                "translation": [800, 0, 38],
                "tag": "Studs",
            },
            # Door span [838, 1738] (900 mm <= 3000 mm -> 38 mm bearing)
            {
                "definition": "TimberJack_38x89",
                "name": "Jack_Door_R",
                "translation": [1738, 0, 38],
                "tag": "Studs",
            },
            {
                "definition": "TimberStud_38x89",
                "name": "King_Door_R",
                "translation": [1776, 0, 38],
                "tag": "Studs",
            },
            {
                "definition": "Lintel_Door_976",
                "name": "Lintel_Door",
                "translation": [800, 0, 2100],
                "tag": "Headers_Sills",
            },
            # Regular bay between door and wide window
            {
                "definition": "TimberStud_38x89",
                "name": "Stud_Mid",
                "translation": [2100, 0, 38],
                "tag": "Studs",
            },
            {
                "definition": "TimberStud_38x89",
                "name": "King_Wide_L",
                "translation": [2386, 0, 38],
                "tag": "Studs",
            },
            {
                "definition": "TimberJack_38x89",
                "name": "Jack_Wide_L1",
                "translation": [2424, 0, 38],
                "tag": "Studs",
            },
            {
                "definition": "TimberJack_38x89",
                "name": "Jack_Wide_L2",
                "translation": [2462, 0, 38],
                "tag": "Studs",
            },
            # Wide window clear span [2500, 5700] (3200 mm > 3000 mm -> 76 mm bearing)
            {
                "definition": "TimberJack_38x89",
                "name": "Jack_Wide_R1",
                "translation": [5700, 0, 38],
                "tag": "Studs",
            },
            {
                "definition": "TimberJack_38x89",
                "name": "Jack_Wide_R2",
                "translation": [5738, 0, 38],
                "tag": "Studs",
            },
            {
                "definition": "TimberStud_38x89",
                "name": "King_Wide_R",
                "translation": [5776, 0, 38],
                "tag": "Studs",
            },
            {
                "definition": "Lintel_Wide_3352",
                "name": "Lintel_Wide",
                "translation": [2424, 0, 2100],
                "tag": "Headers_Sills",
            },
            {
                "definition": "Sill_Wide_3200",
                "name": "Sill_Wide",
                "translation": [2500, 0, 862],
                "tag": "Headers_Sills",
            },
            {
                "definition": "TimberStud_38x89",
                "name": "Stud_End",
                "translation": [6362, 0, 38],
                "tag": "Studs",
            },
        ],
    }


def test_valid_timber_wall_passes_all_checks(tmp_path: pathlib.Path):
    skp = _build_plan_skp(_valid_timber_wall_plan(), tmp_path / "valid_timber_wall.skp")

    sp = check_stud_spacing(str(skp), system="timber_wall")
    assert sp["status"] == "ok", sp
    assert sp["warnings_count"] == 0

    op = check_opening_clearances(str(skp), system="timber_wall")
    assert op["status"] == "ok", op
    assert op["warnings_count"] == 0
    assert op["openings_checked"] == 2
    by_name = {o["name"]: o for o in op["openings"]}
    assert by_name["Lintel_Door"]["clear_span_mm"] == 900.0
    assert by_name["Lintel_Door"]["left_bearing_mm"] == 38.0
    assert by_name["Lintel_Wide"]["clear_span_mm"] == 3200.0
    assert by_name["Lintel_Wide"]["left_bearing_mm"] == 76.0
    assert by_name["Lintel_Wide"]["right_bearing_mm"] == 76.0

    fm = check_framing_members(str(skp), system="timber_wall")
    assert fm["status"] == "ok", fm
    assert fm["warnings_count"] == 0


def test_multi_wall_corner_analyzes_each_wall_run_separately(tmp_path: pathlib.Path):
    plan = {
        "units": "mm",
        "format": "vff",
        "definitions": [
            {"name": "Stud_XWall", "faces": _box_faces(45.0, 90.0, 2600.0)},
            {"name": "Stud_YWall", "faces": _box_faces(90.0, 45.0, 2600.0)},
        ],
        "instances": [
            # Wall along X at Y=[0, 90] with 600 mm spacing (OK)
            {"definition": "Stud_XWall", "name": "Stud_X1", "translation": [0, 0, 0]},
            {"definition": "Stud_XWall", "name": "Stud_X2", "translation": [600, 0, 0]},
            {"definition": "Stud_XWall", "name": "Stud_X3", "translation": [1200, 0, 0]},
            # Wall along Y at X=[0, 90] with one 850 mm over-spaced bay (WARNING)
            {"definition": "Stud_YWall", "name": "Stud_Y1", "translation": [0, 200, 0]},
            {"definition": "Stud_YWall", "name": "Stud_Y2", "translation": [0, 1050, 0]},
            {"definition": "Stud_YWall", "name": "Stud_Y3", "translation": [0, 1650, 0]},
        ],
    }
    skp = _build_plan_skp(plan, tmp_path / "l_corner.skp")
    res = check_stud_spacing(str(skp), system="lgs_wall")
    assert res["walls_analyzed"] == 2
    assert res["status"] == "warnings"
    assert res["warnings_count"] == 1
    w = res["warnings"][0]
    assert w["rule_id"] == "LGS-WALL-SPACING-MAX"
    assert w["measured"] == 850.0
    assert w["context"]["wall_axis"] == "y"
    _assert_all_warnings_sourced(res["warnings"])


# ---------------------------------------------------------------------------
# 3. Failing models — every rule warning triggers accurately with citations
# ---------------------------------------------------------------------------


def test_overspaced_and_overheight_lgs_studs_trigger_warnings(tmp_path: pathlib.Path):
    plan = {
        "units": "mm",
        "format": "vff",
        "definitions": [
            {"name": "Stud_Tall", "faces": _box_faces(45.0, 90.0, 3400.0)},
        ],
        "instances": [
            {"definition": "Stud_Tall", "name": "Stud_1", "translation": [0, 0, 0]},
            {"definition": "Stud_Tall", "name": "Stud_2", "translation": [800, 0, 0]},
            {"definition": "Stud_Tall", "name": "Stud_3", "translation": [1400, 0, 0]},
        ],
    }
    skp = _build_plan_skp(plan, tmp_path / "bad_lgs_spacing.skp")
    res = check_stud_spacing(str(skp), system="lgs_wall")
    assert res["status"] == "warnings"
    rule_ids = [w["rule_id"] for w in res["warnings"]]
    assert rule_ids.count("LGS-WALL-SPACING-MAX") == 1
    assert rule_ids.count("LGS-WALL-HEIGHT-MAX") == 3
    _assert_all_warnings_sourced(res["warnings"])


def test_overspaced_timber_wall_metric_vs_us_rules(tmp_path: pathlib.Path):
    plan = {
        "units": "mm",
        "format": "vff",
        "definitions": [
            {"name": "Stud_2x4", "faces": _box_faces(38.0, 89.0, 2400.0)},
        ],
        "instances": [
            {"definition": "Stud_2x4", "name": "Stud_1", "translation": [0, 0, 0]},
            {"definition": "Stud_2x4", "name": "Stud_2", "translation": [750, 0, 0]},
        ],
    }
    skp = _build_plan_skp(plan, tmp_path / "bad_timber_spacing.skp")

    r_metric = check_stud_spacing(str(skp), system="timber_wall")
    assert r_metric["warnings_count"] == 1
    assert r_metric["warnings"][0]["rule_id"] == "TIMBER-WALL-SPACING-MAX-METRIC"
    assert "CMHC" in r_metric["warnings"][0]["source"]

    r_us = check_stud_spacing(str(skp), system="timber_wall_us")
    assert r_us["warnings_count"] == 1
    assert r_us["warnings"][0]["rule_id"] == "TIMBER-WALL-SPACING-MAX-US"
    assert "HUD" in r_us["warnings"][0]["source"]


def test_opening_clearances_catches_intrusion_missing_header_missing_king_and_short_bearing(
    tmp_path: pathlib.Path,
):
    # Model with:
    # - Auto-detected header opening with: intruding common stud, intruding noggin,
    #   missing left king stud, and short 20 mm right header bearing.
    plan = {
        "units": "mm",
        "format": "vff",
        "definitions": [
            {"name": "TimberStud", "faces": _box_faces(38.0, 89.0, 2400.0)},
            {"name": "TimberJack", "faces": _box_faces(38.0, 89.0, 2062.0)},
            {"name": "ShortHeader", "faces": _box_faces(1040.0, 89.0, 184.0)},
            {"name": "BadNoggin", "faces": _box_faces(500.0, 89.0, 38.0)},
        ],
        "instances": [
            # Left jack at X=[962, 1000] (header starts at 980 -> only 20 mm bearing!)
            # Deliberately NO left king stud!
            {"definition": "TimberJack", "name": "Jack_L", "translation": [962, 0, 38]},
            # Right jack at X=[2000, 2038] (header ends at 2020 -> only 20 mm bearing!)
            {"definition": "TimberJack", "name": "Jack_R", "translation": [2000, 0, 38]},
            {"definition": "TimberStud", "name": "King_R", "translation": [2038, 0, 38]},
            {"definition": "ShortHeader", "name": "Header_Door", "translation": [980, 0, 2100]},
            # Intruding common stud right inside [1000, 2000]
            {"definition": "TimberStud", "name": "Stud_Intruder", "translation": [1450, 0, 38]},
            # Intruding noggin poking into [1000, 2000]
            {"definition": "BadNoggin", "name": "Noggin_Intruder", "translation": [800, 0, 1200]},
        ],
    }
    skp = _build_plan_skp(plan, tmp_path / "bad_openings.skp")
    res = check_opening_clearances(str(skp), system="timber_wall")
    assert res["status"] == "warnings"
    assert res["openings_checked"] == 1
    _assert_all_warnings_sourced(res["warnings"])

    by_rule: dict[str, list[dict[str, Any]]] = {}
    for w in res["warnings"]:
        by_rule.setdefault(w["rule_id"], []).append(w)

    # 2 intruders: Stud_Intruder and Noggin_Intruder
    assert len(by_rule.get("OPENING-CLEAR-APERTURE", [])) == 2
    # Missing left king stud
    assert len(by_rule.get("OPENING-TIMBER-KING-STUDS-MIN", [])) == 1
    assert by_rule["OPENING-TIMBER-KING-STUDS-MIN"][0]["context"]["side"] == "left"
    # Both left and right bearing are 20 mm < 38 mm
    assert len(by_rule.get("OPENING-TIMBER-LINTEL-BEARING-SHORT", [])) == 2
    assert all(w["measured"] == 20.0 for w in by_rule["OPENING-TIMBER-LINTEL-BEARING-SHORT"])

    # Explicit opening at an unframed location (X=[3000, 3900]) triggers missing header + missing kings
    res_exp = check_opening_clearances(
        str(skp),
        system="lgs_wall",
        openings=[
            {
                "name": "Unframed_Door",
                "min_mm": [3000, 0, 0],
                "max_mm": [3900, 90, 2100],
            }
        ],
    )
    assert res_exp["status"] == "warnings"
    exp_ids = [w["rule_id"] for w in res_exp["warnings"]]
    assert "OPENING-HEADER-REQUIRED" in exp_ids
    assert exp_ids.count("OPENING-LGS-KING-STUDS-MIN") == 2


def test_wide_timber_opening_single_jack_triggers_76mm_bearing_warning(tmp_path: pathlib.Path):
    """Span 3400 mm (>3000 mm) with only 38 mm bearing fires OPENING-TIMBER-LINTEL-BEARING-LONG."""
    plan = {
        "units": "mm",
        "format": "vff",
        "definitions": [
            {"name": "TimberStud", "faces": _box_faces(38.0, 89.0, 2400.0)},
            {"name": "TimberJack", "faces": _box_faces(38.0, 89.0, 2062.0)},
            {"name": "Lintel_3476", "faces": _box_faces(3476.0, 89.0, 235.0)},
        ],
        "instances": [
            {"definition": "TimberStud", "name": "King_L", "translation": [24, 0, 38]},
            {"definition": "TimberJack", "name": "Jack_L", "translation": [62, 0, 38]},
            # Opening [100, 3500] -> 3400 mm > 3000 mm
            {"definition": "TimberJack", "name": "Jack_R", "translation": [3500, 0, 38]},
            {"definition": "TimberStud", "name": "King_R", "translation": [3538, 0, 38]},
            {"definition": "Lintel_3476", "name": "Lintel_Wide", "translation": [62, 0, 2100]},
        ],
    }
    skp = _build_plan_skp(plan, tmp_path / "wide_timber_short_bearing.skp")
    res = check_opening_clearances(str(skp), system="timber_wall")
    assert res["status"] == "warnings"
    long_warns = [
        w for w in res["warnings"] if w["rule_id"] == "OPENING-TIMBER-LINTEL-BEARING-LONG"
    ]
    assert len(long_warns) == 2
    assert all(w["measured"] == 38.0 and w["limit"] == 76.0 for w in long_warns)
    _assert_all_warnings_sourced(res["warnings"])


def test_framing_members_checks_sizes_floors_roofs_and_mirrored_instances(tmp_path: pathlib.Path):
    # 1. Undersized timber studs (30 x 70 mm)
    bad_timber = _build_plan_skp(
        {
            "units": "mm",
            "format": "vff",
            "definitions": [{"name": "ThinStud", "faces": _box_faces(30.0, 70.0, 2400.0)}],
            "instances": [{"definition": "ThinStud", "name": "Stud_1", "translation": [0, 0, 0]}],
        },
        tmp_path / "undersized_timber.skp",
    )
    r_tim = check_framing_members(str(bad_timber), system="timber_wall")
    assert {w["rule_id"] for w in r_tim["warnings"]} == {
        "TIMBER-WALL-STUD-THICKNESS-MIN",
        "TIMBER-WALL-STUD-DEPTH-MIN",
    }

    # 2. Timber floor joists: one valid (400 mm o.c., 38 mm thick), one bad (750 mm o.c., 30 mm thick)
    good_floor = _build_plan_skp(
        {
            "units": "mm",
            "format": "vff",
            "definitions": [
                {"name": "FloorJoist_38x184", "faces": _box_faces(3600.0, 38.0, 184.0)}
            ],
            "instances": [
                {"definition": "FloorJoist_38x184", "name": "Joist_1", "translation": [0, 0, 0]},
                {"definition": "FloorJoist_38x184", "name": "Joist_2", "translation": [0, 400, 0]},
                {"definition": "FloorJoist_38x184", "name": "Joist_3", "translation": [0, 800, 0]},
            ],
        },
        tmp_path / "good_floor.skp",
    )
    assert check_framing_members(str(good_floor), system="timber_floor")["warnings_count"] == 0

    bad_floor = _build_plan_skp(
        {
            "units": "mm",
            "format": "vff",
            "definitions": [
                {"name": "FloorJoist_30x184", "faces": _box_faces(3600.0, 30.0, 184.0)}
            ],
            "instances": [
                {"definition": "FloorJoist_30x184", "name": "Joist_1", "translation": [0, 0, 0]},
                {"definition": "FloorJoist_30x184", "name": "Joist_2", "translation": [0, 750, 0]},
            ],
        },
        tmp_path / "bad_floor.skp",
    )
    r_fl = check_framing_members(str(bad_floor), system="timber_floor")
    assert {w["rule_id"] for w in r_fl["warnings"]} == {
        "TIMBER-FLOOR-JOIST-SPACING-MAX",
        "TIMBER-FLOOR-JOIST-THICKNESS-MIN",
    }

    # 3. LGS roof rafters: 800 mm o.c. triggers LGS-ROOF-SPACING-MAX
    bad_roof = _build_plan_skp(
        {
            "units": "mm",
            "format": "vff",
            "definitions": [{"name": "Rafter_LGS", "faces": _box_faces(4000.0, 45.0, 150.0)}],
            "instances": [
                {"definition": "Rafter_LGS", "name": "Rafter_1", "translation": [0, 0, 2700]},
                {"definition": "Rafter_LGS", "name": "Rafter_2", "translation": [0, 800, 2700]},
            ],
        },
        tmp_path / "bad_roof.skp",
    )
    r_rf = check_framing_members(str(bad_roof), system="lgs_roof")
    assert [w["rule_id"] for w in r_rf["warnings"]] == ["LGS-ROOF-SPACING-MAX"]

    # 4. Negatively scaled (mirrored) stud detected in mirrored_instances
    mirrored_skp = tmp_path / "mirrored_stud.skp"
    b = openskp.create_vff()
    mm = 1.0 / 25.4
    with b.add_component_definition("Stud_45x90") as d:
        for face in _box_faces(45.0, 90.0, 2600.0):
            d.add_face([(p[0] * mm, p[1] * mm, p[2] * mm) for p in face["points"]])
    # Negative X scale matrix (det = -1)
    b.add_instance(
        d,
        name="Stud_Mirrored",
        matrix3x3=(-1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0),
        translation=(45.0 * mm, 0.0, 0.0),
    )
    b.save(str(mirrored_skp))

    r_mir = check_framing_members(str(mirrored_skp), system="lgs_wall")
    assert r_mir["mirrored_instances"] == ["Stud_Mirrored"]


# ---------------------------------------------------------------------------
# 4. Error handling
# ---------------------------------------------------------------------------


def test_check_tools_return_clear_errors_for_bad_inputs(tmp_path: pathlib.Path):
    missing = str(tmp_path / "does_not_exist.skp")
    not_skp = tmp_path / "notes.txt"
    not_skp.write_text("not a model", encoding="utf-8")
    damaged = tmp_path / "truncated.skp"
    valid = _build_plan_skp(_valid_lgs_wall_plan(), tmp_path / "good.skp")
    damaged.write_bytes(valid.read_bytes()[:64])

    for fn in (check_stud_spacing, check_opening_clearances, check_framing_members):
        assert "error" in fn(missing)
        assert "error" in fn(str(not_skp))
        assert "error" in fn(str(damaged))
        assert "error" in fn(str(valid), system="unknown_sys")
        assert "error" in fn(str(valid), tolerance_mm=-1.0)

    assert "error" in check_stud_spacing(str(valid), wall_axis="z")
    assert "error" in check_stud_spacing(str(valid), max_spacing_mm=0.0)
    assert "error" in check_opening_clearances(str(valid), openings=[{"name": "bad"}])
    assert "error" in check_opening_clearances(
        str(valid), openings=[{"name": "inv", "min_mm": [500, 0, 0], "max_mm": [100, 90, 2100]}]
    )


# ---------------------------------------------------------------------------
# 5. Offline MCP stdio & CLI integration tests (no SketchUp running)
# ---------------------------------------------------------------------------


def test_mcp_stdio_runs_check_tools_offline(tmp_path: pathlib.Path):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    skp = _build_plan_skp(_valid_lgs_wall_plan(), tmp_path / "mcp_lgs_wall.skp")

    env = dict(os.environ)
    env["SKETCHUP_HOST"] = "127.0.0.1"
    env["SKETCHUP_PORT"] = str(_unused_local_port())

    async def _run() -> None:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "su_mcp_bridge.mcp_server.server"],
            env=env,
        )
        async with (
            stdio_client(params) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            await session.initialize()
            r1 = await session.call_tool("check_rules_list", {"system": "lgs_wall"})
            d1 = json.loads(r1.content[0].text)
            assert d1["status"] == "ok" and d1["returned"] >= 5

            r2 = await session.call_tool(
                "check_stud_spacing", {"path": str(skp), "system": "lgs_wall"}
            )
            d2 = json.loads(r2.content[0].text)
            assert d2["status"] == "ok" and d2["warnings_count"] == 0

            r3 = await session.call_tool(
                "check_opening_clearances", {"path": str(skp), "system": "lgs_wall"}
            )
            d3 = json.loads(r3.content[0].text)
            assert d3["status"] == "ok" and d3["openings_checked"] == 2

            r4 = await session.call_tool(
                "check_framing_members", {"path": str(skp), "system": "lgs_wall"}
            )
            d4 = json.loads(r4.content[0].text)
            assert d4["status"] == "ok" and d4["members_checked"] == 11

    asyncio.run(_run())


@pytest.mark.parametrize(
    "subargs",
    [
        ["check", "rules", "--system", "lgs_wall", "--json"],
        ["check", "stud-spacing", "{skp}", "--system", "lgs_wall", "--json"],
        ["check", "opening-clearances", "{skp}", "--system", "lgs_wall", "--json"],
        ["check", "framing-members", "{skp}", "--system", "lgs_wall", "--json"],
    ],
)
def test_cli_check_commands_offline(tmp_path: pathlib.Path, subargs: list[str]):
    skp = _build_plan_skp(_valid_lgs_wall_plan(), tmp_path / "cli_lgs_wall.skp")
    argv = [sys.executable, "-m", "su_mcp_bridge.cli.sb"] + [
        a.format(skp=str(skp)) for a in subargs
    ]
    env = dict(os.environ)
    env["SKETCHUP_PORT"] = str(_unused_local_port())
    proc = subprocess.run(argv, capture_output=True, text=True, env=env, timeout=30)
    assert proc.returncode == 0, f"CLI failed: {proc.stderr}"
    payload = json.loads(proc.stdout)
    assert payload["status"] == "ok"


# ---------------------------------------------------------------------------
# 6. Concrete & masonry offline checks (passing, failing, MCP stdio, CLI)
# ---------------------------------------------------------------------------


def _valid_concrete_plan() -> dict[str, Any]:
    """Valid concrete foundation: 400 x 200 mm strip footing, 100 mm slab, 200 mm wall, rebar with >=45 mm cover."""
    return {
        "units": "mm",
        "format": "vff",
        "tags": [
            {"name": "Footings"},
            {"name": "Slabs"},
            {"name": "Concrete_Walls"},
            {"name": "Rebar"},
        ],
        "definitions": [
            {"name": "StripFooting_400x200", "faces": _box_faces(4000.0, 400.0, 200.0)},
            {"name": "Slab_GF_100", "faces": _box_faces(4000.0, 3000.0, 100.0)},
            {"name": "FoundationWall_200", "faces": _box_faces(4000.0, 200.0, 2400.0)},
            {"name": "Rebar_N12_Horiz", "faces": _box_faces(3800.0, 12.0, 12.0)},
        ],
        "instances": [
            {
                "definition": "StripFooting_400x200",
                "name": "Footing_South",
                "translation": [0, 0, 0],
                "tag": "Footings",
            },
            {
                "definition": "Slab_GF_100",
                "name": "Slab_Main",
                "translation": [0, 400, 200],
                "tag": "Slabs",
            },
            {
                "definition": "FoundationWall_200",
                "name": "Concrete_Wall_South",
                "translation": [0, 100, 200],
                "tag": "Concrete_Walls",
            },
            # Bar centered inside Concrete_Wall_South (Y=[100,300], Z=[200,2600]):
            # cover: X=100 mm, Y=94 mm, Z>=200 mm -> passes formed_exposed_small (38 mm) & large (50 mm)
            {
                "definition": "Rebar_N12_Horiz",
                "name": "Rebar_Wall_1",
                "translation": [100, 194, 400],
                "tag": "Rebar",
            },
        ],
    }


def test_concrete_elements_pass_and_fail_warnings(tmp_path: pathlib.Path):
    good = _build_plan_skp(_valid_concrete_plan(), tmp_path / "good_concrete.skp")
    r_ok = check_concrete_elements(
        str(good), exposure="formed_exposed_small", wall_type="reinforced"
    )
    assert r_ok["status"] == "ok", r_ok
    assert r_ok["warnings_count"] == 0
    assert r_ok["counts"] == {"slabs": 1, "footings": 1, "concrete_walls": 1, "rebar_elements": 1}

    # Failing concrete model: thin 65 mm slab, narrow/shallow 250 x 120 mm footing,
    # thin 140 mm plain wall, and rebar with only 15 mm cover inside the wall.
    bad = _build_plan_skp(
        {
            "units": "mm",
            "format": "vff",
            "definitions": [
                {"name": "ThinSlab_65", "faces": _box_faces(4000.0, 3000.0, 65.0)},
                {"name": "SmallFooting_250x120", "faces": _box_faces(4000.0, 250.0, 120.0)},
                {"name": "ThinFoundationWall_140", "faces": _box_faces(4000.0, 140.0, 2400.0)},
                {"name": "Rebar_Shallow", "faces": _box_faces(3800.0, 12.0, 12.0)},
            ],
            "instances": [
                {"definition": "ThinSlab_65", "name": "Slab_Thin", "translation": [0, 300, 120]},
                {
                    "definition": "SmallFooting_250x120",
                    "name": "Footing_Small",
                    "translation": [0, 0, 0],
                },
                {
                    "definition": "ThinFoundationWall_140",
                    "name": "Foundation_Wall_1",
                    "translation": [0, 55, 120],
                },
                # Y=70..82 inside wall Y=55..195 -> 15 mm cover at front_y face (< 38 mm)
                {"definition": "Rebar_Shallow", "name": "Rebar_1", "translation": [100, 70, 500]},
            ],
        },
        tmp_path / "bad_concrete.skp",
    )
    r_bad = check_concrete_elements(
        str(bad), exposure="formed_exposed_small", wall_type="plain", slab_code="irc"
    )
    assert r_bad["status"] == "warnings"
    _assert_all_warnings_sourced(r_bad["warnings"])
    got_ids = {w["rule_id"] for w in r_bad["warnings"]}
    assert got_ids == {
        "CONC-SLAB-THICKNESS-MIN-IRC",
        "CONC-FOOTING-WIDTH-MIN",
        "CONC-FOOTING-DEPTH-MIN",
        "CONC-FOUND-WALL-THICKNESS-PLAIN-MIN",
        "CONC-COVER-EXPOSED-SMALL-MIN",
    }
    cov_w = next(w for w in r_bad["warnings"] if w["rule_id"] == "CONC-COVER-EXPOSED-SMALL-MIN")
    assert cov_w["measured"] == 15.0
    assert cov_w["context"]["critical_face"] == "front_y"

    # Error checks
    assert "error" in check_concrete_elements(str(good), exposure="underwater")
    assert "error" in check_concrete_elements(str(good), wall_type="stone")
    assert "error" in check_concrete_elements(str(good), slab_code="eurocode")


def _valid_cavity_masonry_plan() -> dict[str, Any]:
    """Valid cavity masonry wall: two 100 mm leaves + 75 mm cavity, 2700 mm tall (h/t_sum=13.5 <= 18),
    plus 1500 mm opening spanned by a lintel with 150 mm end bearing on both jambs."""
    return {
        "units": "mm",
        "format": "vff",
        "tags": [{"name": "Masonry_Outer"}, {"name": "Masonry_Inner"}, {"name": "Lintels"}],
        "definitions": [
            {"name": "Brick_Leaf_Left", "faces": _box_faces(1200.0, 100.0, 2700.0)},
            {"name": "Brick_Leaf_Right", "faces": _box_faces(1200.0, 100.0, 2700.0)},
            {"name": "Lintel_1800", "faces": _box_faces(1800.0, 100.0, 150.0)},
        ],
        "instances": [
            # Outer leaf left & right of 1500 mm opening X=[1200, 2700]
            {
                "definition": "Brick_Leaf_Left",
                "name": "Masonry_Outer_L",
                "translation": [0, 0, 0],
                "tag": "Masonry_Outer",
            },
            {
                "definition": "Brick_Leaf_Right",
                "name": "Masonry_Outer_R",
                "translation": [2700, 0, 0],
                "tag": "Masonry_Outer",
            },
            # Inner leaf parallel across 75 mm clear cavity (Y=[175, 275])
            {
                "definition": "Brick_Leaf_Left",
                "name": "Masonry_Inner_L",
                "translation": [0, 175, 0],
                "tag": "Masonry_Inner",
            },
            {
                "definition": "Brick_Leaf_Right",
                "name": "Masonry_Inner_R",
                "translation": [2700, 175, 0],
                "tag": "Masonry_Inner",
            },
            # Lintel X=[1050, 2850] -> 150 mm bearing on both left [0..1200] and right [2700..3900] jambs (span 1500 > 1200)
            {
                "definition": "Lintel_1800",
                "name": "Masonry_Lintel_Outer",
                "translation": [1050, 0, 2100],
                "tag": "Lintels",
            },
        ],
    }


def test_masonry_elements_cavity_single_wythe_slenderness_and_lintel_bearing(
    tmp_path: pathlib.Path,
):
    good = _build_plan_skp(_valid_cavity_masonry_plan(), tmp_path / "good_masonry.skp")
    r_ok = check_masonry_elements(str(good), wall_type="bearing_hollow")
    assert r_ok["status"] == "ok", r_ok
    assert r_ok["warnings_count"] == 0
    assert r_ok["counts"]["cavity_pairs"] == 2
    assert r_ok["counts"]["lintels"] == 1
    assert r_ok["lintels"][0]["clear_span_mm"] == 1500.0
    assert r_ok["lintels"][0]["left_bearing_mm"] == 150.0
    assert r_ok["lintels"][0]["right_bearing_mm"] == 150.0

    # Failing cavity & lintel model: 75 mm thin leaves (<90), 30 mm narrow cavity (<50),
    # 3500 mm tall (h/t_sum = 3500/150 = 23.33 > 18), and lintel with only 80 mm bearing (<150 on 1500 mm span)
    bad_cav = _build_plan_skp(
        {
            "units": "mm",
            "format": "vff",
            "definitions": [
                {"name": "ThinLeaf", "faces": _box_faces(1200.0, 75.0, 3500.0)},
                {"name": "ShortLintel", "faces": _box_faces(1660.0, 75.0, 150.0)},
            ],
            "instances": [
                {"definition": "ThinLeaf", "name": "Brick_Outer_L", "translation": [0, 0, 0]},
                {
                    "definition": "ThinLeaf",
                    "name": "Brick_Inner_L",
                    "translation": [0, 105, 0],
                },  # 30 mm gap!
                {"definition": "ThinLeaf", "name": "Brick_Outer_R", "translation": [2700, 0, 0]},
                {"definition": "ThinLeaf", "name": "Brick_Inner_R", "translation": [2700, 105, 0]},
                {
                    "definition": "ShortLintel",
                    "name": "Lintel_Door",
                    "translation": [1120, 0, 2100],
                },  # 80 mm bearing each end
            ],
        },
        tmp_path / "bad_cavity.skp",
    )
    r_bad = check_masonry_elements(str(bad_cav), wall_type="bearing_hollow")
    assert r_bad["status"] == "warnings"
    _assert_all_warnings_sourced(r_bad["warnings"])
    got_ids = {w["rule_id"] for w in r_bad["warnings"]}
    assert got_ids == {
        "MAS-CAVITY-LEAF-THICKNESS-MIN",
        "MAS-CAVITY-WIDTH-MIN",
        "MAS-HT-RATIO-BEARING-HOLLOW-MAX",
        "MAS-LINTEL-BEARING-LONG-MIN",
    }

    # Failing single-wythe CMU wall: 150 mm thick (< 203 mm) and 3800 mm tall (h/t = 25.3 > 20)
    bad_cmu = _build_plan_skp(
        {
            "units": "mm",
            "format": "vff",
            "definitions": [{"name": "CMU_Wall_150", "faces": _box_faces(4000.0, 150.0, 3800.0)}],
            "instances": [
                {"definition": "CMU_Wall_150", "name": "CMU_Exterior", "translation": [0, 0, 0]}
            ],
        },
        tmp_path / "bad_cmu.skp",
    )
    r_cmu = check_masonry_elements(str(bad_cmu), wall_type="bearing_solid")
    assert {w["rule_id"] for w in r_cmu["warnings"]} == {
        "MAS-EXT-WALL-THICKNESS-MIN",
        "MAS-HT-RATIO-BEARING-SOLID-MAX",
    }

    assert "error" in check_masonry_elements(str(good), wall_type="unknown_wall")


def test_mcp_stdio_and_cli_concrete_masonry_offline(tmp_path: pathlib.Path):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    conc_skp = _build_plan_skp(_valid_concrete_plan(), tmp_path / "mcp_concrete.skp")
    mas_skp = _build_plan_skp(_valid_cavity_masonry_plan(), tmp_path / "mcp_masonry.skp")

    env = dict(os.environ)
    env["SKETCHUP_HOST"] = "127.0.0.1"
    env["SKETCHUP_PORT"] = str(_unused_local_port())

    async def _run() -> None:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "su_mcp_bridge.mcp_server.server"],
            env=env,
        )
        async with (
            stdio_client(params) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            await session.initialize()
            rc = await session.call_tool("check_concrete_elements", {"path": str(conc_skp)})
            dc = json.loads(rc.content[0].text)
            assert dc["status"] == "ok" and dc["warnings_count"] == 0

            rm = await session.call_tool("check_masonry_elements", {"path": str(mas_skp)})
            dm = json.loads(rm.content[0].text)
            assert dm["status"] == "ok" and dm["warnings_count"] == 0

    asyncio.run(_run())

    for cmd_args in (
        ["check", "concrete", str(conc_skp), "--json"],
        ["check", "masonry", str(mas_skp), "--json"],
    ):
        proc = subprocess.run(
            [sys.executable, "-m", "su_mcp_bridge.cli.sb", *cmd_args],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        assert proc.returncode == 0, proc.stderr
        assert json.loads(proc.stdout)["status"] == "ok"
