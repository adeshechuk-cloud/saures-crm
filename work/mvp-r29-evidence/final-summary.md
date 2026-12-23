# R29 — integrated verification, 2026-12-22

Status: REVIEW_PENDING; G-E0/G-E1 OPEN. Local synthetic working candidate, not production release.

## Exact prepared runtime
Launcher: `C:\Users\Saures pc\Documents\Codex\2026-12-16\new-chat-9\work\mvp-r29-runtime\SAURES CRM - DEMO.cmd`
Source snapshot: `SAURES-CRM-mvp-r29`; prior R28 runtime and owner data remain unchanged. New R29 state is isolated.

## Evidence
- Initial R28 bootstrap only created administrator. R29 fresh-only pinned SQL seed populated actual PostgreSQL; wrong ownership marker rejected, forced rollback complete, repeated seed rejected (`devops-seed-pg.json`).
- Actual fresh counts: 12 clients incl 8 companies, 10 leads, 12 deals, 14 tasks, 8 illustrative products, 1 local mail, 2 calls, 1 MAX and 1 Telegram. No provider accounts or send preparations.
- Backend: 30 targeted mocked/controller tests and API TypeScript check reported successful. Frontend typecheck reported successful. Launcher: 11 unit tests. Exact API/Web/Tailwind/Vite build succeeded; default Vite config load attempts failed under Windows sandbox, equivalent prior isolated Vite invocation succeeded (`devops-build.json`).
- QA v2: 8/10 live workflow groups verified; QA v3: separately targeted remaining two groups verified on same exact runtime. Not a single all-green comprehensive run.
- QA v1: exact saved company/product/drafts restart readback verified. QA v2 after restart failed because stale expected lead snapshot; aggregate database counts and marker persisted. QA v3 exact converted lead/deal/call field-level restart readback verified, zero writes. No hidden failed attempts; raw attempt reports retained.
- V3 managed lifecycle exit 0; owned process cleanup true; source/runtime hashes unchanged; owner state untouched.
- Independent review: `security-review.md` no new critical finding in reviewed delta; `architecture-scope-audit.md` maps 35 modules and current FR groups to source and gaps (pre-v3 snapshot; this summary adds v3 proof).

## Live scenario groups
- v2 verified: Fresh seeded demo/API dashboard
- v2 verified: Company/client create-edit-search
- v2 failed (retained): Lead create-edit-qualify-convert / deal update and ownership linkage; addressed by targeted v3 below
- v2 verified: Task create-edit and direct persistence
- v2 verified: Catalog create-edit-search
- v2 failed (retained): Call register-edit; addressed by targeted v3 below
- v2 verified: Mail local draft
- v2 verified: max local draft
- v2 verified: telegram local draft
- v2 verified: Manager and viewer ACL/API negatives
- v3 verified: Targeted lead create/edit/qualification/conversion, deal update and actual client relationship
- v3 verified: Targeted call registration and actual transcript update
- v3 after restart verified: Real restart durable readback of all saved data, no writes

## Unresolved
- Historic 410 FR/SUP inventory (35 modules) is classified, not fully newly accepted. 19 user-facing directions deferred by owner scope. Workflows tested do not exhaust individual FR/AT, NFR, integration and operational requirements.
- Real email/MAX/Telegram and telephony/recordings are not connected/qualified; no actual sends or external traffic claimed. Demo cannot be used with real clients or provider credentials.
- Real data migration/import and prices, production CI/staging, backup/restore and qualification gates remain open. No owner profile, production or GitHub mutation.
- No exact weekly token counter available; daily 7.5% target cannot be confirmed.
