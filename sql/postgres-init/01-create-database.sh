#!/bin/bash
# Creates the Keycloak and API databases. Passwords come from POSTGRES_PASSWORD (set via KM_PASSWORD in .env).
set -e
psql -v ON_ERROR_STOP=1 --username postgres --dbname postgres -v pw="${POSTGRES_PASSWORD}" <<'EOSQL'
CREATE DATABASE keycloak;
CREATE USER keycloak WITH PASSWORD :'pw';
ALTER DATABASE keycloak OWNER TO keycloak;

CREATE DATABASE rivendell;
CREATE USER rivendell WITH PASSWORD :'pw';
ALTER DATABASE rivendell OWNER TO rivendell;
EOSQL
