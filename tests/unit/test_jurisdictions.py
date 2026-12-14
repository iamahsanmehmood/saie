"""Unit tests for rules/jurisdictions.json, standards_lookup, and location-aware check_* tools."""

from __future__ import annotations

import asyncio
import json
import pathlib
import subprocess
import sys

import pytest

from su_mcp_bridge.core.construction_checks import (
    check_concrete_elements,
    check_framing_members,
    check_masonry_elements,
    check_opening_clearances,
    check_rules_list,
    check_stud_spacing,
    load_rule_tables,
)
from su_mcp_bridge.core.file_mode import file_build
from su_mcp_bridge.core.jurisdictions import (
    load_jurisdictions_table,
    standards_lookup,
)

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]


def _box_def(name: str, dx: float, dy: float, dz: float) -> dict:
    return {
        "name": name,
        "faces": [
            {"points": [[0.0, 0.0, 0.0], [0.0, dy, 0.0], [dx, dy, 0.0], [dx, 0.0, 0.0]]},
            {"points": [[0.0, 0.0, dz], [dx, 0.0, dz], [dx, dy, dz], [0.0, dy, dz]]},
            {"points": [[0.0, 0.0, 0.0], [dx, 0.0, 0.0], [dx, 0.0, dz], [0.0, 0.0, dz]]},
            {"points": [[0.0, dy, 0.0], [0.0, dy, dz], [dx, dy, dz], [dx, dy, 0.0]]},
            {"points": [[0.0, 0.0, 0.0], [0.0, 0.0, dz], [0.0, dy, dz], [0.0, dy, 0.0]]},
            {"points": [[dx, 0.0, 0.0], [dx, dy, 0.0], [dx, dy, dz], [dx, 0.0, dz]]},
        ],
    }


def test_jurisdictions_table_schema_covers_six_regions_and_subdivisions():
    table = load_jurisdictions_table()
    entries = table["jurisdictions"]
    codes = {e["code"] for e in entries}

    # All 6 required top-level regions + key state/province/nation variations
    for required in (
        "US",
        "US-CA",
        "US-FL",
        "US-NY",
        "US-TX",
        "CA",
        "CA-ON",
        "CA-BC",
        "CA-QC",
        "CA-AB",
        "AU",
        "AU-NSW",
        "AU-QLD",
        "AU-VIC",
        "AU-WA",
        "NZ",
        "UK",
        "UK-ENG",
        "UK-WLS",
        "UK-SCT",
        "UK-NIR",
        "EU",
        "EU-DE",
        "EU-FR",
        "EU-IE",
    ):
        assert required in codes, f"Missing jurisdiction {required}"

    for entry in entries:
        assert entry["local_amendments_warning"].strip()
        bc = entry["building_code_in_force"]
        assert bc["name"].strip()
        assert isinstance(bc["free_to_read"], bool)
        assert bc["url"].startswith("https://")
        assert bc.get("checked") == "2026-12", f"Missing/stale checked date on {entry['code']}"
        for sys_name in ("lgs", "timber", "concrete", "masonry"):
            sys_block = entry["systems"][sys_name]
            assert sys_block["residential"], f"{entry['code']}/{sys_name} missing residential"
            assert sys_block["structural"], f"{entry['code']}/{sys_name} missing structural"
            for tier in ("residential", "structural"):
                for std in sys_block[tier]:
                    assert std["standard"].strip()
                    assert isinstance(std["free_to_read"], bool)
                    assert std["url"].startswith("https://")


def test_every_rule_row_has_valid_jurisdiction_field():
    rules, tables = load_rule_tables()
    assert len(tables) == 5
    assert "jurisdictions.json" not in tables
    assert len(rules) == 53
    for row in rules:
        jur = row.get("jurisdiction")
        assert isinstance(jur, list) and jur, f"Missing jurisdiction on {row['rule_id']}"
        assert all(isinstance(code, str) and code.strip() for code in jur)


def test_standards_lookup_refuses_to_guess_when_missing_or_unknown():
    missing = standards_lookup(None)
    assert missing["status"] == "location_required"
    assert missing["location_specified"] is False
    assert missing["matched"] is False
    assert "does not guess" in missing["message"].lower()
    assert missing["supported_jurisdictions"]

    blank = standards_lookup("   ")
    assert blank["status"] == "location_required"
    assert blank["matched"] is False

    unknown = standards_lookup("Atlantis")
    assert unknown["status"] == "not_found"
    assert unknown["matched"] is False
    assert "error" in unknown
    assert unknown["supported_jurisdictions"]

    bad_sys = standards_lookup("US", system="bamboo")
    assert "error" in bad_sys


@pytest.mark.parametrize(
    ("query", "expected_code"),
    [
        ("USA", "US"),
        ("California", "US-CA"),
        ("Los Angeles, CA, USA", "US-CA"),
        ("Florida", "US-FL"),
        ("Canada", "CA"),
        ("Ontario", "CA-ON"),
        ("British Columbia", "CA-BC"),
        ("Australia", "AU"),
        ("Queensland", "AU-QLD"),
        ("New Zealand", "NZ"),
        ("UK", "UK"),
        ("England", "UK-ENG"),
        ("Scotland", "UK-SCT"),
        ("EU", "EU"),
        ("Germany", "EU-DE"),
        ("Ireland", "EU-IE"),
    ],
)
def test_standards_lookup_resolves_countries_and_subdivisions(query: str, expected_code: str):
    res = standards_lookup(query)
    assert res["status"] == "ok"
    assert res["matched"] is True
    assert res["jurisdiction_code"] == expected_code
    assert set(res["standards"].keys()) == {"lgs", "timber", "concrete", "masonry"}
    assert "confirm" in res["local_amendments_warning"].lower()


def test_standards_lookup_disambiguates_ca_and_filters_by_system():
    ca = standards_lookup("CA", system="timber")
    assert ca["jurisdiction_code"] == "CA"
    assert "California" in ca["disambiguation_note"]
    assert list(ca["standards"].keys()) == ["timber"]
    assert ca["saie_bundled_rule_count"] > 0

    nz = standards_lookup("New Zealand", system="concrete")
    assert nz["jurisdiction_code"] == "NZ"
    assert list(nz["standards"].keys()) == ["concrete"]
    assert nz["saie_bundled_rule_count"] == 0
    assert "bundled_rules_note" in nz


def test_dec_2026_editions_verified_across_updated_jurisdictions():
    assert "2025 Edition" in standards_lookup("US-CA")["building_code_in_force"]["edition"]
    assert "1 January 2026" in standards_lookup("US-CA")["building_code_in_force"]["edition"]
    assert "9th Edition" in standards_lookup("US-FL")["building_code_in_force"]["edition"]
    assert "2025 Uniform Code" in standards_lookup("US-NY")["building_code_in_force"]["edition"]
    assert "NBC 2025" in standards_lookup("CA")["building_code_in_force"]["edition"]
    assert "NBC 2020" in standards_lookup("CA-ON")["building_code_in_force"]["edition"]
    assert "NBC 2020" in standards_lookup("CA-BC")["building_code_in_force"]["edition"]
    assert "NBC 2020" in standards_lookup("CA-AB")["building_code_in_force"]["edition"]
    assert "17 April 2025" in standards_lookup("CA-QC")["building_code_in_force"]["edition"]
    assert "NCC 2025" in standards_lookup("AU")["building_code_in_force"]["edition"]
    assert "1 May 2026" in standards_lookup("AU-VIC")["building_code_in_force"]["edition"]
    assert "1 May 2027" in standards_lookup("AU-NSW")["building_code_in_force"]["edition"]
    assert "1 May 2027" in standards_lookup("AU-QLD")["building_code_in_force"]["edition"]
    assert "30 April 2027" in standards_lookup("AU-WA")["building_code_in_force"]["edition"]
    assert "April 2026" in standards_lookup("UK-SCT")["building_code_in_force"]["edition"]
    assert "October 2012" in standards_lookup("UK-NIR")["building_code_in_force"]["edition"]
    assert "2012 Edition" in standards_lookup("EU-IE")["building_code_in_force"]["edition"]
    nz_lgs = standards_lookup("NZ", system="lgs")["standards"]["lgs"]["residential"][0]
    assert nz_lgs["free_to_read"] is True
    assert "nashnz.org.nz" in nz_lgs["url"]


def test_check_rules_list_location_filtering_and_no_location_notice():
    no_loc = check_rules_list(system="concrete")
    assert no_loc["location_specified"] is False
    assert no_loc["jurisdiction"] is None
    assert "did not guess" in no_loc["location_notice"].lower()
    assert no_loc["returned"] == 14

    us_conc = check_rules_list(system="concrete", location="US")
    assert us_conc["location_specified"] is True
    assert us_conc["jurisdiction"]["code"] == "US"
    assert us_conc["returned"] == 11
    assert all("US" in r["jurisdiction"] for r in us_conc["rules"])

    ca_conc = check_rules_list(system="concrete", location="Canada")
    assert ca_conc["returned"] == 3
    assert all("CA" in r["jurisdiction"] for r in ca_conc["rules"])

    uk_mas = check_rules_list(system="masonry", location="England")
    assert uk_mas["returned"] == 4
    assert all("UK" in r["jurisdiction"] for r in uk_mas["rules"])

    au_mas = check_rules_list(system="masonry", location="Australia")
    assert au_mas["returned"] == 3
    assert all("AU" in r["jurisdiction"] for r in au_mas["rules"])

    nz_all = check_rules_list(system="all", location="New Zealand")
    assert nz_all["returned"] == 0
    assert "location_notice" in nz_all

    bad = check_rules_list(location="Atlantis")
    assert "error" in bad


def test_location_aware_stud_spacing_and_concrete_and_masonry_checks(tmp_path: pathlib.Path):
    # 1. Timber wall with 605 mm stud spacing: passes US (609.6 mm) and warns Canada (600 mm)
    timber_plan = {
        "units": "mm",
        "format": "vff",
        "tags": ["Framing_Studs"],
        "definitions": [_box_def("TimberStud", 38, 89, 2400)],
        "instances": [
            {
                "definition": "TimberStud",
                "name": f"Stud_{i}",
                "tag": "Framing_Studs",
                "translation": [i * 605.0, 0.0, 0.0],
            }
            for i in range(4)
        ],
    }
    timber_skp = tmp_path / "timber_605.skp"
    build_t = file_build(timber_plan, str(timber_skp))
    assert "error" not in build_t, build_t

    res_us = check_stud_spacing(
        str(timber_skp), system="timber_wall", tolerance_mm=0.0, location="US"
    )
    assert res_us["status"] == "ok"
    assert res_us["rules_checked"] == ["TIMBER-WALL-SPACING-MAX-US"]
    assert res_us["warnings_count"] == 0

    res_ca = check_stud_spacing(
        str(timber_skp), system="timber_wall", tolerance_mm=0.0, location="Canada"
    )
    assert res_ca["status"] == "warnings"
    assert res_ca["rules_checked"] == ["TIMBER-WALL-SPACING-MAX-METRIC"]
    assert res_ca["warnings_count"] == 3
    assert res_ca["warnings"][0]["jurisdiction"] == ["CA"]

    res_uk = check_stud_spacing(str(timber_skp), system="timber_wall", location="UK")
    assert res_uk["rules_checked"] == []
    assert res_uk["warnings_count"] == 0
    assert "TIMBER-WALL-SPACING-MAX-METRIC" in res_uk["skipped_rules_not_in_jurisdiction"]
    assert "location_notice" in res_uk

    res_none = check_stud_spacing(str(timber_skp), system="timber_wall")
    assert res_none["location_specified"] is False
    assert "did not guess" in res_none["location_notice"].lower()

    # 2. Concrete slab of 80 mm + valid footing: fails US IRC (89 mm), passes Canada CMHC (75 mm), skipped for NZ
    conc_plan = {
        "units": "mm",
        "format": "vff",
        "tags": ["Concrete_Slab", "Concrete_Footings"],
        "definitions": [
            _box_def("Concrete_Slab", 4000, 3000, 80),
            _box_def("Concrete_Footing", 4000, 400, 200),
        ],
        "instances": [
            {
                "definition": "Concrete_Slab",
                "name": "Slab_1",
                "tag": "Concrete_Slab",
                "translation": [0.0, 0.0, 0.0],
            },
            {
                "definition": "Concrete_Footing",
                "name": "Footing_1",
                "tag": "Concrete_Footings",
                "translation": [0.0, -400.0, -200.0],
            },
        ],
    }
    conc_skp = tmp_path / "slab_80.skp"
    build_c = file_build(conc_plan, str(conc_skp))
    assert "error" not in build_c, build_c

    c_us = check_concrete_elements(str(conc_skp), location="US")
    assert c_us["status"] == "warnings"
    assert any(w["rule_id"] == "CONC-SLAB-THICKNESS-MIN-IRC" for w in c_us["warnings"])
    assert c_us["warnings"][0]["jurisdiction"] == ["US"]

    c_ca = check_concrete_elements(str(conc_skp), location="Canada")
    assert c_ca["status"] == "ok"
    assert "CONC-SLAB-THICKNESS-MIN-CMHC" in c_ca["rules_checked"]
    assert "CONC-FOOTING-WIDTH-MIN" in c_ca["skipped_rules_not_in_jurisdiction"]

    c_nz = check_concrete_elements(str(conc_skp), location="New Zealand")
    assert c_nz["rules_checked"] == []
    assert c_nz["warnings_count"] == 0
    assert "location_notice" in c_nz

    # 3. Cavity masonry wall + lintel: UK checks leaf/cavity/lintel, US checks h/t only, AU skips US/UK
    mas_plan = {
        "units": "mm",
        "format": "vff",
        "tags": ["Masonry_Walls", "Masonry_Lintels"],
        "definitions": [
            _box_def("Brick_Outer_Leaf", 1200, 102, 2400),
            _box_def("Block_Inner_Leaf", 1200, 100, 2400),
            _box_def("Masonry_Lintel", 1200, 102, 200),
        ],
        "instances": [
            {
                "definition": "Brick_Outer_Leaf",
                "name": "Outer_Left",
                "tag": "Masonry_Walls",
                "translation": [0.0, 0.0, 0.0],
            },
            {
                "definition": "Block_Inner_Leaf",
                "name": "Inner_Left",
                "tag": "Masonry_Walls",
                "translation": [0.0, 177.0, 0.0],
            },
            {
                "definition": "Brick_Outer_Leaf",
                "name": "Outer_Right",
                "tag": "Masonry_Walls",
                "translation": [2100.0, 0.0, 0.0],
            },
            {
                "definition": "Block_Inner_Leaf",
                "name": "Inner_Right",
                "tag": "Masonry_Walls",
                "translation": [2100.0, 177.0, 0.0],
            },
            {
                "definition": "Masonry_Lintel",
                "name": "Lintel_1",
                "tag": "Masonry_Lintels",
                "translation": [1050.0, 0.0, 2400.0],
            },
        ],
    }
    mas_skp = tmp_path / "cavity.skp"
    build_m = file_build(mas_plan, str(mas_skp))
    assert "error" not in build_m, build_m

    m_uk = check_masonry_elements(str(mas_skp), location="England")
    assert "MAS-CAVITY-LEAF-THICKNESS-MIN" in m_uk["rules_checked"]
    assert "MAS-CAVITY-WIDTH-MIN" in m_uk["rules_checked"]
    assert "MAS-LINTEL-BEARING-SHORT-MIN" in m_uk["rules_checked"]
    assert "MAS-HT-RATIO-BEARING-HOLLOW-MAX" in m_uk["skipped_rules_not_in_jurisdiction"]

    m_us = check_masonry_elements(str(mas_skp), location="US")
    assert "MAS-HT-RATIO-BEARING-HOLLOW-MAX" in m_us["rules_checked"]
    assert "MAS-CAVITY-LEAF-THICKNESS-MIN" in m_us["skipped_rules_not_in_jurisdiction"]

    m_au = check_masonry_elements(str(mas_skp), location="Australia")
    assert m_au["rules_checked"] == []
    assert "location_notice" in m_au

    # 4. Opening clearances & framing members honor unknown location error & no-location notice
    assert "error" in check_opening_clearances(str(timber_skp), location="Nowhere")
    assert "error" in check_framing_members(str(timber_skp), location="Nowhere")
    fm_none = check_framing_members(str(timber_skp), system="timber_wall")
    assert fm_none["location_specified"] is False
    assert "location_notice" in fm_none


def test_mcp_stdio_and_cli_standards_lookup_offline():
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def _run():
        params = StdioServerParameters(command=sys.executable, args=["-m", "saie"])
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            names = {t.name for t in tools.tools}
            assert "standards_lookup" in names

            res_eu = await session.call_tool(
                "standards_lookup", {"location": "EU", "system": "concrete"}
            )
            data_eu = json.loads(res_eu.content[0].text)
            assert data_eu["jurisdiction_code"] == "EU"
            assert "EN 1992-1-1" in data_eu["standards"]["concrete"]["residential"][0]["standard"]

            res_none = await session.call_tool("standards_lookup", {})
            data_none = json.loads(res_none.content[0].text)
            assert data_none["status"] == "location_required"

    asyncio.run(_run())

    cli_res = subprocess.run(
        [
            sys.executable,
            "-m",
            "su_mcp_bridge.cli.sb",
            "check",
            "standards",
            "California",
            "--system",
            "concrete",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=True,
        cwd=str(REPO_ROOT),
    )
    parsed = json.loads(cli_res.stdout)
    assert parsed["jurisdiction_code"] == "US-CA"
    assert "Title 24" in parsed["building_code_in_force"]["name"]

    cli_no_loc = subprocess.run(
        [sys.executable, "-m", "su_mcp_bridge.cli.sb", "check", "standards", "--json"],
        capture_output=True,
        text=True,
        check=True,
        cwd=str(REPO_ROOT),
    )
    parsed_no_loc = json.loads(cli_no_loc.stdout)
    assert parsed_no_loc["status"] == "location_required"
