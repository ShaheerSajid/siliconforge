"""API smoke tests: the GUI's contract, exercised end-to-end over the example."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from siliconforge.api.server import create_app


@pytest.fixture()
def client(example_dir: Path) -> TestClient:
    return TestClient(create_app(example_dir))


def test_summary_lists_stages_and_choices(client: TestClient) -> None:
    data = client.get("/api/summary").json()
    assert data["design"]["top"] == "counter"
    synth = next(s for s in data["stages"] if s["stage"] == "synthesis")
    assert synth["tool"] == "genus"
    assert synth["groups"][0] == "setup" and synth["groups"][-1] == "write"


def test_tools_and_flow_discovery(client: TestClient) -> None:
    tools = {t["tool"] for t in client.get("/api/tools").json()}
    assert {"genus", "dc"} <= tools
    flow = client.get("/api/flows/synthesis").json()
    assert flow["group_order"] == [
        "setup", "read", "elaborate", "constrain", "compile", "report", "write",
    ]
    assert any(g["id"] == "setup_slack_ok" for g in flow["knowledge"]["gates"])


def test_preview_matches_both_tools(client: TestClient) -> None:
    genus = client.post("/api/preview", json={"stage": "synthesis", "tool": "genus"}).json()
    dc = client.post("/api/preview", json={"stage": "synthesis", "tool": "dc"}).json()
    assert "read_hdl -sv" in genus["script"]
    assert "analyze -format sverilog" in dc["script"]
    assert genus["params"]["max_paths"] == 20


def test_preview_bad_override_is_friendly_400(client: TestClient) -> None:
    r = client.post(
        "/api/preview",
        json={"stage": "synthesis", "overrides": {"effort": "turbo"}},
    )
    assert r.status_code == 400
    assert "must be one of" in r.json()["detail"]


def test_generate_ingest_roundtrip(client: TestClient, example_dir: Path) -> None:
    gen = client.post("/api/generate", json={"stage": "synthesis"}).json()
    run_id = gen["run_id"]
    run_dir = Path(gen["run_dir"])
    for rpt in (example_dir / "sample_reports" / "genus").glob("*.rpt"):
        shutil.copy(rpt, run_dir / "reports" / rpt.name)

    result = client.post(
        "/api/runs/ingest", json={"run_id": run_id, "stage": "synthesis"}
    ).json()
    assert result["status"] == "pass"
    assert result["metrics"]["worst_slack_ns"] == pytest.approx(0.12)

    runs = client.get("/api/runs").json()
    assert runs[0]["run_id"] == run_id and runs[0]["status"] == "pass"

    detail = client.get(f"/api/runs/synthesis/{run_id}").json()
    assert detail["script"].startswith("#")
    assert detail["result"]["status"] == "pass"


def test_tool_edit_via_api_lands_in_project_file(client: TestClient, example_dir: Path) -> None:
    tool = client.get("/api/tools/genus").json()
    tool["stages"]["synthesis"]["groups"]["read"][0]["args"] = [
        "-define", "{{SYNTHESIS}}", "-sv", "{rtl_files}",
    ]
    r = client.put("/api/tools/genus", json=tool)
    assert r.status_code == 200
    # The write landed in the PROJECT, not the packaged defaults.
    assert (example_dir / "tools" / "genus.yaml").is_file()
    # And the edit is live for the next preview (files are the source of truth).
    script = client.post("/api/preview", json={"stage": "synthesis", "tool": "genus"}).json()["script"]
    assert "read_hdl -define {SYNTHESIS} -sv {rtl/counter.sv}" in script


def test_validate_endpoint_clean(client: TestClient) -> None:
    assert client.get("/api/validate").json() == []
