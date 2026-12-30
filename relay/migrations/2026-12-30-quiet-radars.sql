-- A word to the maintainer when a radar goes quiet (src/quiet.js).
-- Run ONCE, before setting QUIET_ALERTS (the Worker may be deployed first:
-- without this table it behaves as if the setting were off):
--
--   npx wrangler d1 execute stratoscan-relay --remote --file=migrations/2026-12-30-quiet-radars.sql
--
-- If the login may not use --file (README), run the statement with
-- --command="...". Additive only: one new table. A fresh database needs none
-- of this: schema.sql has it. Repeatable.

CREATE TABLE IF NOT EXISTS quiet_units (unit TEXT PRIMARY KEY, last_seen INTEGER NOT NULL);
