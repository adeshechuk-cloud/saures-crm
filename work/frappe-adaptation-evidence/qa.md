# Frappe CRM adaptation — independent QA (22.12.2026)

**Runtime/browser acceptance: BLOCKED.** The current code is not an installed or validated working CRM. No container, database, registry fetch, install, public demo, browser session, provider connection or R31/R32 data was used for this QA.

## Actually executed locally (offline)

| Scope | Result / evidence |
|---|---|
| Catalog authored pure tests (`test_catalog.py`) | 6/6, unittest exit 0. XML validation/XXE, duplicates, decimals, missing SKU, non-confirmed disabled candidates/no rate write, digest confirmation, planning replay and unmanaged collision. |
| Independent `qa-pure.py` | exit 0, `qa-pure.json`: 15 distinct malformed XML/entity/ID/decimal input variants rejected; deterministic plan hash, no rate without exact digest, no mutation during planning, repeat unchanged, stale state changes digest, persisted nonfinite/malformed rate rejected. Synthetic test bytes only. |
| CP pure functions | Same independent script: 10 invalid type/requisite/field/body cases rejected, leading zeros retained, all 6 input fields change conversion intent hash. This tests validation and digest only, not Frappe permissions, DB locking, native create or conversion. |
| Native layout pure tests (`test_ui_setup.py`) | 4/4, unittest exit 0; layout preservation, no duplicated custom field, malformed layout rejected. |
| Static syntax | Python AST parsed 29 files, 2 DocType JSON definitions parse and field-order/schema keys match; cached Node `--check public/js/counterparties.js` exit 0. Source hashes for checked Python/JSON in `qa-pure.json`; not an integration or rendered UI test. |
| Compose rendered config | `docker compose --env-file SAURES-CRM-frappe/infra/empty.env -f SAURES-CRM-frappe/infra/compose.yaml -p saures-qa-render-only config --format json`, exit 0 with dummy image digests/owner token (no pull). Render in `qa-compose-rendered-synthetic.json` is NOT an image lock. Only frontend published at `127.0.0.1:18800`; internal bridge true, rendered service pull policies never; static profiles also require locked images. Docker CLI warned access denied reading local .docker/config.json. |
| Actual supported preflight | Cached Python `SAURES-CRM-frappe/infra/local.py preflight`, exit 1: `BLOCKED: Docker Engine is unavailable; start Docker Desktop manually and verify docker version (no services changed)`. Not a false readiness message. README explicitly states blocked deployment; even hypothetical successful preflight says images/site not yet qualified. |

## Structural review / exact remaining blockers

- CP code defines canonical typed DocType with read-only native links, immutable/unique conversion receipt, authenticated POST override and entity permissions, explicit CP/contact/org links, request-local guard flags, no manual commit in conversion. The bridge builds user text through textContent, same-origin authenticated requests with CSRF, validates responses, guards unsaved/uncertain forms. Source review is not proof that Frappe actually executes the hooks, that ACLs and native UX work, or that concurrent save/rollback paths are sound.
- Initial UI/API discrepancy reported: `www/saures.html` search hint promised «Название, ИНН или ID», while the endpoint omitted the canonical ID. **Fixed in frozen source, independently rechecked:** `counterparty/api.py:123–125` now includes `name` and `city` in permission-aware OR filters, retaining literal wildcard escaping. Actual ID/city search through MariaDB/browser remains BLOCKED until runtime. No product edits by QA.
- CP page deliberately states common communication timeline not connected, MAX/Telegram/WestCall not verified. Native CRM links/tasks/history, role ACLs and actual conversion are untested on this machine.
- Catalog preview/apply RPC actual transaction, state/digest conflicts, DB permission enforcement, currency setting, real SKU/price import and native price/totals are not established by pure parser/planner tests. No real feed imported; CSV disabled if schema unverified.
- Need Docker Linux Engine and exact official image/Framework pins, isolated fresh site install, then independent live API/browser tests (CP→lead→deal, exact repeat/conflict, role and Guest negatives, Product preview/apply/stale, links/tasks/activity, restart, backup/restore and actual egress). No service start or pull during QA. Overall PASS denied.

## Addressed frozen-source follow-up

Cached Python `-m unittest discover -s SAURES-CRM-frappe/app/saures_crm/tests -p test_counterparty_contract.py -v`: **3/3 tests, exit 0** (requisite format/type not identity proof; intent digest actual identity and target; manifest and native resource guard contract). Prior catalog/layout suites were not repeated. These are pure/static contract checks, not actual Frappe runtime or ACL validation.

## Final conversion envelope delta

Independent post-delta execution of the same CP contract suite: **4/4 tests, exit 0**. New pure test accepts `doctype: CRM Deal`, boolean `__newDocument: true`, status, and exact matching optional native relation echoes; only status is returned. Sixteen negative payloads reject mismatching owner/CP/org/contact, wrong document markers/type, arbitrary lead/owner/name/products/converted/permissions fields, missing status value, duplicate JSON keys, and wrong container type. Source review confirms conversion passes server-resolved lead/counterparty/owner/org/contact into the normalizer, checks requested status, and creates the native deal from server-resolved fields rather than the submitted document. Exact checked hashes: `conversion.py` f16a81cdefb76ef4830b90de71cb346959673cc457cb4367b97475786b42994a; `validation.py` 8f6e3e784893e267317615a8fd3c4739c3bcc9557607a841d71af3cb2808ca22; `test_counterparty_contract.py` d9abe3a63c8086c3417163182274e046c3644a45d8d80bc9dac333a7ad16d759. Actual modal/RPC conversion through installed Frappe still **BLOCKED**. No catalog/layout duplicate execution.

## Final P1/P2 + product-policy freeze

Only the two changed suites independently executed again using cached Python:

- `test_counterparty_contract.py`: **5/5, exit 0**. New pure policy assertions reject linked organization title changes (unchanged/unlinked/control type permitted); canonical CP/receipt, linked Organization/Contact/Lead/Deal and managed/reserved Product identities protected while ordinary unrelated/manual identities are not. Manifest test confirms the seven before_rename bindings and Product on_trash binding. Source shows rename guard examines both old and destination identities, and delete guard rejects protected Product; **actual Frappe rename/merge/delete or native save hooks were not executed**.
- `test_catalog.py`: **8/8, exit 0**. New tests validate a 20,000-node deepest-first category chain without recursion, reject cyclic/dangling parents; source uses resolved-set linear traversal. Historical disabled Product row policy accepts only an unchanged existing child with numerically equivalent commercial values, rejects new/changed ID, code, quantity, rate, discount, malformed numeric, boolean and duplicate previous rows; new deal/conversion with no history rejected for disabled line. Source verifies this predicate is applied when Product is disabled and confirmed pricing remains required. **Actual native document persistence and SQL-level concurrency not exercised**.

Latest targeted result totals 13/13 pure/static tests, not 13 deployed scenarios. Prior 4 layout tests not repeated. Runtime/independent API and browser E2E remain **BLOCKED**, no overall PASS.
