-- Watch alerts with the app closed (#156; src/watches.js).
-- Run ONCE, before setting WATCH_ALERTS (the Worker may be deployed first:
-- without these tables it behaves as if the setting were off):
--
--   npx wrangler d1 execute stratoscan-relay --remote --file=migrations/2026-12-23-watch-alerts.sql
--
-- If the login may not use --file (README), run each statement below in
-- order with --command="...". Each is one line for that reason. watch_sent
-- comes first: nothing is stored in either until phone_watches exists.
--
-- Additive only: two new tables and an index. Both hold only sealed parts
-- the relay cannot open. No existing row is touched. A fresh database needs
-- none of this: schema.sql has it all. Repeatable.

CREATE TABLE IF NOT EXISTS watch_sent (phone TEXT NOT NULL, key TEXT NOT NULL, at INTEGER NOT NULL, blob TEXT, PRIMARY KEY (phone, key));
CREATE TABLE IF NOT EXISTS phone_watches (phone TEXT PRIMARY KEY, unit TEXT NOT NULL, blob TEXT NOT NULL, rev INTEGER NOT NULL, expires INTEGER NOT NULL, updated INTEGER NOT NULL, collected INTEGER);
CREATE INDEX IF NOT EXISTS phone_watches_unit ON phone_watches (unit);
