"""Per-PDK tech bundles (tech/<pdk>/tech.yaml) referenced via ``tech:``.

The tech file's ``vars``/``libraries`` are the base; a project's inline values
override them (per-key for vars, wholesale for libraries). Binding sees the
merged view via ``Project.resolved_design``; the raw project stays untouched so
``save_design`` never inlines PDK paths back into design.yaml.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from siliconforge.core import Project
from siliconforge.core.binding import bind_slots
from siliconforge.core.errors import LoadError
from siliconforge.core.models import StageChoice

REPO = Path(__file__).resolve().parent.parent

TECH = {
    "tech": {"name": "faketech", "node": "1nm"},
    "vars": {"PDK": "/pdk/fake", "gds_map": "/pdk/fake/map/layers.map"},
    "libraries": [
        {
            "name": "tt",
            "search_paths": ["${PDK}/lib"],
            "timing_libs": ["${PDK}/lib/fake_tt.lib"],
            "tech_lef": "${PDK}/lef/fake.tlef",
            "lef_files": ["${PDK}/lef/fake_cells.lef"],
            "qrc_tech": "${PDK}/qrc/qrcTechFile_typ",
        }
    ],
}

DESIGN = {
    "design": {"name": "d", "top": "t", "rtl_files": ["rtl/t.sv"]},
    "tech": "tech/faketech/tech.yaml",
    "flow": {"synthesis": {"tool": "genus"}},
}


def _write_project(root: Path, design: dict, tech: dict | None = TECH) -> Path:
    proj = root / "proj"
    proj.mkdir()
    (proj / "design.yaml").write_text(yaml.safe_dump(design))
    if tech is not None:
        tdir = proj / "tech" / "faketech"
        tdir.mkdir(parents=True)
        (tdir / "tech.yaml").write_text(yaml.safe_dump(tech))
    return proj


def test_tech_supplies_vars_and_libraries(tmp_path: Path) -> None:
    p = Project(_write_project(tmp_path, DESIGN))
    resolved = p.resolved_design
    assert resolved.vars["PDK"] == "/pdk/fake"
    assert resolved.libraries[0].timing_libs == ["${PDK}/lib/fake_tt.lib"]
    # Raw project stays lean: no inlined PDK data.
    assert p.design.vars == {} and p.design.libraries == []


def test_inline_vars_override_tech_per_key(tmp_path: Path) -> None:
    design = {**DESIGN, "vars": {"PDK": "/pdk/other"}}
    p = Project(_write_project(tmp_path, design))
    assert p.resolved_design.vars["PDK"] == "/pdk/other"  # design wins
    assert p.resolved_design.vars["gds_map"] == "/pdk/fake/map/layers.map"  # tech kept


def test_inline_libraries_merge_by_name(tmp_path: Path) -> None:
    # Same-name corner REPLACES the tech's (in place); new names APPEND after
    # the tech catalog — so one corner can be tweaked/added without repeating
    # the whole catalog, and libraries[0] stays the tech's primary corner.
    design = {
        **DESIGN,
        "libraries": [
            {"name": "tt", "timing_libs": ["/custom/tt.lib"]},  # override tech's tt
            {"name": "wc", "timing_libs": ["/x/wc.lib"]},  # new corner
        ],
    }
    p = Project(_write_project(tmp_path, design))
    libs = p.resolved_design.libraries
    assert [lib.name for lib in libs] == ["tt", "wc"]
    assert libs[0].timing_libs == ["/custom/tt.lib"]  # project's tt won
    assert libs[1].timing_libs == ["/x/wc.lib"]


def test_no_tech_is_identity(tmp_path: Path) -> None:
    design = {k: v for k, v in DESIGN.items() if k != "tech"}
    p = Project(_write_project(tmp_path, design, tech=None))
    assert p.resolved_design is p.design


def test_missing_tech_file_is_friendly_error(tmp_path: Path) -> None:
    proj = _write_project(tmp_path, DESIGN, tech=None)
    with pytest.raises(LoadError, match="tech file not found"):
        Project(proj)


def test_binding_uses_merged_tech(tmp_path: Path) -> None:
    p = Project(_write_project(tmp_path, DESIGN))
    slots = bind_slots(p, p.flow("synthesis"), StageChoice(tool="genus"))
    assert slots["timing_libs"] == ["/pdk/fake/lib/fake_tt.lib"]  # ${PDK} expanded
    assert slots["lib_search_paths"] == ["/pdk/fake/lib"]


def test_counter65_uses_tsmc65_tech() -> None:
    """The refactored example resolves identically to its old inline PDK block."""
    p = Project(REPO / "examples" / "counter65")
    resolved = p.resolved_design
    assert resolved.vars["PDK"] == "/mnt/eda/pdk/65nm/stdcell"
    assert resolved.vars["gds_map"].endswith("PRTF_EDI_N65_gdsout_6X1Z1U.24a.map")
    lib = resolved.libraries[0]
    assert lib.name == "tc"
    assert lib.timing_libs == ["${PDK}/lib/tcbn65gplustc.lib"]
    assert lib.tech_lef == "${PDK}/lef/tcbn65gplus_9lmT2.lef"
    assert lib.lef_files == []


def test_counter22_uses_tsmc22ull_tech() -> None:
    p = Project(REPO / "examples" / "counter22")
    resolved = p.resolved_design
    assert resolved.vars["PDK"] == "/mnt/eda/pdk/22nm/stdcell"
    assert "gds_map" not in resolved.vars  # no gdsout map in this PDK -> GDS skipped
    lib = resolved.libraries[0]
    assert lib.name == "tt"
    assert lib.timing_libs == ["${PDK}/lib/tcbn22ullbwp30p140tt0p8v25c.lib"]
    # 22nm ships SEPARATE tech + cells LEFs (unlike 65nm's combined LEF).
    assert lib.tech_lef == "${PDK}/lef/PRTF_Innovus_22nm_9M_6X2ZRDL_9T.11_1a.tlef"
    assert lib.lef_files == ["${PDK}/lef/tcbn22ullbwp30p140.lef"]
