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
    preview_stage,
    read_log,
    refresh_exec,
    run_pipeline,
)
from ..core.loader import PACKAGED_DATA
from ..core.models import ProjectDef, SlotValue, TechDef, ToolDef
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

    # mtime-keyed cache: the GUI polls exec/log on a timer, and reconstructing a
    # Project re-parses every packaged + project YAML. The signature stats the
    # small set of files that feed Project state (runs/ are read per-call and are
    # NOT part of it), so a text-editor edit still invalidates instantly and the
    # "files are the source of truth" contract holds.
    _cache: dict[str, Any] = {"sig": None, "project": None}

    def _project_sig() -> tuple:
        def mt(p: Path) -> float:
            try:
                return p.stat().st_mtime
            except OSError:
                return -1.0
        files: list[Path] = [root / "design.yaml"]
        for base in (PACKAGED_DATA, root):
            for sub in ("flows", "tools", "recipes"):
                d = base / sub
                if d.is_dir():
                    files.extend(sorted(d.glob("**/*.yaml")))
        sig = [(str(p), mt(p)) for p in files]
        # The tech file may live outside the project root — stat it via the raw
        # design.yaml reference without building a full Project.
        try:
            import yaml as _yaml

            tech_ref = (_yaml.safe_load((root / "design.yaml").read_text()) or {}).get("tech")
            if tech_ref:
                tp = Path(tech_ref)
                tp = tp if tp.is_absolute() else root / tp
                sig.append((str(tp), mt(tp)))
        except Exception:
            sig.append(("tech-unreadable", -1.0))
        return tuple(sig)

    def load() -> Project:
        sig = _project_sig()
        if _cache["sig"] == sig and _cache["project"] is not None:
            return _cache["project"]
        try:
            project = Project(root)
        except SFError as e:
            _cache["sig"] = None
            _cache["project"] = None
            raise HTTPException(status_code=400, detail=str(e))
        _cache["sig"] = sig
        _cache["project"] = project
        return project

    def run_dir_of(project: Project, stage: str, run_id: str) -> Path:
        """Resolve runs/<stage>/<run_id> and refuse anything escaping runs_root."""
        run_dir = (project.runs_root / stage / run_id).resolve()
        runs_root = project.runs_root.resolve()
        if runs_root not in run_dir.parents:
            raise HTTPException(status_code=404, detail="no such run")
        return run_dir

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
        tech = project.tech_def
        return {
            "design": project.design.design.model_dump(),
            "vars": project.resolved_design.vars,  # effective PDK vars (tech merged in)
            "tech_path": project.design.tech,
            "tech_name": tech.tech.name if tech else None,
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
        try:
            path = project.save_design(updated)
        except (SFError, OSError) as e:
            raise HTTPException(status_code=500, detail=f"could not save design.yaml: {e}")
        return {"saved": str(path)}

    # ------------------------------ tech (PDK) ------------------------------ #
    @app.get("/api/tech")
    def get_tech() -> dict[str, Any]:
        """The project's PDK bundle: raw tech.yaml + the resolved (merged) view."""
        project = load()
        tech = project.tech_def
        resolved = project.resolved_design
        return {
            "path": project.design.tech,
            "tech": tech.model_dump() if tech else None,
            "resolved_vars": resolved.vars,
            "resolved_libraries": [lib.model_dump() for lib in resolved.libraries],
        }

    @app.put("/api/tech")
    def put_tech(body: dict[str, Any]) -> dict[str, Any]:
        project = load()
        if not project.design.tech:
            raise HTTPException(status_code=400, detail="this project has no 'tech:' reference to save to")
        try:
            updated = TechDef.model_validate(body)
        except ValidationError as e:
            raise HTTPException(status_code=422, detail=_friendly(e))
        try:
            path = project.save_tech(updated)
        except (SFError, OSError) as e:
            raise HTTPException(status_code=500, detail=f"could not save tech file: {e}")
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
        try:
            path = project.save_tool(updated)
        except (SFError, OSError) as e:
            raise HTTPException(status_code=500, detail=f"could not save tool file: {e}")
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
            return preview_stage(project, req.stage, req.tool, req.recipe, req.overrides)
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
        except OSError as e:
            raise HTTPException(status_code=500, detail=f"could not create run: {e}")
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
        run_dir = run_dir_of(project, req.stage, req.run_id)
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
        except OSError as e:
            raise HTTPException(status_code=500, detail=f"could not launch run: {e}")
        return {
            "run_id": manifest.run_id,
            "run_dir": str(run_dir),
            "stage": req.stage,
            "exec": state.model_dump(),
        }

    @app.get("/api/runs/{stage}/{run_id}/exec")
    def run_exec(stage: str, run_id: str) -> dict[str, Any]:
        project = load()
        run_dir = run_dir_of(project, stage, run_id)
        try:
            state = refresh_exec(project, run_dir)
        except SFError as e:
            raise HTTPException(status_code=404, detail=str(e))
        if state is None:
            raise HTTPException(status_code=404, detail="no execution state for this run")
        # Auto-ingest once the run succeeds so the GUI gets gates in one poll —
        # but only ONCE (idempotent GET: concurrent polls must not race to
        # re-parse reports and re-write result files). A failed ingest is
        # surfaced, not swallowed: a green run with unparseable reports is a
        # problem the user must see.
        result = load_ingest_result(run_dir)
        ingest_error: str | None = None
        if result is None and state.status == "succeeded":
            try:
                result = ingest_run(project, run_dir)
            except SFError as e:
                ingest_error = str(e)
        return {
            "exec": state.model_dump(),
            "result": result.model_dump() if result else None,
            "ingest_error": ingest_error,
        }

    @app.get("/api/runs/{stage}/{run_id}/log")
    def run_log(stage: str, run_id: str, tail: int | None = None) -> dict[str, Any]:
        project = load()
        return {"log": read_log(run_dir_of(project, stage, run_id), tail=tail)}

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
        run_dir = run_dir_of(project, stage, run_id)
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
            # Containment: resolve and refuse anything escaping the dist dir
            # (../ traversal would otherwise serve arbitrary files).
            dist = FRONTEND_DIST.resolve()
            candidate = (FRONTEND_DIST / path).resolve()
            if path and candidate.is_file() and dist in candidate.parents:
                return FileResponse(candidate)
            return FileResponse(FRONTEND_DIST / "index.html")

    return app


def _friendly(err: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in err.errors()
    )
