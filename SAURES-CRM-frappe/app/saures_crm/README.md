# SAURES CRM extension (AGPL-3.0-or-later)

Pinned upstream: Frappe CRM `v16.10.0`; compatible Framework must be qualified separately (major 16). New isolated site only, `saures-test.localhost`, with numerical `saures_catalog_test_mode: 1`. Admin must configure RUB site currency explicitly before price confirmation. No background job, product download, provider credentials, or external transfer is enabled by this package. Docker/WSL runtime is not currently proven.

Install into **a new synthetic bench site** only. The package root is this directory (`pyproject.toml`); build backend is Flit. `bench --site saures-test.localhost install-app saures_crm` runs schema and one-time UI setup after CRM is installed. `bench --site saures-test.localhost migrate` rechecks/installs app-owned fields. This is not a production deployment instruction. Do not install on the previous CRM or use its DB.

## Catalog

The approved local file source label is `https://www.saures.ru/files/saures_catalog.xml`. `preview_import` and `apply_import` under `saures_crm.catalog_import.api` are authenticated System Manager POST RPCs: upload file base64, source URL, and (apply only) exact current hex `preview_sha256`. Optional `price_confirmation_sha256` must equal the exact uploaded bytes' SHA256. A digest proves byte identity, not authenticity nor current prices. CSV source `https://www.saures.ru/files/saures_catalog.csv` is blocked because exact format was not verified. XML observed 177 offers, 8 with missing vendorCode; no raw real data stored in repository.

The native key `SAURES:<offer-id>` is technical, never displayed as actual SKU. Vendor code is separately optional, category and source revision are explicit. New rows disabled, no rate written without separate price confirmation; existing enabled/disabled state and prices preserved without confirmation. Price approval never automatically enables products or asserts stocks/availability. Full snapshot re-preview after stale/concurrent changes; exact repeated upsert of unchanged state performs no write. Native product rate/provenance guarded on ordinary document saves. Browser/Bench and database transaction/permission tests remain mandatory.

## Counterparties and conversion

Canonical `Saures Counterparty` has native links; individuals have real Contact, companies/IP have real CRM Organization (distinct name collision suffix) and no invented person. CP update does not silently rename/edit separate native identity records. Native sales records require explicit CP; creation and direct API guard preserve native permissions and actual links. Native conversion method override restricts custom patch to status, explicit same-party contact/organization, no automatic merge. Source lead lock + unique immutable `Saures Lead Conversion` receipt, exact intent replay, atomic normal document inserts/saves. Native status/permission and generic write-bypass behavior still require independent runtime verification. Extended owner row-scope and viewer native CRM access are not certified, while existing native record permissions remain checked. MAX/Telegram/Westcall live connectors are not provided.

Pure tests: `python -m unittest discover -s tests -v`. See `work/frappe-adaptation-evidence/backend.md` for limits.

## Legal notices

AGPL-3.0-or-later package metadata is intentional for the new extension. Upstream Frappe CRM license source `https://github.com/frappe/crm/blob/v16.10.0/LICENSE`, blob `29ebfa545f5580919a4e884d7014d7a3eb2df762`; bundled text is GNU AGPL v3. Framework/CRM notices and dependencies remain upstream; no code/assets copied from a proprietary CRM. Owner/operator must independently verify distribution, network use, dependency notices and any applicable legal obligations before deployment. No license/production compliance certification.
