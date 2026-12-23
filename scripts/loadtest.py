"""Load test for a running ORQIVON: how fast the API answers, and how fast workers get through intake.

    python scripts/loadtest.py --base http://localhost:8000 --token dev_owner --users 20 --seconds 30

Each simulated user opens pages the way the web app does (projects, one project's summary, requirements,
backlog, approvals, traceability) with a short pause between them, and now and then saves a change. Then
documents are uploaded together and the time until all are processed is measured. Exits with 1 if a limit
is missed. Use a test installation: it creates projects and leaves them there. Raise RATE_LIMIT_PER_MINUTE
there, because all users share one token.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

BRD = Path(__file__).resolve().parent.parent / "samples/documents/task-title-validation-brd.docx"
PAGES = {
    "projects": "/projects",
    "me": "/me",
    "summary": "/projects/{p}/summary",
    "requirements": "/projects/{p}/requirements",
    "backlog": "/projects/{p}/backlog",
    "approvals": "/projects/{p}/approvals",
    "impact": "/projects/{p}/knowledge/impact?ref=FR-001",
}


def percentile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * q))] if ordered else 0.0


class Load:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client
        self.times: dict[str, list[float]] = {}
        self.errors: dict[str, int] = {}

    async def call(self, name: str, method: str, path: str, **kwargs: Any) -> httpx.Response | None:
        start = time.perf_counter()
        try:
            r = await self.client.request(method, "/api/v1" + path, **kwargs)
            failed = r.status_code >= 400 and r.status_code != 409
        except httpx.HTTPError:
            r, failed = None, True
        self.times.setdefault(name, []).append((time.perf_counter() - start) * 1000)
        if failed:
            self.errors[name] = self.errors.get(name, 0) + 1
        return r

    async def user(self, projects: list[str], until: float, think: float) -> None:
        while time.monotonic() < until:
            p = random.choice(projects)
            if random.random() < 0.05:
                r = await self.call("read before save", "GET", f"/projects/{p}")
                if r is not None and r.status_code == 200:
                    body = {
                        "expected_version": r.json()["version"],
                        "goals": f"Load {uuid.uuid4().hex[:8]}",
                    }
                    await self.call("save", "PATCH", f"/projects/{p}", json=body)
            else:
                name = random.choice(list(PAGES))
                await self.call(name, "GET", PAGES[name].format(p=p))
            await asyncio.sleep(random.uniform(0.5, 1.5) * think)


async def upload(client: httpx.AsyncClient, project: str) -> None:
    files = {"file": (f"{uuid.uuid4().hex[:8]}.docx", BRD.read_bytes())}
    r = await client.post(
        f"/api/v1/projects/{project}/documents", files=files, data={"kind": "brd"}
    )
    r.raise_for_status()


async def processed(client: httpx.AsyncClient, project: str) -> bool:
    r = await client.get(f"/api/v1/projects/{project}/requirements")
    r.raise_for_status()
    return bool(r.json())


async def new_projects(client: httpx.AsyncClient, n: int) -> list[str]:
    out = []
    for i in range(n):
        r = await client.post("/api/v1/projects", json={"name": f"Load test {i} {uuid.uuid4().hex[:6]}"})
        r.raise_for_status()
        out.append(r.json()["id"])
    return out


async def intake(client: httpx.AsyncClient, projects: list[str], timeout: float) -> float:
    start = time.monotonic()
    await asyncio.gather(*(upload(client, p) for p in projects))
    waiting = set(projects)
    while waiting:
        if time.monotonic() - start > timeout:
            raise SystemExit(f"error: {len(waiting)} documents were not processed within {timeout:.0f} s")
        await asyncio.sleep(0.25)
        waiting -= {p for p in list(waiting) if await processed(client, p)}
    return time.monotonic() - start


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default="http://localhost:8000")
    ap.add_argument("--token", default="dev_owner")
    ap.add_argument("--users", type=int, default=20)
    ap.add_argument("--seconds", type=float, default=30)
    ap.add_argument("--think", type=float, default=1.0, help="average pause between a user's requests (s)")
    ap.add_argument("--documents", type=int, default=20)
    ap.add_argument("--max-p95-ms", type=float, default=1000)
    ap.add_argument("--max-error-rate", type=float, default=0.001)
    ap.add_argument("--min-documents-per-minute", type=float, default=0)
    ap.add_argument("--json", action="store_true", help="print the result as JSON only")
    a = ap.parse_args()

    limits = httpx.Limits(max_connections=a.users + 10, max_keepalive_connections=a.users + 10)
    headers = {"Authorization": f"Bearer {a.token}"}
    async with httpx.AsyncClient(base_url=a.base, headers=headers, limits=limits, timeout=60) as client:
        projects = await new_projects(client, a.documents)
        intake_s = await intake(client, projects, timeout=600)
        load = Load(client)
        start = time.monotonic()
        await asyncio.gather(*(load.user(projects, start + a.seconds, a.think) for _ in range(a.users)))
        elapsed = time.monotonic() - start

    every = [t for ts in load.times.values() for t in ts]
    result = {
        "users": a.users,
        "requests": len(every),
        "requests_per_second": round(len(every) / elapsed, 1),
        "p50_ms": round(percentile(every, 0.50)),
        "p95_ms": round(percentile(every, 0.95)),
        "p99_ms": round(percentile(every, 0.99)),
        "error_rate": round(sum(load.errors.values()) / max(1, len(every)), 5),
        "documents_per_minute": round(a.documents / intake_s * 60, 1),
        "p95_by_request_ms": {k: round(percentile(v, 0.95)) for k, v in sorted(load.times.items())},
        "errors": load.errors,
    }
    missed = [
        text
        for bad, text in (
            (result["p95_ms"] > a.max_p95_ms, f"p95 above {a.max_p95_ms:.0f} ms"),
            (result["error_rate"] > a.max_error_rate, f"error rate above {a.max_error_rate}"),
            (
                result["documents_per_minute"] < a.min_documents_per_minute,
                f"fewer than {a.min_documents_per_minute} documents a minute",
            ),
        )
        if bad
    ]
    print(json.dumps({**result, "missed": missed}, indent=2))
    return 1 if missed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
