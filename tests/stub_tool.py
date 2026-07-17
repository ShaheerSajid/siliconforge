"""A stub EDA tool for tests: pretends to run, writing canned reports.

LocalRunner invokes it as ``python stub_tool.py <script>`` inside a run dir. It
reads ``manifest.yaml`` to find the report slots and writes a passing report to
each (or a multivoltage-violating one when ``STUB_FAIL_STAGE`` matches the
stage, to exercise a stop-gate halt).
"""

from __future__ import annotations

import os
import pathlib
import sys

import yaml


def _content(stage: str) -> str:
    fail = os.environ.get("STUB_FAIL_STAGE")
    mv = (
        "Information: Total 2 MV-071 violations. (MV-080)"
        if fail == stage
        else "Information: Total 0 MV-080 violations. (MV-080)"
    )
    return (
        "WNS 0.050\n"
        "TNS 0.000\n"
        "No. of Violating Paths: 0\n"
        "Design Area: 100.0\n"
        "Total Dynamic Power = 1.00 mW\n"
        "Both Dirs | 0\n"
        "Global Skew : 0.050\n"
        "Total violations : 0\n"
        f"{mv}\n"
    )


def main() -> int:
    cwd = pathlib.Path.cwd()
    manifest = yaml.safe_load((cwd / "manifest.yaml").read_text())
    text = _content(manifest.get("stage", ""))
    reports = manifest.get("reports", {}) or {}
    for rel in reports.values():
        p = cwd / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    print(f"[stub] ran {manifest.get('stage')} -> wrote {len(reports)} reports")
    if os.environ.get("STUB_EXIT"):
        return int(os.environ["STUB_EXIT"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
