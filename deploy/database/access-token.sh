#!/bin/sh
# Prints the access token of the installation. With --new, makes another one first. The API reads it
# when it starts, so it has to be restarted then, which ends all sessions.
set -eu

file=/run/rankwise/access/token
case "${1:-}" in
    "") ;;
    --new)
        if [ -n "${RANKWISE_ACCESS_TOKEN:-}" ]; then
            echo "RANKWISE_ACCESS_TOKEN sets the token. Change it there." >&2
            exit 1
        fi
        new-secret >"$file.new"
        chmod 0440 "$file.new"
        mv "$file.new" "$file"
        echo "Restart the API to use the new token." >&2
        ;;
    *)
        echo "usage: access-token [--new]" >&2
        exit 2
        ;;
esac
if [ ! -s "$file" ]; then
    echo "There is no token yet. The first start of the stack makes one." >&2
    exit 1
fi
printf '%s\n' "$(cat "$file")"
