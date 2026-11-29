# Key Management Tool

Proof of concept for accessing servers and databases in a private network with minimal, short-lived credentials.

A user uploads an SSH public key through a web portal, connects to a jump host with the matching private key, and receives temporary database credentials for the session. Access to MSSQL then goes through the SSH tunnel. Currently the jump host forwards only to MSSQL; Linux and Windows server access are planned.

> **Not production-ready.** This is a local PoC: one shared password for every service, HTTP only, and a passwordless `jump` system user (SSH key auth only). Do not expose it to the internet as-is.

## Quick start

1. Create your environment file and change the password:

   ```sh
   cp .env.example .env
   ```

   `KM_PASSWORD` is used for every service: Postgres, Keycloak admin, the realm test users, the Keycloak client secret, MSSQL `sa` and broker logins, the API session secret and the internal API token.

2. Build and start the stack:

   ```sh
   podman compose up -d --build
   ```

   This runs two containers: `core` (Postgres, Keycloak, the API and the SSH jump host, managed by supervisord) and `mssql` (the target database), plus a one-off `mssql-init` job that creates the broker login. Check status with `podman compose ps`; `docker compose` works the same way.

3. Open the portal at http://localhost:8000, log in as a test user and upload an SSH public key.

4. Connect to the jump host and keep the tunnel open:

   ```sh
   chmod 600 test/*_rsa_key   # git checks keys out world-readable; ssh refuses those
   ssh -T -i test/frodo_rsa_key -p 2222 -L 1433:mssql:1433 jump@localhost
   ```

   The session prints temporary MSSQL credentials. Connect to `localhost:1433` with them while the session is open.

> Keycloak imports the realm only on first start. If you change `KM_PASSWORD` later, remove the volumes (`podman compose down -v`) so the databases and realm are recreated.

## Access

| Service  | URL                    | Login                         |
|----------|------------------------|-------------------------------|
| API      | http://localhost:8000  | realm user (see below)        |
| Keycloak | http://localhost:8180  | `admin` / `KM_PASSWORD`       |
| Postgres | `localhost:5432`       | `postgres` / `KM_PASSWORD`    |
| Jump host| `localhost:2222`       | `jump` + uploaded SSH key     |

Test users in the `rivendell` realm: `frodo`, `gimli`, `legolas` — all with password `KM_PASSWORD`. Only `frodo` has an MSSQL role (`mssql-appdb-reader`); the others can log in and upload keys but get no database credentials.

Test key pairs in [`test/`](test/): `frodo_rsa_key`, `gimli_rsa_key`, and `unknown_rsa_key` (not tied to any user; never upload it, use it to check that the jump host denies access). They are for local testing only.

## Workflow

1. User logs in through Keycloak.
2. User uploads an SSH public key.
3. The API stores the key and its fingerprint in Postgres.
4. User connects to the jump host using SSH with the private key (and a tunnel if needed).
5. The jump host verifies the key fingerprint via the internal API.
6. The API looks up the user's realm role in Keycloak and creates a temporary MSSQL login with the matching entitlement (reader, writer or admin).
7. The user gets temporary MSSQL credentials in the SSH session.
8. The user connects to MSSQL through the SSH tunnel using those credentials.

## Components

- Keycloak — user authentication
- FastAPI — key management and credential broker API
- PostgreSQL — Keycloak and API storage
- Microsoft SQL Server — target database
- OpenSSH — jump host and tunnel entry
- Podman / Docker Compose — orchestration

## Repository layout

| Path | Contents |
|------|----------|
| `docker-compose.yml`, `Dockerfile` | The stack and the `core` image |
| `container/` | Entrypoint and supervisord config for `core` |
| `api/` | FastAPI key management and credential broker |
| `jump-host/` | `sshd_config` and the SSH session scripts |
| `keycloak/import/` | `rivendell` realm (imported on first start) |
| `sql/` | Postgres and MSSQL init scripts |
| `test/` | Test SSH key pairs |

## License

[MIT](LICENSE)
