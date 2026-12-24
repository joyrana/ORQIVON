"""Are the built-in domain packs recent, and do their sources still exist? Run weekly in CI.

Exits with 1 if a pack is due for review or a source is gone (404 or 410). A site that blocks scripts or is
down for a moment is only reported: that says nothing about the source.
"""

from __future__ import annotations

import sys

import httpx

from agentic_sdlc.knowledge import domains


def main() -> int:
    failed = False
    headers = {"User-Agent": "Mozilla/5.0 (compatible; ORQIVON link check)"}
    with httpx.Client(timeout=30, follow_redirects=True, headers=headers) as client:
        for pack in domains.available().values():
            if pack.stale():
                failed = True
                print(f"{pack.id}: last checked on {pack.as_of}; review its rules and update as_of")
            for url in sorted({f.source for f in pack.facts.values()}):
                try:
                    status = client.get(url).status_code
                except httpx.HTTPError as exc:
                    print(f"{pack.id}: no answer from {url} ({type(exc).__name__})")
                    continue
                if status in (404, 410):
                    failed = True
                    print(f"{pack.id}: gone ({status}): {url}")
                elif status >= 400:
                    print(f"{pack.id}: HTTP {status} from {url}")
    print("domain packs need attention" if failed else "domain packs ok")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
