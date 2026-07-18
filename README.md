# SiliconForge

**One RTL-to-GDS flow, many tools.** A universal, portable, GUI-based
methodology where each stage is described once as tool-agnostic intent, and
every EDA tool — Cadence, Synopsys, or anything else — is just an **editable
data file** that translates that intent into its own commands.

```
design.yaml + flows/<stage>.yaml ──► bound parameters ──► tools/<tool>.yaml ──► script
     (what you have)                (tool-agnostic)       (user-owned mapping)   (Genus/DC/… Tcl)
                                                              ▲
reports ──► metrics (per-tool patterns) ──► gates + decisions ┘   (generate + parse loop)
```

## Why it's different

- **Tools are data, not code.** Every command, its arguments — and the ability
  to add more arguments — is specified by *you*, per tool, in YAML or in the
  GUI. Porting the methodology to a new tool means writing one file.
- **Intents are coarse groups.** All reads are ONE group, all writes are ONE
  group (`setup → read → elaborate → constrain → compile → report → write` for
  synthesis). Tools fill in the groups; the flow never changes.
- **Methodology-as-knowledge.** Flows carry the expert's *rationale* (the why),
  *gates* (metric guardrails: warn/stop), *decision rules* (what to try when a
  metric goes bad), and *recipes* (curated parameter bundles) — not just
  commands.
- **Files and GUI are equal views.** Human-readable, git-friendly YAML is the
  source of truth. Professionals edit files in a terminal; the GUI edits the
  same files and reloads from disk on every request. Nothing hides in a
  database.
- **Matches your expertise.** The GUI adapts: **Guided** (juniors — essential
  knobs, teaching notes, guardrails), **Standard** (full control), **Expert**
  (author mappings, gates and methodology). Same engine underneath.
- **Metric-gated closure.** You run the EDA tools; SiliconForge parses the
  reports into canonical metrics, evaluates the gates, and surfaces the
  captured expert reactions.

## Quick start

```bash
pip install -e .                      # backend + CLI
cd frontend && npm install && npm run build && cd ..   # GUI (optional)

cd examples/counter
sf validate                           # friendly cross-file checking
sf preview  --stage synthesis --tool genus       # see the Genus script
sf diff     --stage synthesis --tools genus,dc   # same intent, two vendors
sf generate --stage synthesis                    # create runs/synthesis/<id>/

# ... execute runs/synthesis/<id>/run.tcl in your EDA environment ...
# (no licenses handy? copy sample_reports/genus/*.rpt into the run's reports/)

sf ingest runs/synthesis/synthesis-genus-0001    # parse reports, evaluate gates
sf runs                                          # dashboard in a table
sf serve                                         # GUI + API at :8000
```

## Run it for you (execution layer)

SiliconForge can also *launch the tool* — locally or on **LSF** — track the job,
capture the log, and auto-ingest the gates. How a tool is invoked is data (a
`launch:` block in its YAML), so the runner stays tool-agnostic.

```bash
sf run    --stage synthesis --backend local      # generate + execute + ingest
sf submit --stage floorplan --backend lsf        # non-blocking bsub; returns a job id
sf status runs/floorplan/<id>                    # poll job state
sf logs   runs/floorplan/<id> --tail 40          # tail the log
sf pipeline --backend local                      # run configured stages in order,
                                                 #   halting at the first stop-gate
```

Site setup (licenses, `module load`, `source …`) goes in `design.yaml` under
`environment.setup`; LSF queue/cores/resource under `lsf:`. The GUI's **Run** tab
does the same with a backend selector, live status, streaming log, and gate
lights; the dashboard has a **Run pipeline** button.

## The loop

1. **Generate** — binds your design + parameters into the chosen tool's mapping
   and writes `runs/<stage>/<run-id>/` with the script, a manifest (every bound
   value, for audit), and a snapshot of the exact mapping used.
2. **Run** — locally or on LSF via `sf run`/`sf submit` (or run the script
   yourself). Execution state lands in `exec.yaml`, output in `log.txt`.
3. **Ingest** — SiliconForge parses the reports using the tool's metric
   patterns, evaluates the flow's gates, and surfaces the expert's decision
   rules. `sf pipeline` chains all three across stages and stops on a stop-gate.

## Project layout (files are the source of truth)

```
your-project/
├── design.yaml          # the design: RTL, SDC, libraries, per-stage tool+recipe
├── tools/               # optional: project tool mappings (shadow the defaults)
├── flows/               # optional: project stage definitions
├── recipes/             # optional: project recipes
└── runs/                # generated: one dir per run (script, manifest, metrics)
```

Packaged defaults live in `siliconforge/data/` (flows, tools, recipes). A
project file with the same id shadows the packaged one — copy, edit, done.

### A tool is one file

```yaml
# tools/genus.yaml (excerpt) — commands in, metrics out. No code.
stages:
  synthesis:
    groups:
      read:
        - { cmd: read_hdl, args: ["-sv", "{rtl_files}"] }
      write:
        - { cmd: write_hdl, args: [">", "{out.netlist}"] }
metrics:
  worst_slack_ns:
    from: rpt.timing
    pattern: 'Timing slack\s*:\s*(-?[\d.]+)\s*ps'
    scale: 0.001
```

`{slot}` references bind design/parameter values (`{{...}}` escapes literal Tcl
braces); `when:` skips a command when its slot is empty; `foreach:` emits one
command per list element; `raw:` blocks are a verbatim escape hatch anchored
before/after any group.

### Methodology lives in the flow

```yaml
# flows/synthesis.yaml (excerpt)
knowledge:
  rationale:
    compile: "Generic -> map -> opt at matched effort; final opt recovers timing."
  gates:
    - { id: setup_slack_ok, metric: worst_slack_ns, check: ">= 0", on_fail: warn,
        message: "Setup timing is negative after synthesis." }
  decisions:
    - { when: "worst_slack_ns < 0",
        suggest: "Raise effort to 'high'; audit false/multicycle paths first." }
```

Juniors see this knowledge as teaching notes, traffic lights and "what to try
next" suggestions; experts author it. That's the point.

## Status & roadmap

**Full RTL→GDS on real silicon tools.** SiliconForge drives a complete flow on a
real **TSMC 65nm** PDK through real **Cadence Genus + Innovus** (in a Docker
container) — verified end to end on the `examples/counter65` MAC:

    synthesis (Genus, real DFT scan) → floorplan → place-opt → CTS → route + SI-opt → GDS

produced by `sf pipeline --backend docker --from synthesis --to route`, with every
methodology gate green (timing, congestion, clock skew, DRC) and metrics parsed
from real tool reports. Highlights delivered so far:

- **Engine**: schema/loader/binding/renderer, metric extraction, gates/decisions,
  run manifests + ingest; **Docker execution backend** (`docker exec` into the
  tool container); auto-threaded stage handoff (`from: prev.out.*`).
- **Tools as data**: Genus + Design Compiler (synthesis), Fusion Compiler (RTL→GDS,
  multivoltage), and **Innovus** (floorplan/place/CTS/route on 65nm).
- **Configurable DFT/scan** (design-wide `dft:` block — Genus stitches chains +
  scandef, Innovus reads it for scan-aware place/reorder) and **user Tcl hooks**
  (inject anywhere: before/after any group or command id, with slot substitution).
- **74 tests** (golden scripts, parsing, gates, API, hooks/DFT, plus metric tests
  against captured *real* Genus & Innovus reports).

Next: signoff (Tempus / PrimeTime, Quantus / StarRC, PVS / ICV / Calibre), MMMC
multi-corner, and the AI layer for time-to-silicon (recipe suggestion, parameter
tuning, report triage, closure guidance) over the accumulated runs + methodology.

> Real-tool note: the tool container must have the `en_US` locale generated
> (`localedef -c -i en_US -f ISO-8859-1 en_US`) or Innovus `optDesign` aborts in
> `std::locale`; the license date is faked per-project via `environment.command_prefix`.

## Development

```bash
pip install -e ".[dev]"
python -m pytest            # 74 tests: golden scripts, parsing, gates, API, DFT/hooks, real reports
cd frontend && npm run dev  # GUI dev server (proxies /api to sf serve)
```
