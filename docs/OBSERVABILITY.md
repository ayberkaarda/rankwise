# Observability

The API and the worker send traces and metrics over OTLP, and write their logs as JSON. The Compose
stack contains everything that is needed to look at them.

```mermaid
flowchart LR
  API["API"] -- "OTLP/HTTP" --> COL["otel-collector"]
  WORKER["worker"] -- "OTLP/HTTP" --> COL
  PROM[("Prometheus")] -- "fetches metrics every 5 s" --> COL
  COL -- "traces" --> TEMPO[("Tempo")]
  GRAFANA["Grafana"] --> PROM
  GRAFANA --> TEMPO
```

| Service    | Address on the host     | What for                                                |
| ---------- | ----------------------- | ------------------------------------------------------- |
| Grafana    | <http://127.0.0.1:3480> | Opens the dashboard, without a login                    |
| Prometheus | <http://127.0.0.1:9480> | Ad hoc metric queries                                   |
| Tempo      | <http://127.0.0.1:3482> | Trace API, for example `/api/traces/<trace id>`         |
| Collector  | <http://127.0.0.1:4480> | OTLP over HTTP, for a process that runs outside Compose |

None of them has a login, and the [access token](ARCHITECTURE.md#sign-in) of Rankwise is not for them. All ports are bound to the
loopback interface, so every program and every user of the machine can open them, and nobody else. Prometheus and Tempo keep three days, in volumes that
`docker compose down --volumes` deletes.

## The dashboard

`deploy/observability/grafana/dashboards/rankwise.json` is the start page of Grafana. A colour always
means a search mode, the same one as in the web interface: amber is keyword, violet is vector and
pale grey is hybrid.

- **Headline**: p50 and p95 per mode over the whole time range, searches and failed searches.
- **Search latency**: p50 and p95 by mode over time, the mean time of each stage by mode, and the
  newest slow searches.
- **Requests**: requests per second, search timeouts, 5xx and 4xx answers.
- **Ingestion**: waiting and running sources, chunks stored, runs by outcome, mean time per stage.
- **Experiments and lost workers**: experiment runs by outcome, and the jobs of killed workers.

There are two ways from a latency to its trace. Every dot on the p95 panel is a real search: point at
it and follow _Open the trace_. In the table of recent searches, click the duration. Both open the
second dashboard, _Search trace_, which also accepts a trace id. New traces appear in the table
within about a minute; by id they are found within seconds. A dot at the upper edge lies above the scale.

Things to know when reading it:

- Percentiles are computed from histogram buckets and interpolated between two bucket borders. Read
  the exact time of one search from its trace.
- The stages of a hybrid search do not add up to its total. `keyword` runs while the query is embedded,
  `vector` follows, and parsing the query and connecting to the database belong to no stage.
- The latency panels show the searches of the API only. The searches of an experiment are neither traced nor
  measured here: there are thousands of them, and exporting them would disturb the latencies that the
  experiment itself records.
- A dashboard file that was changed is picked up by `docker compose restart grafana`.

Nobody has to log in, because visitors get the role _Viewer_. There is no administrator behind it:
the initial account is not created and both the login form and basic authentication are off. Viewers have no access to
_Explore_, so use the interfaces of Prometheus and Tempo for queries of your own.

## Traces

| Root span             | Process | Children                                                        |
| --------------------- | ------- | --------------------------------------------------------------- |
| `<method> <route>`    | API     | `search`, below it `embed`, `keyword`, `vector`, `fuse`, `explain` |
| `ingest`              | worker  | `fetch`, `parse`, `embed`, `store`                              |
| `experiment`          | worker  | `quality pass`, then one `timing pass` for each repetition      |

A mode has only the stages that it runs: `keyword` searches have no `embed`, `vector` and `fuse`, for
example. If an ingestion replaces a chunk while it is being searched, the search runs its database
stages again, so that they appear twice.

- `search` and its stages carry `search.mode` and `search.fusion`, which is `none` outside hybrid mode.
- `ingest` carries `source.id`, `source.kind` and `outcome`.
- `experiment` carries `experiment.id` and `outcome`.
- A span that failed has the status _error_ and `error.type`, the name of the exception.
- The API continues a trace from a `traceparent` header. It ignores `tracestate` and `baggage`.
- Health checks are counted in the metrics, but get no trace and no log line.

## Metrics

The names are those in Prometheus. Durations are histograms in seconds, with `_bucket`, `_sum` and
`_count`. `job` is `rankwise-api` or `rankwise-worker`, and `instance` is the host name of the process.

| Metric                                   | Labels                                                                 |
| ---------------------------------------- | ---------------------------------------------------------------------- |
| `http_server_request_duration_seconds`   | `http_request_method`, `http_route`, `http_response_status_code`       |
| `rankwise_search_duration_seconds`       | `search_mode`, `search_fusion`, `outcome`: `ok`, `timeout`, `unavailable`, `error`, `cancelled` |
| `rankwise_search_stage_duration_seconds` | `search_stage`, `search_mode`; completed stages only                   |
| `rankwise_ingest_jobs_total`             | `source_kind`, `outcome`, see below                                    |
| `rankwise_ingest_stage_duration_seconds` | `ingest_stage`; completed stages only                                  |
| `rankwise_ingest_chunks_total`           | `chunk_kind`                                                           |
| `rankwise_ingest_queue_jobs`             | `status`: `queued`, `running`; a gauge                                 |
| `rankwise_experiment_duration_seconds`   | `outcome`, see below                                                   |
| `rankwise_job_expired_leases_total`      | `job_type`: `ingestion`, `experiment`; `job_action`: `retried`, `given_up` |

Every label takes its values from a small fixed set. The route is the declared template, such as
`/api/sources/{source_id}`; a path that matches none is counted as `unmatched`.

Outcomes of an ingestion run: `ready`; `incomplete`, if some files could not be processed in time;
`unchanged`; `failed`; `timeout`; `superseded`, if a newer submission took the source over;
`interrupted`, if the worker was stopped and gave the source back; `error`, if the database was lost.

Outcomes of an experiment run: `done`; `stepped_aside`, if a source was waiting, so that the run was
dropped and starts over after the ingestion; and `failed`, `timeout`, `superseded`, `interrupted` and
`error` with the same meaning as above.

A worker that is killed cannot report an outcome. Its job stays `running` until the lease ends, and the
next worker that looks for work counts it in `rankwise_job_expired_leases_total`: as `retried` if it takes
the job up again, or as `given_up` if the job has used up its attempts and fails.

The API measures the queue and not the worker, because a queue grows exactly when no worker runs.

## Logs

Both processes write one JSON object per line to stderr:

```json
{
  "time": "2026-12-14T15:08:06.366+00:00",
  "level": "INFO",
  "service": "rankwise-api",
  "logger": "rankwise.telemetry",
  "message": "request",
  "trace_id": "1b3f133f4dc7961c2122f0f9e0f4026c",
  "span_id": "a5992a03dfe6d169",
  "method": "GET",
  "route": "/api/search",
  "status": 200,
  "duration_ms": 130.38
}
```

`trace_id` is there whenever the line belongs to a request, an ingestion or an experiment, and telemetry is on.

## What never leaves the process

Spans, metrics and the logs of both processes contain no query text, document text, file names, URLs,
names of sources and experiments, labels of variants or credentials:

- The access log of the server is off, because it quotes the query string. The line above replaces it.
- The telemetry that FastAPI has built in is off, because it puts the query string into every span.
- An exception is logged with its type, its stack and the SQLSTATE of a database error. Its message is
  included only for failed connections and system calls, as other messages may quote values.
- A file that cannot be ingested is reported by the id of its source. The error output of Git is logged
  without URLs, the name of the host and everything that the server sent.
- The reason why an experiment failed may name its source, queries and variants. It is stored with the
  experiment and shown there, and the log has only its id.

The ids can be resolved through the API, by whoever may use it.

The access log of nginx in the web container has a format of its own, with the path but without the query
string.

## Configuration

Telemetry uses the standard variables of OpenTelemetry. Compose sets the first two.

| Variable                      | Meaning                                                                |
| ----------------------------- | ---------------------------------------------------------------------- |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | Base URL of a collector that speaks OTLP over HTTP. Unset: telemetry is off |
| `OTEL_METRIC_EXPORT_INTERVAL` | Milliseconds between two exports of metrics, 60000 by default          |
| `OTEL_EXPORTER_OTLP_HEADERS`  | Headers for the collector, such as an API key                          |
| `OTEL_TRACES_SAMPLER`         | Which requests are traced, all by default                              |

Telemetry is never a condition for anything else:

- Without an endpoint nothing is started, and the instrumentation does nothing.
- If the collector cannot be reached, spans wait in a queue of limited size and are then dropped. The SDK
  may complain in the log once every ten minutes.
- Wrong settings are logged, and switch only the telemetry off.
- A process that stops gives the last spans at most one second, and none if the collector was not
  reachable before.

### Measured overhead

Two API containers on the same database, one with telemetry, answered the same queries in turn and in
random order, 400 pairs per mode, one request at a time. The times are the totals that the API reports.

| Mode    | p50 off | p50 on  | Median difference of a pair (95% interval) | Control: off against off |
| ------- | ------- | ------- | ------------------------------------------ | ------------------------ |
| keyword | 16.0 ms | 16.6 ms | +0.1 ms (-0.2 to +0.3)                     | +0.0 ms (-0.7 to +0.6)   |
| vector  | 33.9 ms | 35.5 ms | +1.7 ms (+0.4 to +2.7)                     | -0.9 ms (-3.1 to +0.8)   |
| hybrid  | 38.2 ms | 40.4 ms | +1.4 ms (+0.5 to +2.5)                     | +0.4 ms (-2.0 to +2.1)   |

The machine was a desktop with 12 logical CPUs and other containers running, so the differences are
barely above what two identical containers show. The instrumentation itself takes about 0.4 ms of
CPU time for the six spans and their measurements in a hybrid search.

## Checking it

`bash scripts/smoke.sh` sends a hybrid search with a trace id of its own. It then waits until Tempo
returns a trace with all stages and without the query, and until Prometheus has counted them. It also
checks that the default experiment was measured, and that the words of the search are in no log.
