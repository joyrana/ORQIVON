"""What the developer agent is shown: the files it may change, and read-only code around them.

A model that cannot see a class guesses its constructor. So besides the approved plan files it gets the
files they import, their neighbours, and the tests related to them, within what its context can hold.
"""

from __future__ import annotations

import ast
import posixpath
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

Read = Callable[[str], str | None]

WHOLE_FILE_CHARS = 12_000  # up to here a model returns the whole file; above, replacements
MAX_FILE_CHARS = 80_000
MAX_CONTEXT_CHARS = 120_000
CHARS_PER_TOKEN = 3.0  # below the usual 4 for code, so that an estimate errs on the side of fitting
MAX_READ_ONLY = 8

_JS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")
_JS_IMPORT = re.compile(r"""(?:from\s+|import\s+|require\(\s*|import\(\s*)["'](\.{1,2}/[^"']+)["']""")
_SOURCE = (".py", ".go", ".java", ".kt", ".cs", ".rb", ".rs", ".php", ".scala", ".c", ".h", ".cpp", *_JS)


@dataclass
class CodeContext:
    current: dict[str, str | None] = field(default_factory=dict)  # editable and tests; None = to be created
    tests: list[str] = field(default_factory=list)
    read_only: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def _stem_words(path: str) -> set[str]:
    stem = path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    return {w for w in re.split(r"[^a-z0-9]+", stem.lower()) if len(w) > 2 and w != "test"}


def _is_test_file(path: str) -> bool:
    from agentic_sdlc.execution.test_profiles import is_test_path

    return is_test_path(path)


def _python_imports(path: str, source: str, files: set[str]) -> Iterator[str]:
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return
    package = path.split("/")[:-1]
    for node in ast.walk(tree):
        names: list[list[str]] = []
        if isinstance(node, ast.Import):
            names = [a.name.split(".") for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            module = node.module.split(".") if node.module else []
            if node.level:
                module = package[: len(package) - node.level + 1] + module
            names = [module, *([*module, a.name] for a in node.names)]
        for parts in names:
            if not parts:
                continue
            for root in ("", "src/", "app/", "lib/"):
                base = root + "/".join(parts)
                yield from (p for p in (f"{base}.py", f"{base}/__init__.py") if p in files)


def _js_imports(path: str, source: str, files: set[str]) -> Iterator[str]:
    for m in _JS_IMPORT.finditer(source):
        base = posixpath.normpath(posixpath.join(posixpath.dirname(path), m.group(1)))
        stem = base.rsplit(".", 1)[0] if base.endswith(_JS) else base
        for ext in _JS:
            yield from (p for p in (f"{stem}{ext}", f"{base}{ext}", f"{base}/index{ext}") if p in files)


def imported_files(path: str, source: str, files: set[str]) -> list[str]:
    """Files of this repository that `source` imports."""
    if path.endswith(".py"):
        found = _python_imports(path, source, files)
    elif path.endswith(_JS):
        found = _js_imports(path, source, files)
    else:
        return []
    return [p for p in dict.fromkeys(found) if p != path]


def context_chars(context_window: int, max_output_tokens: int, overhead_chars: int) -> int:
    """Room for files in a model's context, after its answer and the rest of the prompt."""
    room = int((context_window - max_output_tokens) * CHARS_PER_TOKEN) - overhead_chars
    return max(0, min(MAX_CONTEXT_CHARS, room))


def build(read: Read, tree: list[str], plan_files: list[str], budget: int = MAX_CONTEXT_CHARS) -> CodeContext:
    out = CodeContext()
    files = set(tree)
    for path in plan_files:
        content = read(path) if path in files else None
        size = len(content or "")
        if size > MAX_FILE_CHARS or size > budget:
            why = (
                "is too large to edit safely"
                if size > MAX_FILE_CHARS
                else "does not fit in the model's context"
            )
            out.warnings.append(f"{path} {why} ({size} characters); not editable")
            continue
        out.current[path] = content
        budget -= size

    wanted = set().union(*(_stem_words(p) for p in plan_files)) if plan_files else set()
    related = [t for t in tree if _is_test_file(t) and t not in out.current and _stem_words(t) & wanted]
    for t in sorted(related, key=lambda t: (-len(_stem_words(t) & wanted), t))[:3]:
        content = read(t)
        if content is not None and len(content) <= min(MAX_FILE_CHARS, budget):
            out.current[t] = content
            out.tests.append(t)
            budget -= len(content)

    imported = [q for p, c in out.current.items() if c for q in imported_files(p, c, files)]
    folders = {(posixpath.dirname(p), p.rsplit(".", 1)[-1]) for p in plan_files if p.endswith(_SOURCE)}
    beside = [t for t in sorted(tree) if (posixpath.dirname(t), t.rsplit(".", 1)[-1]) in folders]
    share = budget // 2  # leave room: a longer prompt is slower, and later rounds add test output
    for p in dict.fromkeys([*imported, *beside]):
        if len(out.read_only) >= MAX_READ_ONLY:
            break
        if p in out.current or p in plan_files or _is_test_file(p):
            continue
        content = read(p)
        if content and content.strip() and len(content) <= share:
            out.read_only[p] = content
            share -= len(content)
    return out
