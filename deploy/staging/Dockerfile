# Stage keeps build tooling out of the API runtime. All bases are stable releases.
FROM node:22-trixie-slim@sha256:8aab0e10f343ab58893adc2250a47ec2bd1d3bf0d255e2d971a3045abbaea4e1 AS builder
WORKDIR /build/next
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates openssl python3 && rm -rf /var/lib/apt/lists/*
COPY next/package.json next/package-lock.json /build/next/
COPY next/tools/supply_chain.py ./tools/supply_chain.py
RUN python3 tools/supply_chain.py lock . /tmp/npm-preinstall-inventory.json --lock-only \
    && npm ci --no-audit --no-fund
COPY next/apps ./apps
COPY next/packages ./packages
COPY next/tools ./tools
COPY next/migration ./migration
COPY *.py /build/
COPY VERSION /build/
COPY deploy/staging/seed.py /build/deploy/staging/
RUN DATABASE_URL='postgresql://saures_demo:build-only@127.0.0.1:55432/saures_demo?schema=saures_pilot' npm run build \
    && python3 /build/deploy/staging/seed.py /build/demo.sql \
    && PYTHONPATH=tools python3 -c 'from core_migrate import render; print(render(closed_stage=True))' > /build/core-stage.sql \
    && mv node_modules/.prisma /build/generated-prisma \
    && npm prune --omit=dev --ignore-scripts --no-audit --no-fund \
    && mv /build/generated-prisma node_modules/.prisma \
    && node -e 'new (require("@prisma/client").PrismaClient)()'

FROM debian:trixie-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0 AS api
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends ca-certificates libatomic1 libstdc++6 openssl \
    && rm -rf /var/lib/apt/lists/*
COPY --from=builder /usr/local/bin/node /usr/local/bin/node
WORKDIR /app
COPY --from=builder /build/next/dist ./dist
COPY --from=builder /build/next/node_modules ./node_modules
COPY deploy/staging/start-api.cjs .
RUN ! command -v npm \
    && ! command -v npx \
    && ! command -v yarn \
    && ! command -v gcc \
    && node -e 'new (require("@prisma/client").PrismaClient)()'
USER 1000:1000
CMD ["node", "start-api.cjs"]

# Pin gosu's upstream commit and signed module checksum. Installing the
# versioned module retains its identity in Go build information for Trivy.
FROM golang:1.26-trixie@sha256:d4ca7b1da911392371dfaa6475e733b7a6426da36ab8d28ccc7b0899c8191cf9 AS gosu_build
ENV CGO_ENABLED=0 GOTOOLCHAIN=local GOPROXY=https://proxy.golang.org GOSUMDB=sum.golang.org
WORKDIR /src
RUN set -eu; \
    module=github.com/tianon/gosu@v0.0.0-20250923190938-6456aaa0f3c8; \
    go mod download -json "$module" > /tmp/gosu-module.json; \
    grep -F '"Sum": "h1:HIpXk5mGBQGfOqcaBbRT4Vnss8NPICnMGlD5xTlPBdQ="' /tmp/gosu-module.json; \
    go install -trimpath "$module"; \
    go version -m /go/bin/gosu > /tmp/gosu-build-info; \
    grep -F 'go1.26.12' /tmp/gosu-build-info; \
    grep -F 'v0.0.0-20250923190938-6456aaa0f3c8' /tmp/gosu-build-info

FROM postgres:16-trixie@sha256:ce81150802644ddfac1db4da9e63be6f2a3818aa6ee98a7a28838aeea65dc37a AS db
COPY --from=gosu_build /go/bin/gosu /usr/local/bin/gosu
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/* \
    && postgres --version | grep -E '^postgres \(PostgreSQL\) 16[.]' \
    && test "$(gosu postgres id -un)" = postgres \
    && install -d -o postgres -g postgres -m 700 /archive /archive/base
COPY --from=builder --chmod=0444 /build/demo.sql /opt/saures/demo.sql
COPY --from=builder --chmod=0444 /build/core-stage.sql /opt/saures/core-stage.sql
COPY --chmod=0444 next/migration/core-dev-ops/fence_restore.sql /opt/saures/fence-restore.sql
COPY --chmod=0444 next/migration/auth-dev-ops/quarantine_restore.sql /opt/saures/auth-quarantine.sql
COPY --chmod=755 deploy/staging/core-migrate.sh /usr/local/bin/saures-core-migrate
COPY --chmod=755 deploy/staging/init-db.sh /docker-entrypoint-initdb.d/10-saures-staging.sh
COPY --chmod=755 deploy/staging/archive-wal.sh /usr/local/bin/saures-archive-wal
COPY --chmod=755 deploy/staging/base-backup.sh /usr/local/bin/saures-base-backup

# Use Alpine's signed main package. The project configuration does not
# load the optional modules or entrypoint scripts from the upstream bundle.
FROM alpine:3.24@sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf AS nginx
RUN apk upgrade --no-cache \
    && apk add --no-cache 'nginx>=1.30.7-r0' \
    && test -r /etc/nginx/mime.types \
    && nginx -V 2>&1 | grep -F -- --with-http_ssl_module
USER 101:101
