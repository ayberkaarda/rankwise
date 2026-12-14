#!/usr/bin/env bash
# Checks the web image on its own, with an API that is down and with one that never answers: what it
# logs, and what it does with too many uploads. Needs bash, curl, Docker and the image.
set -euo pipefail

image="${1:-rankwise-web}"
word="privateword$RANDOM$RANDOM"
network="rankwise-test-web-$$"
web="$network-web"
api="$network-api"
failed=0

# shellcheck disable=SC2329 # the trap calls it
cleanup() {
  docker rm --force "$web" "$api" >/dev/null 2>&1 || true
  docker network rm "$network" >/dev/null 2>&1 || true
}
trap cleanup EXIT

check() {
  if [[ "$2" == yes ]]; then printf 'ok    %s\n' "$1"; else
    printf 'FAIL  %s\n' "$1" >&2
    failed=1
  fi
}

docker network create "$network" >/dev/null
docker run --detach --name "$web" --network "$network" --publish 127.0.0.1::8080 "$image" >/dev/null
url="http://$(docker port "$web" 8080/tcp | head -n 1)"
for _ in $(seq 50); do
  ! curl --silent --fail --max-time 2 --output /dev/null "$url/" || break
  sleep 0.2
done
logs() { docker logs "$web" 2>&1; }

# The name of the API does not exist yet.
status="$(curl --silent --max-time 60 --output /dev/null --write-out '%{http_code}' \
  --header "Authorization: Bearer $word-token" --cookie "rankwise_session=$word-session" \
  "$url/api/search?q=$word")"
[[ "$status" == 50* ]] && result=yes || result=no
check "a search without an API fails ($status)" "$result"
[[ "$(logs)" == *"/api/search"* ]] && result=yes || result=no
check "the failed search is in the log" "$result"
[[ "$(logs)" != *"$word"* ]] && result=yes || result=no
check "its words, its token and its session are not" "$result"

# Accepts connections and says nothing. The web image brings everything that this takes.
docker run --detach --name "$api" --network "$network" --network-alias api --entrypoint sh "$image" \
  -c 'nc -lk -p 8000 -e sleep 60' >/dev/null
sleep 11 # nginx remembers for ten seconds that the name does not exist

body="$(mktemp -d)"
trap 'rm -r "$body"; cleanup' EXIT
for number in $(seq 12); do
  curl --silent --max-time 12 --output "$body/$number" --dump-header "$body/$number.headers" \
    --form "file=@${BASH_SOURCE[0]};filename=a.md" "$url/api/sources" &
done
wait
refused_files="$(grep -l '^HTTP/1.1 429' "$body"/*.headers || true)"
refused="$(grep -c . <<<"$refused_files" || true)"
((refused >= 4)) && result=yes || result=no
check "of twelve uploads at the same time, at least four are refused ($refused)" "$result"
((refused < 12)) && result=yes || result=no
check "and the others are passed on" "$result"
if ((refused > 0)); then
  first="$(head -n 1 <<<"$refused_files")"
  [[ "$(cat "${first%.headers}")" == '{"error":{"code":"too_many_requests","message":"'*'"}}' ]] &&
    grep -qi '^retry-after: [1-9]' "$first" && grep -qi '^content-type: application/json' "$first" &&
    grep -qi '^x-content-type-options: nosniff' "$first" && result=yes || result=no
  check "the refusal has the error format of the API and says when to try again" "$result"
fi

exit "$failed"
