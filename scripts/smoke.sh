#!/usr/bin/env bash
# Checks a running Compose stack from the outside. What it prints may end up in a public log, so a
# failure names what is wrong and shows no text of a source, a search or an error message. Needs bash
# and curl, and Docker Compose for the logs and the access token. RANKWISE_ACCESS_TOKEN can give the
# token instead. COMPOSE_FILE and COMPOSE_PROJECT_NAME name the stack if it is not the usual one.
set -euo pipefail

export COMPOSE_FILE="${COMPOSE_FILE:-$(dirname "${BASH_SOURCE[0]}")/../deploy/docker-compose.yml}"

web_url="${WEB_URL:-http://127.0.0.1:5480}"
api_url="${API_URL:-http://127.0.0.1:8480}"
prometheus_url="${PROMETHEUS_URL:-http://127.0.0.1:9480}"
tempo_url="${TEMPO_URL:-http://127.0.0.1:3482}"
grafana_url="${GRAFANA_URL:-http://127.0.0.1:3480}"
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

token="${RANKWISE_ACCESS_TOKEN:-}"
[[ -n "$token" ]] || token="$(docker compose exec -T db access-token </dev/null 2>/dev/null)" ||
  fail "there is no access token, set RANKWISE_ACCESS_TOKEN"
# Calls curl with the access token. It comes on standard input, because every user of the machine can
# read the arguments of a command.
with_token() { curl --silent --max-time 10 --config - "$@" <<<"oauth2-bearer = $token"; }

# Like fetch, for the API.
ask() { with_token --show-error --fail "$1"; }

# Prints one field of a flat JSON object: the number, or the text without its quotes.
json_field() { grep -oE "\"$1\":(\"[^\"]*\"|-?[0-9]+(\.[0-9]+)?(e-?[0-9]+)?)" <<<"$2" | head -n 1 | cut -d: -f2- | tr -d '"' || true; }

# Status and progress of a source or an experiment, without names and messages.
describe_run() { grep -oE '"(status|stage|processed|total|done)":("[a-z]+"|null|[0-9]+)' <<<"$1" | tr '\n' ' ' || true; }

check_demo_corpus() {
  local sources demo id body status count kind deadline=$((SECONDS + ingest_wait_seconds))
  sources="$(ask "$api_url/api/sources")" || fail "sources: request failed"
  # One source per line, then the one of the demo.
  demo="$(grep '"name":"resilience"' <<<"${sources//'},{'/$'}\n{'}")" ||
    fail "the demo corpus is not among the $(grep -o '"chunk_count"' <<<"$sources" | wc -l) sources"
  id="$(json_field id "$demo")"

  while true; do
    body="$(ask "$api_url/api/sources/$id/status")" || fail "source status: request failed"
    status="$(json_field status "$body")"
    [[ "$status" != ready ]] || break
    [[ "$status" != failed ]] || fail "the demo corpus could not be ingested, GET /api/sources/$id says why"
    ((SECONDS < deadline)) || fail "no demo corpus after ${ingest_wait_seconds}s: $(describe_run "$body")"
    sleep 2
  done

  for kind in function:100 class:150 method:700 section:200; do
    count="$(json_field "${kind%:*}" "$body" || true)"
    ((${count:-0} >= ${kind#*:})) || fail "expected at least ${kind#*:} ${kind%:*} chunks, found ${count:-0}"
  done
  count="$(json_field chunk_count "$(ask "$api_url/api/sources/$id")")"
  [[ "$count" == "$(json_field total "$body")" ]] || fail "chunk_count is $count, but: $(describe_run "$body")"
  pass "demo corpus is ingested: $count chunks, ${body##*\"chunks_by_kind\":}"
}

# Prints the whole number that a PromQL query returns, or 0 if it finds nothing.
count_in_prometheus() {
  local body
  body="$(curl --silent --show-error --fail --max-time 10 --get "$prometheus_url/api/v1/query" \
    --data-urlencode "query=$1")" || fail "Prometheus: request failed"
  grep -oE '"[0-9]+"\]' <<<"$body" | tr -d '"]' || echo 0
}

# The hybrid searches of the API that ran every stage.
count_searches() {
  count_in_prometheus 'min(sum by (search_stage) (rankwise_search_stage_duration_seconds_count{job="rankwise-api",search_mode="hybrid"}))'
}

# The word is different in every run, so that old log lines cannot hide or cause a failure.
word="smokeprobe$RANDOM$RANDOM"

check_telemetry() {
  local stage trace_id trace before count missing deadline=$((SECONDS + wait_seconds))
  before="$(count_searches)"
  trace_id="$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')"
  with_token --show-error --fail --output /dev/null \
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
  [[ "$trace" != *"$token"* ]] || fail "the trace of a search contains the access token"
  pass "a search is traced with all of its stages: $trace_id"

  # After a restart of the API, the count before can be that of the old process, and the new one can
  # reach the same number. One more search per round tells them apart.
  until count="$(count_searches)" && ((count > 0 && count != before)); do
    ((SECONDS < deadline)) || fail "the search was not counted in Prometheus"
    with_token --output /dev/null "$web_url/api/search?q=retry+$word&mode=hybrid" || true
    sleep 1
  done
  pass "the stages of a search are measured in Prometheus"

  until (($(count_in_prometheus 'sum(max_over_time(rankwise_experiment_duration_seconds_count{outcome="done"}[3d]))') > 0)); do
    ((SECONDS < deadline)) || fail "the experiment was not counted in Prometheus"
    sleep 1
  done
  # Its two thousand searches would hide those of people.
  (($(count_in_prometheus 'sum(rankwise_search_duration_seconds_count{job!="rankwise-api"}) or vector(0)') == 0)) ||
    fail "the searches of an experiment are counted like those of the API"
  pass "the experiment is measured in Prometheus, and its searches are kept out"

  fetch "$grafana_url/api/dashboards/uid/rankwise" >/dev/null || fail "Grafana has no dashboard"
  pass "the dashboard is there without a login"
}

check_search() {
  local mode="$1" body first
  body="$(ask "$web_url/api/search?q=retry+with+exponential+backoff&mode=$mode&k=3")" ||
    fail "$mode search: request failed"
  first="$(json_field chunk_key "$body")"
  [[ -n "$first" ]] || fail "$mode search has no result"
  # The side that a mode does not use is null, and hybrid adds up the two sides.
  case "$mode" in
    keyword) [[ "$body" == *'"explain":{"keyword":{"rank":1,'*'"vector":null,'* ]] ;;
    vector) [[ "$body" == *'"explain":{"keyword":null,"vector":{"rank":1,'* ]] ;;
    hybrid) [[ "$body" == *'"contribution":0.'*'"fused_score":0.'* ]] ;;
  esac || fail "$mode search does not explain its first result, $first"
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

# The settings that were fixed before the first run, in the order of the API.
expected_variants=(
  '"label":"Keyword","config":{"mode":"keyword","fusion":null,"alpha":null,"rrf_k":null,"candidates":50,"ef_search":null}'
  '"label":"Vector","config":{"mode":"vector","fusion":null,"alpha":null,"rrf_k":null,"candidates":50,"ef_search":100}'
  '"label":"Hybrid RRF","config":{"mode":"hybrid","fusion":"rrf","alpha":null,"rrf_k":60,"candidates":50,"ef_search":100}'
  '"label":"Hybrid weighted 0.3","config":{"mode":"hybrid","fusion":"weighted","alpha":0.3,"rrf_k":null,"candidates":50,"ef_search":100}'
  '"label":"Hybrid weighted 0.5","config":{"mode":"hybrid","fusion":"weighted","alpha":0.5,"rrf_k":null,"candidates":50,"ef_search":100}'
  '"label":"Hybrid weighted 0.7","config":{"mode":"hybrid","fusion":"weighted","alpha":0.7,"rrf_k":null,"candidates":50,"ef_search":100}'
)

# Prints the id of the oldest experiment with the default name that runs the current golden set. An
# experiment with an older version of the set stays in the list and must not stand in for it.
find_seeded_experiment() {
  local sets set_id list id found=""
  sets="$(ask "$api_url/api/eval-sets")" || fail "evaluation sets: request failed"
  set_id="$(sed -nE 's/.*\{"id":"([^"]+)","name":"resilience".*/\1/p' <<<"$sets")"
  [[ -n "$set_id" ]] || fail "the golden set is not loaded"
  list="$(ask "$api_url/api/experiments")" || fail "experiments: request failed"
  # The newest is first.
  while IFS= read -r id; do
    [[ -z "$id" || "$(ask "$api_url/api/experiments/$id")" != *"\"eval_set\":{\"id\":\"$set_id\""* ]] ||
      found="$id"
  done < <(grep -oE '\{"id":"[^"]+","name":"Keyword, vector and hybrid"' <<<"$list" | cut -d'"' -f4)
  [[ -n "$found" ]] || fail "no default experiment for the current golden set"
  printf '%s' "$found"
}

# Checks that the numbers are there and possible, not which variant is best.
check_experiment() {
  local id body status variants line metrics count=0 deadline=$((SECONDS + experiment_wait_seconds))
  id="$(find_seeded_experiment)" || exit 1

  while true; do
    body="$(ask "$web_url/api/experiments/$id")" || fail "experiment: request failed"
    status="$(grep -oE '"status":"[a-z]+"' <<<"$body" | head -n 1 | cut -d'"' -f4)"
    [[ "$status" != 'done' ]] || break
    [[ "$status" != failed ]] || fail "the experiment failed, GET /api/experiments/$id says why"
    ((SECONDS < deadline)) || fail "no result after ${experiment_wait_seconds}s: $(describe_run "$body")"
    sleep 2
  done

  # One variant per line. The scores per query come after the variants.
  variants="${body#*'"variants":['}"
  variants="${variants%%'],"per_query":'*}"
  printf '\n%-22s %8s %9s %10s %8s %8s %8s\n' variant nDCG@10 Recall@5 Recall@10 MRR@10 p50_ms p95_ms
  while IFS= read -r line; do
    metrics="$(metrics_of "$line")" || fail "metrics of variant $((count + 1)) are missing or out of range"
    [[ "$line" == *"${expected_variants[count]:-no seventh variant}"* ]] ||
      fail "variant $((count + 1)) is not the one that is seeded"
    # shellcheck disable=SC2086 # six numbers
    LC_ALL=C printf '%-22s %8.4f %9.4f %10.4f %8.4f %8.1f %8.1f\n' "$(json_field label "$line")" $metrics
    count=$((count + 1))
  done <<<"${variants//'},{"label"'/$'},\n{"label"'}"
  printf '\n'
  ((count == 6)) || fail "expected 6 variants, found $count"
  pass "the default experiment is done: $(json_field query_count "$body") queries, $count variants"
}

# check_telemetry has searched for the word through the proxy, and check_sign_in has used the session.
check_logs() {
  local service logs
  for service in web api worker roles gateway-app gateway-ops; do
    logs="$(docker compose logs --no-color --no-log-prefix "$service" 2>&1)" ||
      fail "the log of $service cannot be read"
    [[ "$logs" != *"$token"* ]] || fail "the log of $service contains the access token"
    [[ "$logs" != *"$session"* ]] || fail "the log of $service contains a session"
    [[ "$logs" != *"$word"* ]] || fail "the log of $service contains the words of a search"
    case "$service" in
      gateway-*) continue ;;
      web | api) [[ "$logs" == *"/api/search"* ]] || fail "$service does not log searches" ;;
    esac
    [[ -n "$logs" ]] || fail "the log of $service is empty, is COMPOSE_PROJECT_NAME right?"
  done
  pass "searches are logged without their words, and no log has the token or a session"
}

status_of() { curl --silent --max-time 10 --output /dev/null --write-out '%{http_code}' "$@"; }

# Through the web server, as a browser does it.
check_sign_in() {
  local url answer attribute cookie
  for url in "$api_url" "$web_url"; do
    answer="$(curl --silent --max-time 10 --write-out ' %{http_code}' "$url/api/sources")"
    [[ "$answer" == '{"error":{"code":"unauthenticated"'*' 401' ]] ||
      fail "a request without credentials is not refused: ${answer##* }"
  done
  # 429 if somebody else has just sent ten wrong ones.
  answer="$(curl --silent --max-time 10 --dump-header - --header 'Content-Type: application/json' \
    --data '{"token":"wrong"}' "$web_url/api/session")"
  case "$answer" in
    HTTP/1.[01]\ 401\ *'{"error":{"code":"invalid_token"'*) ;;
    HTTP/1.[01]\ 429\ *'{"error":{"code":"too_many_attempts"'*)
      grep -qiE '^retry-after: [1-9]' <<<"$answer" || fail "a wrong token is not refused as documented"
      ;;
    *) fail "a wrong token is not refused" ;;
  esac

  answer="$(curl --silent --show-error --fail --max-time 10 --dump-header - --output /dev/null \
    --header 'Content-Type: application/json' --data @- "$web_url/api/session" <<<"{\"token\":\"$token\"}")" ||
    fail "signing in failed"
  session="$(sed -nE 's/^set-cookie: rankwise_session=([^;]+);.*/\1/Ip' <<<"$answer")"
  ((${#session} >= 32)) || fail "signing in sets no session"
  for attribute in httponly samesite=strict path=/api; do
    grep -qiE "^set-cookie: .*; $attribute" <<<"$answer" || fail "the cookie of the session lacks $attribute"
  done

  cookie="header = \"Cookie: rankwise_session=$session\""
  [[ "$(status_of --config - "$web_url/api/sources" <<<"$cookie")" == 200 ]] || fail "the session does not work"
  [[ "$(status_of --config - --request DELETE "$web_url/api/session" <<<"$cookie")" == 204 ]] ||
    fail "signing out failed"
  [[ "$(status_of --config - "$web_url/api/sources" <<<"$cookie")" == 401 ]] ||
    fail "the session still works after signing out"
  pass "the API needs the access token or a session, and signing in and out works"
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

check_sign_in

missing="$(with_token --write-out ' %{http_code}' "$web_url/api/does-not-exist")"
[[ "$missing" == '{"error":{"code":"not_found"'*' 404' ]] || fail "unexpected answer to an unknown route: ${missing##* }"
pass "unknown API route answers with the error format"

check_demo_corpus
for mode in keyword vector hybrid; do check_search "$mode"; done
check_experiment
check_telemetry
check_logs
