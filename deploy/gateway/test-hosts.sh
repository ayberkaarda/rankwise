#!/bin/sh
# Run with sh against the default Compose ports once the stack is healthy.
set -eu

for endpoint in \
    5480/ 8480/api/health 3480/api/health 9480/-/ready 3482/ready 4480/v1/traces
do
    url="http://127.0.0.1:$endpoint"
    status="$(curl --noproxy '*' -sS -o /dev/null -w '%{http_code}' \
        -H 'Host: unexpected.invalid' "$url")"
    if [ "$status" != 421 ]; then
        echo "$endpoint: expected 421 for an unlisted Host, received $status" >&2
        exit 1
    fi

    case "$endpoint" in
        4480/*)
            curl --noproxy '*' -fsS -o /dev/null -H 'Content-Type: application/json' \
                --data '{}' "$url"
            ;;
        *)
            curl --noproxy '*' -fsS -o /dev/null "$url"
            ;;
    esac
done
