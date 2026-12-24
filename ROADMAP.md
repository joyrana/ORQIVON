# Roadmap

Where ORQIVON is going. Order shows priority, not dates; open an issue to argue for a change.

## Now
- First tagged release (0.2.0) with public images and chart
- Larger models measured, on a GPU or a hosted endpoint. Small ones are
  [measured already](docs/testing/model-results.md)
- A second [maintainer](MAINTAINERS.md)

## Next
- First reports from people running it on their own repositories
- Several pods without a shared volume

## Needs someone outside the project
- An independent penetration test
- Accessibility tested by people who use assistive technology

## Help wanted

| Work | Start at | Done when |
|---|---|---|
| **Review the Hindi translation.** It was drafted by a machine | `apps/web/src/locales/hi.ts` | A fluent speaker has corrected it and the note in the file is gone |
| **Add a language** | `apps/web/src/locales/en.ts`, [web app](docs/architecture/web-app.md) | It can be chosen in the app and every key is translated |
| **Translate the remaining screens** | `apps/web/src/i18n.tsx` | One more page takes its text from the catalogue. One page per pull request |
| **Data-flow rules for another language.** Python, JavaScript and TypeScript are followed today | `services/api/src/agentic_sdlc/security/taint_js.py` | Request data reaching a query or command is found in Go, Java or C#, with cases in `evals/security_scanning` |
| **More injection cases.** Reworded attacks get past the patterns | `evals/injection/cases.json` | New cases are labelled and the measured rate is recorded, even if it drops |
| **A domain pack** for an industry you know | [domain packs](docs/operations/knowledge-graph.md#domain-packs-industry-knowledge-for-the-ba-agent) | `scripts/check_domain_packs.py` passes and every fact cites a public source |
| **Measure a model** you have access to | [model results](docs/testing/model-results.md#add-a-model) | A row is added with the exact model, settings and report |
| **Try an integration for real.** Jira, Azure Boards, Confluence, Slack, Teams, Git hosts, deployment pipelines and AWS KMS were only tested against stand-ins | [integrations](docs/operations/integrations.md), [Git hosting](docs/operations/git-hosting.md), [storage](docs/operations/storage.md) | An issue says what worked, with versions, and what did not |
| **Repository copies without a shared volume** (larger; propose a design first) | `services/api/src/agentic_sdlc/projects/repositories.py` | Several workers run with a volume each, and no unpushed work is lost when one stops |

See [CONTRIBUTING.md](CONTRIBUTING.md) for how to set up and send a change.
