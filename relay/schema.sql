-- StratoScan relay: StratoScan's only server. See docs/ROADMAP.md.
-- Nothing here identifies where a unit is: units never send a location.

CREATE TABLE IF NOT EXISTS units (
  id          TEXT PRIMARY KEY,   -- base64url Ed25519 public key; the unit's identity
  name        TEXT,               -- set by the maintainer on the fleet page
  first_seen  INTEGER NOT NULL,   -- unix seconds
  last_seen   INTEGER NOT NULL,
  last_ts     INTEGER NOT NULL,   -- last accepted signed timestamp (replay guard)
  version     TEXT,
  payload     TEXT,               -- latest heartbeat, its whitelisted fields only (limits.js cleanHeartbeat), JSON
  -- How many reports it has sent (security review 2026-11-03, SR-03): the
  -- shared network cache serves only units with a few days of them. An older
  -- database gets it from migrations/2026-11-04-relay-harden.sql.
  reports     INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS units_last_seen ON units (last_seen);

CREATE TABLE IF NOT EXISTS heartbeats (
  unit     TEXT NOT NULL,
  ts       INTEGER NOT NULL,
  payload  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS heartbeats_unit_ts ON heartbeats (unit, ts);
CREATE INDEX IF NOT EXISTS heartbeats_ts ON heartbeats (ts);

-- Unit events (roadmap 2.2): moments a unit decided are worth telling its
-- paired phones about. Kept only long enough to deliver (EVENT_RETENTION_S):
-- an event says, roughly, where a unit is to anyone who reads it.
CREATE TABLE IF NOT EXISTS event_senders (
  unit          TEXT PRIMARY KEY,   -- same id as units.id; a unit may send events without health reports
  last_ts       INTEGER NOT NULL,   -- last accepted signed timestamp (replay guard)
  window_start  INTEGER NOT NULL,   -- rate-limit window
  window_count  INTEGER NOT NULL    -- alerts, plus a thousandth for each approach by a distance (limits.js DISTANCE_COUNT)
);

CREATE TABLE IF NOT EXISTS events (
  unit      TEXT NOT NULL,
  ts        INTEGER NOT NULL,       -- when the unit saw it
  received  INTEGER NOT NULL,       -- when the relay accepted it
  kind      TEXT NOT NULL,
  payload   TEXT NOT NULL           -- the validated event, JSON
);
CREATE INDEX IF NOT EXISTS events_unit_received ON events (unit, received);
CREATE INDEX IF NOT EXISTS events_received ON events (received);

-- Pairing (roadmap 2.3). A unit's screen shows a QR code holding its id and
-- a one-time secret; the unit registers only the secret's SHA-256 here. A
-- phone that presents the secret within PAIRING_TTL_S is linked to the unit.
CREATE TABLE IF NOT EXISTS pairing_offers (
  unit         TEXT PRIMARY KEY,
  secret_hash  TEXT NOT NULL,       -- hex sha256 of the secret; the secret itself never reaches the relay until a phone uses it
  expires      INTEGER NOT NULL,
  attempts     INTEGER NOT NULL DEFAULT 0,   -- no longer counted (SR-17); kept for older databases
  -- A fingerprint of the network block (/24 or /48) the offer came from,
  -- kept only as long as the offer, to cap how many one network has open
  -- (SR-03). Never the address. Added by migrations/2026-11-04-relay-harden.sql.
  net          TEXT
);
CREATE INDEX IF NOT EXISTS pairing_offers_net ON pairing_offers (net);
CREATE INDEX IF NOT EXISTS pairing_offers_expires ON pairing_offers (expires);

CREATE TABLE IF NOT EXISTS pairings (
  unit     TEXT NOT NULL,
  phone    TEXT NOT NULL,           -- base64url Ed25519 public key; the phone's identity
  name     TEXT,                    -- what the phone gives: its model ("iPhone 16 Pro") or a typed name
  created  INTEGER NOT NULL,
  -- A pairing's first day (SR-03): its own hourly count of emergencies and
  -- tests (limits.js YOUNG_PAIRING_*). An older database gets them from
  -- migrations/2026-11-04-relay-budget.sql.
  urgent_start  INTEGER NOT NULL DEFAULT 0,
  urgent_count  INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (unit, phone)
);
CREATE INDEX IF NOT EXISTS pairings_phone ON pairings (phone);

-- Push (roadmap 2.1): where each phone receives notifications, and what it
-- wants. A token is only an address for Apple's push service; it is not
-- tied to the phone's identity key and says nothing about its owner.
CREATE TABLE IF NOT EXISTS phones (
  id            TEXT PRIMARY KEY,   -- same id as pairings.phone
  token         TEXT,               -- APNs device token (hex); NULL once Apple says it is dead
  env           TEXT NOT NULL,      -- 'sandbox' (development builds) or 'production'
  kinds         TEXT NOT NULL,      -- JSON array of event kinds this phone wants
  updated       INTEGER NOT NULL,
  window_start  INTEGER NOT NULL DEFAULT 0,   -- per-phone push rate limit
  window_count  INTEGER NOT NULL DEFAULT 0
);

-- Live Activities (roadmap 2.4): a card on the phone's lock screen for an
-- aircraft about to pass over. A phone's push-to-start token lets the relay
-- start one; each running activity then has its own token, used to end it.
CREATE TABLE IF NOT EXISTS live_activity_phones (
  phone        TEXT PRIMARY KEY,
  start_token  TEXT NOT NULL,        -- APNs push-to-start token (hex)
  updated      INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS live_activities (
  phone    TEXT NOT NULL,
  unit     TEXT NOT NULL,
  hex      TEXT NOT NULL,            -- the aircraft
  token    TEXT NOT NULL,            -- this activity's update token (hex)
  created  INTEGER NOT NULL,
  PRIMARY KEY (phone, hex)
);

-- An approach can end before the phone has reported its Live Activity's
-- token (the phone reports it within about a minute of the start). The end
-- is kept here briefly and sent the moment the token arrives.
CREATE TABLE IF NOT EXISTS live_activity_ends (
  phone  TEXT NOT NULL,
  hex    TEXT NOT NULL,
  at     INTEGER NOT NULL,
  PRIMARY KEY (phone, hex)
);

-- Alerts for aircraft approaching where a phone is (roadmap 2.7). The phone's
-- location is end-to-end encrypted to the one radar that runs the prediction:
-- this relay stores and forwards it, and can never read it.
--
-- Each radar's X25519 "box" key, which phones encrypt to, signed by the
-- radar's Ed25519 identity. A phone checks that signature against the radar
-- id it scanned when pairing, so this relay can't hand it a key of its own.
CREATE TABLE IF NOT EXISTS unit_box_keys (
  unit     TEXT PRIMARY KEY,
  key      TEXT NOT NULL,          -- base64url X25519 public key
  sig      TEXT NOT NULL,          -- base64url Ed25519 signature by the unit
  updated  INTEGER NOT NULL
);

-- A phone's latest location for one radar: an opaque, encrypted blob. Kept
-- only LOCATION_TTL_S, and gone when the pairing is.
CREATE TABLE IF NOT EXISTS phone_locations (
  phone    TEXT NOT NULL,
  unit     TEXT NOT NULL,
  blob     TEXT NOT NULL,          -- base64url: ephemeral X25519 key, nonce, ChaCha20-Poly1305 ciphertext
  updated  INTEGER NOT NULL,
  PRIMARY KEY (phone, unit)
);

-- Fleets (roadmap 1.13): groups of radars with their own administrators. A
-- radar joins only when its owner enters the fleet's invite code, and can
-- leave at any time. Only fingerprints of the invite code and of each
-- administrator's sign-in link are stored; both are shown once when made.
CREATE TABLE IF NOT EXISTS fleets (
  id           TEXT PRIMARY KEY,
  name         TEXT NOT NULL,
  invite_hash  TEXT NOT NULL,   -- SHA-256 of the normalized invite code
  created      INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS fleets_invite ON fleets (invite_hash);

CREATE TABLE IF NOT EXISTS fleet_admins (
  fleet       TEXT NOT NULL,
  label       TEXT,
  token_hash  TEXT NOT NULL UNIQUE,   -- SHA-256 of the administrator's link token
  created     INTEGER NOT NULL,
  -- A replaced link (security review 2026-10-04, item 3): the previous
  -- token's fingerprint and when it stopped working, kept only so that
  -- opening the old link can say so. A database from before
  -- 2026-10-08 needs both added with ALTER TABLE ... ADD COLUMN.
  replaced_hash TEXT,
  replaced    INTEGER
);

CREATE TABLE IF NOT EXISTS fleet_members (
  unit    TEXT PRIMARY KEY,   -- a radar is in at most one fleet
  fleet   TEXT NOT NULL,
  joined  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS fleet_members_fleet ON fleet_members (fleet);

-- Signed requests that change something are accepted once (audit
-- 2026-10-12): each signature is kept until it could no longer be fresh
-- (twice the allowed clock skew, plus a minute), and a second use is refused.
CREATE TABLE IF NOT EXISTS replay_guard (
  sig      TEXT PRIMARY KEY,        -- base64url Ed25519 signature, as sent
  expires  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS replay_guard_expires ON replay_guard (expires);

-- What keys have written today, per address and, for settled ones, per key
-- (security review 2026-11-03, SR-04; src/budget.js). The tag is a
-- fingerprint of the key, or of the address's /64 (IPv4: the address) or
-- IPv6 /48, mixed with the day; never the address. Deleted by the daily
-- cleanup once the day is over. An older database gets it from
-- migrations/2026-11-04-relay-budget.sql.
CREATE TABLE IF NOT EXISTS write_budget (
  tag  TEXT PRIMARY KEY,
  day  INTEGER NOT NULL,      -- unix days (UTC)
  n    INTEGER NOT NULL
);

-- A public address for managed radars, set up for someone else (#48,
-- 2026-12-05; src/tailnet.js). One row per radar id that has asked: it is what holds
-- each id to its one key, so only rows nobody approved are ever swept.
-- An older database gets it from migrations/2026-12-05-tailnet-grants.sql.
CREATE TABLE IF NOT EXISTS tailnet_grants (
  unit         TEXT PRIMARY KEY,
  hostname     TEXT NOT NULL UNIQUE,   -- stratoscan-<6 hex of a hash of the id>
  state        TEXT NOT NULL CHECK (state IN ('waiting', 'issued', 'joined', 'erased', 'forgotten')),
  requested    INTEGER NOT NULL,       -- its first ask
  last_ask     INTEGER NOT NULL,
  approved     INTEGER,
  approved_by  TEXT,                   -- 'phone <first 8 of its id>' or 'fleet'
  issued       INTEGER,                -- the first key's time
  issues       INTEGER NOT NULL DEFAULT 0,
  key_id       TEXT,                   -- Tailscale's id for the last key; never the key
  joined       INTEGER,
  joined_name  TEXT,                   -- the name it says it got, if not the one asked for
  problem      TEXT                    -- the last thing that went wrong, for /fleet
);
CREATE INDEX IF NOT EXISTS tailnet_grants_state ON tailnet_grants (state, last_ask);

-- The maintainer's own phones, marked on /fleet: pairing one with a
-- managed radar while it is being set up approves its key.
CREATE TABLE IF NOT EXISTS owner_phones (
  phone  TEXT PRIMARY KEY,
  added  INTEGER NOT NULL
);

-- Flight times and search (docs/flight-lookups.md; src/flights.js). An older
-- database gets them from migrations/2026-12-19-flight-lookups.sql. Counters
-- only: no table here ever holds an answer from AeroDataBox, a flight
-- number, an airport or a phone id. Who may ask is owner_phones, above.
-- Units spent in each billing cycle, in totals.
CREATE TABLE IF NOT EXISTS flight_usage (
  cycle       TEXT PRIMARY KEY,          -- the cycle's first day, YYYY-MM-DD
  units       INTEGER NOT NULL,
  calls       INTEGER NOT NULL,
  refused     INTEGER NOT NULL,
  hold_until  INTEGER NOT NULL DEFAULT 0,
  remaining   INTEGER,                   -- the provider's own count, when it sends one
  updated     INTEGER NOT NULL
);
-- Each day's shares, under keyed tags only the relay can work out; deleted
-- the next day.
CREATE TABLE IF NOT EXISTS flight_spend (
  tag  TEXT NOT NULL,
  day  INTEGER NOT NULL,
  n    INTEGER NOT NULL,
  PRIMARY KEY (tag, day)
);

-- Watch alerts with the app closed (#156; src/watches.js), off unless
-- WATCH_ALERTS is set. An older database gets them from
-- migrations/2026-12-23-watch-alerts.sql.
-- A phone's watch list, signed by the phone and sealed to the one radar it
-- chose: this relay can neither read nor alter it. Kept WATCH_TTL_S from the
-- last write, whatever is in it, then never handed out and deleted within
-- the hour. Gone at once when it is withdrawn or unpaired.
CREATE TABLE IF NOT EXISTS phone_watches (
  phone      TEXT PRIMARY KEY,           -- one list per phone: another radar replaces it
  unit       TEXT NOT NULL,
  blob       TEXT NOT NULL,              -- base64url, one of eight padded sizes
  rev        INTEGER NOT NULL,           -- always rises; an alert must name the current one
  expires    INTEGER NOT NULL,
  updated    INTEGER NOT NULL,
  collected  INTEGER,                    -- when the radar first fetched this version
  -- The flights added at the radar's own screen (#212), sealed by it to this
  -- phone: always one size. An older database gets both columns from
  -- migrations/2026-12-29-radar-flights.sql.
  shown      TEXT,
  shown_rev  INTEGER                     -- always rises while the row lasts
);
CREATE INDEX IF NOT EXISTS phone_watches_unit ON phone_watches (unit);
-- Alerts sent, so a moment is sent once: an opaque key, and the alert,
-- sealed to the phone, until the phone says it has it (then NULL). After
-- WATCH_SENT_KEEP_S neither is used, and the hourly cleanup deletes both. A try Apple didn't accept leaves a row of its own,
-- counted in the hour: `key` is then 'try-' and random digits, `blob` NULL.
CREATE TABLE IF NOT EXISTS watch_sent (
  phone  TEXT NOT NULL,
  key    TEXT NOT NULL,
  at     INTEGER NOT NULL,
  blob   TEXT,
  PRIMARY KEY (phone, key)
);

-- Radars the maintainer has been told are quiet and not yet told are back
-- (src/quiet.js), off unless QUIET_ALERTS is set. last_seen is the last report
-- before it went quiet. An older database gets it from
-- migrations/2026-12-30-quiet-radars.sql.
CREATE TABLE IF NOT EXISTS quiet_units (
  unit       TEXT PRIMARY KEY,
  last_seen  INTEGER NOT NULL
);
