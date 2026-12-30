-- Flights added at a radar's own screen, on its phones (#212; src/watches.js).
-- Run ONCE, on a database that has migrations/2026-12-23-watch-alerts.sql.
-- Before or after deploying the Worker: until it has run, a radar's flights
-- are answered as "off" and everything else works as before.
--
--   npx wrangler d1 execute stratoscan-relay --remote --file=migrations/2026-12-29-radar-flights.sql
--
-- If the login may not use --file (README), run each statement below in
-- order with --command="...". Each is one line for that reason.
--
-- Additive only: two empty columns. No existing row is changed. NOT
-- repeatable: a second run fails with "duplicate column name", harmlessly.
-- A fresh database needs none of this: schema.sql has it all.

ALTER TABLE phone_watches ADD COLUMN shown TEXT;
ALTER TABLE phone_watches ADD COLUMN shown_rev INTEGER;
