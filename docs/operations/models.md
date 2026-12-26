# Connecting Models

The platform talks to models through the OpenAI Chat Completions API or, for Claude, the
Anthropic Messages API. Anything that serves Chat Completions works: vLLM, TGI, llama.cpp server,
Ollama or mlx-lm for self-hosted models, and Azure OpenAI, OpenRouter, Together or similar for
hosted ones. No model is bundled and none is required: without one, skills fall back to their
rule-based strategy and every result says so.

## The quick way: one model, by name

Set these on the API and the worker (for Docker Compose, in a `.env` file next to `docker-compose.yml`):

```bash
MODEL_ENDPOINT_URL=https://models.example.com/v1
MODEL_NAME=<the name the server lists>
MODEL_ENDPOINT_API_KEY=...            # if it needs one
MODEL_CONTEXT_WINDOW=32768            # the default; what the server really allows
```

That model then does every task, in place of the built-in entries for `MODEL_ENDPOINT_URL`.

- **Hosted services** also need `MODEL_PRIVACY_POLICY=any`, which lets them receive your documents and code.
  A server counts as hosted unless its address is on this machine or a private network. If yours has a public name but
  is your own, set `MODEL_ENDPOINT_PRIVACY=self_hosted`.
- **Costs** show as zero, and spending limits don't apply, until you say what the model costs: set
  `MODEL_INPUT_PRICE` and `MODEL_OUTPUT_PRICE`, in US dollars per million tokens. Do this for any paid service.
- **Models that think first** (gpt-oss, OpenAI's reasoning models and similar) need no setting. The first call that
  runs out of room while thinking is repeated with more, and ORQIVON remembers.
- **Ollama** cuts prompts to a small default context without saying so. `./try.sh --model <name>` makes a
  copy of the model with a larger one; do the same if you connect it yourself (`PARAMETER num_ctx 16384`).
  On Linux, containers reach Ollama only if it listens beyond localhost (`OLLAMA_HOST=0.0.0.0`), so put it
  behind a firewall.

Use a registry file for several models, a model per task, or prices.

## Local development: mlx-lm by default, Claude as an option

The shipped registry has two entries for this:

| Model | Endpoint | Configured when | Selected |
|---|---|---|---|
| `qwen3-4b-instruct-mlx` (mlx-community/Qwen3-4B-Instruct-2507-4bit) | `local-mlx` | `MLX_LM_URL` is set | first, whenever it is running (priority 70, no cost) |
| `claude-opus-5-5` | `anthropic` | `ANTHROPIC_API_KEY` is set | only with `MODEL_PRIVACY_POLICY=any`; then when the local model is not running, or has already failed the task |

On a Mac, put `MLX_LM_DIR` (a directory whose `.venv` has `mlx-lm`) in `services/api/.env` and run
`./dev.sh --llm`. That starts `mlx_lm.server` on port 8001 and sets `MLX_LM_URL`. mlx-lm ignores
`response_format`, so this endpoint is declared `structured_output: prompt`, which puts the JSON
Schema in the system message. Output is validated like any other.

To allow Claude as well, add `ANTHROPIC_API_KEY` and `MODEL_PRIVACY_POLICY=any` to
`services/api/.env`. This sends project content to Anthropic whenever Claude is selected. The
provider uses the official `anthropic` SDK with structured outputs (`output_config.format`), turns on
server-side refusal fallbacks, and takes `effort` from the entry's `deployment.effort` (`high` as
shipped). If the API rejects a schema, it retries once with the schema in the prompt. To prefer
Claude over the local model, give its entry the higher `priority`.

## 1. Declare endpoints and models

Copy `services/api/src/agentic_sdlc/config/models.yaml`, edit it, and point `MODEL_REGISTRY_PATH`
at the copy.

```yaml
endpoints:
  - name: default                       # always exists; reads MODEL_ENDPOINT_URL / MODEL_ENDPOINT_API_KEY
    base_url_env: MODEL_ENDPOINT_URL
    api_key_env: MODEL_ENDPOINT_API_KEY
    privacy: self_hosted
  - name: azure-openai
    base_url_env: AZURE_OPENAI_BASE_URL # https://<resource>.openai.azure.com/openai/v1
    api_key_env: AZURE_OPENAI_API_KEY
    auth: api_key_header                # sends `api-key:` instead of `Authorization: Bearer`
    privacy: external

models:
  - model_id: qwen2.5-coder-32b
    provider: openai_compatible
    endpoint: default
    served_model_name: Qwen/Qwen2.5-Coder-32B-Instruct   # the id the server lists at /models
    revision: <commit hash you deployed>
    family: qwen2.5-coder
    license: Apache-2.0
    license_verified: true              # only after you have read the model card and licence
    tokenizer: Qwen/Qwen2.5-Coder-32B-Instruct
    context_window: 32768
    max_output_tokens: 8192
    tasks: [code_generation, test_generation, code_review, repair]
    capabilities: [code, structured_output, instruction_following]
    privacy: self_hosted
    priority: 60
```

Rules the registry enforces at start-up:

- Keys come only from environment variables (`api_key_env`). A credential in `headers` is rejected.
- A model on an endpoint declared `privacy: external` must itself declare `privacy: external`.
- A model that names an endpoint that does not exist is rejected.
- A model's `provider` must match its endpoint's `api` (`openai_compatible` or `anthropic`).
- An endpoint whose URL is not set is skipped; its models show as "provider not configured".

## 2. Choose a privacy policy

`MODEL_PRIVACY_POLICY` decides whether project content (requirements, source code) may be sent to
hosted endpoints.

| Value | Effect |
|---|---|
| `self_hosted_only` (default) | Hosted models are never selected, whatever their score. |
| `any` | Hosted models may be selected. A project can still opt out with `limits.model_privacy: self_hosted_only`. |

A project can narrow the deployment policy but never widen it.

## 3. Which tasks need which capability

| Task (registry `tasks`) | Skills | What the model returns |
|---|---|---|
| `extraction` | brd-analysis, transcript-analysis | requirements quoting source passages (checked against the document) |
| `planning` | backlog-decomposition | backlog items (dependencies validated deterministically) |
| `architecture` | architecture-design | design options and a recommendation (a human approves) |
| `code_generation`, `repair` | code-generation | complete new contents of each changed file, or find-and-replace edits for one over 12,000 characters; the platform builds and reviews the diff |
| `test_generation` | acceptance-test-generation | QA acceptance tests written from the criteria before any code exists |

Code generation and test generation are what make the platform work on a customer repository.
Without a model for them, delivery stops at implementation with a clear reason, and criteria
without tests stay *unverifiable*, which blocks a release.

## 4. Verify a deployment

```bash
agentic-sdlc models list     # endpoints, availability, privacy
agentic-sdlc models check    # sends a synthetic prompt (no project data) to every non-mock model
```

`models check` reports, per model: whether the server lists it, whether its output matched the JSON
schema, which structured-output mode the server accepted (`json_schema`, or the `json_object`
fallback), whether token usage was reported, and latency. It exits non-zero if any model fails.
The **Capabilities → Models** page shows the same endpoints (never their keys).

## 5. Structured output across servers

The provider asks for `response_format: json_schema`. If a server rejects that with HTTP 400, it
retries once in `json_object` mode with the schema in the system prompt and keeps using that mode
for the endpoint. Output wrapped in a single Markdown code fence is accepted. Either way, every
result is validated against the skill's schema and postconditions, and invalid output is retried
within the skill's bounded retry budget.

## Spending limits

| Limit | Where | Default |
|---|---|---|
| Per run | Project settings, or `MAX_COST_USD` | USD 25 |
| Per project and month | Project settings | None |
| Whole workspace, per month | `MAX_COST_USD_PER_MONTH` | None |

Months are calendar months in UTC. A limit is checked before each model call, using the prices in your
model registry, so a missing price counts as free. When one is reached, the run stops and escalates to a
person; models that cost nothing keep working. Calls already in flight can pass a monthly limit by about one
call per worker. The example alerts warn at 80% of the workspace budget.

## 6. Licensing

`license_verified` stays `false` until someone has read the model card and licence for the exact
revision you deploy. Skills can require a verified licence; the router then skips unverified models
and says why. Record the revision you deployed (`revision:`), not `main`.
