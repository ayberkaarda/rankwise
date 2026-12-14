#!/bin/sh
# Prints 32 random bytes as 64 characters.
set -eu
od -An -N32 -tx1 /dev/urandom | tr -d ' \n'
