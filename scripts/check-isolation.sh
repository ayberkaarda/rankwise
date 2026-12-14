#!/usr/bin/env bash
# Checks on a running Compose stack that no service can do or reach what it has no business with.
# Needs bash and Docker Compose. COMPOSE_FILE and COMPOSE_PROJECT_NAME name the stack if it does not
# run under its usual name.
set -euo pipefail

scripts="$(dirname "${BASH_SOURCE[0]}")"
export COMPOSE_FILE="${COMPOSE_FILE:-$scripts/../deploy/docker-compose.yml}"
# As seen from the host, where Docker Desktop also lets containers in.
grafana_port="${GRAFANA_URL:-http://127.0.0.1:3480}"
grafana_port="${grafana_port##*:}"
output=""

add() {
  printf '%s\n' "$1"
  output+="$1"$'\n'
}

# The probe travels on standard input, so the images need no copy of it.
for service in api worker; do
  add "$(docker compose exec -T "$service" python - "$service" "$grafana_port" <"$scripts/isolation_probe.py")"
done

# The web image has no Python. Prints whether a TCP connection works.
web_reaches() { docker compose exec -T web sh -c "nc -z -w 4 $1 $2" 2>/dev/null; }
expect_web() {
  local expected="$1" host="$2" port="$3" reached=no
  ! web_reaches "$host" "$port" || reached=yes
  if [[ "$reached" == "$expected" ]]; then add "ok    web: $host:$port reached: $reached"; else
    add "FAIL  web: $host:$port reached: $reached"
  fi
}
expect_web yes api 8000
for target in "db 5432" "worker 8000" "otel-collector 4318" "grafana 3000" "prometheus 9090" \
  "tempo 3200" "gateway-ops 3480" "gateway-app 8480" "host.docker.internal $grafana_port" "1.1.1.1 443"; do
  # shellcheck disable=SC2086 # host and port
  expect_web no $target
done

# What the probe reports for the others, from the outside.
for service in web db gateway-app gateway-ops; do
  id="$(docker compose ps --quiet "$service" 2>/dev/null || true)"
  [[ -n "$id" ]] || { add "FAIL  $service: does not run"; continue; }
  found="$(docker inspect --format '{{.HostConfig.CapDrop}} {{.HostConfig.SecurityOpt}} {{.HostConfig.ReadonlyRootfs}} {{if .HostConfig.PidsLimit}}true{{end}}' "$id")"
  if [[ "$found" == "[ALL] [no-new-privileges:true] true true" ]]; then
    add "ok    $service: no capabilities, no new privileges, read-only root, limited processes"
  else
    add "FAIL  $service: capabilities dropped, security options, read-only root, process limit: $found"
  fi
done

# Docker Desktop lets containers reach the published ports through the address of the host. The worker
# needs its way out, so this cannot be closed here. Its parser process has no network at all.
if docker compose exec -T worker python -c \
  "import socket; socket.create_connection(('host.docker.internal', $grafana_port), 4)" 2>/dev/null; then
  printf 'note  worker: reaches the ports on the host through Docker Desktop\n'
fi

failed="$(grep -c '^FAIL' <<<"$output" || true)"
printf '\n%s checks, %s failed\n' "$(grep -cE '^(ok|FAIL)' <<<"$output")" "$failed"
[[ "$failed" == 0 ]]
