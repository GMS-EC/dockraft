# Multi-JRE runtime using official Eclipse Temurin JREs (Java 17, Java 21 & Java 25)
FROM eclipse-temurin:17-jre AS jre-17
FROM eclipse-temurin:21-jre AS jre-21
FROM eclipse-temurin:25-jre AS jre-25

FROM python:3.12-slim-bookworm

ENV DEBIAN_FRONTEND=noninteractive

# Install system utilities, Bedrock C++ dependencies, and official Playit.gg agent
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    gnupg \
    libcurl4 \
    libssl3 \
    ca-certificates \
    unzip \
    tzdata \
    && curl -SsL https://packages.playit.gg/keys/playit.gpg | gpg --dearmor -o /usr/share/keyrings/playit.gpg \
    && chmod 0644 /usr/share/keyrings/playit.gpg \
    && curl -fsSL -o /etc/apt/sources.list.d/playit.list https://packages.playit.gg/repo-files/playit-debian.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends playit \
    && rm -rf /var/lib/apt/lists/*

# Copy official Eclipse Temurin Java 17, 21, and 25 runtimes
COPY --from=jre-17 /opt/java/openjdk /opt/java/java-17
COPY --from=jre-21 /opt/java/openjdk /opt/java/java-21
COPY --from=jre-25 /opt/java/openjdk /opt/java/java-25

# Link default system Java to Java 25 (supports all modern MC versions including 25.x / 26.x)
RUN ln -s /opt/java/java-25/bin/java /usr/local/bin/java

# Setup work directory
WORKDIR /app

# Install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application source code
COPY app/ ./app/
COPY web/ ./web/
COPY CHANGELOG.md ./CHANGELOG.md

# Prepare non-root user, privilege-drop entrypoint, and isolated state/data/backups directories
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN sed -i 's/\r$//' /usr/local/bin/docker-entrypoint.sh \
    && chmod 0755 /usr/local/bin/docker-entrypoint.sh \
    && groupadd -g 1000 dockraft \
    && useradd -u 1000 -g dockraft -m -d /home/dockraft -s /usr/sbin/nologin dockraft \
    && mkdir -p /app/.dockraft_state /server_data /server_backups /server_instances \
    && chown -R dockraft:dockraft /app /server_data /server_backups /server_instances \
    && chmod 700 /app/.dockraft_state

ENV DATA_DIR="/server_data"
ENV BACKUPS_DIR="/server_backups"
ENV INSTANCES_DIR="/server_instances"
ENV DOCKRAFT_STATE_DIR="/app/.dockraft_state"
ENV PLAYIT_ENABLED="false"
ENV ADMIN_USER="admin"
ENV HOST="0.0.0.0"
ENV PORT="8000"
ENV PUID="1000"
ENV PGID="1000"

# Expose ports:
# 8000: Web Panel
# 25565-25569: 5 Minecraft Java TCP servers
# 19132-19141/udp: 5 Minecraft Bedrock UDP server pairs (IPv4 + IPv6)
EXPOSE 8000 25565-25569 19132-19141/udp

# Healthcheck
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD curl -f http://localhost:8000/api/health || exit 1

# Entrypoint aligns bind-mount ownership to PUID/PGID (never running uvicorn/Minecraft as root)
# and drops privileges via setpriv before exec'ing CMD.
ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
