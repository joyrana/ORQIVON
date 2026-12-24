"""Data-flow analysis for JavaScript and TypeScript: the counterpart of `taint`, with the same limits.

It follows values within one file, from request data, `process.argv` and the page's address, through
assignments, destructuring, templates, callbacks and the file's own functions, to calls that run commands,
code or SQL, open files, fetch URLs, redirect, or write HTML. Files are parsed with tree-sitter, never run.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from functools import lru_cache

import tree_sitter_javascript
import tree_sitter_typescript
from tree_sitter import Language, Node, Parser

from agentic_sdlc.security.findings import Finding
from agentic_sdlc.security.taint import (
    CODE,
    COMMAND,
    OWN_CHOICE,
    PATH,
    REDIRECT,
    SQL,
    SSRF,
    UNPICKLE,
    Sink,
    Summary,
    Taint,
    Value,
    _merge,
    findings,
)

XSS = Sink(
    "taint-xss",
    "high",
    "Caller-controlled value in HTML",
    "Escape it, set textContent, or let the framework render it.",
    "CWE-79",
)
# Not a rule: marks a value that has not been put into HTML text, so sending it is harmless.
NOT_HTML = "not-html"

GRAMMARS = {
    (".js", ".mjs", ".cjs", ".jsx"): tree_sitter_javascript.language,
    (".ts", ".mts", ".cts"): tree_sitter_typescript.language_typescript,
    (".tsx",): tree_sitter_typescript.language_tsx,
}
SKIP = (".min.js", ".d.ts", ".d.mts", ".d.cts")
FUNCTIONS = {
    "function_declaration", "generator_function_declaration", "function_expression", "generator_function",
    "arrow_function", "method_definition",
}  # fmt: skip

REQUESTS = {"req", "request", "ctx", "ctx.request", "ctx.req", "context.req", "context.request", "c.req"}
REQUEST_FIELDS = {
    "query", "body", "params", "headers", "cookies", "url", "originalUrl", "path", "hostname", "files",
    "file", "rawBody", "nextUrl", "signedCookies",
}  # fmt: skip
REQUEST_CALLS = {"query", "param", "header", "json", "text", "formData", "get", "queries", "parseBody"}
PAGE = {f"{w}location.{f}" for w in ("", "window.", "document.") for f in ("hash", "search", "href")}
CLEAN_EVERYWHERE = {
    "Number", "Number.parseInt", "Number.parseFloat", "parseInt", "parseFloat", "Boolean", "BigInt", "isNaN",
    "Date.parse", "Number.isInteger", "Array.isArray", "crypto.createHash",
}  # fmt: skip
CLEANS: dict[str, frozenset[str]] = {
    "path.basename": frozenset({PATH.rule}),
    "encodeURIComponent": frozenset({PATH.rule, SSRF.rule, REDIRECT.rule, XSS.rule}),
    "DOMPurify.sanitize": frozenset({XSS.rule}),
    "escapeHtml": frozenset({XSS.rule}),
    "escapeHTML": frozenset({XSS.rule}),
    "he.encode": frozenset({XSS.rule}),
    "validator.escape": frozenset({XSS.rule}),
}
TRUTH_CALLS = {"includes", "startsWith", "endsWith", "has", "test", "some", "every", "indexOf"}
DATABASE = re.compile(
    r"(^|[._])(db|database|conn|connection|pool|client|sql|sqlite|mysql|pg|postgres|knex|sequelize|prisma|trx|tx"
    r"|transaction|cursor|manager|datasource|querybuilder)$",
    re.I,
)
FILE_CALLS = {
    "readFile", "readFileSync", "createReadStream", "createWriteStream", "writeFile", "writeFileSync",
    "appendFile", "appendFileSync", "unlink", "unlinkSync", "rm", "rmSync", "readdir", "readdirSync", "open",
    "openSync", "rmdir", "rmdirSync", "copyFile", "copyFileSync", "rename", "renameSync",
}  # fmt: skip
HTTP_CLIENTS = {"fetch", "axios", "got", "needle", "node-fetch", "superagent", "undici", "http", "https"}
HTTP_VERBS = {"get", "post", "put", "patch", "delete", "head", "request", "stream"}
# A template's own beginning can already fix the host, or keep a redirect on this site.
FIXED_HOST = re.compile(r"^https?://[^/\s]+/")
FIXED_SITE = re.compile(r"^(https?://[^/\s]+/|/[^/\\])")


@lru_cache(maxsize=3)
def _parser(suffixes: tuple[str, ...]) -> Parser:
    return Parser(Language(GRAMMARS[suffixes]()))


def _text(node: Node | None) -> str:
    return (node.text or b"").decode("utf-8", "replace") if node is not None else ""


def _first(node: Node) -> Node | None:
    """The first child that is code; a comment can stand anywhere."""
    return next((c for c in node.named_children if c.type != "comment"), None)


def _dotted(node: Node | None) -> str:
    """`a?.b!.c` as "a.b.c"; anything that is not a plain chain of names is ""."""
    if node is None:
        return ""
    if node.type in {"identifier", "this", "super", "import"}:
        return _text(node)
    if node.type in {"non_null_expression", "parenthesized_expression", "await_expression", "as_expression"}:
        return _dotted(_first(node))
    if node.type == "member_expression":
        base = _dotted(node.child_by_field_name("object"))
        return f"{base}.{_text(node.child_by_field_name('property'))}" if base else ""
    return ""


def _string(node: Node | None) -> str | None:
    """The value of a string literal, or None."""
    if node is None or node.type != "string":
        return None
    return "".join(_text(c) for c in node.named_children)


def _fixed_text(node: Node) -> str:
    return _text(node) if node.type == "string_fragment" else _string(node) or ""


def _pieces(node: Node | None) -> list[Node]:
    """The operands of `a + b + c` and the parts of a template, in order; anything else is one piece."""
    todo, out = [node], []
    while todo:
        n = todo.pop()
        while n is not None and n.type == "parenthesized_expression":
            n = _first(n)
        if n is None:
            continue
        if n.type == "binary_expression" and _text(n.child_by_field_name("operator")) == "+":
            todo += [n.child_by_field_name("right"), n.child_by_field_name("left")]
        elif n.type == "template_string":
            for c in reversed(n.named_children):
                todo.append(_first(c) if c.type == "template_substitution" else c)
        else:
            out.append(n)
    return out


def _pattern_names(node: Node) -> Iterable[str]:
    """Names a parameter or a destructuring pattern binds."""
    if node.type in {"identifier", "shorthand_property_identifier_pattern"}:
        yield _text(node)
    elif node.type in {"required_parameter", "optional_parameter"}:
        if (p := node.child_by_field_name("pattern")) is not None:
            yield from _pattern_names(p)
    elif node.type in {"assignment_pattern", "object_assignment_pattern"}:
        if (left := node.child_by_field_name("left")) is not None:
            yield from _pattern_names(left)
    elif node.type == "pair_pattern":
        if (v := node.child_by_field_name("value")) is not None:
            yield from _pattern_names(v)
    elif node.type in {"object_pattern", "array_pattern", "rest_pattern"}:
        for c in node.named_children:
            yield from _pattern_names(c)


def _parameters(fn: Node) -> list[Node]:
    single = fn.child_by_field_name("parameter")
    if single is not None:
        return [single]
    params = fn.child_by_field_name("parameters")
    return [c for c in params.named_children if c.type != "comment"] if params is not None else []


def _untouched(source: str, node: Node) -> Value:
    return (Taint(source, node.start_point.row + 1, frozenset({NOT_HTML})),)


class _Scope:
    """Walks code in order, tracking which names hold caller-controlled values."""

    def __init__(self, module: _Module, env: dict[str, Value], summary: Summary) -> None:
        self.module, self.env, self.summary = module, env, summary
        self.result: Value = ()

    def visit(self, node: Node | None) -> Value:
        if node is None:
            return ()
        handler = getattr(self, f"_{node.type}", None)
        if handler is not None:
            result: Value = handler(node)
            return result
        return _merge(*(self.visit(c) for c in node.named_children))

    def field(self, node: Node, name: str) -> Value:
        return self.visit(node.child_by_field_name(name))

    # -------------------------------------------------------------- statements

    def _nothing(self, node: Node) -> Value:
        return ()

    _comment = _string = _number = _regex = _type_annotation = _interface_declaration = _nothing
    _type_alias_declaration = _import_statement = _class_heritage = _enum_declaration = _nothing

    def _variable_declarator(self, node: Node) -> Value:
        value = node.child_by_field_name("value")
        name = node.child_by_field_name("name")
        if value is not None and value.type in FUNCTIONS and _text(name) in self.module.functions:
            return ()  # analysed on its own
        if name is not None:
            self.bind(name, self.visit(value), value)
        return ()

    def bind(self, target: Node, v: Value, source: Node | None = None) -> None:
        if target.type == "object_pattern" and _dotted(source) in REQUESTS:
            # const { query, method } = req
            for c in target.named_children:
                key = c.child_by_field_name("key") or c.child_by_field_name("left") or c
                hit = _untouched("the request", c) if _text(key) in REQUEST_FIELDS else ()
                for name in _pattern_names(c):
                    self.env[name] = hit
        elif target.type in {"member_expression", "subscript_expression"}:
            name = _dotted(target) or _dotted(target.child_by_field_name("object"))
            if name:
                self.env[name] = _merge(self.env.get(name, ()), v)
        else:
            for name in _pattern_names(target):
                self.env[name] = v

    def _assignment_expression(self, node: Node) -> Value:
        left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
        v = self.visit(right)
        if left is not None:
            if left.type == "member_expression" and _text(left.child_by_field_name("property")) in {
                "innerHTML", "outerHTML",
            }:  # fmt: skip
                self.report(XSS, v, node)
            self.bind(left, v, right)
        return v

    def _augmented_assignment_expression(self, node: Node) -> Value:
        left = node.child_by_field_name("left")
        v = self.joined([left, node.child_by_field_name("right")])
        if left is not None:
            if _text(left.child_by_field_name("property")) in {"innerHTML", "outerHTML"}:
                self.report(XSS, v, node)
            self.bind(left, v)
        return v

    def _return_statement(self, node: Node) -> Value:
        self.returned(self.visit(_first(node)))
        return ()

    def returned(self, v: Value) -> None:
        self.result = _merge(self.result, v)
        for t in v:
            if t.param is not None:
                self.summary.returns.add(t.param)
            else:
                self.summary.returns_source = _merge(self.summary.returns_source, (t,))

    def branches(self, ways: list[list[Node | None]]) -> None:
        before = dict(self.env)
        results = []
        for nodes in ways:
            self.env = dict(before)
            for n in nodes:
                self.visit(n)
            results.append(self.env)
        self.env = {k: _merge(*(r.get(k, ()) for r in results)) for r in results for k in r}

    def _if_statement(self, node: Node) -> Value:
        self.field(node, "condition")
        self.branches([[node.child_by_field_name("consequence")], [node.child_by_field_name("alternative")]])
        return ()

    def _switch_statement(self, node: Node) -> Value:
        self.field(node, "value")
        body = node.child_by_field_name("body")
        cases: list[list[Node | None]] = [[c] for c in body.named_children] if body is not None else []
        self.branches([*cases, []])
        return ()

    def _try_statement(self, node: Node) -> Value:
        self.field(node, "body")
        self.branches([[node.child_by_field_name("handler")], []])
        self.field(node, "finalizer")
        return ()

    def _loop(self, node: Node) -> Value:
        self.field(node, "initializer")
        self.field(node, "condition")
        body, step = node.child_by_field_name("body"), node.child_by_field_name("increment")
        # Twice: a value built up in the loop reaches uses earlier in its body.
        self.branches([[body, step, body], []])
        return ()

    _for_statement = _while_statement = _do_statement = _loop

    def _for_in_statement(self, node: Node) -> Value:
        left = node.child_by_field_name("left")
        if left is not None:
            self.bind(left, self.field(node, "right"))
        body = node.child_by_field_name("body")
        self.branches([[body, body], []])
        return ()

    # --------------------------------------------------------------- functions

    def _function(self, node: Node) -> Value:
        """A function where it is written, such as a callback or a route handler: it sees this scope."""
        name = _text(node.child_by_field_name("name"))
        if node.type != "arrow_function" and self.module.functions.get(name) == node:
            return ()  # analysed on its own
        self.inline(node, [])
        return ()

    _function_declaration = _generator_function_declaration = _function_expression = _function
    _generator_function = _arrow_function = _method_definition = _function

    def inline(self, fn: Node, passed: list[Value]) -> Value:
        # What it does with this function's own parameters counts for this function.
        inner = _Scope(self.module, dict(self.env), Summary(sinks=self.summary.sinks))
        for i, p in enumerate(_parameters(fn)):
            for name in _pattern_names(p):
                inner.env[name] = passed[i] if i < len(passed) else ()
            inner.request_fields(p)
        inner.body(fn)
        return inner.result

    def body(self, fn: Node) -> None:
        body = fn.child_by_field_name("body")
        if body is None:
            return
        if body.type == "statement_block":
            self.visit(body)
        else:  # x => expression
            self.returned(self.visit(body))

    def request_fields(self, param: Node) -> None:
        """`({ query, body }, res) => ...`: a first argument taken apart is a request if it looks like one."""
        pattern = param.child_by_field_name("pattern") or param
        if pattern.type != "object_pattern" or param.prev_named_sibling is not None:
            return
        if param.next_named_sibling is None or not re.match(
            r"(res|response|reply)\b", _text(param.next_named_sibling)
        ):
            return
        for name in _pattern_names(pattern):
            if name in REQUEST_FIELDS:
                self.env[name] = _untouched("the request", param)

    # ------------------------------------------------------------- expressions

    def _identifier(self, node: Node) -> Value:
        return self.env.get(_text(node), ())

    _shorthand_property_identifier = _identifier

    def _member_expression(self, node: Node) -> Value:
        name, prop = _dotted(node), _text(node.child_by_field_name("property"))
        if name in self.env:
            return self.env[name]
        if name == "process.argv":
            return (Taint("the command line", node.start_point.row + 1, OWN_CHOICE | {NOT_HTML}),)
        if name in PAGE:
            return _untouched("the page's address", node)
        obj = node.child_by_field_name("object")
        if prop in REQUEST_FIELDS and _dotted(obj) in REQUESTS:
            return _untouched("the request", node)
        if prop in {"length", "size"}:
            return ()
        return self.visit(obj)

    def _subscript_expression(self, node: Node) -> Value:
        self.field(node, "index")
        return self.field(node, "object")  # table[tainted] is one of the table's own values

    def _ternary_expression(self, node: Node) -> Value:
        self.field(node, "condition")
        return _merge(self.field(node, "consequence"), self.field(node, "alternative"))

    def _unary_expression(self, node: Node) -> Value:
        self.field(node, "argument")
        return ()  # a number, a truth value or a type name

    _update_expression = _unary_expression

    def _binary_expression(self, node: Node) -> Value:
        op = _text(node.child_by_field_name("operator"))
        left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
        if op == "+":
            return self.joined([node])
        v = _merge(self.visit(left), self.visit(right))
        return v if op in {"||", "&&", "??"} else ()

    def _template_string(self, node: Node) -> Value:
        return self.joined([node])

    _string_fragment = _escape_sequence = _nothing

    def joined(self, parts: list[Node | None]) -> Value:
        """Text put together from parts: what is fixed around a value decides what the value can do."""
        flat = [piece for p in parts for piece in _pieces(p)]
        values = [self.visit(p) for p in flat]
        fixed = ["" if v else _fixed_text(p) for p, v in zip(flat, values, strict=True)]
        prefix = ""
        for text, v in zip(fixed, values, strict=True):
            if v:
                break
            prefix += text
        add = frozenset(
            ({SSRF.rule} if FIXED_HOST.match(prefix) else set())
            | ({REDIRECT.rule} if FIXED_SITE.match(prefix) else set())
        )
        html = any("<" in text for text in fixed)
        return tuple(
            Taint(t.source, t.line, (t.clean | add) - ({NOT_HTML} if html else set()), t.param)
            for t in _merge(*values)
        )

    def _new_expression(self, node: Node) -> Value:
        name = _dotted(node.child_by_field_name("constructor"))
        nodes = self.arguments(node)
        args = [self.visit(a) for a in nodes]
        if name == "Function":
            self.report(CODE, _merge(*args), node)
        return _merge(*args)

    def _jsx_attribute(self, node: Node) -> Value:
        v = _merge(*(self.visit(c) for c in node.named_children[1:]))
        if _text(_first(node)) == "dangerouslySetInnerHTML":
            self.report(XSS, v, node)
        return ()

    @staticmethod
    def arguments(call: Node) -> list[Node]:
        args = call.child_by_field_name("arguments")
        if args is None or args.type != "arguments":
            return []
        return [a for a in args.named_children if a.type != "comment"]

    def _call_expression(self, node: Node) -> Value:
        fn = node.child_by_field_name("function")
        raw = node.child_by_field_name("arguments")
        name = self.module.resolve(_dotted(fn))
        method = fn is not None and fn.type == "member_expression"
        last, base = name.rsplit(".", 1)[-1], ""
        if method and fn is not None:
            last = _text(fn.child_by_field_name("property"))
            base = _dotted(fn.child_by_field_name("object"))
        if raw is not None and raw.type == "template_string":
            v = self.visit(raw)  # sql`... ${x}`: the tag gets values apart from the text, and binds them
            return tuple(Taint(t.source, t.line, t.clean | {SQL.rule}, t.param) for t in v)
        if base in REQUESTS and last in REQUEST_CALLS:
            for a in self.arguments(node):
                self.visit(a)
            return _untouched("the request", node)

        receiver = self.visit(fn.child_by_field_name("object")) if method and fn is not None else ()
        nodes = self.arguments(node)
        args: list[Value] = []
        for a in nodes:
            if a.type in FUNCTIONS:
                # items.map(x => ...): the callback's argument is one of the items.
                args.append(self.inline(a, [receiver] if receiver else []))
            else:
                args.append(self.visit(a))
        self.sinks(node, name, last, base, nodes, args)

        if name in CLEAN_EVERYWHERE or last in TRUTH_CALLS:
            return ()
        everything = _merge(receiver, *args)
        if name in CLEANS or last in {"escapeHtml", "escapeHTML"}:
            safe = CLEANS.get(name, frozenset({XSS.rule}))
            return tuple(Taint(t.source, t.line, t.clean | safe, t.param) for t in everything)
        summary = self.module.summary(name)
        if summary is not None:
            for i, hits in summary.sinks.items():
                for sink, line in hits:
                    self.report(sink, args[i] if i < len(args) else (), line)
            return _merge(summary.returns_source, *(args[i] for i in summary.returns if i < len(args)))
        if method and last in {"push", "unshift", "set", "append", "add"} and base:
            self.env[base] = _merge(self.env.get(base, ()), *args)
            return ()
        return everything

    # ------------------------------------------------------------------- sinks

    def sinks(
        self, node: Node, name: str, last: str, base: str, nodes: list[Node], args: list[Value]
    ) -> None:
        first = args[0] if args else ()
        options = " ".join(_text(a) for a in nodes[1:] if a.type == "object")
        if name in {"child_process.exec", "child_process.execSync"}:
            self.report(COMMAND, first, node)
        elif name.startswith("child_process."):
            words = _text(nodes[1]) if len(nodes) > 1 else ""
            shell = re.search(r"\bshell\s*:\s*(true|['\"])", options)
            direct = (_string(nodes[0]) or "").rsplit("/", 1)[-1] in {"sh", "bash", "zsh"} if nodes else False
            if shell or (direct and re.search(r"['\"]-c['\"]", words)):
                self.report(COMMAND, _merge(*args[:2]), node)
        elif name in {"eval", "vm.runInNewContext", "vm.runInThisContext", "vm.runInContext", "vm.Script"}:
            self.report(CODE, first, node)
        elif last in {"$queryRawUnsafe", "$executeRawUnsafe"}:
            self.report(SQL, first, node)
        elif last in {"query", "execute", "raw", "exec", "prepare"} and DATABASE.search(base):
            if nodes and nodes[0].type == "object":  # { text: "...", values: [...] }
                first = _merge(
                    *(
                        self.field(p, "value")
                        for p in nodes[0].named_children
                        if p.type == "pair" and _text(p.child_by_field_name("key")) in {"text", "sql"}
                    )
                )
            self.report(SQL, first, node)
        elif name in {"node-serialize.unserialize", "serialize.unserialize"}:
            self.report(UNPICKLE, first, node)
        elif last in FILE_CALLS and re.match(r"(node:)?fs(-extra)?(/promises|\.promises)?\.", name):
            self.report(PATH, first, node)
        elif last in {"sendFile", "download"} and base in {"res", "response", "reply"}:
            if not re.search(r"\broot\s*:", options):
                self.report(PATH, first, node)
        elif name in HTTP_CLIENTS or (last in HTTP_VERBS and name.rpartition(".")[0] in HTTP_CLIENTS):
            self.report(SSRF, first, node)
        elif name == "next/navigation.redirect" or (
            last == "redirect" and base in {"res", "response", "reply", "ctx", "c", "NextResponse"}
        ):
            self.report(REDIRECT, args[-1] if args else (), node)
        elif last in {"send", "end", "write"} and base in {"res", "response", "reply"}:
            self.report(XSS, tuple(t for t in first if NOT_HTML not in t.clean), node)
        elif name in {"document.write", "document.writeln"}:
            self.report(XSS, first, node)
        elif last == "insertAdjacentHTML" and len(args) > 1:
            self.report(XSS, args[1], node)

    def report(self, sink: Sink, value: Value, at: Node | int) -> None:
        line = at if isinstance(at, int) else at.start_point.row + 1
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
    def __init__(self, root: Node) -> None:
        self.hits: set[tuple[Sink, int, str, int]] = set()
        self.functions: dict[str, Node] = {}
        self.aliases: dict[str, str] = {}
        self._summaries: dict[str, Summary] = {}
        self._active: set[str] = set()
        stack = [root]
        while stack:
            node = stack.pop()
            stack += node.named_children
            self.register(node)
        for name in self.functions:
            self.summary(name)
        _Scope(self, {}, Summary()).visit(root)

    def register(self, node: Node) -> None:
        name = node.child_by_field_name("name")
        if node.type in {"function_declaration", "generator_function_declaration", "method_definition"}:
            self.functions.setdefault(_text(name), node)
        elif node.type == "variable_declarator":
            value = node.child_by_field_name("value")
            if value is not None and value.type in FUNCTIONS:
                self.functions.setdefault(_text(name), value)
            elif name is not None and (module := self.required(value)):
                self.alias(name, module)
        elif node.type == "import_statement":
            module = _string(node.child_by_field_name("source")) or ""
            for clause in node.named_children:
                for part in clause.named_children if clause.type == "import_clause" else []:
                    if part.type == "named_imports":
                        for spec in part.named_children:
                            original = _text(spec.child_by_field_name("name"))
                            local = _text(spec.child_by_field_name("alias")) or original
                            self.aliases[local] = f"{module}.{original}"
                    else:  # import x from "m", import * as x from "m"
                        local = _text(part if part.type == "identifier" else _first(part))
                        self.aliases[local] = module

    @staticmethod
    def required(value: Node | None) -> str:
        """The module in `require("m")`, `await import("m")` or `require("m").promises`."""
        found = re.fullmatch(
            r"(?:await\s+)?(?:require|import)\(\s*['\"]([^'\"]+)['\"]\s*\)((?:\.\w+)*)", _text(value)
        )
        return found[1] + found[2] if found else ""

    def alias(self, name: Node, module: str) -> None:
        if name.type == "identifier":
            self.aliases[_text(name)] = module
        elif name.type == "object_pattern":
            for c in name.named_children:
                key = _text(c.child_by_field_name("key") or c)
                self.aliases[_text(c.child_by_field_name("value") or c)] = f"{module}.{key}"

    def resolve(self, name: str) -> str:
        head, _, rest = name.partition(".")
        full = self.aliases.get(head, head).removeprefix("node:")
        return f"{full}.{rest}" if rest else full

    def summary(self, name: str) -> Summary | None:
        name = name.removeprefix("this.")
        fn = self.functions.get(name)
        if fn is None or name in self._active:
            return None  # not in this file, or recursion
        if name not in self._summaries:
            self._active.add(name)
            summary = Summary()
            env: dict[str, Value] = {}
            scope = _Scope(self, env, summary)
            for i, p in enumerate(_parameters(fn)):
                for n in _pattern_names(p):
                    if n not in REQUESTS:
                        env[n] = (Taint("", 0, frozenset({NOT_HTML}), param=i),)
                scope.request_fields(p)
            scope.body(fn)
            self._summaries[name] = summary
            self._active.discard(name)
        return self._summaries[name]


def scan_text(path: str, text: str, added_lines: set[int] | None = None) -> list[Finding]:
    lower = path.lower()
    suffixes = next((s for s in GRAMMARS if lower.endswith(s)), None)
    if suffixes is None or lower.endswith(SKIP):
        return []
    try:
        module = _Module(_parser(suffixes).parse(text.encode()).root_node)
    except RecursionError:
        return []  # nested too deeply to be written by hand
    return findings("js", path, text, module.hits, added_lines)
