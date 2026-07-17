"""The ``sf`` command-line interface.

Experts who live in terminals get the full loop without the GUI:

    sf validate                      # check every file, friendly messages
    sf tools / sf flows / sf recipes # discover what's available
    sf preview  --stage synthesis --tool genus     # script to stdout
    sf diff     --stage synthesis --tools genus,dc # side-by-side portability
    sf generate --stage synthesis [--set k=v ...]  # create runs/<stage>/<id>/
    (run the script in your EDA environment)
    sf ingest   runs/synthesis/<id>  # parse reports -> metrics + gates
    sf runs                          # dashboard in a table
    sf serve                         # API + GUI
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .core import (
    Project,
    SFError,
    generate_run,
    ingest_run,
    list_runs,
    resolve_choice,
)
from .core.binding import bind_slots
from .core.render import render_script
from .core.runs import load_ingest_result, load_manifest


def _project(args: argparse.Namespace) -> Project:
    return Project(args.project)


def _parse_sets(pairs: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for pair in pairs:
        if "=" not in pair:
            raise SFError(f"--set expects key=value (got {pair!r})")
        key, value = pair.split("=", 1)
        out[key.strip()] = value.strip()
    return out


def _preview_text(project: Project, stage: str, tool_id: str | None,
                  recipe: str | None, overrides: dict) -> str:
    flow = project.flow(stage)
    choice = resolve_choice(project, stage, tool_id, recipe)
    tool = project.tool(choice.tool)
    slots = bind_slots(project, flow, choice, overrides)
    return render_script(tool, flow, slots, design_name=project.design.design.name)


# ---------------------------- commands ------------------------------------- #
def cmd_validate(args: argparse.Namespace) -> int:
    project = _project(args)
    issues = project.validate()
    errors = [i for i in issues if i.level == "error"]
    for issue in issues:
        print(issue)
    if not issues:
        print("ok: design, flows, tools and recipes are consistent")
    return 1 if errors else 0


def cmd_tools(args: argparse.Namespace) -> int:
    project = _project(args)
    for tool in project.tools():
        stages = ", ".join(sorted(tool.stages)) or "-"
        print(f"{tool.tool:12} {tool.display_name:32} vendor={tool.vendor or '-':10} stages: {stages}")
    return 0


def cmd_flows(args: argparse.Namespace) -> int:
    project = _project(args)
    for flow in project.flows():
        print(f"{flow.stage:12} groups: {' -> '.join(flow.group_order)}")
    return 0


def cmd_recipes(args: argparse.Namespace) -> int:
    project = _project(args)
    for recipe in project.recipes(args.stage):
        params = ", ".join(f"{k}={v}" for k, v in recipe.params.items())
        print(f"{recipe.stage}/{recipe.recipe:16} {params:32} {recipe.note or ''}")
    return 0


def cmd_preview(args: argparse.Namespace) -> int:
    project = _project(args)
    print(_preview_text(project, args.stage, args.tool, args.recipe, _parse_sets(args.set)), end="")
    return 0


def cmd_diff(args: argparse.Namespace) -> int:
    project = _project(args)
    tools = [t.strip() for t in args.tools.split(",") if t.strip()]
    if len(tools) != 2:
        raise SFError("--tools expects exactly two tool ids, e.g. --tools genus,dc")
    overrides = _parse_sets(args.set)
    left = _preview_text(project, args.stage, tools[0], args.recipe, overrides).splitlines()
    right = _preview_text(project, args.stage, tools[1], args.recipe, overrides).splitlines()
    width = max((len(l) for l in left), default=0) + 4
    print(f"{tools[0]:<{width}}| {tools[1]}")
    print("-" * width + "+" + "-" * (width // 2))
    for i in range(max(len(left), len(right))):
        l = left[i] if i < len(left) else ""
        r = right[i] if i < len(right) else ""
        print(f"{l:<{width}}| {r}")
    return 0


def cmd_generate(args: argparse.Namespace) -> int:
    project = _project(args)
    run_dir, manifest, _script = generate_run(
        project, args.stage, args.tool, args.recipe, _parse_sets(args.set)
    )
    print(f"generated {manifest.run_id}")
    print(f"  script:   {run_dir / manifest.script}")
    print(f"  manifest: {run_dir / 'manifest.yaml'}")
    print("next: run the script in your EDA environment, then:")
    print(f"  sf ingest {run_dir}")
    return 0


def cmd_ingest(args: argparse.Namespace) -> int:
    project = _project(args)
    result = ingest_run(project, args.run_dir)
    print(f"status: {result.status}")
    for name, value in result.metrics.items():
        print(f"  {name:20} = {value if value is not None else '(unavailable)'}")
    for gate in result.gates:
        flag = {True: "PASS", False: "FAIL", None: "NO DATA"}[gate.passed]
        print(f"  gate {gate.id:20} [{flag}] {gate.metric} {gate.check}"
              + (f" — {gate.message}" if gate.message else ""))
    for s in result.suggestions:
        print(f"  suggest: {s}")
    if result.missing_reports:
        print(f"  missing reports: {', '.join(result.missing_reports)}")
    return 0 if result.status in ("pass", "warn") else 1


def cmd_gates(args: argparse.Namespace) -> int:
    result = load_ingest_result(Path(args.run_dir))
    if result is None:
        manifest = load_manifest(Path(args.run_dir))  # raises nicely if not a run dir
        print(f"run {manifest.run_id} has not been ingested yet — run: sf ingest {args.run_dir}")
        return 1
    print(json.dumps(result.model_dump(), indent=2))
    return 0 if result.status in ("pass", "warn") else 1


def cmd_runs(args: argparse.Namespace) -> int:
    project = _project(args)
    rows = list_runs(project, args.stage)
    if not rows:
        print("no runs yet — create one with: sf generate --stage synthesis")
        return 0
    for r in rows:
        status = r["status"] or ("ingested" if r["ingested"] else "awaiting reports")
        print(f"{r['run_id']:28} {r['created']}  [{status}]")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from .api.server import create_app

    app = create_app(args.project)
    uvicorn.run(app, host=args.host, port=args.port)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="sf", description="SiliconForge — one RTL-to-GDS flow, many tools."
    )
    parser.add_argument("--project", default=".", help="project directory (default: cwd)")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("validate", help="validate all project files").set_defaults(func=cmd_validate)
    sub.add_parser("tools", help="list available tools").set_defaults(func=cmd_tools)
    sub.add_parser("flows", help="list available stages").set_defaults(func=cmd_flows)

    p = sub.add_parser("recipes", help="list recipes")
    p.add_argument("--stage", default=None)
    p.set_defaults(func=cmd_recipes)

    for name, fn, needs_tool in (("preview", cmd_preview, True), ("generate", cmd_generate, True)):
        p = sub.add_parser(name, help=f"{name} a stage script")
        p.add_argument("--stage", required=True)
        p.add_argument("--tool", default=None if needs_tool else None)
        p.add_argument("--recipe", default=None)
        p.add_argument("--set", action="append", default=[], metavar="PARAM=VALUE")
        p.set_defaults(func=fn)

    p = sub.add_parser("diff", help="render two tools side by side (portability check)")
    p.add_argument("--stage", required=True)
    p.add_argument("--tools", required=True, help="two tool ids, e.g. genus,dc")
    p.add_argument("--recipe", default=None)
    p.add_argument("--set", action="append", default=[], metavar="PARAM=VALUE")
    p.set_defaults(func=cmd_diff)

    p = sub.add_parser("ingest", help="parse a run's reports and evaluate gates")
    p.add_argument("run_dir")
    p.set_defaults(func=cmd_ingest)

    p = sub.add_parser("gates", help="show a run's gate evaluation (JSON)")
    p.add_argument("run_dir")
    p.set_defaults(func=cmd_gates)

    p = sub.add_parser("runs", help="list runs")
    p.add_argument("--stage", default=None)
    p.set_defaults(func=cmd_runs)

    p = sub.add_parser("serve", help="start the API + GUI server")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.set_defaults(func=cmd_serve)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except SFError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
