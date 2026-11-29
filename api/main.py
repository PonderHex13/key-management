import os
import psycopg
import base64
import hashlib
import html
import secrets
import string

from datetime import datetime, timedelta, timezone

import httpx
import pytds

from fastapi import FastAPI, Request, Header, Form, Query
from fastapi.responses import RedirectResponse, HTMLResponse, JSONResponse, PlainTextResponse
from starlette.middleware.sessions import SessionMiddleware
from authlib.integrations.starlette_client import OAuth
from psycopg.errors import UniqueViolation
from cryptography.hazmat.primitives.serialization import (
  load_ssh_public_key,
  Encoding,
  PublicFormat,
)

app = FastAPI()
app.add_middleware(
    SessionMiddleware,
    secret_key=os.environ["SESSION_SECRET"],
)

DATABASE_URL = os.environ["DATABASE_URL"]
MSSQL_HOST = os.environ["MSSQL_HOST"]
MSSQL_PORT = int(os.environ.get("MSSQL_PORT", "1433"))
MSSQL_APP_DB = os.environ["MSSQL_APP_DB"]
MSSQL_BROKER_LOGIN = os.environ["MSSQL_BROKER_LOGIN"]
MSSQL_BROKER_PASSWORD = os.environ["MSSQL_BROKER_PASSWORD"]
KEYCLOAK_ADMIN_USERNAME = os.environ["KEYCLOAK_ADMIN_USERNAME"]
KEYCLOAK_ADMIN_PASSWORD = os.environ["KEYCLOAK_ADMIN_PASSWORD"]
public_realm = os.environ["KEYCLOAK_PUBLIC_URL"]
internal_realm = os.environ["KEYCLOAK_INTERNAL_URL"]

KEYCLOAK_REALM = internal_realm.rstrip("/").rsplit("/", 1)[-1]
KEYCLOAK_BASE_URL = internal_realm.split("/realms/", 1)[0]
KEYCLOAK_ADMIN_REALM = os.environ.get("KEYCLOAK_ADMIN_REALM", "master")
KEYCLOAK_TOKEN_URL = f"{KEYCLOAK_BASE_URL}/realms/{KEYCLOAK_ADMIN_REALM}/protocol/openid-connect/token"
KEYCLOAK_ADMIN_USERS_URL = f"{KEYCLOAK_BASE_URL}/admin/realms/{KEYCLOAK_REALM}/users"

DB_ROLE_MAPPING = {
    "mssql-appdb-reader": ["db_datareader"],
    "mssql-appdb-writer": ["db_datareader", "db_datawriter"],
    "mssql-appdb-admin": ["db_owner"],
}

@app.on_event("startup")
def create_tables():
    with psycopg.connect(DATABASE_URL) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS ssh_keys (
                id BIGSERIAL PRIMARY KEY,
                keycloak_user_id TEXT NOT NULL,
                username TEXT,
                public_key TEXT NOT NULL UNIQUE,
                fingerprint TEXT UNIQUE,
                created_at TIMESTAMPTZ DEFAULT now()
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS issued_db_credentials (
                id BIGSERIAL PRIMARY KEY,
                keycloak_user_id TEXT NOT NULL,
                username TEXT NOT NULL,
                database_name TEXT NOT NULL,
                role_name TEXT NOT NULL,
                issued_at TIMESTAMPTZ DEFAULT now(),
                expires_at TIMESTAMPTZ NOT NULL
            )
        """)

def get_fingerprint(public_key: str) -> str:
    key = load_ssh_public_key(public_key.encode())

    key_data = key.public_bytes(
        Encoding.OpenSSH,
        PublicFormat.OpenSSH,
    ).split()[1]

    digest = hashlib.sha256(
        base64.b64decode(key_data)
    ).digest()

    return "SHA256:" + base64.b64encode(digest).decode().rstrip("=")


def format_authorized_key(public_key: str, fingerprint: str) -> str:
    return f'environment="KM_SSH_FINGERPRINT={fingerprint}" {public_key}'

oauth = OAuth()

oauth.register(
    name="keycloak",
    client_id=os.environ["KEYCLOAK_CLIENT_ID"],
    client_secret=os.environ["KEYCLOAK_CLIENT_SECRET"],
    issuer=public_realm,
    authorize_url=f"{public_realm}/protocol/openid-connect/auth",
    access_token_url=f"{internal_realm}/protocol/openid-connect/token",
    userinfo_endpoint=f"{internal_realm}/protocol/openid-connect/userinfo",
    jwks_uri=f"{internal_realm}/protocol/openid-connect/certs",
    client_kwargs={
        "scope": "openid profile email",
    },
)


def make_sql_password(length: int = 24) -> str:
    alphabet = string.ascii_letters + string.digits + "!@#$%^&*()-_=+"
    password_chars = [
        secrets.choice(string.ascii_lowercase),
        secrets.choice(string.ascii_uppercase),
        secrets.choice(string.digits),
        secrets.choice("!@#$%^&*()-_=+"),
    ]
    while len(password_chars) < length:
        password_chars.append(secrets.choice(alphabet))
    secrets.SystemRandom().shuffle(password_chars)
    return "".join(password_chars)


def sql_identifier(name: str) -> str:
    return "[" + name.replace("]", "]]" ) + "]"


def sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def get_user_for_fingerprint(fingerprint: str):
    with psycopg.connect(DATABASE_URL) as conn:
        return conn.execute(
            """
            SELECT keycloak_user_id, username
            FROM ssh_keys
            WHERE fingerprint = %s
            ORDER BY id DESC
            LIMIT 1
            """,
            (fingerprint,),
        ).fetchone()


def get_keycloak_admin_token() -> str:
    with httpx.Client(timeout=10.0) as client:
        response = client.post(
            KEYCLOAK_TOKEN_URL,
            data={
                "grant_type": "password",
                "client_id": "admin-cli",
                "username": KEYCLOAK_ADMIN_USERNAME,
                "password": KEYCLOAK_ADMIN_PASSWORD,
            },
        )
        response.raise_for_status()
    return response.json()["access_token"]


def get_user_realm_roles(keycloak_user_id: str) -> set[str]:
    token = get_keycloak_admin_token()
    with httpx.Client(timeout=10.0) as client:
        response = client.get(
            f"{KEYCLOAK_ADMIN_USERS_URL}/{keycloak_user_id}/role-mappings/realm",
            headers={"Authorization": f"Bearer {token}"},
        )
        response.raise_for_status()
    return {role["name"] for role in response.json()}


def pick_mssql_entitlement(realm_roles: set[str]) -> str | None:
    for role_name in ("mssql-appdb-admin", "mssql-appdb-writer", "mssql-appdb-reader"):
        if role_name in realm_roles:
            return role_name
    return None


def apply_mssql_access(username: str, password: str, entitlement_role: str) -> None:
    login_name = sql_identifier(username)
    password_literal = sql_literal(password)
    desired_db_roles = DB_ROLE_MAPPING[entitlement_role]

    with pytds.connect(
        server=MSSQL_HOST,
        port=MSSQL_PORT,
        database="master",
        user=MSSQL_BROKER_LOGIN,
        password=MSSQL_BROKER_PASSWORD,
        autocommit=True,
        cafile=None,
        validate_host=False,
        enc_login_only=False,
    ) as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                f"""
                IF NOT EXISTS (SELECT 1 FROM sys.server_principals WHERE name = {sql_literal(username)})
                    CREATE LOGIN {login_name} WITH PASSWORD = {password_literal}, CHECK_POLICY = ON;
                ELSE
                    ALTER LOGIN {login_name} WITH PASSWORD = {password_literal};
                """
            )

    with pytds.connect(
        server=MSSQL_HOST,
        port=MSSQL_PORT,
        database=MSSQL_APP_DB,
        user=MSSQL_BROKER_LOGIN,
        password=MSSQL_BROKER_PASSWORD,
        autocommit=True,
        cafile=None,
        validate_host=False,
        enc_login_only=False,
    ) as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                f"""
                IF NOT EXISTS (SELECT 1 FROM sys.database_principals WHERE name = {sql_literal(username)})
                    CREATE USER {login_name} FOR LOGIN {login_name};
                """
            )
            for db_role in ("db_owner", "db_datareader", "db_datawriter"):
                membership_exists = f"""
                    SELECT 1
                    FROM sys.database_role_members drm
                    JOIN sys.database_principals role_principal ON role_principal.principal_id = drm.role_principal_id
                    JOIN sys.database_principals member_principal ON member_principal.principal_id = drm.member_principal_id
                    WHERE role_principal.name = {sql_literal(db_role)}
                      AND member_principal.name = {sql_literal(username)}
                """
                if db_role in desired_db_roles:
                    cursor.execute(
                        f"IF NOT EXISTS ({membership_exists}) ALTER ROLE {sql_identifier(db_role)} ADD MEMBER {login_name};"
                    )
                else:
                    cursor.execute(
                        f"IF EXISTS ({membership_exists}) ALTER ROLE {sql_identifier(db_role)} DROP MEMBER {login_name};"
                    )


def record_issued_credential(
    keycloak_user_id: str,
    username: str,
    database_name: str,
    role_name: str,
    expires_at: datetime,
) -> None:
    with psycopg.connect(DATABASE_URL) as conn:
        conn.execute(
            """
            INSERT INTO issued_db_credentials
                (keycloak_user_id, username, database_name, role_name, expires_at)
            VALUES
                (%s, %s, %s, %s, %s)
            """,
            (keycloak_user_id, username, database_name, role_name, expires_at),
        )

@app.get("/")
async def home(request: Request):
    user = request.session.get("user")
    if not user:
        return HTMLResponse('<a href="/login">Log in with Keycloak</a>')
    return HTMLResponse(
        f"""
        <p>Logged in as: {user.get("preferred_username")}</p>
        <a href="/keys">Manage SSH keys</a><br>
        <a href="/logout">Logout</a>
        """
    )

@app.get("/login")
async def login(request: Request):
    redirect_uri = request.url_for("callback")
    # Force Keycloak to show login prompt even if SSO session exists
    return await oauth.keycloak.authorize_redirect(request, redirect_uri, prompt="login")

@app.get("/auth/callback", name="callback")
async def callback(request: Request):
    token = await oauth.keycloak.authorize_access_token(request)
    user = await oauth.keycloak.userinfo(token=token)
    request.session["user"] = dict(user)
    request.session["id_token"] = token.get("id_token")  # Store for proper logout
    return RedirectResponse("/")


@app.get("/logout")
async def logout(request: Request):
    id_token = request.session.get("id_token")
    request.session.clear()
    # Redirect to Keycloak logout with id_token_hint for proper session termination
    keycloak_logout_url = f"{os.environ['KEYCLOAK_PUBLIC_URL']}/protocol/openid-connect/logout"
    redirect_uri = "http://localhost:8000/"
    logout_url = f"{keycloak_logout_url}?post_logout_redirect_uri={redirect_uri}"
    if id_token:
        logout_url += f"&id_token_hint={id_token}"
    return RedirectResponse(logout_url)

@app.get("/keys", response_class=HTMLResponse)
async def keys(request: Request):
    user = request.session.get("user")
    if not user:
        return RedirectResponse("/login", status_code=303)
    with psycopg.connect(DATABASE_URL) as conn:
        rows = conn.execute(
            """
            SELECT id, fingerprint, public_key, created_at
            FROM ssh_keys
            WHERE keycloak_user_id = %s
            ORDER BY created_at DESC
            """,
            (user["sub"],),
        ).fetchall()
    key_list = ""
    for key_id, fingerprint, public_key, created_at in rows:
        key_list += f"""
        <li>
            <strong>{html.escape(fingerprint)}</strong><br>
            <small>{html.escape(public_key)}</small><br>
            <small>Uploaded: {created_at}</small>
            <form method="post" action="/keys/{key_id}/delete">
                <button type="submit">Delete</button>
            </form>    
        </li>
        <br>
        """
    if not key_list:
        key_list = "<li>No SSH keys uploaded.</li>"

    return HTMLResponse(
        f"""
        <h1>SSH keys</h1>
        <h2>Your keys</h2>
        <ul>
            {key_list}
        </ul>
        <h2>Upload another key</h2>
        <form method="post" action="/keys">
            <textarea name="public_key" rows="5" cols="80"></textarea>
            <br>
            <button type="submit">Upload</button>
        </form>
        <br>
        <a href="/">Home</a>
        """
    )

@app.post("/keys")
async def upload_key(request: Request, public_key: str = Form(...)):
    user = request.session.get("user")
    if not user:
        return RedirectResponse("/login", status_code=303)
    public_key = public_key.strip()
    if not public_key.startswith(("ssh-ed25519 ", "ssh-rsa ", "ecdsa-sha2-")):
        return JSONResponse(
            status_code=400,
            content={"error": "Invalid SSH public key"},
        )
    try:
        fingerprint = get_fingerprint(public_key)
    except ValueError:
        return JSONResponse(
            status_code=400,
            content={"error": "Invalid SSH public key format"},
        )
    try:
        with psycopg.connect(DATABASE_URL) as conn:
            row = conn.execute(
                """
                INSERT INTO ssh_keys
                    (keycloak_user_id, username, public_key, fingerprint)
                VALUES
                    (%s, %s, %s, %s)
                RETURNING id
                """,
                (user["sub"], user.get("preferred_username"), public_key, fingerprint),
            ).fetchone()
    except UniqueViolation:
        return JSONResponse(
            status_code=409,
            content={"error": "This SSH key already exists in the database"},
        )
    return JSONResponse(
        status_code=201,
        content={
            "message": "SSH key stored successfully",
            "key_id": row[0],
            "fingerprint": fingerprint,
            },
    )

@app.post("/keys/{key_id}/delete")
async def delete_key(request: Request, key_id: int):
    user = request.session.get("user")
    if not user:
        return RedirectResponse("/login", status_code=303)
    with psycopg.connect(DATABASE_URL) as conn:
        deleted = conn.execute(
            """
            DELETE FROM ssh_keys
            WHERE id = %s
              AND keycloak_user_id = %s
            RETURNING id
            """,
            (key_id, user["sub"]),
        ).fetchone()
    if not deleted:
        return JSONResponse(
            status_code=404,
            content={"error": "SSH key not found"},
        )
    return RedirectResponse("/keys", status_code=303)

@app.get("/internal/authorized-keys", response_class=PlainTextResponse)
def authorized_keys(
    x_internal_token: str = Header(default=""),
    username: str = Query(default=""),
    fingerprint: str = Query(default=""),
):
    expected = os.environ["INTERNAL_API_TOKEN"]
    if not secrets.compare_digest(x_internal_token, expected):
        return PlainTextResponse("Unauthorized", status_code=401)
    if not fingerprint:
        return PlainTextResponse("", status_code=200)
    with psycopg.connect(DATABASE_URL) as conn:
        rows = conn.execute(
            """
            SELECT public_key
            FROM ssh_keys
            WHERE fingerprint = %s
            ORDER BY id
            """,
            (fingerprint,),
        ).fetchall()
    return "\n".join(format_authorized_key(row[0], fingerprint) for row in rows)


@app.post("/internal/db-credentials")
def issue_db_credentials(
    x_internal_token: str = Header(default=""),
    fingerprint: str = Query(default=""),
    database_name: str = Query(default=MSSQL_APP_DB),
):
    expected = os.environ["INTERNAL_API_TOKEN"]
    if not secrets.compare_digest(x_internal_token, expected):
        return JSONResponse(status_code=401, content={"error": "Unauthorized"})
    if not fingerprint:
        return JSONResponse(status_code=400, content={"error": "Missing fingerprint"})
    if database_name != MSSQL_APP_DB:
        return JSONResponse(status_code=400, content={"error": "Unknown database"})

    user_record = get_user_for_fingerprint(fingerprint)
    if not user_record:
        return JSONResponse(status_code=404, content={"error": "No SSH key found for fingerprint"})

    keycloak_user_id, username = user_record
    if not username:
        return JSONResponse(status_code=400, content={"error": "SSH key owner has no username"})
    realm_roles = get_user_realm_roles(keycloak_user_id)
    entitlement_role = pick_mssql_entitlement(realm_roles)
    if entitlement_role is None:
        return JSONResponse(status_code=403, content={"error": "No MSSQL entitlement"})

    password = make_sql_password()
    expires_at = datetime.now(timezone.utc) + timedelta(hours=4)
    apply_mssql_access(username, password, entitlement_role)
    record_issued_credential(keycloak_user_id, username, database_name, entitlement_role, expires_at)

    return JSONResponse(
        status_code=200,
        content={
            "server": MSSQL_HOST,
            "port": MSSQL_PORT,
            "database": database_name,
            "username": username,
            "password": password,
            "role": entitlement_role,
            "expires_at": expires_at.isoformat(),
        },
    )