#!/usr/bin/env python3
"""Run the sample delivery with whatever model is configured, and record how far it gets.

    python3 scripts/measure_delivery.py --base-url http://localhost:8000 --report delivery.json

scripts/smoke_slice.py checks that the product works, so it expects exact results. This measures a
model: a run that stops because the model's work was not good enough is a result, not a failure of
this script. It approves each gate as the right role, so the only thing being tested is the model.
Exits non-zero only when nothing could be measured.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from smoke_slice import BRD, Api, expect, multipart

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
GATE_ROLE = {
    "architecture": "reviewer",
    "implementation_scope": "owner",
    "release_staging": "approver",
}
FINISHED = ("completed", "escalated", "failed", "cancelled")


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--base-url", default="http://localhost:8000")
    ap.add_argument(
        "--timeout", type=float, default=14400, help="seconds for the whole run"
    )
    ap.add_argument("--report", type=Path, required=True)
    args = ap.parse_args()
    api = Api(args.base_url)
    started = time.monotonic()

    def ok(
        want: int, method: str, path: str, who: str, body: Any = None, **kw: Any
    ) -> Any:
        status, out = api.call(method, path, who, body, **kw)
        expect(status == want, f"{method} {path}", out)
        return out

    pid = ok(
        201,
        "POST",
        "/projects",
        "owner",
        {"name": f"Model measurement {int(time.time())}"},
    )["id"]
    for who, role in [
        ("engineer", "engineer"),
        ("reviewer", "reviewer"),
        ("qa", "qa"),
        ("approver", "release_approver"),
    ]:
        ok(
            201,
            "POST",
            f"/projects/{pid}/members",
            "owner",
            {"email": f"{who}@example.dev", "role": role},
        )
    raw, ctype = multipart({"kind": "brd"}, "file", BRD.name, BRD.read_bytes(), DOCX)
    doc = ok(
        202,
        "POST",
        f"/projects/{pid}/documents",
        "engineer",
        raw=raw,
        content_type=ctype,
    )

    report: dict[str, Any] = {
        "document": doc.get("id"),
        "gates": [],
        "result": "timed out",
    }
    reqs: list[Any] = []
    while time.monotonic() - started < args.timeout and not reqs:
        time.sleep(10)
        reqs = ok(200, "GET", f"/projects/{pid}/requirements", "reviewer")
    report["requirements"] = len(reqs)
    report["requirements_seconds"] = round(time.monotonic() - started)
    if reqs:
        print(
            f"{len(reqs)} requirements after {report['requirements_seconds']}s",
            flush=True,
        )
        repo = ok(
            201,
            "POST",
            f"/projects/{pid}/repositories",
            "owner",
            {
                "name": "sample-task-service",
                "kind": "fixture",
                "location": "sample-task-service",
            },
        )
        run_id = ok(
            202,
            "POST",
            f"/projects/{pid}/runs",
            "engineer",
            {"repository_id": repo["id"]},
        )["id"]
        run: dict[str, Any] = {}
        stage = None
        while time.monotonic() - started < args.timeout:
            run = ok(200, "GET", f"/projects/{pid}/runs/{run_id}", "owner")
            if run["current_stage"] != stage:
                stage = run["current_stage"]
                print(
                    f"{round(time.monotonic() - started)}s {run['status']} {stage}",
                    flush=True,
                )
            if run["status"] in FINISHED:
                break
            for a in run["approvals"]:
                if a["status"] == "pending" and a["gate"] in GATE_ROLE:
                    ok(
                        200,
                        "POST",
                        f"/projects/{pid}/approvals/{a['id']}/decision",
                        GATE_ROLE[a["gate"]],
                        {
                            "decision": "approved",
                            "comment": "Approved to measure the model",
                        },
                    )
                    report["gates"].append(a["gate"])
            time.sleep(10)
        report["result"] = run["status"] if run["status"] in FINISHED else "timed out"
        report["stage"] = run["current_stage"]
        report["counters"] = run["counters"]
        report["escalation"] = (run.get("outcome") or {}).get("escalation") or run.get(
            "error"
        )
        report["skills"] = [
            {
                k: a[k]
                for k in (
                    "stage",
                    "skill_id",
                    "strategy",
                    "model_ref",
                    "status",
                    "attempts",
                    "duration_ms",
                    "error",
                )
            }
            for a in run["agent_runs"]
        ]
        tests = ok(200, "GET", f"/projects/{pid}/test-runs?run_id={run_id}", "qa")
        report["tests"] = [
            {k: x.get(k) for k in ("suite", "attempt", "status", "totals")}
            for x in tests
        ]
        changes = ok(
            200,
            "GET",
            f"/projects/{pid}/code-changes?run_id={run_id}&include_diff=true",
            "reviewer",
        )
        defects = ok(200, "GET", f"/projects/{pid}/defects?run_id={run_id}", "qa")
        report["defects"] = [
            {
                k: d[k]
                for k in (
                    "criterion_key",
                    "status",
                    "found_in_attempt",
                    "fixed_in_attempt",
                    "actual",
                )
            }
            for d in defects
        ]
        for c in changes:
            print(f"--- attempt {c['attempt']}\n{c.get('diff')}", flush=True)
    report["usage"] = ok(200, "GET", f"/projects/{pid}/usage", "owner")
    report["seconds"] = round(time.monotonic() - started)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2, default=str))
    print(json.dumps(report, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
