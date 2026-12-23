# R29 independent QA harness correction — no product code change

Attempt 1 `qa-r29-browser-before.json` exit 1, preserved; after restart exit 0 for 5 saved objects. Source/build remained exact. Seed API counts verified across all MVP modules, real dashboard counts for 12 clients / 8 companies / 8 products, seed UI 12/8/14/8/1 client/company/task/product/mail rows, actual company create/edit/search and three local draft mutations verified. Product POST persisted stock 7, but UI edit path not reached. No external browser requests or page errors. Remaining test failures were not accepted as product defects nor dismissed as passing.

Corrections for attempt 2 (separate `qa-r29-mvp-browser-v2.py`, fresh fixture and filenames):

* Attempt 1 line 117 (seed pipeline selector), line 68 (lead selector), line 156 (task status): native implicit labels include child option text. Actual independent Chromium micro-reproduction on label-wrapped select: `get_by_label('Воронка',exact=True).count()==0`, fuzzy count 1; same exact/fuzzy 0/1 on `Статус`. Choose actual select within label prefix, disambiguated by scope. No claim that lead/task functionality worked until the corrected run.
* Line 80 (catalog search after actual POST): `next/apps/web/src/main.tsx` `productSaved()` deliberately opens the newly saved card. Correct test navigates back, searches, opens it and edits the stock.
* Line 171 (call result): fuzzy locator `Результат` can match both the actual call select and added client picker `Результаты поиска`; use actual answered-option select within the call form.
* Line 189 (roles KeyError): previously depended on failed task/call tests. Independent role tests now fall back to seeded admin records. Also contrast valid own-client manager call/create + denied foreign rebind and verify preserved backlink.
* Attempt 2 errors include redacted diagnostic text and synthetic-only masked screenshots (not production data). Attempt 1 artifact and reports unchanged, release gate status unchanged.
