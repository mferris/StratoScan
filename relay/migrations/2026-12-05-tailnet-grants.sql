-- A public address for managed radars, set up for someone else (#48, 2026-12-05).
-- Run ONCE, before deploying the Worker that uses it:
--
--   npx wrangler d1 execute stratoscan-relay --remote --file=migrations/2026-12-05-tailnet-grants.sql
--
-- If the login may not use --file (README), run each statement below in
-- order with --command="...". Each is one line for that reason.
--
-- Additive only: two new tables and an index. No existing row is touched. A
-- fresh database needs none of this: schema.sql has it all. Repeatable.

CREATE TABLE IF NOT EXISTS tailnet_grants (unit TEXT PRIMARY KEY, hostname TEXT NOT NULL UNIQUE, state TEXT NOT NULL CHECK (state IN ('waiting', 'issued', 'joined', 'erased', 'forgotten')), requested INTEGER NOT NULL, last_ask INTEGER NOT NULL, approved INTEGER, approved_by TEXT, issued INTEGER, issues INTEGER NOT NULL DEFAULT 0, key_id TEXT, joined INTEGER, joined_name TEXT, problem TEXT);
CREATE INDEX IF NOT EXISTS tailnet_grants_state ON tailnet_grants (state, last_ask);
CREATE TABLE IF NOT EXISTS owner_phones (phone TEXT PRIMARY KEY, added INTEGER NOT NULL);
