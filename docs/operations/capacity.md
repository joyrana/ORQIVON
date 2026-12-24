# Capacity and service levels

## What one instance handles

Measured on 2026-12-23 with `scripts/loadtest.py`: one API process and one worker, on a machine with 2 CPU
cores that they shared with PostgreSQL and the load generator. Each simulated user makes about one request a
second, which is far busier than a person reading. No AI model was involved: requirements were extracted by
rules.

| Busy users | Requests per second | Median | 95th percentile | Errors |
|---|---|---|---|---|
| 20 | 19 | 21 ms | 287 ms | 0 |
| 50 | 46 | 37 ms | 514 ms | 0 |
| 100 | 53 | 799 ms | 1,657 ms | 0 |

One API process on this machine is saturated at about 50 requests a second. The same machine took in 300 to
370 small documents a minute.

**Not measured:** more than one API replica, projects with thousands of requirements, delivery runs, and
anything with a real model, whose speed then decides how long a run takes.

## Sizing

Start here, then measure your own load:

| Component | Start with | Add more when |
|---|---|---|
| API | 2 replicas of 1 CPU; autoscaling on | 95th percentile above 1 s, or CPU above 70% |
| Worker | 2; each does one job at a time | `asw_job_queue_lag_seconds` stays above 60 |
| PostgreSQL | 2 CPU, 8 GB | CPU above 60%, or connections near the limit |

A delivery run holds a worker while it builds, tests or waits for a model, so plan one worker for each run
that should progress at the same time.

## Service levels

Targets to run ORQIVON by. They are goals for an operator, not a promise from the project.

| Objective | Target over 30 days | Measured by |
|---|---|---|
| API requests that don't fail with a 5xx | 99.9% | `asw_http_requests_total` |
| API requests answered within 1 s | 95% | `asw_http_request_duration_seconds` |
| Jobs started within 60 s of being due | 99% | `asw_job_queue_lag_seconds` |
| A restore from the newest backup | under 1 hour, proven weekly | restore drill |

99.9% leaves 43 minutes of failure a month.
[`prometheus-rules.example.yaml`](../../infrastructure/config/prometheus-rules.example.yaml) alerts when that
allowance is being used up too fast. Live-update streams stay open by design; leave
`/events/stream` out of latency figures.

## Testing your installation

Use a test installation: the script creates projects and leaves them there.

```bash
python scripts/loadtest.py --base https://orqivon-test.example.com --token "$TOKEN" --users 50 --seconds 120
```

It needs a token that may create projects, and a high `RATE_LIMIT_PER_MINUTE`, because every simulated user
shares the token. CI runs it weekly and fails if the 95th percentile passes 1 second.
