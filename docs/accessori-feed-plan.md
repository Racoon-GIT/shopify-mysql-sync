# Accessories in the nightly sync — this project's part of the «accessori» feeds

Full plan, facts, alternatives and Ale's answers of 2026-12-25: `../../Feed-Exporter/docs/accessori-feed-plan.md` (that file wins on any difference).

**Goal**: the nightly sync also writes socks, beanies, laces, charms and keyrings to `online_accessories`, the table Feed-Exporter reads for `accessori_google` and `accessori_meta`. Nothing changes for the shoes.

**Built in `8e1b98b`**
- `accessory_family`: keywords at a word start in the productType (`ACCESSORY_FAMILIES`, `src/config.py`); «outlet» in the title is out. A product can be both a shoe (by tag) and an accessory: the 5 Nike socks go to both tables.
- Rows are collected during the existing sweep: one more field (`inventoryPolicy`), no extra Shopify call.
- Written after the last shoe commit, in a transaction of their own. Any error → rollback, one ERROR line, run result unchanged.
- Vanished variants are deleted. A run that collects none, or fails while collecting, writes and deletes nothing.
- No DDL at runtime: SERVER created the table on 2026-12-25 (`sql/online_accessories.sql`).

**Check after a run** (Render log): «✅ Accessori: 65 prodotti, 80 varianti …» on the catalogue of 2026-12-25; an «❌ ERROR accessori» line means the shoes are fine and the accessory feeds are not fresh.

**Rollback**: revert the commit; the table can stay, only Feed-Exporter reads it.
