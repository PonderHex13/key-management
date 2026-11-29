# Multi-stage build for the all-in-one container
# Combines: PostgreSQL, Keycloak, Python API, and SSH Jump Host

ARG POSTGRES_VERSION=18.4-trixie
ARG KEYCLOAK_VERSION=26.7
ARG PYTHON_VERSION=3.13

# ============================================================
# Stage 1: Build Keycloak
# ============================================================
FROM quay.io/keycloak/keycloak:${KEYCLOAK_VERSION} AS keycloak-builder

ENV KC_DB=postgres
ENV KC_HEALTH_ENABLED=true
ENV KC_METRICS_ENABLED=true
ENV KC_CACHE=ispn

WORKDIR /opt/keycloak
RUN /opt/keycloak/bin/kc.sh build

# ============================================================
# Stage 2: Final all-in-one image based on PostgreSQL
# ============================================================
FROM docker.io/library/postgres:${POSTGRES_VERSION}

ARG PYTHON_VERSION=3.13
ARG KEYCLOAK_VERSION=26.7

LABEL image.version="all-in-one-${POSTGRES_VERSION}-kc${KEYCLOAK_VERSION}-py${PYTHON_VERSION}"

# Install all required packages
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        # Python runtime
        python${PYTHON_VERSION} \
        python3-pip \
        python3-venv \
        # SSH server for jump host
        openssh-server \
        curl \
        jq \
        # Java for Keycloak (trixie has openjdk-21+)
        openjdk-21-jre-headless \
        # Process manager
        supervisor \
        # Utilities
        ca-certificates \
        gosu \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /var/log/supervisor

# ============================================================
# Set up Python API
# ============================================================
WORKDIR /app
COPY api/requirements.txt .
# Install Python dependencies directly in the final image
RUN pip3 install --no-cache-dir --break-system-packages --ignore-installed -r requirements.txt
COPY api/ .

# ============================================================
# Set up Keycloak
# ============================================================
COPY --from=keycloak-builder /opt/keycloak /opt/keycloak
RUN mkdir -p /opt/keycloak/data/import /opt/keycloak/data/export
COPY keycloak/import /opt/keycloak/data/import

# ============================================================
# Set up SSH Jump Host
# ============================================================
# Create jump user
RUN useradd --create-home --shell /bin/bash jump && \
    passwd -d jump && \
    mkdir -p /run/sshd /var/lib/ssh/hostkeys

# Copy SSH configuration and scripts
COPY jump-host/sshd_config /etc/ssh/sshd_config
COPY jump-host/get-authorized-keys.sh /usr/local/bin/get-authorized-keys
COPY jump-host/get-db-credentials.sh /usr/local/bin/get-db-credentials
COPY jump-host/start-db-session.sh /usr/local/bin/start-db-session
RUN chmod +x /usr/local/bin/get-authorized-keys \
    /usr/local/bin/get-db-credentials \
    /usr/local/bin/start-db-session

# ============================================================
# Set up PostgreSQL initialization
# ============================================================
COPY sql/postgres-init /docker-entrypoint-initdb.d

# ============================================================
# Set up Supervisor to manage all processes
# ============================================================
COPY container/supervisord.conf /etc/supervisor/conf.d/supervisord.conf
COPY container/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

# Environment defaults
ENV POSTGRES_USER=postgres \
    POSTGRES_DB=postgres \
    KC_DB=postgres \
    KC_HEALTH_ENABLED=true \
    KC_HTTP_ENABLED=true \
    KC_METRICS_ENABLED=true \
    KC_DB_URL=jdbc:postgresql://localhost:5432/keycloak \
    KC_DB_USERNAME=postgres \
    KC_HOSTNAME=http://localhost:8180 \
    KC_BOOTSTRAP_ADMIN_USERNAME=admin

# Expose all ports
EXPOSE 5432 8080 8000 22

ENTRYPOINT ["/entrypoint.sh"]
CMD ["/usr/bin/supervisord", "-c", "/etc/supervisor/conf.d/supervisord.conf"]
