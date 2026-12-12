FROM node:22-bookworm-slim@sha256:bb1bfa8eeb0ecbb463fc52f1b689d147b73f53cc57ab6cf0d22eb27504e27070 AS node_runtime
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates openssl && rm -rf /var/lib/apt/lists/*

FROM node_runtime AS builder
WORKDIR /build/next
RUN apt-get update && apt-get install -y --no-install-recommends python3 && rm -rf /var/lib/apt/lists/*
COPY next/package.json next/package-lock.json /build/next/
RUN npm ci --no-audit --no-fund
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

FROM node_runtime AS api
WORKDIR /app
COPY --from=builder /build/next/dist ./dist
COPY --from=builder /build/next/node_modules ./node_modules
COPY deploy/staging/start-api.cjs .
USER 1000:1000
CMD ["node", "start-api.cjs"]

FROM postgres:16@sha256:ce81150802644ddfac1db4da9e63be6f2a3818aa6ee98a7a28838aeea65dc37a AS db
RUN install -d -o postgres -g postgres -m 700 /archive /archive/base
COPY --from=builder --chmod=0444 /build/demo.sql /opt/saures/demo.sql
COPY --from=builder --chmod=0444 /build/core-stage.sql /opt/saures/core-stage.sql
COPY --chmod=0444 next/migration/core-dev-ops/fence_restore.sql /opt/saures/fence-restore.sql
COPY --chmod=0444 next/migration/auth-dev-ops/quarantine_restore.sql /opt/saures/auth-quarantine.sql
COPY --chmod=755 deploy/staging/core-migrate.sh /usr/local/bin/saures-core-migrate
COPY --chmod=755 deploy/staging/init-db.sh /docker-entrypoint-initdb.d/10-saures-staging.sh
COPY --chmod=755 deploy/staging/archive-wal.sh /usr/local/bin/saures-archive-wal
COPY --chmod=755 deploy/staging/base-backup.sh /usr/local/bin/saures-base-backup
