# shopify-mysql-sync

Daily **Shopify → MySQL** sync via GraphQL. Feeds the `online_products` table read by multiple downstream projects (authoritative reader list: `../docs/shared-database.md`).

## Stack
- Python + Flask + Shopify GraphQL → Render FREE web service `shopify-sync-ws`.
- DB: shared MySQL `racoon`.

## Trigger architecture

- Render Web Service `shopify-sync-ws` (FREE, Frankfurt).
- Triggered by Scheduler at **03:00 Rome** via `GET /api/trigger`, auth `Authorization: Bearer` (or `X-Trigger-Secret`); never query-string.
- `/api/trigger` returns **immediate `202`**, sync runs in a background thread (**~212s**). It is a *background* thread, so gunicorn's `--timeout 120` does not apply to it — only to the request, which returns at once.
- `/api/status` to check last execution status — in-memory: reset on every deploy/restart; proof of a run = Render logs.
- KeepAlive from Scheduler `*/5 2-3 * * *` to wake the service before the sync.

## Always-on rules

1. **`online_products` is read by multiple downstream projects**: do NOT change the schema without checking consumers — authoritative reader list in `../docs/shared-database.md`.
2. **Mandatory tag filter**: `online_products` only includes products with tags `sneakers personalizzate`, `scarpe personalizzate`, `ciabatte personalizzate`, `stivali personalizzati`. Changing the list impacts all consumers. Accessories go to their own table `online_accessories`, chosen by productType (`ACCESSORY_FAMILIES`, `src/config.py`) and written last: their failure is one ERROR line and never touches the shoes.
3. **Sleep 0.5s between mutating REST calls** (POST/DELETE), exponential backoff on 429/502-504.
4. **GraphQL preferred**: ~75 calls vs ~9000 with REST. 10 products/page, 1000 points/query limit.
5. **Coverage test** (`/usr/bin/python3 -m pytest`): mock Shopify/MySQL (no external deps). Files: `test_sync.py`, `test_accessories.py`, `test_app.py`, `test_reset.py`.
6. **Keepalive must precede the trigger**: same pattern as Feed-Exporter. Reversed = cold-start fail.

## Env vars

```
SHOPIFY_DOMAIN, SHOPIFY_TOKEN                          # Shopify Admin API. Version = constant `SHOPIFY_API_VERSION` in src/config.py; the env var of that name is optional and, if set, must equal it or app.py refuses to boot
DB_HOST, DB_USER, DB_PASS, DB_NAME                     # MySQL `racoon` (NB: DB_PASS, NOT DB_PASSWORD)
DB_CA_CERT                                              # MySQL CA (base64, 1 line) — TLS rollout handoff-13. Unset: loud encrypt-only fallback, not silent. Set but corrupted (bad base64 / not a PEM): raises — a config error must not hide behind a working-looking fallback (src/db.py::build_ssl_config)
TRIGGER_SECRET                                          # Auth for /api/trigger (optional but recommended)
PRODUCT_IDS                                             # Only for reset_variants (comma-separated)
```

## `reset_variants` (separate script)

- Variant recreation with inventory backup/restore.
- Render cron `reset-variants` with **impossible** schedule (`0 0 31 2 *`) — manual trigger only from Render dashboard.
- Requires `PRODUCT_IDS` env var (comma-separated) set **before** trigger.
- Detailed docs in `ANALISI_FUNZIONALE_reset_variants.md`.

## Lazy docs — read ONLY if the task matches

| Current task trigger | File to read |
|---|---|
| **Schema change on `online_products`** or finding writer/reader of a `racoon` table | `../docs/shared-database.md` |
| **Modifying keepalive/trigger time** or understanding the downstream cron pipeline (Feed-Exporter depends on you) | `../docs/dependencies-graph.md` |
| **Rotating Shopify token** | `../docs/shared-secrets.md` |
