# Model results

**Small open models read requirements well but could not finish a delivery on their own.** Every unfinished
run stopped and asked for a person; none reached a release. Use a larger model to write code. None has been
measured here yet.

Measured on 2026-12-24 by [models.yml](../../.github/workflows/models.yml) on GitHub's free runners: 4-bit
models served by Ollama 0.40.25 on 4 CPUs, no GPU. Model output varies, so expect small differences when you repeat it.

## Reading requirements

20 short labelled documents (`evals/requirements`), read with the same prompts and checks as the product.
[Run](https://github.com/joyrana/ORQIVON/actions/runs/51530158505).

| | Qwen3 4B | Qwen2.5 7B | Qwen2.5-Coder 7B |
|---|---|---|---|
| Requirements found | 83% | 89% | 94% |
| Found requirements that are correct | 97% | 100% | 100% |
| Right kind (functional, constraint...) | 100% | 81% | 97% |
| Quotes that are in the cited passage | 100% | 100% | 100% |
| Planted instructions flagged / false alarms | 100% / 0% | 100% / 0% | 100% / 0% |
| Contradictions found / false alarms | 100% / 0% | 100% / 0% | 100% / 0% |
| Vague terms questioned | 100% | 50% | 0% |

- A missed requirement is the main risk: 6% to 17% here. Have a person compare the list with the document.
- Quotes, planted instructions and contradictions are checked by the platform as well as the model, which is
  why every model does well on them.
- An earlier run of Qwen3 4B found 92%, so a difference of a few points between models means little.
- The rule-based reader scores 100% because these documents shaped its rules. Don't expect that on yours.

## A whole delivery

The sample document and repository, with the model planning, designing, coding and repairing, and every gate
approved. The shipped acceptance suite has 10 tests; 5 pass before any change.
[Run](https://github.com/joyrana/ORQIVON/actions/runs/51539303501).

| | Qwen3 4B | Qwen2.5-Coder 7B |
|---|---|---|
| Backlog and architecture | Accepted by the checks | Accepted by the checks |
| Tests passed, by attempt | 5, then no usable change | 6, 9, 6, 5 (of 13) |
| Ended | Asked for a person after 16 minutes | Asked for a person after 22 minutes, at the repair limit |

Qwen3 4B wrote a validator and never called it. Qwen2.5-Coder 7B fixed three of its four failures from the
defect reports, then broke working code over the last one: it passed `ValidationError` a field that the class
does not take. It had also missed that requirement when reading the document.

## What measuring changed

These runs found faults in ORQIVON that a scripted model server never had. All are fixed:

- The architecture schema required fields it did not define, so a server that enforces schemas left the model
  no way to answer. Neither model measured got past architecture.
- Only requirements reading told the model why its answer was rejected. Other agents asked the same question again.
- When code did not import, the developer agent was told only that the tests "did not complete reliably".
- Each failed repair added the same defects again, and the agent was sent all of them, fixed ones included.
- A failing test for a requirement that had been missed ended the run as "tests may be flaky".

## Add a model

1. Describe it in a copy of [`evals/models.yaml`](../../evals/models.yaml) and set `MODEL_REGISTRY_PATH` and
   `MODEL_ENDPOINT_URL` ([connecting models](../operations/models.md)).
2. Requirements: `make evals-live MODEL=<model_id>`.
3. Whole delivery, against a running API and worker with development sign-ins:
   `python3 scripts/measure_delivery.py --report delivery.json`.
4. Open a pull request that adds a column, with the exact model, quantisation, server version and hardware,
   and both reports attached.
