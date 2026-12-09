# SAURES CRM v0.15.3 — Cloud Connector Pilot

## Scope
Synthetic normalized inbound events only. Not a native SAURES Cloud API client. No network calls, real account tokens, remote configuration, firmware updates, device commands or notifications. The original v0.13.0 local Alpha remains unchanged. The new pilot requires a fresh dedicated demo PostgreSQL database; direct upgrades from earlier pilots are not supported.

## Setup
Follow `docs/CORE-MIGRATION-WORKFLOW.md` and `docs/STABILIZATION-WORKFLOW.md` for the isolated loopback PostgreSQL schema, synthetic SQLite export, core.sql, bootstrap and startup. `next/tests/preflight.py` checks direct prerequisites. Use `SAURES_PILOT_DEMO=1`, loopback DB schema `saures_pilot`, and fresh test accounts. The CI workflow `.github/workflows/target-core-pilot.yml` includes all previous scenarios and `cloud-smoke.mjs`. It has not been run here. `npm run test:cloud` checks local logic and a repository double, not PostgreSQL transactions.

## Manual exercise in new pilot (after successful full build)
1. Create a synthetic device in Service; record its local ID and serial number.
2. In Integrations, create an event with provider `saures-cloud`, direction `inbound`, kind `cloud.map`, unique key `DEMO-CLOUD-MAP-1`. Payload (replace the local ID and serial):

```json
{"device_id":"1","external_id":"DEMO-CLOUD-D1","serial":"DEMO-SERIAL-1"}
```

Run the event. Mapping must be one-to-one; serial is compared case-insensitively. Missing device, serial mismatch, or conflicting mapping fails without creating a mapping. Mapping correction requires a future audited procedure.

3. Create and run `cloud.telemetry.snapshot` with a distinct DEMO key:

```json
{"external_id":"DEMO-CLOUD-D1","revision":"1","observed_at":"2026-12-09T08:00:00.000Z","last_seen_at":"2026-12-09T07:55:00.000Z","reported_state":"online","battery_mv":3600,"signal_dbm":-90,"firmware":"4.4.5"}
```

Dates are strictly UTC ISO with milliseconds. `battery_mv` (0..60000), `signal_dbm` (-160..0), `last_seen_at` and `firmware` may be null. These limits are generic test contract bounds, NOT SAURES hardware specs or alarm thresholds. Unknown connectivity is represented explicitly. A lower revision is ignored; same revision and same normalized payload is a duplicate; differing data in the same revision fails; higher revision with an older observation fails. Future-dated snapshots are stored but shown as future, not recent. Passport firmware is not overwritten. The queue retains submitted events; only the latest accepted snapshot is held in the telemetry table.

4. Create and run `cloud.event` with another key:

```json
{"external_id":"DEMO-CLOUD-D1","external_event_id":"DEMO-ALERT-1","occurred_at":"2026-12-09T08:00:00.000Z","code":"low_battery","severity":"warning"}
```

Allowed codes: `connection_lost`, `connection_restored`, `low_battery`, `sensor_alert`, `firmware_changed`, `other`. Severity: `info`, `warning`, `critical`. Event ID is unique per device; identical events are reused, conflicting events rejected. Late historical events can be recorded without changing the current telemetry. No automatic ticket or device command is created.

5. Open Service → Equipment → Cloud · test diagnostics. Inspect mapping, observed time, last contact, reported connectivity, battery voltage, signal, firmware, up to 50 latest events. Missing snapshot, future snapshot, snapshot age >24h and age <=24h are separate freshness states. This demo threshold is NOT the actual permitted controller connection interval and does not infer a failure. No automatic battery diagnosis from voltage alone. Existing ticket creation is still manual via Service; the device can be linked to a ticket using its local ID.

## API
All relative to `/api/pilot`.
- `POST /integrations/events` and `POST /integrations/events/:id/run` — admin only; use the above operations.
- `GET /integrations/cloud/mappings?page=1` — admin, 50 rows per page.
- `GET /service/devices/:id/cloud` — admin/manager according to current Service access (all service devices), not viewer, partner or client. Reads mapping, latest snapshot and up to 50 historical events in a consistent transaction.

## Database
Three additional tables: `pilot_cloud_mappings`, `pilot_cloud_telemetry`, `pilot_cloud_events`. Foreign keys, unique IDs and numeric checks are defined in core.sql. Corresponding Prisma models exist. Prior synthetic data export is unchanged; Cloud data is created only via new test events. Native Cloud endpoint schema, authentication, rate limits, units, sensor types, per-device communication intervals, real account ownership, operational alerts and secure credential management still require official API documentation and a test tenant. Do not deploy publicly or use real personal data.
