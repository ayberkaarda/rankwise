#!/usr/bin/env bash
# Checks a running Compose stack from the outside. Needs bash and curl.
set -euo pipefail

web_url="${WEB_URL:-http://127.0.0.1:5480}"
api_url="${API_URL:-http://127.0.0.1:8480}"
prometheus_url="${PROMETHEUS_URL:-http://127.0.0.1:9480}"
tempo_url="${TEMPO_URL:-http://127.0.0.1:3482}"
grafana_url="${GRAFANA_URL:-http://127.0.0.1:3480}"
wait_seconds="${SMOKE_WAIT_SECONDS:-120}"
# Embedding the demo corpus is CPU work, which takes minutes on a small machine.
ingest_wait_seconds="${SMOKE_INGEST_WAIT_SECONDS:-600}"

pass() { printf 'ok    %s\n' "$1"; }
fail() {
  printf 'FAIL  %s\n' "$1" >&2
  exit 1
}

wait_for() {
  local url="$1" deadline=$((SECONDS + wait_seconds))
  until curl --silent --fail --max-time 5 --output /dev/null "$url"; do
    ((SECONDS < deadline)) || fail "$url did not answer 2xx within ${wait_seconds}s"
    sleep 2
  done
}

check_health() {
  local name="$1" url="$2" body
  body="$(curl --silent --show-error --fail --max-time 10 "$url")" || fail "$name: request failed"
  for field in status database embedder; do
    [[ "$body" == *"\"$field\":\"ok\""* ]] || fail "$name: $field is not ok in $body"
  done
  pass "$name: $body"
}

fetch() { curl --silent --show-error --fail --max-time 10 "$1"; }

# Prints one field of a flat JSON object: the number, or the text without its quotes.
json_field() { grep -oE "\"$1\":(\"[^\"]*\"|-?[0-9]+)" <<<"$2" | head -n 1 | cut -d: -f2- | tr -d '"'; }

check_demo_corpus() {
  local sources demo id body status count kind deadline=$((SECONDS + ingest_wait_seconds))
  sources="$(fetch "$api_url/api/sources")" || fail "sources: request failed"
  # One source per line, then the one of the demo.
  demo="$(grep '"name":"resilience"' <<<"${sources//'},{'/$'}\n{'}")" ||
    fail "the demo corpus is not among the sources: $sources"
  id="$(json_field id "$demo")"

  while true; do
    body="$(fetch "$api_url/api/sources/$id/status")" || fail "source status: request failed"
    status="$(json_field status "$body")"
    [[ "$status" != ready ]] || break
    [[ "$status" != failed ]] || fail "the demo corpus could not be ingested: $body"
    ((SECONDS < deadline)) || fail "no demo corpus after ${ingest_wait_seconds}s: $body"
    sleep 2
  done

  for kind in function:100 class:150 method:700 section:200; do
    count="$(json_field "${kind%:*}" "$body" || true)"
    ((${count:-0} >= ${kind#*:})) || fail "expected at least ${kind#*:} ${kind%:*} chunks: $body"
  done
  count="$(json_field chunk_count "$(fetch "$api_url/api/sources/$id")")"
  [[ "$count" == "$(json_field total "$body")" ]] || fail "chunk_count is $count, but: $body"
  pass "demo corpus is ingested: $count chunks, $body"
}

# How many searches of the API Prometheus knows of: hybrid ones that ran every stage.
count_searches() {
  local query body
  query='min(sum by (search_stage) (rankwise_search_stage_duration_seconds_count'
  query+='{job="rankwise-api",search_mode="hybrid"}))'
  body="$(curl --silent --show-error --fail --max-time 10 --get "$prometheus_url/api/v1/query" \
    --data-urlencode "query=$query")" || fail "Prometheus: request failed"
  grep -oE '"[0-9]+"\]' <<<"$body" | tr -d '"]' || echo 0
}

check_telemetry() {
  local word=smokeprobe stage trace_id trace before missing deadline=$((SECONDS + wait_seconds))
  before="$(count_searches)"
  trace_id="$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')"
  curl --silent --show-error --fail --max-time 10 --output /dev/null \
    --header "traceparent: 00-$trace_id-00f067aa0ba902b7-01" \
    "$web_url/api/search?q=retry+$word&mode=hybrid" || fail "search: request failed"

  while true; do
    missing=""
    # 404 until the trace has arrived.
    trace="$(curl --silent --max-time 10 "$tempo_url/api/traces/$trace_id")" || trace=""
    for stage in search embed keyword vector fuse explain; do
      [[ "$trace" == *"\"name\":\"$stage\""* ]] || missing+=" $stage"
    done
    [[ -n "$missing" ]] || break
    ((SECONDS < deadline)) || fail "the trace $trace_id of a search lacks these spans:$missing"
    sleep 1
  done
  [[ "$trace" != *"$word"* ]] || fail "the trace of a search contains its query"
  pass "a search is traced with all of its stages: $trace_id"

  until (($(count_searches) > before)); do
    ((SECONDS < deadline)) || fail "the search was not counted in Prometheus"
    sleep 1
  done
  pass "the stages of a search are measured in Prometheus"

  fetch "$grafana_url/api/dashboards/uid/rankwise" >/dev/null || fail "Grafana has no dashboard"
  pass "the dashboard is there without a login"
}

wait_for "$api_url/api/health"
wait_for "$web_url/"

check_health "health from the API" "$api_url/api/health"
check_health "health through the web proxy" "$web_url/api/health"

page="$(curl --silent --show-error --fail --max-time 10 "$web_url/")"
[[ "$page" == *'<div id="root">'* ]] || fail "the web page has no application root"
pass "web page is served"

script="$(grep -oE '/assets/[^"]+\.js' <<<"$page" | head -n 1)"
curl --silent --show-error --fail --max-time 10 --output /dev/null "$web_url$script" ||
  fail "script $script is not served"
pass "web script is served: $script"

missing="$(curl --silent --max-time 10 --write-out ' %{http_code}' "$web_url/api/does-not-exist")"
[[ "$missing" == '{"error":{"code":"not_found"'*' 404' ]] || fail "unexpected error body: $missing"
pass "unknown API route answers with the error format"

check_demo_corpus
check_telemetry
