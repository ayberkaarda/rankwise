#!/bin/sh
# Prints the address under which the published database can be used from the host, as its owner.
set -eu
printf 'postgresql+psycopg://rankwise_owner:%s@%s/rankwise\n' \
    "$(cat /run/rankwise/owner/password)" "${1:-127.0.0.1:55480}"
