# Built from an extracted, checksum-verified release directory (the build
# context), so the image contains exactly the wheels pinned in requirements.lock.
# UNTESTED: see docs/installation.md.

FROM debian:trixie-slim AS build
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 python3-venv \
    && rm -rf /var/lib/apt/lists/*
COPY . /release
RUN cd /release && sha256sum --quiet --check MANIFEST.sha256 \
    && python3 -m venv /opt/nestyx-gate/current/venv \
    && /opt/nestyx-gate/current/venv/bin/pip install --no-index --find-links /release/wheels \
        --only-binary=:all: --require-hashes -r /release/requirements.lock \
    && cp -R /release/web /opt/nestyx-gate/current/web

FROM debian:trixie-slim
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        python3 wireguard-tools openvpn nftables iproute2 ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Fixed ids: SO_PEERCRED compares numeric uids across containers.
RUN groupadd --system --gid 10010 nestyx-tls \
    && for spec in control:10001 mcp:10002 exec:10003 ovpn:10004; do \
        name="nestyx-${spec%:*}"; id="${spec#*:}"; \
        groupadd --system --gid "$id" "$name"; \
        useradd --system --uid "$id" --gid "$id" --no-create-home \
            --home-dir /nonexistent --shell /usr/sbin/nologin "$name"; \
    done \
    && usermod -aG nestyx-tls nestyx-control \
    && usermod -aG nestyx-tls nestyx-mcp \
    && install -d -m 0755 /etc/nestyx-gate /var/lib/nestyx-gate /run/nestyx-gate-netd \
    && install -d -m 0755 -o nestyx-control -g nestyx-control /run/nestyx-gate-control \
    && install -d -m 0755 -o nestyx-exec -g nestyx-exec /run/nestyx-gate-executor \
    && install -d -m 0700 -o nestyx-control -g nestyx-control /var/lib/nestyx-gate/control \
    && install -d -m 0700 -o nestyx-exec -g nestyx-exec /var/lib/nestyx-gate/executor

COPY --from=build /opt/nestyx-gate /opt/nestyx-gate
ENV PATH=/opt/nestyx-gate/current/venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# compose.yaml sets the user of every service; this is the safe default.
USER 10002:10002
ENTRYPOINT ["/opt/nestyx-gate/current/venv/bin/nestyx-gate"]
CMD ["serve", "mcp"]
