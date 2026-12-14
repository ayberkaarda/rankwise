#!/usr/bin/env bash
# Checks a running Compose stack from the outside. Needs bash and curl.
set -euo pipefail

web_url="${WEB_URL:-http://127.0.0.1:5480}"
api_url="${API_URL:-http://127.0.0.1:8480}"
wait_seconds="${SMOKE_WAIT_SECONDS:-120}"
# Embedding the demo corpus is CPU work, which takes minutes on a small machine.
ingest_wait_seconds="${SMOKE_INGEST_WAIT_SECONDS:-600}"
# The default experiment runs about two thousand searches one after another.
experiment_wait_seconds="${SMOKE_EXPERIMENT_WAIT_SECONDS:-600}"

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
json_field() { grep -oE "\"$1\":(\"[^\"]*\"|-?[0-9]+(\.[0-9]+)?(e-?[0-9]+)?)" <<<"$2" | head -n 1 | cut -d: -f2- | tr -d '"'; }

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

check_search() {
  local mode="$1" body first
  body="$(fetch "$web_url/api/search?q=retry+with+exponential+backoff&mode=$mode&k=3")" ||
    fail "$mode search: request failed"
  first="$(json_field chunk_key "$body")"
  [[ -n "$first" ]] || fail "$mode search has no result: $body"
  # The side that a mode does not use is null, and hybrid adds up the two sides.
  case "$mode" in
    keyword) [[ "$body" == *'"explain":{"keyword":{"rank":1,'*'"vector":null,'* ]] ;;
    vector) [[ "$body" == *'"explain":{"keyword":null,"vector":{"rank":1,'* ]] ;;
    hybrid) [[ "$body" == *'"contribution":0.'*'"fused_score":0.'* ]] ;;
  esac || fail "$mode search does not explain its first result: $body"
  pass "$mode search finds and explains $first"
}

# Prints "nDCG@10 Recall@5 Recall@10 MRR@10 p50 p95" of one variant, or fails without all of them.
metrics_of() {
  local name value
  for name in ndcg@10 recall@5 recall@10 mrr@10; do
    value="$(json_field "$name" "$1")"
    awk -v v="$value" 'BEGIN { exit !(v != "" && v >= 0 && v <= 1) }' || return 1
    printf '%s ' "$value"
  done
  for name in p50 p95; do
    value="$(json_field "$name" "$1")"
    awk -v v="$value" 'BEGIN { exit !(v > 0) }' || return 1
    printf '%s ' "$value"
  done
}

# Checks that the numbers are there and possible, not which variant is best.
check_experiment() {
  local list id body status variants line metrics count=0 deadline=$((SECONDS + experiment_wait_seconds))
  list="$(fetch "$api_url/api/experiments")" || fail "experiments: request failed"
  # The newest is first, so the seeded one is the last with this name.
  id="$(grep -oE '\{"id":"[^"]+","name":"Keyword, vector and hybrid"' <<<"$list" | tail -n 1 | cut -d'"' -f4)"
  [[ -n "$id" ]] || fail "the default experiment is not listed: $list"

  while true; do
    body="$(fetch "$web_url/api/experiments/$id")" || fail "experiment: request failed"
    status="$(grep -oE '"status":"[a-z]+"' <<<"$body" | head -n 1 | cut -d'"' -f4)"
    [[ "$status" != 'done' ]] || break
    [[ "$status" != failed ]] || fail "the experiment failed: $body"
    ((SECONDS < deadline)) || fail "no result after ${experiment_wait_seconds}s: ${body:0:600}"
    sleep 2
  done

  # One variant per line. The scores per query come after the variants.
  variants="${body#*'"variants":['}"
  variants="${variants%%'],"per_query":'*}"
  printf '\n%-22s %8s %9s %10s %8s %8s %8s\n' variant nDCG@10 Recall@5 Recall@10 MRR@10 p50_ms p95_ms
  while IFS= read -r line; do
    metrics="$(metrics_of "$line")" || fail "metrics are missing or out of range: $line"
    # shellcheck disable=SC2086 # six numbers
    LC_ALL=C printf '%-22s %8.4f %9.4f %10.4f %8.4f %8.1f %8.1f\n' "$(json_field label "$line")" $metrics
    count=$((count + 1))
  done <<<"${variants//'},{"label"'/$'},\n{"label"'}"
  printf '\n'
  ((count == 6)) || fail "expected 6 variants, found $count"
  pass "the default experiment is done: $(json_field query_count "$body") queries, $count variants"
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
for mode in keyword vector hybrid; do check_search "$mode"; done
check_experiment
