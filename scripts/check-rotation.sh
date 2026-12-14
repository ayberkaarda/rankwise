#!/usr/bin/env bash
# Checks on a running Compose stack that another access token takes effect and locks the old one out,
# and that Compose and the containers do not show it. The stack has another random token afterwards, and
# its sessions are over. Needs bash, curl and Docker Compose, see smoke.sh for the variables.
set -euo pipefail

export COMPOSE_FILE="${COMPOSE_FILE:-$(dirname "${BASH_SOURCE[0]}")/../deploy/docker-compose.yml}"
api_url="${API_URL:-http://127.0.0.1:8480}"
# Neither comes from this shell. That is the point of some of these checks.
unset RANKWISE_ACCESS_TOKEN RANKWISE_ACCESS_TOKEN_FILE

fail() {
  printf 'FAIL  %s\n' "$1" >&2
  exit 1
}
pass() { printf 'ok    %s\n' "$1"; }

access_token() { docker compose exec -T db access-token "$@" 2>/dev/null; }
status_of() { curl --silent --max-time 10 --output /dev/null --write-out '%{http_code}' "$@"; }
status_with_token() { status_of --config - "$api_url/api/sources" <<<"oauth2-bearer = $1"; }
status_with_session() { status_of --config - "$api_url/api/sources" <<<"header = \"Cookie: rankwise_session=$1\""; }
start_session() {
  curl --silent --max-time 10 --dump-header - --output /dev/null --header 'Content-Type: application/json' \
    --data @- "$api_url/api/session" <<<"{\"token\":\"$1\"}" | sed -nE 's/^set-cookie: rankwise_session=([^;]+);.*/\1/Ip'
}
restart_api() {
  docker compose restart api >/dev/null 2>&1
  for _ in $(seq 60); do
    [[ "$(status_of "$api_url/api/health")" != 200 ]] || return 0
    sleep 1
  done
  fail "the API did not come back"
}
# The old token, the old session, the new token.
check_change() {
  [[ "$(status_with_token "$2")" == 401 ]] || fail "$1: the old token still works"
  [[ "$(status_with_session "$3")" == 401 ]] || fail "$1: the old session still works"
  [[ "$(status_with_token "$4")" == 200 ]] || fail "$1: the new token does not work"
  pass "$1: the new token works, the old one and its session do not"
}

first="$(access_token)"
first_session="$(start_session "$first")"
[[ "$(status_with_token "$first") $(status_with_session "$first_session")" == "200 200" ]] ||
  fail "the printed token does not work"

own="chosen-$(od -An -N24 -tx1 /dev/urandom | tr -d ' \n')"
docker compose exec -T db access-token --set <<<"$own" 2>/dev/null || fail "the token was not accepted"
restart_api
check_change "a token of one's own" "$first" "$first_session" "$own"
own_session="$(start_session "$own")"

if docker compose exec -T db access-token --set <<<"too-short" 2>/dev/null; then fail "a short token was accepted"; fi
[[ "$(access_token)" == "$own" ]] || fail "a refused token replaced the stored one"
pass "a refused token changes nothing"

# As on the day of a rotation: a start with a variable in one shell must not outlive it in another.
RANKWISE_ACCESS_TOKEN="from-an-older-shell-$own" docker compose up --detach --no-build --wait >/dev/null 2>&1 ||
  fail "the stack did not start with the variable set"
[[ "$(status_with_token "$own")" == 200 ]] || fail "a variable of the shell replaced the stored token"
pass "a variable of the shell has no effect on the stack"

last="$(access_token --new)"
restart_api
check_change "a new random token" "$own" "${own_session:-none}" "$last"

shown="$(RANKWISE_ACCESS_TOKEN="$own" docker compose config)"
while IFS= read -r id; do
  shown+="$(docker inspect "$id")$(docker logs "$id" 2>&1)"
done < <(docker compose ps --all --quiet)
for secret in "$first" "$own" "$last" "$first_session" "${own_session:-none}"; do
  [[ "$shown" != *"$secret"* ]] || fail "the configuration, a container or a log shows a token or a session"
done
pass "neither the configuration nor a container or its log shows a token"
