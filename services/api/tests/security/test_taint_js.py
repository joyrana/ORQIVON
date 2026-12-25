"""Data-flow findings in JavaScript and TypeScript."""

from __future__ import annotations

import pytest

from agentic_sdlc.security.taint_js import scan_text


def found(code: str, path: str = "app.js") -> list[str]:
    return [f.rule_id.removeprefix("js-taint-") for f in scan_text(path, code)]


VULNERABLE = {
    "sql in a template": (
        "sql",
        """
app.get('/users', async (req, res) => {
  const { name } = req.query;
  const q = `SELECT * FROM users WHERE name = '${name}'`;
  res.json(await pool.query(q));
});
""",
    ),
    "sql in a config object": ("sql", "db.query({ text: 'SELECT ' + req.body.col, values: [] })"),
    "prisma's unsafe query": ("sql", "await prisma.$queryRawUnsafe(`SELECT ${ctx.query.id}`)"),
    "command, required and renamed": (
        "command",
        "const { exec: run } = require('node:child_process');\nrun('ping ' + req.params.host);",
    ),
    "command through a helper": (
        "command",
        """
import { execSync } from "child_process";
const sh = (cmd) => execSync(cmd, { encoding: "utf8" });
export function handler(req, res) { res.send(sh(`git log ${req.query.ref}`)); }
""",
    ),
    "command with a shell": (
        "command",
        "import cp from 'child_process';\ncp.spawn('ls', [req.query.dir], { shell: true });",
    ),
    "command after sh -c": (
        "command",
        "import * as cp from 'child_process';\ncp.spawn('/bin/sh', ['-c', process.argv[2]]);",
    ),
    "path": (
        "path",
        "const fs = require('fs').promises;\nconst path = require('path');\n"
        "async function get(req) { return fs.readFile(path.join(ROOT, req.params.file)); }",
    ),
    "file sent": ("path", "app.get('/d', (req, res) => res.sendFile('/srv/' + req.query.f));"),
    "fetched url": ("ssrf", "app.post('/hook', async ({ body }, res) => { await fetch(body.url); });"),
    "fetched host": ("ssrf", "axios.get(`https://${req.query.host}/status`)"),
    "redirect": ("redirect", "res.redirect(302, req.query.next)"),
    "html sent": ("xss", "app.get('/', (req, res) => { res.send('<h1>' + req.query.q + '</h1>') })"),
    "html in the page": ("xss", "const q = location.hash.slice(1);\nel.innerHTML = q;"),
    "code": ("code", "const f = new Function('x', req.body.expr);"),
    "in a callback": (
        "command",
        "const cp = require('child_process');\nreq.body.names.forEach((n) => { cp.exec(`id ${n}`); });",
    ),
    "a callback in a function that is called": (
        "command",
        "const cp = require('child_process');\n"
        "function all(names) { names.map((n) => cp.exec('id ' + n)); }\nall(req.body.names);",
    ),
    "a method of the class": (
        "sql",
        """
class Users {
  find(where) { return this.db.query('SELECT * FROM u WHERE ' + where); }
  list(req) { return this.find(req.query.where); }
}
""",
    ),
    "built up in a loop": (
        "sql",
        "let s = 'SELECT 1';\nfor (const k of Object.keys(req.query)) { s += ' AND ' + k; }\ndb.query(s);",
    ),
    "only one branch": (
        "code",
        "let x = '1';\nif (a) { x = req.query.x } else { x = '2' }\neval(x);",
    ),
}


@pytest.mark.parametrize("name", VULNERABLE)
def test_follows_caller_data_to_the_dangerous_call(name: str) -> None:
    rule, code = VULNERABLE[name]
    assert found(code) == [rule]


SAFE = {
    "bound parameters": "pool.query('SELECT * FROM u WHERE id = $1', [req.params.id])",
    "bound parameters in an object": "db.query({ text: 'SELECT $1', values: [req.query.a] })",
    "a tagged template binds": "await sql`SELECT * FROM u WHERE id = ${req.params.id}`",
    "a tagged template, passed on": "db.execute(sql`SELECT ${req.params.id}`)",
    "something else called execute": "await createOrder.execute(req.body)",
    "a number": "db.query(`SELECT * FROM t LIMIT ${Number(req.query.n)}`)",
    "no shell": "const cp = require('child_process');\ncp.execFile('git', ['log', req.query.ref]);",
    "a regular expression's exec": "const m = /a(b)/.exec(req.url); pattern.exec(req.query.q);",
    "base name only": "fs.readFile(path.join(DIR, path.basename(req.params.f)))",
    "root option": "res.sendFile(req.params.f, { root: DIR })",
    "path on a fixed host": "fetch(`https://api.example.com/users/${req.params.id}`)",
    "redirect on this site": "res.redirect('/users/' + req.params.id)",
    "json": "res.send(req.body); res.json({ q: req.query.q });",
    "escaped": "res.send(`<p>${escapeHtml(req.query.q)}</p>`)",
    "chosen from a table": "eval(TABLE[req.query.k])",
    "text content": "el.textContent = location.hash",
    "a tool that opens the file it is given": "fs.readFileSync(process.argv[2])",
    "only compared": "if (req.query.x === 'a') { eval('1') }",
    "overwritten": "let x = req.query.x; x = 'fixed'; eval(x);",
}


@pytest.mark.parametrize("name", SAFE)
def test_leaves_safe_code_alone(name: str) -> None:
    assert found("const fs = require('fs');\nconst path = require('path');\n" + SAFE[name]) == []


def test_typescript_and_jsx() -> None:
    code = """
import { exec } from 'node:child_process';
export class Jobs {
  constructor(private readonly db: Pool) {}
  async run(req: Request<{ id: string }>, res: Response): Promise<void> {
    const id = (req.params as Params).id!;
    exec(`job ${id}` as string);
  }
}
"""
    assert found(code, "jobs.ts") == ["command"]
    jsx = "const P = () => <div dangerouslySetInnerHTML={{ __html: location.hash }}>{a < b}</div>;"
    assert found(jsx, "p.tsx") == found(jsx, "p.jsx") == ["xss"]


def test_reports_where_the_value_came_from_and_what_is_new() -> None:
    code = "const q = req.query.q;\n\neval(q);\n"
    (f,) = scan_text("a.js", code, {1})
    assert (f.line, f.introduced, f.extra["source_line"], f.extra["cwe"]) == (3, True, 1, "CWE-94")
    assert "from the request on line 1" in f.message
    assert not scan_text("a.js", code, {2})[0].introduced
    assert scan_text("a.js", "eval(req.query.q); // asw:allow-code") == []


@pytest.mark.parametrize("path", ["a.min.js", "a.d.ts", "a.py", "a.json"])
def test_other_files_are_skipped(path: str) -> None:
    assert found("eval(req.query.q)", path) == []


def test_broken_and_hostile_files_do_not_stop_a_scan() -> None:
    assert found("function f() { return; /* a */ } const g = () => { return /* b */ };") == []
    assert found("function ( { eval(req.query.q") in ([], ["code"])
    assert found("x = " + "(" * 5000 + "1" + ")" * 5000) == []
    assert found("eval(" + " + ".join(["'a'"] * 5000) + " + req.query.q)") == ["code"]
