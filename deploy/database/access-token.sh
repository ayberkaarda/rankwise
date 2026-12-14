#!/bin/sh
# Prints the access token of the installation, or replaces it:
#
#   access-token          prints it
#   access-token --new    makes another random one and prints it
#   access-token --set    takes the one on standard input
#
# Called with `docker compose exec`, whose output is in no log. The API reads the token when it starts,
# so it has to be restarted after a change, which also ends all sessions.
set -eu
export LC_ALL=C

file=/run/rankwise/access/token

store() {
    umask 0337
    rm -f "$file.new"
    printf '%s' "$1" >"$file.new"
    mv "$file.new" "$file"
    echo "The token is stored. Restart the API to use it: docker compose -f deploy/docker-compose.yml restart api" >&2
}

# The same rule as in rankwise/api/auth.py. These characters need no quoting anywhere a token goes.
is_usable() {
    case "$1" in
        *[!A-Za-z0-9._~+/=-]*) return 1 ;;
    esac
    [ "${#1}" -ge 24 ] && [ "${#1}" -le 1024 ]
}

case "${1:-}" in
    "") ;;
    --new) store "$(new-secret)" ;;
    --set)
        # A little more than allowed, so that a longer one is not cut to a usable length.
        token="$(head -c 2048 | tr -d '\r')"
        if ! is_usable "$token"; then
            echo "The token is unchanged. A token has 24 to 1024 characters out of A-Z a-z 0-9 . _ ~ + / = -" >&2
            exit 1
        fi
        store "$token"
        exit
        ;;
    *)
        echo "usage: access-token [--new | --set]" >&2
        exit 2
        ;;
esac
if [ ! -s "$file" ]; then
    echo "There is no token yet. The first start of the stack makes one." >&2
    exit 1
fi
printf '%s\n' "$(cat "$file")"
