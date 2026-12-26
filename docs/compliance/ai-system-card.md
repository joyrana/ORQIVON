# AI system card

**What it is.** ORQIVON uses AI agents to turn business documents into requirements, designs, code and
tests. People approve each step that matters. It works with a model you choose and supplies none itself.

**What it is for.** Software delivery teams that review what the agents produce.

**What it is not for.** Shipping code nobody reads, legal or regulatory advice, or assessing people. It does
not score or rank team members.

## What each agent does

| Agent | Produces | Who checks it |
|---|---|---|
| Business analyst | Requirements, acceptance criteria, open questions | People edit and answer; every item must quote its source |
| Planner | Backlog and implementation plan | Project owner approves the scope |
| Architect | Design and decision record | Reviewer or owner approves |
| Developer | A code change on its own branch | Tests, security scan, your CI and pull request review |
| QA | Tests written from the criteria before the code exists | Run in the sandbox; hidden from the developer agent |
| BA verification | Whether each acceptance criterion is met, with evidence | Unmet criteria go back as defects |
| Security | Findings | Blocks release; only a person can accept a risk |
| Shipping | Release candidate and staging deployment | Release approver approves |

Every result shows how it was made: by a model (and which one), by rules, or by a scripted sample.

## How people stay in control

- Agents cannot approve. Approvals need a person who holds the role, at a signed-in session.
- An approval covers exactly the content that was reviewed. If it changes, approval is asked for again.
- Runs stop and ask for a person when they reach a limit on repairs, calls, tokens, cost or time.
- Anyone with the owner's role can cancel a run. Agents push only to `asw/` branches and cannot merge.
- Production deployment is off until an operator turns it on, and then has its own approval.

## Known limits

- **Models have been measured only on a small sample** ([results](../testing/model-results.md)). One, gpt-oss-20b,
  finished it in all three runs. Smaller ones usually stopped for a person and missed 3% to 17% of requirements. The
  scores in the validation report come from
  rule-based strategies and scripted samples. Measure your own model before you rely on it.
- Agents can misread documents, miss requirements and write code that passes its tests but is wrong.
- Extraction and the built-in language rules are designed for English.
- Detection of instructions hidden in documents (prompt injection) is heuristic. The real protection is that
  documents cannot change permissions, tools or approvals.
- Domain packs are reference material with dates. Rules change: check anything you rely on with a specialist.

## Data and training

ORQIVON trains no models and sends nothing to anyone by default. What reaches the model you configure:
[data flows](data-processing.md#data-sent-elsewhere).

## Regulation

**EU AI Act.** As described above, ORQIVON is a software development tool. It is not designed for the uses
listed as high-risk in Annex III, but what you build with it might be. Under the Digital Omnibus,
[Regulation (EU) 2026/1744](https://www.goodwinlaw.com/en/insights/publications/2026/08/alerts-technology-dpc-eu-ai-act-transparency-obligations-now-in-force),
the Annex III obligations apply from 2 December 2027, while the Article 50 transparency duties have applied
since 2 August 2026. Take legal advice on both. If you need evidence for a high-risk system you build:

| Article | What ORQIVON gives you |
|---|---|
| 11, technical documentation | Requirements, designs and decision records, traced to their sources |
| 12, record-keeping | The audit trail, and which model produced what |
| 14, human oversight | The approval gates and stop conditions above |
| 15, accuracy, robustness and cybersecurity | Test, verification and security scan results per release |

**NIST AI Risk Management Framework.**

| Function | In ORQIVON |
|---|---|
| Govern | Roles, approval gates, model privacy policy |
| Map | This card, the threat model, data flows |
| Measure | Evaluation suites with baselines, per-run verification |
| Manage | Limits, escalation, rollback, risk acceptance with a recorded reason |

*Checked 23 December 2026.*
