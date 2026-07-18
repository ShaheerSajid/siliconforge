"""FastAPI backend.

Design principle: the API is a *view over the project files*, exactly like the
GUI is. Every request loads fresh from disk (project loading is a handful of
small YAML files), so an expert editing files in a terminal and a junior
clicking in the browser always see the same truth, with no cache to invalidate.
Writes land in the project directory — never in SiliconForge's packaged data.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError

from ..core import (
    Project,
    SFError,
    execute_run,
    generate_run,
    ingest_run,
    list_runs,
    read_log,
    refresh_exec,
    resolve_choice,
    run_pipeline,
    stage_hooks,
)
from ..core.binding import bind_slots
from ..core.models import ProjectDef, SlotValue, ToolDef
from ..core.render import render_script
from ..core.runs import load_ingest_result

FRONTEND_DIST = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"


class PreviewRequest(BaseModel):
    stage: str
    tool: str | None = None
    recipe: str | None = None
    overrides: dict[str, SlotValue] = Field(default_factory=dict)


class GenerateRequest(PreviewRequest):
    pass


class IngestRequest(BaseModel):
    run_id: str
    stage: str


class ExecuteRequest(GenerateRequest):
    backend: str = "local"


class PipelineRequest(BaseModel):
    from_stage: str | None = None
    to_stage: str | None = None
    backend: str = "local"


def create_app(project_dir: str | Path = ".") -> FastAPI:
    root = Path(project_dir).resolve()
    app = FastAPI(title="SiliconForge", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def load() -> Project:
        try:
            return Project(root)
        except SFError as e:
            raise HTTPException(status_code=400, detail=str(e))

    def preview_parts(project: Project, req: PreviewRequest) -> dict[str, Any]:
        flow = project.flow(req.stage)
        choice = resolve_choice(project, req.stage, req.tool, req.recipe)
        tool = project.tool(choice.tool)
        slots = bind_slots(project, flow, choice, req.overrides)
        script = render_script(
            tool, flow, slots, design_name=project.design.design.name,
            hooks=stage_hooks(project, req.stage, tool.tool),
        )
        return {
            "stage": req.stage,
            "tool": choice.tool,
            "recipe": choice.recipe,
            "script": script,
            "params": {name: slots.get(name) for name in flow.params},
        }

    # ------------------------------- reads --------------------------------- #
    @app.get("/api/summary")
    def summary() -> dict[str, Any]:
        project = load()
        runs = list_runs(project)
        latest_by_stage: dict[str, dict] = {}
        for run in runs:  # newest first
            latest_by_stage.setdefault(run["stage"], run)
        stages = []
        for flow in sorted(project.flows(), key=lambda f: (f.order, f.stage)):
            choice = project.design.flow.get(flow.stage)
            stages.append(
                {
                    "stage": flow.stage,
                    "title": flow.title,
                    "order": flow.order,
                    "groups": flow.group_order,
                    "tool": choice.tool if choice else None,
                    "recipe": choice.recipe if choice else None,
                    "configured": choice is not None,
                    "latest_run": latest_by_stage.get(flow.stage),
                }
            )
        return {
            "design": project.design.design.model_dump(),
            "vars": project.resolved_design.vars,  # effective PDK vars (tech merged in)
            "stages": stages,
            "project_dir": str(root),
        }

    @app.get("/api/design")
    def get_design() -> dict[str, Any]:
        return load().design.model_dump()

    @app.put("/api/design")
    def put_design(body: dict[str, Any]) -> dict[str, Any]:
        project = load()
        try:
            updated = ProjectDef.model_validate(body)
        except ValidationError as e:
            raise HTTPException(status_code=422, detail=_friendly(e))
        path = project.save_design(updated)
        return {"saved": str(path)}

    @app.get("/api/flows")
    def flows() -> list[dict[str, Any]]:
        return [f.model_dump(by_alias=True) for f in load().flows()]

    @app.get("/api/flows/{stage}")
    def flow(stage: str) -> dict[str, Any]:
        try:
            return load().flow(stage).model_dump(by_alias=True)
        except SFError as e:
            raise HTTPException(status_code=404, detail=str(e))

    @app.get("/api/tools")
    def tools() -> list[dict[str, Any]]:
        project = load()
        out = []
        for tool in project.tools():
            out.append(
                {
                    "tool": tool.tool,
                    "display_name": tool.display_name,
                    "vendor": tool.vendor,
                    "language": tool.language,
                    "version_note": tool.version_note,
                    "stages": sorted(tool.stages),
                    "metrics": sorted(tool.metrics),
                    "source": str(project.tool_source(tool.tool)),
                }
            )
        return out

    @app.get("/api/tools/{tool_id}")
    def tool(tool_id: str) -> dict[str, Any]:
        try:
            return load().tool(tool_id).model_dump(by_alias=True)
        except SFError as e:
            raise HTTPException(status_code=404, detail=str(e))

    @app.put("/api/tools/{tool_id}")
    def put_tool(tool_id: str, body: dict[str, Any]) -> dict[str, Any]:
        project = load()
        try:
            updated = ToolDef.model_validate(body)
        except ValidationError as e:
            raise HTTPException(status_code=422, detail=_friendly(e))
        if updated.tool != tool_id:
            raise HTTPException(status_code=422, detail="tool id in body must match URL")
        path = project.save_tool(updated)
        return {"saved": str(path)}

    @app.get("/api/recipes")
    def recipes(stage: str | None = None) -> list[dict[str, Any]]:
        return [r.model_dump() for r in load().recipes(stage)]

    @app.get("/api/validate")
    def validate() -> list[dict[str, str]]:
        return [
            {"level": i.level, "where": i.where, "message": i.message}
            for i in load().validate()
        ]

    # ------------------------------ actions -------------------------------- #
    @app.post("/api/preview")
    def preview(req: PreviewRequest) -> dict[str, Any]:
        project = load()
        try:
            return preview_parts(project, req)
        except SFError as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.post("/api/generate")
    def generate(req: GenerateRequest) -> dict[str, Any]:
        project = load()
        try:
            run_dir, manifest, script = generate_run(
                project, req.stage, req.tool, req.recipe, req.overrides
            )
        except SFError as e:
            raise HTTPException(status_code=400, detail=str(e))
        return {
            "run_id": manifest.run_id,
            "run_dir": str(run_dir),
            "script": script,
            "manifest": manifest.model_dump(),
        }

    @app.get("/api/runs")
    def runs(stage: str | None = None) -> list[dict[str, Any]]:
        return list_runs(load(), stage)

    @app.post("/api/runs/ingest")
    def ingest(req: IngestRequest) -> dict[str, Any]:
        project = load()
        run_dir = (project.runs_root / req.stage / req.run_id).resolve()
        if not str(run_dir).startswith(str(project.runs_root.resolve())):
            raise HTTPException(status_code=400, detail="run must live under the project runs dir")
        try:
            result = ingest_run(project, run_dir)
        except SFError as e:
            raise HTTPException(status_code=400, detail=str(e))
        return result.model_dump()

    @app.post("/api/runs/execute")
    def execute(req: ExecuteRequest) -> dict[str, Any]:
        """Generate + launch a run (non-blocking); the GUI polls .../exec."""
        project = load()
        try:
            run_dir, manifest, _ = generate_run(
                project, req.stage, req.tool, req.recipe, req.overrides
            )
            state = execute_run(project, run_dir, backend=req.backend, wait=False)
        except SFError as e:
            raise HTTPException(status_code=400, detail=str(e))
        return {
            "run_id": manifest.run_id,
            "run_dir": str(run_dir),
            "stage": req.stage,
            "exec": state.model_dump(),
        }

    @app.get("/api/runs/{stage}/{run_id}/exec")
    def run_exec(stage: str, run_id: str) -> dict[str, Any]:
        project = load()
        run_dir = project.runs_root / stage / run_id
        try:
            state = refresh_exec(project, run_dir)
        except SFError as e:
            raise HTTPException(status_code=404, detail=str(e))
        if state is None:
            raise HTTPException(status_code=404, detail="no execution state for this run")
        # Auto-ingest once the run succeeds so the GUI gets gates in one poll.
        ingest = None
        if state.status == "succeeded":
            try:
                ingest = ingest_run(project, run_dir)
            except SFError:
                ingest = None
        else:
            ingest = load_ingest_result(run_dir)
        return {"exec": state.model_dump(), "result": ingest.model_dump() if ingest else None}

    @app.get("/api/runs/{stage}/{run_id}/log")
    def run_log(stage: str, run_id: str, tail: int | None = None) -> dict[str, Any]:
        project = load()
        return {"log": read_log(project.runs_root / stage / run_id, tail=tail)}

    @app.post("/api/pipeline")
    def pipeline(req: PipelineRequest) -> dict[str, Any]:
        project = load()
        try:
            results = run_pipeline(project, req.from_stage, req.to_stage, backend=req.backend)
        except SFError as e:
            raise HTTPException(status_code=400, detail=str(e))
        return {"stages": results}

    @app.get("/api/runs/{stage}/{run_id}")
    def run_detail(stage: str, run_id: str) -> dict[str, Any]:
        project = load()
        run_dir = project.runs_root / stage / run_id
        try:
            from ..core.runs import load_manifest

            manifest = load_manifest(run_dir)
        except SFError as e:
            raise HTTPException(status_code=404, detail=str(e))
        ingest_result = load_ingest_result(run_dir)
        script = (run_dir / manifest.script)
        return {
            "manifest": manifest.model_dump(),
            "script": script.read_text() if script.is_file() else None,
            "result": ingest_result.model_dump() if ingest_result else None,
        }

    # ------------------------- GUI static hosting -------------------------- #
    if FRONTEND_DIST.is_dir():
        app.mount("/assets", StaticFiles(directory=FRONTEND_DIST / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str) -> FileResponse:
            candidate = FRONTEND_DIST / path
            if path and candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(FRONTEND_DIST / "index.html")

    return app


def _friendly(err: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in err.errors()
    )
