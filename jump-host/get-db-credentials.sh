#!/bin/sh
set -eu

API_TOKEN="$(cat /var/lib/ssh/api_token)"
FINGERPRINT="${KM_SSH_FINGERPRINT:-}"
DATABASE_NAME="${1:-app_db}"

if [ -z "${FINGERPRINT}" ]; then
  echo "Authenticated SSH fingerprint is not available in this session." >&2
  exit 1
fi

response="$(curl -s \
  -H "X-Internal-Token: ${API_TOKEN}" \
  -X POST \
  --get \
  --data-urlencode "fingerprint=${FINGERPRINT}" \
  --data-urlencode "database_name=${DATABASE_NAME}" \
  -w "\n%{http_code}" \
  "http://localhost:8000/internal/db-credentials")"

http_code="$(printf '%s\n' "$response" | tail -1)"
body="$(printf '%s\n' "$response" | head -n -1)"

if [ "$http_code" != "200" ]; then
  echo "$(printf '%s\n' "$body" | jq -r '.error // .detail // "Request denied"' 2>/dev/null || echo "Request denied (HTTP $http_code)")" >&2
  echo "User has no database access, proceeding with SSH only" >&2
  exit 0
fi

printf '%s\n' "${body}" | jq -r '"server: " + .server, "port: " + (.port|tostring), "database: " + .database, "username: " + .username, "password: " + .password, "role: " + .role, "expires_at: " + .expires_at'
echo ""
echo "To access database, establish SSH connection with tunnel:"
echo "  ssh -T -i <your-key> -p 2222 -L 1433:mssql:1433 jump@localhost"