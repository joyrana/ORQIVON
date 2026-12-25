"""Data-flow analysis for Python: does something a caller controls reach a dangerous call?

The line rules in `code_rules` see `cursor.execute(sql)` and know nothing about `sql`. This follows values
within a file: from request data, route parameters, `input()` and `sys.argv`, through assignments, string
building, containers and the file's own functions, to the calls where they do harm.

`taint_js` does the same for JavaScript and TypeScript. The limits are deliberate and worth knowing: one
file at a time, no aliasing through objects, and a call it doesn't know passes taint on. For more, or for
other languages, add Semgrep or CodeQL as a SARIF analyser.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field

from agentic_sdlc.security.findings import Finding, Severity


@dataclass(frozen=True)
class Sink:
    rule: str
    severity: Severity
    title: str
    fix: str
    cwe: str


COMMAND = Sink(
    "taint-command",
    "critical",
    "Caller-controlled value in a shell command",
    "Pass an argument list without a shell.",
    "CWE-78",
)
CODE = Sink(
    "taint-code",
    "critical",
    "Caller-controlled value is executed as code",
    "Never evaluate input; parse it.",
    "CWE-94",
)
SQL = Sink("taint-sql", "critical", "Caller-controlled value in SQL text", "Use bound parameters.", "CWE-89")
UNPICKLE = Sink(
    "taint-deserialize",
    "critical",
    "Caller-controlled data is deserialized",
    "Use JSON or another data-only format.",
    "CWE-502",
)
PATH = Sink(
    "taint-path",
    "high",
    "Caller-controlled file path",
    "Resolve the path and check that it stays inside the directory you mean, or look files up by id.",
    "CWE-22",
)
SSRF = Sink(
    "taint-ssrf",
    "high",
    "Caller-controlled URL is fetched by the server",
    "Fetch only from an allow-list of hosts.",
    "CWE-918",
)
TEMPLATE = Sink(
    "taint-template",
    "critical",
    "Caller-controlled template source",
    "Keep templates in files and pass values as variables.",
    "CWE-1336",
)
REDIRECT = Sink(
    "taint-redirect",
    "medium",
    "Caller-controlled redirect target",
    "Redirect only to paths on your own site.",
    "CWE-601",
)

# Someone who runs a tool may choose what it opens or fetches; they have those rights already.
OWN_CHOICE = frozenset({PATH.rule, SSRF.rule})

REQUEST_NAMES = {"request", "req", "flask.request"}
REQUEST_FIELDS = {
    "args", "form", "values", "json", "data", "files", "cookies", "headers", "query_params", "path_params",
    "GET", "POST", "body", "query_string", "get_json", "get_data", "stream", "url", "path", "META", "COOKIES",
}  # fmt: skip
ROUTE_DECORATORS = {"route", "get", "post", "put", "patch", "delete", "websocket", "api_view"}
# Framework-provided parameters of a route that callers do not control.
INJECTED = {"Depends", "Security", "BackgroundTasks", "Session", "AsyncSession", "Response", "Request"}
CLEAN_EVERYWHERE = {
    "int", "float", "bool", "len", "uuid.UUID", "UUID", "hash", "isinstance", "date.fromisoformat",
    "datetime.fromisoformat", "Decimal", "decimal.Decimal", "ipaddress.ip_address",
}  # fmt: skip
CLEANS: dict[str, frozenset[str]] = {
    "shlex.quote": frozenset({COMMAND.rule}),
    "os.path.basename": frozenset({PATH.rule}),
    "secure_filename": frozenset({PATH.rule}),
    "werkzeug.utils.secure_filename": frozenset({PATH.rule}),
}
# Query builders (SQLAlchemy, Django) bind the values they are given.
SQL_BUILDERS = {
    "select", "insert", "update", "delete", "where", "filter", "filter_by", "exclude", "having", "values",
    "outerjoin", "order_by", "limit", "offset", "on_conflict_do_update",
}  # fmt: skip
INJECTED_NAMES = {"self", "request", "db", "session", "conn", "principal", "current_user", "settings"}
TEMPLATES = {"render_template_string", "flask.render_template_string", "Template", "jinja2.Template"}
FILES = {"open", "io.open", "os.remove", "os.unlink", "shutil.rmtree", "send_file", "FileResponse"}
HTTP_CLIENTS = {"requests", "httpx", "urllib.request"}
HTTP_VERBS = {"get", "post", "put", "patch", "delete", "head", "options", "request", "urlopen", "stream"}


@dataclass(frozen=True)
class Taint:
    """Where a value came from; `clean` lists the sinks it has been made safe for."""

    source: str
    line: int
    clean: frozenset[str] = frozenset()
    # Set while a function's own parameter is followed, to learn what the function does with it.
    param: int | None = None


Value = tuple[Taint, ...]


@dataclass
class Summary:
    """What a function in this file does with each parameter."""

    returns: set[int] = field(default_factory=set)
    returns_source: Value = ()
    sinks: dict[int, list[tuple[Sink, int]]] = field(default_factory=dict)


def _dotted(node: ast.AST) -> str:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return ""


def _merge(*values: Value) -> Value:
    seen: dict[tuple[str, int, int | None], Taint] = {}
    for v in values:
        for t in v:
            key = (t.source, t.line, t.param)
            old = seen.get(key)
            seen[key] = t if old is None else Taint(t.source, t.line, t.clean & old.clean, t.param)
    return tuple(seen.values())


class _Function:
    """Walks one function body in order, tracking which names hold caller-controlled values."""

    def __init__(self, module: _Module, env: dict[str, Value], summary: Summary) -> None:
        self.module, self.env, self.summary = module, env, summary

    # -------------------------------------------------------------- statements

    def body(self, stmts: list[ast.stmt]) -> None:
        for s in stmts:
            self.stmt(s)

    def stmt(self, s: ast.stmt) -> None:
        if isinstance(s, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            return  # analysed on its own
        if isinstance(s, ast.Assign):
            v = self.expr(s.value)
            for t in s.targets:
                self.assign(t, v)
        elif isinstance(s, ast.AnnAssign) and s.value is not None:
            self.assign(s.target, self.expr(s.value))
        elif isinstance(s, ast.AugAssign):
            self.assign(s.target, _merge(self.expr(s.target), self.expr(s.value)))
        elif isinstance(s, ast.Return) and s.value is not None:
            for taint in self.expr(s.value):
                if taint.param is not None:
                    self.summary.returns.add(taint.param)
                else:
                    self.summary.returns_source = _merge(self.summary.returns_source, (taint,))
        elif isinstance(s, ast.If):
            self.expr(s.test)
            self.branches([s.body, s.orelse])
        elif isinstance(s, ast.For | ast.AsyncFor):
            self.assign(s.target, self.expr(s.iter))
            # Twice: a value built up in the loop reaches uses earlier in its body.
            self.branches([[*s.body, *s.body, *s.orelse], []])
        elif isinstance(s, ast.While):
            self.expr(s.test)
            self.branches([[*s.body, *s.body, *s.orelse], []])
        elif isinstance(s, ast.With | ast.AsyncWith):
            for item in s.items:
                v = self.expr(item.context_expr)
                if item.optional_vars is not None:
                    self.assign(item.optional_vars, v)
            self.body(s.body)
        elif isinstance(s, ast.Try):
            self.body(s.body)
            self.branches([h.body for h in s.handlers] + [s.orelse])
            self.body(s.finalbody)
        elif isinstance(s, ast.Match):
            v = self.expr(s.subject)
            for case in s.cases:
                for n in ast.walk(case.pattern):
                    if isinstance(n, ast.MatchAs | ast.MatchStar) and n.name:
                        self.env[n.name] = v
            self.branches([c.body for c in s.cases])
        else:
            for child in ast.iter_child_nodes(s):
                if isinstance(child, ast.expr):
                    self.expr(child)

    def branches(self, bodies: list[list[ast.stmt]]) -> None:
        """A name is tainted afterwards if any way through leaves it tainted."""
        before = dict(self.env)
        results = []
        for b in bodies:
            self.env = dict(before)
            self.body(b)
            results.append(self.env)
        self.env = {k: _merge(*(r.get(k, ()) for r in results)) for r in results for k in r}

    def assign(self, target: ast.expr, v: Value) -> None:
        if isinstance(target, ast.Name):
            self.env[target.id] = v
        elif isinstance(target, ast.Tuple | ast.List):
            for el in target.elts:
                self.assign(el, v)
        elif isinstance(target, ast.Starred):
            self.assign(target.value, v)
        elif isinstance(target, ast.Subscript | ast.Attribute):
            # Putting a tainted value into a container taints it; replacing one element cleans nothing.
            base = target.value
            name = _dotted(target) if isinstance(target, ast.Attribute) else _dotted(base)
            if name:
                self.env[name] = _merge(self.env.get(name, ()), v)

    # ------------------------------------------------------------- expressions

    def expr(self, e: ast.expr | None) -> Value:
        if e is None or isinstance(e, ast.Constant):
            return ()
        if isinstance(e, ast.Name):
            return self.env.get(e.id, ())
        if isinstance(e, ast.Attribute):
            name = _dotted(e)
            if name in self.env:
                return self.env[name]
            base = _dotted(e.value)
            if name == "sys.argv":
                return (Taint("the command line", e.lineno, OWN_CHOICE),)
            if e.attr in REQUEST_FIELDS and (base in REQUEST_NAMES or base == "self.request"):
                return (Taint("the request", e.lineno),)
            return self.expr(e.value)
        if isinstance(e, ast.Call):
            return self.call(e)
        if isinstance(e, ast.NamedExpr):
            v = self.expr(e.value)
            self.assign(e.target, v)
            return v
        if isinstance(e, ast.Compare):
            for child in (e.left, *e.comparators):
                self.expr(child)
            return ()  # a truth value
        if isinstance(e, ast.IfExp):
            self.expr(e.test)
            return _merge(self.expr(e.body), self.expr(e.orelse))
        if isinstance(e, ast.ListComp | ast.SetComp | ast.GeneratorExp | ast.DictComp):
            outer = dict(self.env)
            for g in e.generators:
                self.assign(g.target, self.expr(g.iter))
                for cond in g.ifs:
                    self.expr(cond)
            v = (
                _merge(self.expr(e.key), self.expr(e.value))
                if isinstance(e, ast.DictComp)
                else self.expr(e.elt)
            )
            self.env = outer
            return v
        if isinstance(e, ast.Lambda):
            return ()
        if isinstance(e, ast.Subscript):
            self.expr(e.slice)
            return self.expr(e.value)  # table[tainted] is one of the table's own values
        return _merge(*(self.expr(c) for c in ast.iter_child_nodes(e) if isinstance(c, ast.expr)))

    def call(self, e: ast.Call) -> Value:
        name = self.module.resolve(_dotted(e.func))
        last = e.func.attr if isinstance(e.func, ast.Attribute) else name.rsplit(".", 1)[-1]
        args = [self.expr(a.value if isinstance(a, ast.Starred) else a) for a in e.args]
        kwargs = {k.arg: self.expr(k.value) for k in e.keywords}
        receiver = self.expr(e.func.value) if isinstance(e.func, ast.Attribute) else ()
        self.sinks(e, name, last, args, kwargs, receiver)

        if name == "input":
            return (Taint("input()", e.lineno),)
        if name in CLEAN_EVERYWHERE:
            return ()
        everything = _merge(receiver, *args, *kwargs.values())
        if last in SQL_BUILDERS and self.module.summary(name) is None:
            return tuple(Taint(t.source, t.line, t.clean | {SQL.rule}, t.param) for t in everything)
        if name in CLEANS:
            return tuple(Taint(t.source, t.line, t.clean | CLEANS[name], t.param) for t in everything)
        summary = self.module.summary(name)
        if summary is not None:
            offset = 1 if name.startswith("self.") else 0
            params = self.module.functions[name.removeprefix("self.")]
            names = [a.arg for a in (*params.args.posonlyargs, *params.args.args)]
            passed: dict[int, Value] = {i + offset: v for i, v in enumerate(args)}
            passed |= {names.index(k): v for k, v in kwargs.items() if k in names}
            for i, hits in summary.sinks.items():
                for sink, line in hits:
                    self.report(sink, passed.get(i, ()), line)
            return _merge(summary.returns_source, *(passed.get(i, ()) for i in summary.returns))
        if last in {"append", "add", "extend", "update", "insert"} and isinstance(e.func, ast.Attribute):
            self.assign(ast.Subscript(e.func.value, ast.Constant(0), ast.Store()), everything)
            return ()
        return everything

    # ------------------------------------------------------------------- sinks

    def sinks(
        self,
        e: ast.Call,
        name: str,
        last: str,
        args: list[Value],
        kwargs: dict[str | None, Value],
        receiver: Value,
    ) -> None:
        first = args[0] if args else ()
        line = e.lineno
        shell = any(
            k.arg == "shell" and isinstance(k.value, ast.Constant) and k.value.value is True
            for k in e.keywords
        )
        if name in {"os.system", "os.popen", "subprocess.getoutput", "subprocess.getstatusoutput"} or (
            name.startswith("subprocess.") and shell
        ):
            self.report(COMMAND, _merge(first, kwargs.get("args", ())), line)
        elif name.startswith("subprocess.") and e.args and isinstance(e.args[0], ast.List | ast.Tuple):
            # ["sh", "-c", tainted]
            words = [w.value for w in e.args[0].elts if isinstance(w, ast.Constant)]
            if "-c" in words and words and str(words[0]).rsplit("/", 1)[-1] in {"sh", "bash", "zsh"}:
                self.report(COMMAND, first, line)
        elif name == "asyncio.create_subprocess_shell":
            self.report(COMMAND, first, line)
        elif name in {"eval", "exec", "compile", "__import__", "importlib.import_module"}:
            self.report(CODE, first, line)
        elif last in {"execute", "executemany", "executescript", "raw"} and isinstance(e.func, ast.Attribute):
            self.report(SQL, _merge(first, kwargs.get("statement", ())), line)
        elif name in {"text", "sqlalchemy.text"}:
            self.report(SQL, first, line)
        elif name in {"pickle.loads", "pickle.load", "dill.loads", "marshal.loads", "jsonpickle.decode"}:
            self.report(UNPICKLE, first, line)
        elif name in {"yaml.load", "yaml.unsafe_load", "yaml.full_load"}:
            loader = "".join(_dotted(k.value) for k in e.keywords if k.arg == "Loader")
            if "Safe" not in loader:
                self.report(UNPICKLE, first, line)
        elif name in {
            "render_template_string",
            "flask.render_template_string",
            "Template",
            "jinja2.Template",
        }:
            self.report(TEMPLATE, first, line)
        elif name in FILES:
            self.report(PATH, _merge(first, kwargs.get("path", ())), line)
        elif last in {"read_text", "read_bytes", "write_text", "write_bytes", "unlink"} and receiver:
            self.report(PATH, receiver, line)
        elif last in HTTP_VERBS and name.rsplit(".", 1)[0] in HTTP_CLIENTS:
            url = kwargs.get("url") or (args[1] if last in {"request", "stream"} and len(args) > 1 else first)
            self.report(SSRF, url, line)
        elif name in {"redirect", "flask.redirect", "RedirectResponse", "HttpResponseRedirect"}:
            self.report(REDIRECT, _merge(first, kwargs.get("url", ())), line)

    def report(self, sink: Sink, value: Value, line: int) -> None:
        for t in value:
            if sink.rule in t.clean:
                continue
            if t.param is not None:
                hits = self.summary.sinks.setdefault(t.param, [])
                if (sink, line) not in hits:
                    hits.append((sink, line))
            else:
                self.module.hits.add((sink, line, t.source, t.line))


class _Module:
    def __init__(self, tree: ast.Module) -> None:
        self.hits: set[tuple[Sink, int, str, int]] = set()
        self.functions: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}
        self.aliases: dict[str, str] = {}
        self._summaries: dict[str, Summary] = {}
        self._active: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                self.functions[node.name] = node
            elif isinstance(node, ast.Import):
                for a in node.names:
                    if a.asname:
                        self.aliases[a.asname] = a.name
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                for a in node.names:
                    self.aliases[a.asname or a.name] = f"{node.module}.{a.name}"
        for name in self.functions:
            self.summary(name)
        _Function(self, {}, Summary()).body(tree.body)
        for cls in (n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)):
            _Function(self, {}, Summary()).body(cls.body)

    def resolve(self, name: str) -> str:
        head, _, rest = name.partition(".")
        full = self.aliases.get(head, head)
        # The tables above use the names people write; undo `from flask import request` and the like.
        short = {"flask", "fastapi", "starlette", "django", "jinja2"}
        if full != head and full.split(".")[0] in short:
            full = full.rsplit(".", 1)[-1]
        return f"{full}.{rest}" if rest else full

    def summary(self, name: str) -> Summary | None:
        name = name.removeprefix("self.")
        fn = self.functions.get(name)
        if fn is None or name in self._active:
            return None  # not in this file, or recursion
        if name not in self._summaries:
            self._active.add(name)
            summary = Summary()
            _Function(self, self.parameters(fn), summary).body(fn.body)
            self._summaries[name] = summary
            self._active.discard(name)
        return self._summaries[name]

    @staticmethod
    def parameters(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> dict[str, Value]:
        positional = [*fn.args.posonlyargs, *fn.args.args]
        env: dict[str, Value] = {a.arg: (Taint("", fn.lineno, param=i),) for i, a in enumerate(positional)}
        route = any(
            isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr in ROUTE_DECORATORS
            for d in fn.decorator_list
        )
        if not route:
            return env
        defaults = dict(zip([a.arg for a in positional][::-1], fn.args.defaults[::-1], strict=False))
        defaults |= {
            a.arg: d for a, d in zip(fn.args.kwonlyargs, fn.args.kw_defaults, strict=True) if d is not None
        }
        for a in (*positional, *fn.args.kwonlyargs):
            # A number, a uuid or an enum from the framework is already validated.
            hint = ast.unparse(a.annotation) if a.annotation else ""
            default = ast.unparse(defaults[a.arg]) if a.arg in defaults else ""
            words = {w for w in (hint + " " + default).replace("[", " ").replace("(", " ").split()}
            base = hint.removeprefix("Annotated[").split(",")[0].split("|")[0].strip(" ]")
            injected = bool(words & INJECTED) or "Depends(" in hint or a.arg in INJECTED_NAMES
            if injected or base.rsplit(".", 1)[-1] in {"int", "float", "bool", "UUID", "date", "datetime"}:
                env.pop(a.arg, None)
            else:
                env[a.arg] = (Taint(f"the request ('{a.arg}')", a.lineno),)
        return env


def scan_text(path: str, text: str, added_lines: set[int] | None = None) -> list[Finding]:
    if not path.endswith(".py"):
        return []
    try:
        module = _Module(ast.parse(text))
    except (SyntaxError, ValueError, RecursionError):
        return []  # the tests will say so
    return findings("py", path, text, module.hits, added_lines)


def findings(
    language: str,
    path: str,
    text: str,
    hits: set[tuple[Sink, int, str, int]],
    added_lines: set[int] | None,
) -> list[Finding]:
    lines = text.splitlines()
    added = added_lines or set()
    out: dict[tuple[str, int], Finding] = {}
    for sink, line, source, source_line in sorted(hits, key=lambda h: (h[1], h[0].rule, h[3])):
        new = line in added or source_line in added
        earlier = out.get((sink.rule, line))
        if earlier is not None and (earlier.introduced or not new):
            continue  # one finding per call is enough, preferably the new one
        excerpt = lines[line - 1].strip() if line <= len(lines) else ""
        if "asw:allow-code" in (lines[line - 1] if line <= len(lines) else ""):
            continue
        out[sink.rule, line] = Finding(
            scanner="code",
            rule_id=f"{language}-{sink.rule}",
            severity=sink.severity,
            title=sink.title,
            path=path,
            line=line,
            message=f"{sink.title} ({sink.cwe}): from {source} on line {source_line}. {sink.fix}",
            excerpt=excerpt[:200],
            # New if either end is: adding the source to old code is as bad as adding the sink.
            introduced=new,
            extra={
                "cwe": sink.cwe,
                "source_line": source_line,
                "match_key": " ".join(excerpt.split()),
            },
        )
    return list(out.values())
