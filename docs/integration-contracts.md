# Integration contracts — discovery register

Source: synthetic pilot at 01ab308. No authorized external account confirmed. All live routes remain disabled. Fields not evidenced are UNKNOWN, not assumed.

| Provider | Scope/entity | Contract status | Blocker | Removal criterion |
|---|---|---|---|---|
| 1C UNF | accounts, inventory, orders, financial facts | MOCK_ONLY / BLOCKED_EXTERNAL live | E0-19 | verified methods/auth/version/reconciliation, sandbox, finance rules |
| Telephony | call/delivery | MOCK_ONLY / BLOCKED_EXTERNAL live | E0-20 | stable IDs, event sequence, signature, replay, sandbox |
| Bitrix/site | orders/forms | MOCK_ONLY / BLOCKED_EXTERNAL live | E0-21 | actual payload, signing, consent, sandbox |
| Email | mailbox/message | MOCK_ONLY / BLOCKED_EXTERNAL live | MAIL | verified authorized test mailbox, ID/replay/retention |
| SAURES Cloud | devices/telemetry | MOCK_ONLY / BLOCKED_EXTERNAL live | E0-18 | authorized read-only account, limits and timestamps |
| CDEK | shipment/quote | MOCK_ONLY / BLOCKED_EXTERNAL live | CARRIER | authorized sandbox and reconciliation |
| Telegram/MAX | message | MOCK_ONLY / BLOCKED_EXTERNAL live | MSG | allowed channels, consent, signed delivery |
| n8n | workflow | BLOCKED_EXTERNAL | E0-24 | license, self-hosted isolated test, scoped REST, no GPT |
| Ozon | orders | BLOCKED_EXTERNAL | OZON | authorized test account and contract |
| Advertising | campaigns | BLOCKED_EXTERNAL | LEGAL | lawful operation and contract |

Before enabling: accountScope, method/path, auth, idempotency, reconciliation, retention, license, confirmation actor/date, evidence, exact FR/SUP and blocker must be recorded. No production authorization.

## Runtime development boundary

The current CRM does not wire a model client, generic HTTP adapter or n8n trigger. Startup rejects excluded AI-provider settings, live model activation and unapproved integration transport settings. Rules and reviewed manual candidates remain available. Treat a local model process or webhook adapter as an external trust boundary until the build, model origin and network controls are independently verified.

The isolated mock records one accepted effect in a separate SQLite database and then kills the synthetic caller before acknowledgement. An expired external lease moves to UNKNOWN. Automatic retry and replay are refused. Provider reconciliation remains outside the enabled runtime.
