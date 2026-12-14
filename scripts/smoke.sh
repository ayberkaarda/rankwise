#!/usr/bin/env bash
# Checks a running Compose stack from the outside. Needs bash and curl.
set -euo pipefail

web_url="${WEB_URL:-http://127.0.0.1:5480}"
api_url="${API_URL:-http://127.0.0.1:8480}"
wait_seconds="${SMOKE_WAIT_SECONDS:-120}"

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
