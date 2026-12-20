-- Flight times and search (docs/flight-lookups.md; src/flights.js).
-- Run ONCE, before deploying the Worker that uses it:
--
--   npx wrangler d1 execute stratoscan-relay --remote --file=migrations/2026-12-19-flight-lookups.sql
--
-- If the login may not use --file (README), run each statement below in
-- order with --command="...". Each is one line for that reason.
--
-- Additive only: two new tables of counters (units per cycle, and each
-- day's shares under keyed tags). Neither ever holds an answer, a flight
-- number, an airport or a phone id. No existing row is touched. A fresh
-- database needs none of this: schema.sql has it all. Repeatable.

CREATE TABLE IF NOT EXISTS flight_usage (cycle TEXT PRIMARY KEY, units INTEGER NOT NULL, calls INTEGER NOT NULL, refused INTEGER NOT NULL, hold_until INTEGER NOT NULL DEFAULT 0, remaining INTEGER, updated INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS flight_spend (tag TEXT NOT NULL, day INTEGER NOT NULL, n INTEGER NOT NULL, PRIMARY KEY (tag, day));
