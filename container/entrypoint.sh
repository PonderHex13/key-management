#!/bin/bash
set -e

# ============================================================
# Initialize SSH Jump Host
# ============================================================
echo "Setting up SSH jump host..."
umask 077
mkdir -p /var/lib/ssh
if [ -n "${API_TOKEN}" ]; then
    printf "%s" "${API_TOKEN}" > /var/lib/ssh/api_token
    chown root:jump /var/lib/ssh/api_token
    chmod 640 /var/lib/ssh/api_token
fi

mkdir -p /var/lib/ssh/hostkeys
chmod 700 /var/lib/ssh/hostkeys
if [ ! -f /var/lib/ssh/hostkeys/ssh_host_ed25519_key ]; then
    ssh-keygen -t ed25519 \
        -f /var/lib/ssh/hostkeys/ssh_host_ed25519_key \
        -N ""
fi
if [ ! -f /var/lib/ssh/hostkeys/ssh_host_rsa_key ]; then
    ssh-keygen -t rsa -b 4096 \
        -f /var/lib/ssh/hostkeys/ssh_host_rsa_key \
        -N ""
fi

# Link host keys to /etc/ssh
ln -sf /var/lib/ssh/hostkeys/ssh_host_ed25519_key /etc/ssh/ssh_host_ed25519_key
ln -sf /var/lib/ssh/hostkeys/ssh_host_rsa_key /etc/ssh/ssh_host_rsa_key

# ============================================================
# Initialize PostgreSQL (if needed)
# ============================================================
echo "Setting up PostgreSQL..."
export PGDATA=/var/lib/postgresql/data
mkdir -p "$PGDATA"
chown -R postgres:postgres "$PGDATA"
chmod 700 "$PGDATA"

# Initialize database if it doesn't exist
if [ ! -s "$PGDATA/PG_VERSION" ]; then
    echo "Initializing PostgreSQL database..."
    gosu postgres initdb
    
    # Configure PostgreSQL to listen on all interfaces
    echo "host all all 0.0.0.0/0 md5" >> "$PGDATA/pg_hba.conf"
    echo "listen_addresses = '*'" >> "$PGDATA/postgresql.conf"
    
    # Start PostgreSQL temporarily for initialization scripts
    gosu postgres pg_ctl -D "$PGDATA" -w start
    
    # Set password for postgres user
    gosu postgres psql -v ON_ERROR_STOP=1 --username postgres <<-EOSQL
        ALTER USER postgres WITH PASSWORD '${POSTGRES_PASSWORD}';
EOSQL
    
    # Run initialization scripts
    if [ -d /docker-entrypoint-initdb.d ]; then
        for f in /docker-entrypoint-initdb.d/*; do
            case "$f" in
                *.sh)
                    if [ -x "$f" ]; then
                        echo "Running $f"
                        "$f"
                    else
                        echo "Sourcing $f"
                        . "$f"
                    fi
                    ;;
                *.sql)
                    echo "Running $f"
                    gosu postgres psql -v ON_ERROR_STOP=1 --username postgres --dbname "$POSTGRES_DB" -f "$f"
                    ;;
                *)
                    echo "Ignoring $f"
                    ;;
            esac
        done
    fi
    
    # Stop PostgreSQL
    gosu postgres pg_ctl -D "$PGDATA" -m fast -w stop
    echo "PostgreSQL initialization complete"
fi

# ============================================================
# Start all services via supervisord
# ============================================================
echo "Starting all services with supervisord..."
exec "$@"
