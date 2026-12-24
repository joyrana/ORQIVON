/* global Blob, FormData, URL, console, fetch, process, setTimeout */
// Retakes docs/images from a running workspace that holds the sample delivery (./try.sh, or
// scripts/smoke_slice.py --name "Sample delivery: task titles"). From apps/web:
//   node screenshots.mjs http://localhost:8080
// It also starts a second delivery, and stops at the architecture decision.
import { readFile } from "node:fs/promises";
import { chromium } from "@playwright/test";

const base = process.argv[2] ?? "http://localhost:8080";
const root = new URL("../../", import.meta.url);

async function call(who, method, path, body, form) {
  const res = await fetch(`${base}/api/v1${path}`, {
    method,
    headers: { Authorization: `Bearer dev_${who}`, ...(form ? {} : { "Content-Type": "application/json" }) },
    body: form ?? (body && JSON.stringify(body)),
  });
  if (!res.ok) throw new Error(`${method} ${path}: ${res.status} ${await res.text()}`);
  return res.status === 204 ? null : res.json();
}

async function until(what, get) {
  for (let i = 0; i < 120; i++) {
    const v = await get();
    if (v) return v;
    await new Promise((r) => setTimeout(r, 1000));
  }
  throw new Error(`timed out: ${what}`);
}

async function waitingForArchitect() {
  const name = "Task titles: architecture review";
  const have = (await call("owner", "GET", "/projects")).items.find((p) => p.name === name);
  if (have) return have.id;
  const { id } = await call("owner", "POST", "/projects", { name });
  for (const [who, role] of [
    ["engineer", "engineer"],
    ["reviewer", "reviewer"],
  ])
    await call("owner", "POST", `/projects/${id}/members`, { email: `${who}@example.dev`, role });
  const form = new FormData();
  form.set("kind", "brd");
  const brd = await readFile(new URL("samples/documents/task-title-validation-brd.docx", root));
  form.set("file", new Blob([brd]), "task-title-validation-brd.docx");
  await call("engineer", "POST", `/projects/${id}/documents`, null, form);
  await until(
    "requirements",
    async () => (await call("owner", "GET", `/projects/${id}/requirements`)).length,
  );
  const repo = await call("owner", "POST", `/projects/${id}/repositories`, {
    name: "sample-task-service",
    kind: "fixture",
    location: "sample-task-service",
  });
  const run = await call("engineer", "POST", `/projects/${id}/runs`, { repository_id: repo.id });
  await until("the architecture gate", async () =>
    (await call("owner", "GET", `/projects/${id}/runs/${run.id}`)).approvals.some(
      (a) => a.status === "pending",
    ),
  );
  return id;
}

const sample = (await call("owner", "GET", "/projects")).items.find((p) =>
  p.name.startsWith("Sample delivery"),
);
if (!sample) throw new Error("no sample delivery: run ./try.sh first");
const waiting = await waitingForArchitect();

const browser = await chromium.launch({ executablePath: process.env.PW_CHROMIUM_PATH || undefined });
const shots = [
  ["architecture", waiting, "architecture", "Rae Reviewer"],
  ["overview", sample.id, "", "Olu Owner"],
  ["requirements", sample.id, "requirements", "Olu Owner"],
  ["activity", sample.id, "activity", "Olu Owner"],
  ["verification", sample.id, "quality", "Olu Owner"],
  ["release", sample.id, "releases", "Olu Owner"],
];
for (const [file, project, page, person] of shots) {
  const tab = await browser.newPage({ viewport: { width: 1440, height: 900 }, colorScheme: "light" });
  await tab.goto(base);
  await tab.getByRole("button", { name: person }).click();
  await tab
    .getByRole("button", { name: person })
    .waitFor({ state: "hidden" })
    .catch(() => {});
  await tab.goto(`${base}/projects/${project}/${page}`);
  await tab.waitForLoadState("load");
  await tab.waitForTimeout(2500); // charts and the live connection settle
  await tab.screenshot({ path: new URL(`docs/images/${file}.png`, root).pathname });
  await tab.close();
  console.log(file);
}
await browser.close();
