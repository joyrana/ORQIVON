"""Check that every file that states ORQIVON's version agrees, and read a version's release notes.

    python scripts/release_check.py                 the files agree with each other
    python scripts/release_check.py 0.2.0           ... and with this version, which the changelog has
    python scripts/release_check.py 0.2.0 --notes   print that version's changelog section

Only the standard library, so CI can run it before installing anything.
"""

from __future__ import annotations

import json
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _match(path: str, pattern: str) -> str:
    found = re.search(pattern, (ROOT / path).read_text(), re.M)
    if not found:
        sys.exit(f"{path}: no version found")
    return found[1]


def versions() -> dict[str, str]:
    api, web, chart = "services/api", "apps/web", "infrastructure/helm/agentic-sdlc/Chart.yaml"
    project = tomllib.loads((ROOT / api / "pyproject.toml").read_text())
    lock = tomllib.loads((ROOT / api / "uv.lock").read_text())
    npm_lock = json.loads((ROOT / web / "package-lock.json").read_text())
    return {
        f"{api}/pyproject.toml": project["project"]["version"],
        f"{api}/uv.lock": next(p["version"] for p in lock["package"] if p["name"] == "agentic-sdlc"),
        f"{api}/src/agentic_sdlc/__init__.py": _match(
            f"{api}/src/agentic_sdlc/__init__.py", r'^__version__ = "(.+)"$'
        ),
        f"{api}/openapi.json": json.loads((ROOT / api / "openapi.json").read_text())["info"]["version"],
        f"{web}/package.json": json.loads((ROOT / web / "package.json").read_text())["version"],
        f"{web}/package-lock.json": npm_lock["version"],
        f"{web}/package-lock.json (root package)": npm_lock["packages"][""]["version"],
        f"{chart} (version)": _match(chart, r"^version: (\S+)$"),
        f"{chart} (appVersion)": _match(chart, r'^appVersion: "(.+)"$'),
    }


def notes(version: str) -> str:
    text = (ROOT / "CHANGELOG.md").read_text()
    found = re.search(rf"^## \[{re.escape(version)}\][^\n]*\n(.*?)(?=^## \[|\Z)", text, re.M | re.S)
    body = found[1].strip() if found else ""
    if not body:
        sys.exit(f"CHANGELOG.md has no notes for {version}")
    return body


def main(args: list[str]) -> int:
    wanted = next((a for a in args if not a.startswith("-")), None)
    if "--notes" in args:
        if wanted is None:
            sys.exit("--notes needs a version")
        print(notes(wanted))
        return 0
    found = versions()
    expected = wanted or found["services/api/pyproject.toml"]
    wrong = {path: v for path, v in found.items() if v != expected}
    for path, v in wrong.items():
        print(f"{path}: {v}, expected {expected}")
    if wanted:
        notes(wanted)
    if not wrong:
        print(f"ok   version {expected} in {len(found)} places")
    return 1 if wrong else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
