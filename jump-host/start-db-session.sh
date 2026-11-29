#!/bin/sh
set -eu

/usr/local/bin/get-db-credentials app_db

# Keep SSH connection open for local port forwarding without shell access.
while :; do
  sleep 3600
done