#!/usr/bin/env bash
# Checks the command that stores and prints the access token, in a container without a stack. Needs
# bash, Docker and the database image.
set -euo pipefail

image="${1:-rankwise-db}"
docker run --rm --interactive --network none --entrypoint sh "$image" -s <<'SH'
set -eu
failed=0
check() {
    if [ "$2" = "$3" ]; then echo "ok    $1"; else
        echo "FAIL  $1: $2 instead of $3"
        failed=1
    fi
}
repeat() { head -c "$1" /dev/zero | tr '\0' x; }
file=/run/rankwise/access/token

access-token >/dev/null 2>&1 && status=0 || status=$?
check "without a token there is an error" "$status" 1
first="$(access-token --new 2>/dev/null)"
check "a new token has 64 characters" "${#first}" 64
check "it is the one that is printed" "$(access-token)" "$first"
check "only its owner and the API may read it" "$(stat -c '%a %U %G' "$file")" "440 postgres rankwise"

for size in 0 23 1025 2048 5000; do
    repeat "$size" | access-token --set 2>/dev/null && status=0 || status=$?
    check "$size characters are refused" "$status" 1
    check "and the old token stays" "$(access-token)" "$first"
done
for bad in 'spaces are not allowed in it' 'quotes-"are"-not-allowed-in-it' 'dollars-$are-not-allowed-in-it' \
    'two-lines-are-not-allowed
two-lines-are-not-allowed'; do
    printf '%s\n' "$bad" | access-token --set 2>/dev/null && status=0 || status=$?
    check "other characters are refused" "$status $(access-token)" "1 $first"
done
for size in 24 1024; do
    repeat "$size" | access-token --set 2>/dev/null
    check "$size characters are accepted" "$(access-token)" "$(repeat "$size")"
done
printf 'AZaz09-._~+/=AZaz09-._~+/=\r\n' | access-token --set 2>/tmp/said
check "a line end does not count" "$(access-token)" 'AZaz09-._~+/=AZaz09-._~+/='
check "the token is not repeated" "$(grep -c 'AZaz09' /tmp/said || true)" 0
check "a random one replaces it" "$(access-token --new 2>/dev/null | wc -c)" 65
exit "$failed"
SH
