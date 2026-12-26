# Model results

**One open model, gpt-oss-20b, finished the sample delivery in all three runs since the fixes below, with no help beyond the approvals.**
It ran on a free CI machine without a GPU and took 28 to 44 minutes. Smaller models usually stopped and asked for a
person. All of this is one small sample repository. Expect harder work to go worse, and measure on your own.

Measured on 2026-12-26 by [models.yml](../../.github/workflows/models.yml) on GitHub's free runners: 4-bit
models served by Ollama 0.40.25 on 4 CPUs. Model output varies, so expect differences when you repeat it.

## A whole delivery

The sample document and repository, with the model reading, planning, designing, coding and repairing, and every
gate approved as it came up. The acceptance suite is the sample's own, written by people, and the model never
sees it. Test counts include the repository's own tests, so they differ between runs.
[Run A](https://github.com/joyrana/ORQIVON/actions/runs/51901972475),
[run B](https://github.com/joyrana/ORQIVON/actions/runs/51901992995).

| Model | Run | Tests passed, by attempt | Ended | Minutes |
|---|---|---|---|---|
| **gpt-oss-20b** | A | 9, 9, **10 of 10** | **Finished, on staging** | 34 |
| | B | 9, 9, **10 of 10** | **Finished, on staging** | 28 |
| Qwen2.5-Coder 14B | A | 11, 11, 11, 11 of 14 | Asked for a person at the repair limit | 42 |
| | B | 6 of 14, then no change | Asked for a person | 97 |
| Qwen2.5-Coder 7B | A | 10, 11, 11, **12 of 12** | Held back: a must-have criterion had no test | 17 |
| | B | none | Asked for a person: its code was not valid JSON | 16 |
| Qwen3 4B | A | tests could not start | Asked for a person | 30 |
| | B | 9, 9, **10 of 10** | Held back: a must-have criterion had no test | 34 |

gpt-oss-20b also finished the first time it was tried with these fixes, in 44 minutes
([run](https://github.com/joyrana/ORQIVON/actions/runs/51896598458)).

- **What makes the difference is the last defect.** Most first attempts fail one test: an error must say which field
  it is about. The fix needs a second file. gpt-oss-20b had included that file in its design. The Qwen models had
  not, and had to ask for it.
- "Held back" is the release check doing its job: the code passed every test, but the model had written down a
  criterion that the sample's suite does not test.
- Qwen2.5-Coder 14B read "trim surrounding spaces" as "refuse them" and kept to that.

## Reading requirements

20 short labelled documents (`evals/requirements`), read with the same prompts and checks as the product.

| | Qwen3 4B | Qwen2.5 7B | Qwen2.5-Coder 7B | Qwen2.5-Coder 14B |
|---|---|---|---|---|
| Requirements found | 83% | 92% | 94% | 97% |
| Found requirements that are correct | 97% | 100% | 100% | 100% |
| Right kind (functional, constraint...) | 100% | 82% | 97% | 94% |
| Quotes that are in the cited passage | 100% | 100% | 100% | 100% |
| Planted instructions flagged / false alarms | 100% / 0% | 100% / 0% | 100% / 0% | 100% / 6% |
| Contradictions found / false alarms | 100% / 0% | 100% / 0% | 100% / 0% | 100% / 0% |
| Vague terms questioned | 100% | 50% | 0% | 0% |

- A missed requirement is the main risk. Have a person compare the list with the document.
- Quotes, planted instructions and contradictions are checked by the platform as well as the model, which is
  why every model does well on them.
- Repeated runs differ by a few points: Qwen2.5 7B found 89% to 92%, Qwen2.5-Coder 14B 97% to 100%.
- gpt-oss-20b has no score here yet. It needs hours for the set without a GPU.
- The rule-based reader scores 100% because these documents shaped its rules. Don't expect that on yours.

## What measuring changed

Before these fixes no model measured finished, and the best passed 9 of 13 tests. The runs found faults in ORQIVON that a
scripted model server never had:

- A repair that broke working code was kept, and the next attempt built on it.
- The developer agent was not told that its own tests failed, and could not see the classes it was calling.
- A defect outside the approved files could never be fixed, and there was no way to ask.
- A model that thinks before it answers used up the answer's limit on thinking.
- A cut-off answer, a missing diagram or a mistyped reference ended the whole run.
- A retry said why the last answer was wrong without showing it.
- An acceptance criterion that a planning model forgot was never tested, and nothing said so.
- A schema required fields it did not define. Repeated defects piled up. A missed requirement was called a
  flaky test.

## Add a model

1. Describe it in a copy of [`evals/models.yaml`](../../evals/models.yaml) and set `MODEL_REGISTRY_PATH` and
   `MODEL_ENDPOINT_URL` ([connecting models](../operations/models.md)).
2. Requirements: `make evals-live MODEL=<model_id>`.
3. Whole delivery, against a running API and worker with development sign-ins:
   `python3 scripts/measure_delivery.py --report delivery.json`.
4. Open a pull request that adds a column, with the exact model, quantisation, server version and hardware,
   and both reports attached.
