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
    execute_run,
    generate_run,
    ingest_run,
    list_runs,
    preview_stage,
    read_log,
    refresh_exec,
    run_pipeline,
    run_stage,
)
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
    return preview_stage(project, stage, tool_id, recipe, overrides)["script"]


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


def _print_ingest(result) -> None:
    print(f"gates: {result.status}")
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


def cmd_ingest(args: argparse.Namespace) -> int:
    project = _project(args)
    result = ingest_run(project, args.run_dir)
    _print_ingest(result)
    return 0 if result.status in ("pass", "warn") else 1


def cmd_run(args: argparse.Namespace) -> int:
    project = _project(args)
    run_dir, state, ingest = run_stage(
        project, args.stage, args.tool, args.recipe, _parse_sets(args.set),
        backend=args.backend, wait=True,
    )
    exit_note = f" (exit {state.exit_code})" if state.exit_code is not None else ""
    print(f"run {run_dir.name}: exec {state.status}{exit_note}   log: {run_dir / 'log.txt'}")
    if ingest is not None:
        _print_ingest(ingest)
        return 0 if ingest.status in ("pass", "warn") else 1
    print("execution did not succeed — inspect the log above")
    return 1


def cmd_submit(args: argparse.Namespace) -> int:
    project = _project(args)
    run_dir, _m, _s = generate_run(project, args.stage, args.tool, args.recipe, _parse_sets(args.set))
    state = execute_run(project, run_dir, backend=args.backend, wait=False)
    job = f" job {state.job_id}" if state.job_id else ""
    print(f"submitted {run_dir.name}: {state.status}{job}")
    print(f"  poll:   sf status {run_dir}")
    print(f"  ingest: sf ingest {run_dir}   (once succeeded)")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    project = _project(args)
    state = refresh_exec(project, Path(args.run_dir))
    if state is None:
        print("no execution state — run it first with: sf run / sf submit")
        return 1
    job = f"  job {state.job_id}" if state.job_id else ""
    exit_note = f"  exit {state.exit_code}" if state.exit_code is not None else ""
    print(f"backend: {state.backend}")
    print(f"status:  {state.status}{job}{exit_note}")
    if state.host:
        print(f"host:    {state.host}")
    return 0 if state.status != "failed" else 1


def cmd_logs(args: argparse.Namespace) -> int:
    print(read_log(Path(args.run_dir), tail=args.tail), end="")
    return 0


def cmd_pipeline(args: argparse.Namespace) -> int:
    project = _project(args)
    results = run_pipeline(project, args.from_stage, args.to_stage, backend=args.backend)
    if not results:
        print("no configured stages to run — set flow.<stage>.tool in design.yaml")
        return 0
    for r in results:
        line = f"{r['stage']:12} exec={r['exec_status']:10} gate={r['gate_status'] or '-'}"
        if r.get("halt"):
            line += f"   HALT: {r['halt']}"
        print(line)
        for s in r.get("suggestions", []):
            print(f"    suggest: {s}")
    return 1 if any(r.get("halt") for r in results) else 0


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


def cmd_tech_scan(args: argparse.Namespace) -> int:
    """Draft a tech.yaml corner catalog from a PDK lib/ directory."""
    from .core.techscan import draft_yaml, scan_lib_dir

    lib_dir = Path(args.lib_dir)
    if not lib_dir.is_dir():
        raise SFError(f"not a directory: {lib_dir}")
    corners, leftovers = scan_lib_dir(lib_dir, pdk_var=args.pdk_var)
    if not corners:
        raise SFError(
            f"no TSMC-style '<family><proc><V>v<T>c.lib' names found in {lib_dir} "
            f"({len(leftovers)} other .lib files)"
        )
    text = draft_yaml(corners, leftovers)
    if args.out:
        Path(args.out).write_text(text)
        print(f"draft written to {args.out} ({len(corners)} corners)")
    else:
        print(text, end="")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="sf", description="SiliconForge — one RTL-to-GDS flow, many tools.",
        epilog="exit codes: 0 ok · 1 run/gate failure (run, ingest, pipeline, status) "
               "· 2 configuration or I/O error",
    )
    parser.add_argument("--project", default=".", help="project directory (default: cwd)")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("validate", help="validate all project files").set_defaults(func=cmd_validate)
    sub.add_parser("tools", help="list available tools").set_defaults(func=cmd_tools)

    p = sub.add_parser("tech", help="tech/PDK helpers")
    tech_sub = p.add_subparsers(dest="tech_command", required=True)
    p = tech_sub.add_parser(
        "scan", help="draft a corner catalog from a PDK lib/ directory (filename PVT parsing)"
    )
    p.add_argument("lib_dir", help="host path to the PDK's lib/ dir (the .lib files)")
    p.add_argument("--pdk-var", default="PDK", help="var name used in drafted paths (default: PDK)")
    p.add_argument("--out", default=None, help="write the draft here instead of stdout")
    p.set_defaults(func=cmd_tech_scan)
    sub.add_parser("flows", help="list available stages").set_defaults(func=cmd_flows)

    p = sub.add_parser("recipes", help="list recipes")
    p.add_argument("--stage", default=None)
    p.set_defaults(func=cmd_recipes)

    for name, fn in (("preview", cmd_preview), ("generate", cmd_generate)):
        p = sub.add_parser(name, help=f"{name} a stage script")
        p.add_argument("--stage", required=True)
        p.add_argument("--tool", default=None)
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

    for name, fn, blocking in (("run", cmd_run, True), ("submit", cmd_submit, False)):
        help_ = "generate + execute + ingest a stage" if blocking else "generate + submit a stage (non-blocking)"
        p = sub.add_parser(name, help=help_)
        p.add_argument("--stage", required=True)
        p.add_argument("--tool", default=None)
        p.add_argument("--recipe", default=None)
        p.add_argument("--set", action="append", default=[], metavar="PARAM=VALUE")
        p.add_argument("--backend", default="local", choices=["local", "lsf", "docker"])
        p.set_defaults(func=fn)

    p = sub.add_parser("status", help="show a run's execution status")
    p.add_argument("run_dir")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("logs", help="print a run's log")
    p.add_argument("run_dir")
    p.add_argument("--tail", type=int, default=None)
    p.set_defaults(func=cmd_logs)

    p = sub.add_parser("pipeline", help="run configured stages in order, halting on a stop gate")
    p.add_argument("--from", dest="from_stage", default=None)
    p.add_argument("--to", dest="to_stage", default=None)
    p.add_argument("--backend", default="local", choices=["local", "lsf", "docker"])
    p.set_defaults(func=cmd_pipeline)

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
    except OSError as e:
        # Filesystem problems (permissions, missing dirs, run-id collisions that
        # exhausted retries) get the same friendly contract as SFError.
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
