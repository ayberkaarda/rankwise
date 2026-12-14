#!/bin/sh
# Healthy means that it listens. Whether a service behind it works is for its own check.
set -eu
address="$(sed -n 's/.*listen \([0-9.]*\):5480;.*/\1/p' /tmp/nginx.conf)"
nc -z -w 2 "$address" 5480
