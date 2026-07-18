"""Regression tests for the increment-6 review fixes.

Covers: run-endpoint path containment, orphaned-run settling, handoff validity,
run-id collision handling, /api/tech round-trip, LSF submit/poll hardening, and
the new model/binding validations (when-guard form, scientific notation, nested
${VAR} expansion).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from fastapi.testclient import TestClient
from pydantic import ValidationError

from siliconforge.api.server import create_app
from siliconforge.core import Project, generate_run, refresh_exec, run_stage
from siliconforge.core.binding import expand_vars
from siliconforge.core.errors import BindError, RunError
from siliconforge.core.models import CommandSpec, ExecState, GateSpec, LaunchSpec, LSFConfig
from siliconforge.core.runners import LocalRunner, LSFRunner
from siliconforge.core.runs import _prev_outputs, load_exec_state
from siliconforge.core.util import dump_yaml

STUB = Path(__file__).resolve().parent / "stub_tool.py"
_STAGES = ["synthesis", "floorplan"]


@pytest.fixture()
def stub_dir(tmp_path: Path) -> Path:
    """Minimal two-stage stub project (synthesis -> floorplan handoff)."""
    root = tmp_path / "stub"
    (root / "tools").mkdir(parents=True)
    stub_tool = {
        "tool": "stub",
        "display_name": "Stub Tool",
        "launch": {"executable": sys.executable, "args": [str(STUB)]},
        "stages": {s: {"groups": {}} for s in _STAGES},
        "metrics": {},
    }
    (root / "tools" / "stub.yaml").write_text(yaml.safe_dump(stub_tool))
    design = {
        "design": {"name": "stub", "top": "stub_top", "rtl_files": ["stub.v"]},
        "vars": {"DESIGN_LIB": "./work/stub.nlib"},
        "libraries": [{"name": "typical", "timing_libs": ["x.lib"]}],
        "flow": {s: {"tool": "stub"} for s in _STAGES},
    }
    (root / "design.yaml").write_text(yaml.safe_dump(design))
    return root


# --------------------------------------------------------------------------- #
# API containment
# --------------------------------------------------------------------------- #
def test_run_endpoints_reject_traversal(example_dir: Path) -> None:
    client = TestClient(create_app(example_dir))
    # stage/run_id that resolve outside runs_root must 404, never read files.
    r = client.get("/api/runs/%2E%2E/%2E%2E/log")
    assert r.status_code == 404
    r = client.get("/api/runs/%2E%2E/design.yaml/exec")
    assert r.status_code == 404


# --------------------------------------------------------------------------- #
# Orphaned runs settle instead of sticking at "running"
# --------------------------------------------------------------------------- #
def test_orphaned_run_settles_by_log(tmp_path: Path) -> None:
    launch = LaunchSpec(executable="x", error_patterns=[r"\*\*ERROR"])
    runner = LocalRunner()
    run_dir = tmp_path
    (run_dir / "log.txt").write_text("all good\n")
    # pid 1 is init (alive) -> stays running; an unused pid -> settles.
    state = ExecState(backend="local", status="running", pid=99999999)
    settled = runner.poll(run_dir, state, launch)
    assert settled.status == "succeeded"
    assert settled.finished_at is not None

    (run_dir / "log.txt").write_text("**ERROR: boom\n")
    state = ExecState(backend="local", status="running", pid=99999999)
    assert runner.poll(run_dir, state, launch).status == "failed"


def test_live_pid_stays_running(tmp_path: Path) -> None:
    state = ExecState(backend="local", status="running", pid=1)  # init: always alive
    out = LocalRunner().poll(tmp_path, state, LaunchSpec(executable="x"))
    assert out.status == "running"


# --------------------------------------------------------------------------- #
# Handoff only trusts runs that actually produced their outputs
# --------------------------------------------------------------------------- #
def test_handoff_skips_failed_run(stub_dir: Path) -> None:
    project = Project(stub_dir)
    run_dir, state, _ = run_stage(project, "synthesis", backend="local", wait=True)
    assert state.status == "succeeded"
    assert _prev_outputs(project, "floorplan")  # succeeded run hands off

    # Rewrite the exec state as failed -> the same run must be skipped.
    exec_state = load_exec_state(run_dir)
    assert exec_state is not None
    exec_state.status = "failed"
    dump_yaml(exec_state.model_dump(), run_dir / "exec.yaml")
    assert _prev_outputs(project, "floorplan") == {}


def test_manual_run_hands_off_only_with_outputs_on_disk(stub_dir: Path) -> None:
    project = Project(stub_dir)
    run_dir, _, _ = generate_run(project, "synthesis")  # generated, never executed
    assert _prev_outputs(project, "floorplan") == {}  # outputs don't exist yet
    manifest = yaml.safe_load((run_dir / "manifest.yaml").read_text())
    for rel in manifest["outputs"].values():
        out = run_dir / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("x")
    assert _prev_outputs(project, "floorplan")  # manual execution: files exist


# --------------------------------------------------------------------------- #
# Run-id allocation is collision-safe
# --------------------------------------------------------------------------- #
def test_run_id_collision_exhaustion_is_friendly(stub_dir: Path, monkeypatch) -> None:
    from siliconforge.core import runs as runs_mod

    project = Project(stub_dir)
    monkeypatch.setattr(runs_mod, "_next_run_id", lambda *a: "synthesis-stub-0001")
    generate_run(project, "synthesis")  # takes the pinned id
    with pytest.raises(RunError, match="could not allocate a run id"):
        generate_run(project, "synthesis")  # collides 20x, then a clear error


# --------------------------------------------------------------------------- #
# /api/tech
# --------------------------------------------------------------------------- #
@pytest.fixture()
def tech_project(tmp_path: Path) -> Path:
    proj = tmp_path / "proj"
    (proj / "tech" / "fake").mkdir(parents=True)
    (proj / "design.yaml").write_text(yaml.safe_dump({
        "design": {"name": "d", "top": "t", "rtl_files": ["rtl/t.sv"]},
        "tech": "tech/fake/tech.yaml",
        "flow": {"synthesis": {"tool": "genus"}},
    }))
    (proj / "tech" / "fake" / "tech.yaml").write_text(yaml.safe_dump({
        "tech": {"name": "fake", "node": "1nm"},
        "vars": {"PDK": "/pdk/fake"},
        "libraries": [{"name": "tt", "timing_libs": ["${PDK}/lib/tt.lib"]}],
    }))
    return proj


def test_api_tech_get_and_put(tech_project: Path) -> None:
    client = TestClient(create_app(tech_project))
    data = client.get("/api/tech").json()
    assert data["path"] == "tech/fake/tech.yaml"
    assert data["tech"]["tech"]["name"] == "fake"
    assert data["resolved_vars"]["PDK"] == "/pdk/fake"
    assert data["resolved_libraries"][0]["name"] == "tt"

    # PUT round-trip lands in the referenced tech.yaml, not design.yaml.
    updated = data["tech"]
    updated["vars"]["PDK"] = "/pdk/other"
    r = client.put("/api/tech", json=updated)
    assert r.status_code == 200
    on_disk = yaml.safe_load((tech_project / "tech" / "fake" / "tech.yaml").read_text())
    assert on_disk["vars"]["PDK"] == "/pdk/other"
    assert client.get("/api/tech").json()["resolved_vars"]["PDK"] == "/pdk/other"


def test_api_tech_put_without_ref_is_400(example_dir: Path) -> None:
    client = TestClient(create_app(example_dir))  # examples/counter: no tech
    r = client.put("/api/tech", json={"tech": {"name": "x"}})
    assert r.status_code == 400


def test_api_design_roundtrip_preserves_tech(tech_project: Path) -> None:
    client = TestClient(create_app(tech_project))
    doc = client.get("/api/design").json()
    assert doc["tech"] == "tech/fake/tech.yaml"
    assert doc["libraries"] == []  # raw design stays lean
    assert client.put("/api/design", json=doc).status_code == 200
    on_disk = yaml.safe_load((tech_project / "design.yaml").read_text())
    assert on_disk["tech"] == "tech/fake/tech.yaml"
    assert "libraries" not in on_disk or on_disk["libraries"] == []  # never inlined


# --------------------------------------------------------------------------- #
# LSFRunner: absolute -o log path; vanished jobs settle
# --------------------------------------------------------------------------- #
def test_lsf_submit_uses_absolute_log_path(tmp_path: Path, monkeypatch) -> None:
    captured: dict = {}

    def fake_run(argv, **kwargs):
        captured["argv"] = argv
        return SimpleNamespace(stdout="Job <42> is submitted", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    state = LSFRunner().submit(
        tmp_path, ["genus", "-batch"], LaunchSpec(executable="genus"),
        SimpleNamespace(setup=[]), "run-0001", LSFConfig(queue="normal"),
    )
    assert state.job_id == "42"
    argv = captured["argv"]
    o_path = argv[argv.index("-o") + 1]
    assert Path(o_path).is_absolute() and o_path.endswith("log.txt")
    assert str(tmp_path.resolve()) in o_path


def test_lsf_vanished_job_settles(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        subprocess, "run",
        lambda *a, **k: SimpleNamespace(stdout="", stderr="Job <42> is not found"),
    )
    launch = LaunchSpec(executable="x", error_patterns=[r"\*\*ERROR"])
    # Log exists and is clean -> succeeded; no log at all -> failed.
    (tmp_path / "log.txt").write_text("done\n")
    state = ExecState(backend="lsf", status="running", job_id="42")
    assert LSFRunner().poll(tmp_path, state, launch).status == "succeeded"
    (tmp_path / "log.txt").unlink()
    state = ExecState(backend="lsf", status="running", job_id="42")
    assert LSFRunner().poll(tmp_path, state, launch).status == "failed"


# --------------------------------------------------------------------------- #
# Model/binding validations
# --------------------------------------------------------------------------- #
def test_when_guard_must_be_slot_form() -> None:
    with pytest.raises(ValidationError, match="slot guard"):
        CommandSpec(cmd="x", when="enabled")  # missing braces: always-true typo
    assert CommandSpec(cmd="x", when="{slot}").when == "{slot}"
    assert CommandSpec(cmd="x", when="!{slot}").when == "!{slot}"


def test_gate_check_accepts_scientific_notation() -> None:
    gate = GateSpec(id="leak", metric="leakage_w", check="<= 1e-9")
    assert gate.evaluate(5e-10) and not gate.evaluate(2e-9)


def test_gate_equality_uses_tolerance() -> None:
    gate = GateSpec(id="drc", metric="drc_violations", check="== 0")
    assert gate.evaluate(0.0) and gate.evaluate(1e-15) and not gate.evaluate(1.0)


def test_expand_vars_nested_and_cycle() -> None:
    out = expand_vars("${A}/lib", {"A": "${B}/pdk", "B": "/mnt"})
    assert out == "/mnt/pdk/lib"
    with pytest.raises(BindError, match="cycle"):
        expand_vars("${A}", {"A": "${B}", "B": "${A}"})


def test_unknown_from_path_is_loud(stub_dir: Path) -> None:
    # A flow input pointing at a nonexistent schema field must error, not bind None.
    from siliconforge.core.binding import UnknownInputPath, _dotted_lookup

    project = Project(stub_dir)
    with pytest.raises(UnknownInputPath, match="no field 'toop'"):
        _dotted_lookup(project.resolved_design, "design.toop")
    # Absent-but-valid data stays quiet (empty list index).
    with pytest.raises(BindError):
        _dotted_lookup(project.resolved_design, "libraries[5].timing_libs")
