# Hardened zero-egress container image for the Bloodmist Distributed Cluster
# Requires `/dev/kvm` passed at runtime (`--device /dev/kvm`) and runs as non-root with read-only rootfs.
FROM debian:bookworm-slim AS builder

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates curl clang lld git openssl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/blood
RUN git clone --depth 1 --branch v0.3.12 https://github.com/mcroydon/petard.git \
    && (cd petard && chmod +x scripts/build_guests.sh && ./scripts/build_guests.sh)

COPY . /opt/blood/bloodmist
WORKDIR /opt/blood/bloodmist
RUN chmod +x deploy/download-releases.sh deploy/cluster-up.sh deploy/gen-mtls-certs.sh \
    && deploy/download-releases.sh /opt/blood/bloodmist/target/cluster-bins \
    && curl -fsSL https://raw.githubusercontent.com/anomalyco/blood/main/install.sh | sh -s -- --version 0.0.28 \
    && PATH="/root/.blood/bin:$PATH" ./scripts/build.sh

FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates curl openssl \
    && rm -rf /var/lib/apt/lists/* \
    && useradd -r -u 10001 -s /usr/sbin/nologin bloodmist

COPY --from=builder --chown=root:root /opt/blood/petard/target/guests /opt/blood/petard/target/guests
COPY --from=builder --chown=root:root /opt/blood/bloodmist /opt/blood/bloodmist
RUN rm -rf /opt/blood/bloodmist/.git && chmod -R a+rX,go-w /opt/blood

USER 10001
WORKDIR /opt/blood/bloodmist
ENV BASE_PORT=8080 DATA_DIR=/run/bloodmist-data/cluster PETARD_WORKERS=2
ENTRYPOINT ["/opt/blood/bloodmist/deploy/cluster-up.sh", "--bin-dir", "/opt/blood/bloodmist/target/cluster-bins", "--demo-mode"]
