#!/bin/sh
set -eu

API_TOKEN="$(cat /var/lib/ssh/api_token)"
USERNAME="${1:-}"
FINGERPRINT="${2:-}"

if [ -z "${FINGERPRINT}" ]; then
  exit 0
fi

curl -fsS \
  -H "X-Internal-Token: ${API_TOKEN}" \
  --get \
  --data-urlencode "username=${USERNAME}" \
  --data-urlencode "fingerprint=${FINGERPRINT}" \
  "http://localhost:8000/internal/authorized-keys"