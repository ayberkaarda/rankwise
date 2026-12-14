#!/bin/sh
# Listens on the address in the `outside` network only. Its other networks belong to the services,
# which must not reach each other through this one. Compose decides which of the ports it publishes.
set -eu
# That network is the only one with a way out, so it has the default route.
ADDRESS="$(ip -4 route get 1.1.1.1 | sed -n 's/.* src \([0-9.]*\).*/\1/p')"
[ -n "$ADDRESS" ] || {
    echo "the gateway found no address to listen on" >&2
    exit 1
}
export ADDRESS
# shellcheck disable=SC2016 # envsubst wants the name, and leaves the variables of nginx alone
envsubst '$ADDRESS' </etc/gateway/nginx.conf.template >/tmp/nginx.conf
exec nginx -c /tmp/nginx.conf -g 'daemon off;'
