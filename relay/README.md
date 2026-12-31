# StratoScan relay

StratoScan's one small server: a Cloudflare Worker with a D1 database. It
receives **opt-in health reports** and **events** from units,
pairs phones with units by QR code, sends push alerts and Live Activities to
those phones through Apple (APNs), and shows its maintainer (whoever runs
it) a fleet page. The design is in
[docs/ROADMAP.md](../docs/ROADMAP.md#architecture-the-relay).

**A fork runs its own relay.** If you build your own version of the radar or
the app, deploy your own relay ("Run your own relay", below) and point your
build at it: `STRATOSCAN_RELAY_URL` in `deploy/operator.conf` for the radars
(copy `deploy/operator.example.conf`), and `STRATOSCAN_RELAY_HOST` in
`ios/Config/Team.xcconfig` for the app. The source names no relay, so a radar
or an app built without them has none. To give one radar another relay, set
`STRATOSCAN_RELAY_URL` in the environment of its core, network, events, setupd
and netwatchdog services; that is used instead. Get your own
[FlyItalyADSB](https://flyitalyadsb.com) key for it too: their
[terms](https://flyitalyadsb.com/terms/) give one key to one product, so
this project's relay and key are for this project's own radars and app.

**The radar never depends on it.** A unit that can't reach the relay, or has
reporting switched off, works exactly as before.

## What it stores

For each unit:
- its public key (which is its id);
- a name the maintainer gives it;
- first and last report times;
- its software version;
- its last ~30 days of health reports (only 3 while the unit is under a
  week old): uptime, receiver health, storage wear, temperature, clock
  battery, update state, the weather layer's source and fallbacks. Only those fields are kept, about 1 KB a report
  (`cleanHeartbeat` in `src/limits.js`); anything else a report carries is
  dropped.

A unit not heard from for 30 days is forgotten by the daily cleanup,
unless the maintainer has named it, it is in a fleet, or a phone is paired
with it.

For each unit that sends **events** (roadmap 2.2; only once its owner
pairs a phone): the moments it decided a paired phone should hear about.
There are four kinds: emergency squawks, notable aircraft, low aircraft
overhead and helicopters. Each carries the aircraft's identity, type,
altitude, its distance from the unit rounded to half a nautical mile with
a compass direction, and its track (the direction it's traveling, which it
broadcasts itself). Events are kept for **48 hours** at most (500 per
unit), only long enough to deliver them. The fleet page shows how many
arrived, never what they were.

For **pairing** (roadmap 2.3): which phones are paired with which unit,
each phone's public key (its id) and the name it gave (its model, "iPhone 16 Pro", or one typed in the app),
and while a code is showing on a unit's screen, that code's SHA-256. The
code itself reaches the relay only when a phone presents it, is compared
and then discarded; it works once, and expires after 10 minutes. A wrong
guess changes nothing (the code is 128 random bits), so a stranger who
knows a unit's id can't void its code. While a code is open the relay
also keeps a fingerprint of the network block it came from (the /24 of
an IPv4 address, the /48 of an IPv6 one), to allow only a few open codes
per network; it goes with the code. A unit stops sending events when its last phone unpairs,
and the relay drops events from a unit with no phones.

For **push** (roadmap 2.1): each paired phone's APNs device token, whether
it is a development or App Store build, and which alert kinds it wants.
A token is only an address for Apple's push service. Apple tells the relay
when a token stops working, and the relay then forgets it. Each phone gets
at most 30 ordinary alerts an hour; emergencies go past that, up to 60,
except from a radar paired less than a day ago, whose emergencies and tests
are capped at 5 an hour.

For **alerts about aircraft approaching a phone** (roadmap 2.7; only for
phones whose owner turns on "Approaching me"):
- each unit's X25519 "box" key, signed by the unit's own Ed25519 key;
- each such phone's latest location for each of its units, **as an opaque
  encrypted blob**. The phone seals it to that unit's box key, after
  checking the key's signature against the unit id it scanned at pairing,
  so the relay can neither read it nor substitute a key of its own. Kept 7
  days at most, and deleted when the phone unpairs or turns the option
  off. The unit decrypts it and runs its approach prediction for that
  point; the approach event it sends back names the phone (it goes to that
  phone alone) and the aircraft, without distance or direction.

For **when an approach countdown starts** (#307): three minutes before the
pass, or once the aircraft is within a distance the phone chose.
- **Phone to relay:** the choice is one more entry in the phone's `kinds`
  list: `approach_5mi`, `approach_10mi` or `approach_20mi` (statute miles),
  none for the three minutes. Of several the smallest is kept. It is not an
  alert: a list with nothing else asks for nothing. A relay from before it
  answers 400 `unknown alert kind`, and the app sends the list again
  without it.
- **Relay to radar:** `GET /v1/unit/locations` answers
  `{"locations": [...], "approach_mi": {"<phone id>": 5}}`, with each paired
  phone that chose a distance and wants `approach` or `approach_me`. A radar
  asks every 10 minutes (every minute while a phone shares its location), so
  a new choice takes up to that long. An older radar ignores it.
- **Radar to relay:** the three-minute rule always runs, and each distance
  chosen is a rule beside it. An `approach` for the radar says which rule
  raised it, `within_mi` (0 for the three minutes), and which distances the
  radar runs, `rules` (ascending). Both or neither; one for a phone's own
  location has neither, since that phone's own choice was used.
- **Who gets it:** each phone the event of its own choice, or the
  three-minute one while its distance is not in `rules`, so a new choice
  never means silence. An event with no `within_mi`, from an older radar,
  goes to every phone that wants approaches. `approach_end` comes once, after
  the last rule's pass, whatever the phone's rule.
- **One countdown for an aircraft.** A phone with one running gets no second
  one by another rule. One to the phone's own location takes over from one to
  the radar, and the radar's start and end then leave it alone. The end of an
  approach to the radar does not go to a phone that takes only those to
  itself, nor the other way round.
- **Limits.** An approach by a rule that no phone of the radar goes by is
  dropped. Those by a distance have room of their own, 60 an hour for each
  distance the phones chose, and never use the 120 of the other events. Past
  it they are dropped and the rest of the request goes through. They are
  delivered but not stored, and count in the day's budget for the rows they
  write.

**No locations in the clear.** Reports or events carrying a latitude or
longitude field are rejected outright. No network addresses are stored
either (only the network-block fingerprint of an open pairing code, above). An event
still says roughly where its unit is ("a helicopter passed within 2
miles"), which is why events are opt-in and kept so briefly.

For **the network's aircraft** (`src/aircraft.js`, 2026-12-11): nothing
about who asked for where. `GET /v1/net/aircraft?near=LAT,LON,NM&max_age=S`
answers any signed radar or phone, paired or not, with the aircraft other
people's receivers hear. They come from
[FlyItalyADSB](https://flyitalyadsb.com) (CC BY-SA 4.0), which only the
relay asks, with one key kept as the Worker secret `FIA_API_KEY`; every
answer carries the credit to show. In short:
- **Place:** multiples of 0.5 degrees only (about 30 nautical miles), so
  the relay is never told a finer one; FlyItalyADSB is asked for a 498 km
  disc, for most views one of a fixed grid.
- **Sharing:** a disc is kept 2 minutes in Cloudflare's per-data-center
  cache, keyed by the disc alone, and fetched once however many ask.
- **Pace:** the plan's monthly and per-minute limits are read from
  FlyItalyADSB's answers. Copies may be 15 to 120 s old, longer as the
  month's use runs ahead of the month. Well ahead of it, fetches stop until
  the month catches up, first for wide views and askers that are not
  members, so heavy use makes the copies older instead of using the month
  up early. At 98% nothing more is fetched but one try an hour, which
  notices a bigger plan. A refusal is respected for as long as it asks.
- **Each minute:** 5 under FlyItalyADSB's limit, counted for a data center
  as well as it can be. Askers that are not members get 40% of that between
  them (6 a minute for an address, 8 for an IPv6 /48), and one radar with its
  phones 60%.
- **Who may cause a fetch:** radars that have reported for two days and
  their phones, up to 10,000 a day for a radar and its phones together, or
  2,000 while the month's use runs ahead (`MEMBER_BUDGET` in
  `src/budget.js`). Everyone else within a smaller day's budget
  (`FETCH_BUDGET`): 1,500 per address, 2,000 per IPv6 /48, 5,000 in all, of
  which a third to a half at once and the rest as the day goes on. Answers
  from the cache are free. What is counted is how many, under a fingerprint
  that changes daily, never where.
- **When there is nothing to give:** 503 with a Retry-After and a reason,
  `busy`, `quota` or `unconfigured`.
- **CPU** (Node on an Apple laptop, 2026-12-11; the free plan allows
  10 ms): a request that fetches takes about 2 ms for 700 aircraft (560 KB)
  and 6 ms for 2,000 (1.6 MB); one answered from the cache, 0.5 to 2 ms.

For **one aircraft** (`src/aircraft.js`, #219): `GET /v1/net/find?reg=REG`
or `?hex=HEX` (one of them) says where that aircraft is now, anywhere
FlyItalyADSB sees it, for flight search by tail number. Signed and answered
like the network's aircraft, any radar or phone, paired or not. The
registration is taken in capitals without dashes or spaces (`N-12345` is
`N12345`); the address is six hex digits. The answer is
`{"found":true,"aircraft":{...},"at":MS,"source":{...}}` with the aircraft
in the same form as above, or `{"found":false,"source":{...}}`. In short:
- **Hidden aircraft:** one on the LADD or PIA lists is answered exactly as
  one that is not in the air, and kept the same way, so a search never says
  a hidden aircraft exists.
- **Limits:** a search that causes an upstream fetch is one fetch, under the
  same hold, pace, minute and month, and counted in the day's budgets above.
  On top of that (`FIND_BUDGET` in `src/budget.js`) at most 60 such searches
  an hour for one signing key and 300 a day for one IPv4 address or IPv6
  /64, twice that for members. Past them, 503 `busy`. Keys are free to mint,
  so the address's day is the bound that holds. A search answered from the
  20 s copy is not counted. Following an aircraft once found is not bounded
  by this: the app follows it through the shared area copies
  (`/v1/net/aircraft`), as any other.
- **Privacy:** the answer, found or not, is kept 20 s in the isolate and the
  data center's cache under the search alone, never under who asked, and a
  search answered from it is free. What is counted is how many, under
  fingerprints that change hourly and daily, never what was searched;
  nothing is logged.

For **turbulence** (`src/turbulence.js`, #256): `GET /v1/net/turbulence`,
signed by any radar or phone, gives where turbulence is forecast, for the
flights a phone follows or a radar shows on its screen. It takes no place and
no flight, and everyone gets the same answer: the phone or the radar does the
matching. A radar asks about every ten minutes, only while it shows such a
flight and its health reports are on. It comes from the US National
Weather Service's [Aviation Weather Center](https://aviationweather.gov/)
(public domain, no key): moderate turbulence over the 48 states (G-AIRMET,
up to 12 hours ahead), US warnings of severe turbulence and thunderstorms
(SIGMETs, its oceans too), and pilots' reports from the last 90 minutes
(light ones apart, as `light`),
without the aircraft or the words. Each data center asks at most every ten
minutes and shares its copy. A part that can't be read is served from its
last copy for up to an hour, then named in `missing`, so that nobody ever
says "none forecast" for it. Nothing is kept about who asked.

For **the shared cache** (`src/netcache.js`, 2026-10-09): nothing per
unit. The relay keeps, in Cloudflare's per-data-center cache, for radars and
apps from before 2026-12-11 only, adsb.lol's
aircraft in 250 nm discs on a fixed world lattice (10 seconds),
and for all of them registered owners from adsbdb by aircraft address (7 days). Entries
are keyed by the thing asked for, never by who asked; a unit that has
reported for two days (at least 4 reports) and still does, or a phone paired with one, may ask, and nothing
else. Others are told 403 and ask the services themselves, as before. A disc is fetched from adsb.lol
by the unit that first finds it missing (adsb.lol rate-limits Cloudflare's
shared addresses) and handed up for the others; owners the relay fetches
itself.

Flight routes (#118) come from `POST /v1/routes` (`src/routes.js`), answered
from Virtual Radar Server's standing data (CC0). Only the relay fetches
those files, from raw.githubusercontent.com with jsDelivr as the fallback;
radars and phones never do. Route files are cached 24 h and airport files
7 days, and a file that failed on both mirrors is not asked for again for
2 minutes. Any signed radar, new or not, and any signed phone, paired or
not, may ask, with at most 100 callsigns and `LIMITS.routes` asks a minute
per asker; callsigns only, never a position. Route data is CC0, so there is
no membership rule here: that rule protects the discs radars hand up to the
shared cache, and a new radar no longer waits two days for routes. The retired
`POST /v1/net/routes` answers 503 so older radars and apps know to update.

## Flight times

`POST /v1/flights` (`src/flights.js`; the contract is
[docs/flight-lookups.md](../docs/flight-lookups.md)) looks up a flight's
airline times, the days a number flies, or the nonstop flights from one
airport to another, from AeroDataBox, for "Add a flight" and a saved
flight's times in the app. It is off until the maintainer sets a key:
without one every phone is told `unconfigured` and adds flights with the
route from VRS, as before.

- **Who may ask:** only the maintainer's own phones: a phone marked "Mine"
  under "Your phones" at `/fleet` (`owner_phones`), still paired with a
  radar, and never a radar's key. Every other phone is refused
  `not_enabled`, and the app adds flights with the route from VRS. There is
  no switch to open it to anyone else: that needs AeroDataBox's written
  permission and a change to the code. A yes is read from the database on
  every request, so "Not mine" or an unpairing stops answers at once.
- **What it asks:** four narrow questions, each built by the relay from
  checked values. Nothing about the phone reaches the flight service.
- **What it keeps:** nothing of any answer. Each question is asked, trimmed
  to what a screen shows (never a registration, an aircraft's address or a
  position), answered and forgotten: no database row, no Cache API entry, no KV value. The only
  rows are counters, as numbers: the cycle's units (`flight_usage`, 13
  months) and each day's shares under tags keyed by the secret
  (`flight_spend`, deleted the next day), cleaned up in a batch of their own.
- **What it spends:** every unit is counted before the call, against the
  plan's units for the cycle, with stops at 70% (no route search), 80%
  (only flights within about a day and a half) and 92% (nothing), a pacing
  line across the cycle, and day shares per phone.
- **Free plan, RapidAPI only.** Your own AeroDataBox account and key, on
  its free plan through RapidAPI, for non-commercial use. `ADB_GATEWAY` may
  only be `rapidapi`: AeroDataBox's API.Market listing is for businesses
  only and is refused. Never a plan that bills past its units: on the free
  plan an error in the relay's count only stops lookups early. The app
  always shows "Flight times: AeroDataBox" where the data shows, with
  "Informational only. Not for navigation or safety.", and never shows it on
  the map. Never share your key or commit it.
- **CPU:** a flight's answer is a few KB. A departures board can be large:
  one over 600 KB is not read. Measured in Node 26 on made-up boards, timing
  the whole route ask (reading the bytes, parsing, trimming every row, and
  the answer built from the body already in hand, 200 runs each): 0.5 MB took 3.9 ms
  (median; 4.6 ms for 9 in 10), 0.6 MB 4.7 ms (5.5 ms) and 0.7 MB 5.5 ms
  (6.4 ms). The limit is the largest size whose 9 in 10 stays under 6 ms,
  leaving room inside the free plan's 10 ms a request for the signature check
  and the rest. It is checked again on the real service with a real board
  before boards are used.

Setting it up: `docs/flight-lookups.md`, "Turning it on".

## Watch alerts

Alerts for the flights and aircraft a phone watches, while the app is closed
(#156, `src/watches.js`). The phone signs its watch list and seals it to one
of its radars. That radar follows the list with its own antenna, seals each
alert to the phone, and shows on its own screen the flights and aircraft the phone marked
for it. The relay can't tell which those are, or that there are any. The relay passes both along and can open neither.

**Off unless `WATCH_ALERTS` is set** under `[vars]`:

| Value | Who may use it |
|---|---|
| unset, or anything else | nobody: every path below answers 404, except a withdrawal |
| `owner` | only the maintainer's own phones (marked "Mine" at `/fleet`), still paired |
| `all` | any paired phone. Only once the radars run a version that checks for itself who paired with it (below) |

**Before `all`.** A radar never takes this relay's word that a phone is
paired. It accepts a phone's list only when the list proves that the phone
read the radar's own pairing code, or when root named the phone on the radar
([docs/watch-alerts.md](../docs/watch-alerts.md), "Which phones a radar
accepts"). The code's key for this is not sent here, and nothing here changes
for it. The radars need the version that does this; one installed before watch
alerts needs two updates. With `all` set, an older radar accepts no list but
those of phones named on it, and nothing else about it changes: the app offers
the switch, and says it waits for the radar. A radar that has this version
looks at every list left for it, so `collected` means only that it looked, not
that it took the list. An app from before this version still says "Sent to
your radar" then; the app of this version waits for the radar's own sealed
answer. So the phones need the new app too. A phone paired before its radar
had this version scans the pairing code once more, and the app asks for that
only when the radar has said so. Every radar with a paired phone now asks for
lists: every ten minutes, or two with a phone it accepts, and hourly while
the switch is off.

**What it stores**, in two tables:

- `phone_watches`: one sealed list per phone, good for **7 days** from the
  last write, whatever is in it, then deleted within the hour. The relay is never told when a watch ends. Lists
  are padded to one of eight sizes. It also holds which radar the list is
  for, when it was written and when the radar collected it. Beside it lies
  the last sealed copy of the flights and aircraft added at that radar's own screen
  (`shown`, `shown_rev`; #212), of one size, gone when the list is.
- `watch_sent`: for each alert an opaque key, so that one moment is sent
  once, and the sealed alert until the phone says it has it. After **24
  hours** neither is handed out or used, and an hourly cleanup
  deletes both. A push Apple didn't
  accept leaves only the time of the try.

So the relay does see which phone and radar use this, roughly how big a list
is, when it is written and collected, and when an alert is sent. It could
also tell which flight a phone cares about: adding one asks this relay for its
route, for areas along it and, on the maintainer's phones, for its times, all
signed by the same phone ([docs/privacy.md](../docs/privacy.md)). For a flight
on its screen that its antenna can't hear, the radar asks
`/v1/net/aircraft` about rounded areas too, which line up along the flight's
path: about 20 an hour and 120 a day at most. The push it hands Apple has the same words, priority
and lifetime every time; the app opens the sealed part on the phone. None
of this is logged.

**The paths**, all signed:

| Request | Body | Answer |
|---|---|---|
| `POST /v1/phone/watches` | `{unit, blob}` | `{ok, rev, expires}`. At most every 5 s; 503 `full` when no further list fits |
| `POST /v1/phone/watches` | `{blob: null}` | `{ok, cleared}`. Withdraws the list and the waiting alerts, and keeps the keys. Works with the switch off and with no pairing |
| `POST /v1/phone/watches/status` | `{unit, ack: [keys], shown?}`, at most 20 keys | `{allowed, have, unit, rev, expires, collected, missed: [{key, at, blob}], shown?: {rev, blob}}`: clears the acknowledged alerts, then gives the newest 10 left. With the last `shown` version the phone read (0 for none), a newer one too |
| `GET /v1/unit/watches` | | `{watches: [{phone, rev, expires, blob}]}` |
| `POST /v1/unit/watch-alert` | `{phone, rev, key, blob}` | below |
| `POST /v1/unit/shown` | `{phone, blob}`, 8,274 characters | `{ok, rev}`; 404 `off`, 400, 403 `not_paired`, or 403 `no_list`. Pushes nothing |

An alert is answered, in this order:

| Case | Answer |
|---|---|
| The switch is off | 404 `off` |
| Malformed | 400 |
| Not paired | 403 `not_paired` |
| No live list from this phone for this radar, or the phone isn't allowed | 403 `no_list` |
| `rev` is not the list's current one | 409 `list_changed` |
| The key was used in the last 24 hours | 200 `sent: false`, `repeat` |
| Over 20 an hour for the phone (5 while the pairing is under a day old), tries Apple didn't accept included, or 60 pushes of any kind | 429 `limit` |
| No push token, or Apple calls it dead | 200 `sent: false`, `no_token`; kept for the app to collect |
| Apple refused, was unreachable, or took over 6 s | 502 `apple`; the alert and its key are not kept, so it can be sent again |
| Apple accepted it | 200 `sent: true` |

The word is the answer's `reason`. Accepted is not delivered: Apple keeps
only one waiting notification per app for a phone that is offline, so the
app collects the rest when it is opened.

Unpairing from either side deletes the list, and the phone's alerts once it
has no radar left. The daily cleanup deletes what has expired. Its part runs
in a batch of its own, so tables that aren't there yet stop nothing else.

**Turning it on:** run `migrations/2026-12-23-watch-alerts.sql` and
`migrations/2026-12-29-radar-flights.sql`, deploy, then
set `WATCH_ALERTS = "owner"` and deploy again. Without the tables, every
well-formed request is answered as if the switch were off, whoever sends it
(a malformed one is still a 400). Without the second file's columns only the
flights added at a radar stay off the phones. **Turning it off:** remove the setting
and deploy.

## Quiet radars

The fleet page marks a radar "silent" after 13 hours without a health report
(two missed). With `QUIET_ALERTS = "owner"` under `[vars]`, the relay also
says so (`src/quiet.js`): a push to the maintainer's own phones (marked
"Mine" at `/fleet`) when a radar goes quiet, and one when it is back.

- Off unless set to exactly `"owner"`. No other phone can be sent these,
  whichever radar it is paired with.
- Only radars with a name on `/fleet` count.
- Checked on every scheduled run, so within an hour of the 13. Each is said
  once; several at once are one push. A push Apple didn't take is tried again
  the next hour.
- Quiet doesn't say why: the radar may be off, offline, or have health
  reports switched off.
- A phone with all alerts off in the app gets none. The app needs no change.
- It stores which radars it has said are quiet (`quiet_units`), until they
  are back. Run `migrations/2026-12-30-quiet-radars.sql` once, first.
- It can't report its own absence: with the relay down, nothing is sent.

## Fleets

A fleet is a group of radars with its own administrators (roadmap 1.13): for example, the radars one person looks after, or a club's radars.

**Making one** (the maintainer, on `/fleet` behind `FLEET_TOKEN`):
1. Use **Create fleet** to get an **invite code** and an **administrator link**. Each is shown **once**; the relay keeps only their SHA-256.
2. Send the invite code to radar owners. Send the link only to the administrator.
3. From the same section, **New invite code** replaces the code (the old one stops working), and **New administrator link** adds an administrator.

**Joining:** a radar's owner enters the invite code on the radar's setup page, under *Fleet*. The radar sends it, signed with its own key, to `POST /v1/unit/fleet`. It leaves with `POST /v1/unit/fleet/leave`, from the same card. A radar is in at most one fleet. Joining turns its health reports on, and leaving puts them back the way they were.

**Administrators:** opening the link sets an `HttpOnly`, `Secure`, `SameSite=Strict` cookie and redirects to `/f`, so the secret doesn't stay in the address bar. `/f` shows that fleet's radars only:
- name, software version, last report and health;
- the public page's views and visitors over the last 7 days.

It never shows a location (health reports carry none), phones or alerts. An administrator can remove a radar or replace the invite code.

**Storage:** three tables, `fleets`, `fleet_admins` and `fleet_members`, in `schema.sql`. An administrator's link can be replaced, by the administrator ("Replace my link" on their page) or by the maintainer: the old one stops working at once and says so when opened.

## Security model

- Each unit signs every request with its own Ed25519 key, generated on the
  unit and never copied off it. No shared secret is baked into images.
- Requests are bound to their timestamp, method, path and body. The relay
  rejects anything more than 5 minutes off or replayed. Health reports may
  come at most every 10 minutes. Events are capped at 120 an hour per unit
  and 20 per request, and every field is validated and length-limited
  before it is stored.
- An unknown key registers on first contact. The number of units heard from
  in the last 30 days is capped, so this can't grow without bound, and keys
  that go silent stop counting after a month. Enrollment (#65) is still to
  decide who may report at all.
- Every request is rate-limited per address before anything else, more
  tightly for anything that can write and for the fleet pages; signed
  changes are also limited per signing key once the signature verifies,
  before the database is touched (`src/ratelimit.js`). An IPv6 address
  counts as its /64, and writes from IPv6 are limited per /48 as well.
  Event batches are left out of the tighter per-address limit, so several
  radars behind one address (a fleet site) aren't held up. The route's own
  checks run before the replay record is written, and may read the
  database: a request that would change nothing (a wrong pairing guess,
  leaving a radar the phone isn't paired with) writes nothing at all.
  Bodies are read only up to their limit, and only after the signing
  headers look right.
- What keys write is also budgeted for the whole UTC day (`src/budget.js`).
  New keys: 250 changes per IPv4 address or IPv6 /64, 1,000 per /48.
  Everything else (`SETTLED_BUDGET`): 4,300 changes per key, 4,500 per
  address or /64, 8,000 per /48. No signed change is outside both. Counts
  are kept under fingerprints that change daily, never the address. (The
  network's aircraft have their own budget in the same table, above.) A key
  is new until its radar has two days of reports or a pairing a day old, or
  its phone has such a pairing. See the quota arithmetic below.
- Open pairing codes from new radars are capped at 8 per network block and
  500 in all (the oldest go first). A settled radar's code is never pushed
  out. A brand-new radar's code still can be, by a flood from many networks
  in the minutes before its phone pairs; enrollment (#65) is the real fix.
- Emergencies and tests from a pairing less than a day old are capped at 5
  an hour, counted for that pairing alone.
- A daily cron (`scheduled()` in `src/index.js`, `src/cleanup.js`) prunes
  replay records, expired codes, alerts past 48 hours, reports past 30
  days, yesterday's budget counts, silent keys, box keys of radars with no
  report or pairing that went a month without republishing, pairings
  neither side has used in 90 days, phones no longer paired with
  anything, and expired watch lists and alerts. An hourly one (`WATCH_CRON`
  in `src/watches.js`) deletes only those last two, so they go within the
  hour of their time. An older `wrangler.toml` needs that second trigger
  added; without it they wait for the daily one.

### D1 quota arithmetic

The free plan allows 100,000 rows written and 100,000 requests a day, for
everyone. D1 counts a row in a table, each index entry it touches, and
each row deleted later.

**Rows.** Most changes cost 5 to 9: 4 of them are the replay record, made
and later deleted. An alert is about 5, and one more for each phone paired
with the radar, or four for a phone the end of a countdown is kept for.
(Measured on a local D1, 2026-12-28.) An approach by a distance (#307) is
not stored: it writes one row, and one for each phone it goes to. A phone
past its hourly pushes gets none, and its row is not written.

What real use comes to, in changes a day (an alert is one change; a batch
to more than three phones counts for more, and so does a phone's new name
written to five or more pairings, while approaches by a distance count one
for every ten rows they write):

| Who | Changes |
|---|---|
| A radar: 4 reports, a box key, 100 alerts on a busy day | 105 |
| A radar at the relay's limit of 120 alerts an hour, all day | 2,885 |
| The same, with three phones, one on each approach distance (#307) | 3,749 |
| A phone sharing where it is, 50 moves a day, for each radar | 50 |
| Five busy radars and fifteen such phones behind one address | 1,275 |
| Twenty busy radars at one site | 2,100 |
| A radar under a flight path, 1,500 alerts sent singly to six phones | 3,000 |

The alerts and moves a day are estimates, not measurements. The 3,749 is the
2,885 and 60 events more an hour for each distance: 4,320 a day, at two rows
and so 0.2 of a change each, 864. With the 150 moves of its three phones,
one address comes to 3,899. Counting is by sampling, give or take about 200,
so the limits leave more room than that: 4,300 for a key, 4,500 for an
address.

Anyone can mint keys, so:

- From one address in a day: 250 changes from new keys, about 1,500 to
  2,500 rows, and 4,500 from every other key together, about 22,000 to
  28,000. At the very worst the two come to about 90,000. So one address
  can't use up the day's rows, but a few can. An IPv6 /48 can use
  8,000. Approaches by a distance are part of that: ten rows count as one
  change, and for a new key those of its own budget counts are included.
  What only deletes something that is there (a list or a location taken back,
  an unpairing) counts like the rest, and may go a tenth beyond each of these
  (`DELETE_ROOM`): at the very worst that makes 99,000, just inside the day's
  100,000.
- The wide budget is counted by sampling: one change in ten, picked at
  random, adds ten. Counting costs at most 0.3 of a row a change, and the
  limit holds to within a few hundred.
- At most 500 radars that reported in the last 30 days are accepted
  (`MAX_UNITS`). A minted radar becomes settled after two days of reports or
  a day-old pairing. That moves it to the wide budget, not out of both.
- Fetches of the network's aircraft by keys that are not members write two
  or three rows each, at most 15,000 a day in all. Members' are written
  once in 100: about 14 rows a day for a radar's ring, some 100 at most.
  A search for one aircraft that fetches writes two rows more, members'
  too; the month's pace keeps all fetches together to about 10,000 a day.
- Watch alerts: a list written is about four rows with its index, one when
  the radar first collects it, and an alert about four. A poll or a status
  with nothing new writes none. At most 5,000 lists are held (`MAX_WATCH_LISTS`),
  about 155 MB of the plan's 500 MB with every list at its largest. When it is
  full, an expired list makes room, and for a phone paired a day or more the
  list of one paired since. Otherwise a further phone is told 503 (`full`). A
  list that is there can always be renewed or taken back.
- What is left: someone with several addresses can still use up a day's
  rows. Enrollment (#65) or the paid plan closes that.

**Requests.** No limit in this Worker can save the daily request allowance: a
request it refuses has already been counted. Only a Cloudflare rule in front
of the Worker, or the paid plan, helps:

- A rate-limiting rule in the dashboard stops requests before they reach
  the Worker. 100,000 a day is about 11 every 10 seconds, so a looser rule
  only slows one address down, and many addresses pass any rule.
- The $5 paid plan has no daily stop. It bills past its monthly allowance,
  so set a usage alert.

**Also:**

- Phones sign the same way with their own Ed25519 key (CryptoKit on iOS),
  named in `X-FR-Phone`. A phone can only pair by presenting the code on a
  unit's screen, and can only unpair itself. A unit can list and remove its
  own phones.
- The fleet page requires HTTP Basic auth against the `FLEET_TOKEN` secret.
  With no secret set, the page doesn't exist at all. Its forms refuse
  cross-site posts.
- Managed radars' public addresses (#48, `src/tailnet.js`): a managed radar
  is one set up for someone else, from an image built for that. It
  asks `POST /v1/unit/tailnet` for a one-time, pre-authorized `tag:stratoscan` key to the maintainer's tailnet. Its flag
  only asks; the relay hands a key out only when one of the maintainer's
  phones (marked on `/fleet`) paired with it from half an hour before its
  first ask to a day after, or the maintainer approved it on `/fleet`. At
  most two keys per radar id, within an hour of the first, none after it
  reports it joined, ten keys a day in all; **Allow again** on `/fleet`
  gives a radar that never joined two more. The OAuth client's secret is a Worker secret scoped to
  creating such keys; with it unset, every radar is told "off". Steps in
  `docs/managed-radars.md`.

## Run your own relay

You need:
- a Cloudflare account (the free plan is enough to start), and Node with npm;
- for alerts on phones, an Apple Developer account with an APNs auth key, and
  your own build of the app;
- optionally, a domain on Cloudflare. Without one, take the `routes` line out
  of `wrangler.toml` and the relay answers on its workers.dev address.

First copy `wrangler.example.toml` to `wrangler.toml` (git ignores it) and
fill in your own values; the comments in it say what each one is. Then, once:

```bash
cd relay
npm install
npx wrangler login                                  # opens a browser
npx wrangler d1 create stratoscan-relay             # copy the id into wrangler.toml
npm run db:init                                     # applies schema.sql
npx wrangler secret put FLEET_TOKEN                 # choose a long random password
npx wrangler secret put APNS_KEY < AuthKey_XXXX.p8  # the APNs auth key from developer.apple.com
                                                    # (key id, team id and app id go in wrangler.toml [vars])
# optional, for managed radars' public addresses (#48; docs/managed-radars.md):
# npx wrangler secret put TS_OAUTH_CLIENT_ID
# npx wrangler secret put TS_OAUTH_CLIENT_SECRET
# optional, for the network's aircraft (your own key from flyitalyadsb.com):
# npx wrangler secret put FIA_API_KEY
# optional, for flight times (your own AeroDataBox key; docs/flight-lookups.md):
# npx wrangler d1 execute stratoscan-relay --remote --file=migrations/2026-12-19-flight-lookups.sql
# npx wrangler secret put ADB_API_KEY
# optional, for alerts about quiet radars ("Quiet radars", above; the setting is QUIET_ALERTS in wrangler.toml [vars]):
# npx wrangler d1 execute stratoscan-relay --remote --file=migrations/2026-12-30-quiet-radars.sql
# optional, for watch alerts ("Watch alerts", above; the setting is WATCH_ALERTS in wrangler.toml [vars]):
# npx wrangler d1 execute stratoscan-relay --remote --file=migrations/2026-12-23-watch-alerts.sql
# npx wrangler d1 execute stratoscan-relay --remote --file=migrations/2026-12-29-radar-flights.sql
npm run deploy                                      # serves the custom domain in wrangler.toml (and https://stratoscan-relay.<you>.workers.dev)
```

After a change to `schema.sql` (new tables only, never altered ones), run
`npm run db:init` again before `npm run deploy`. It is safe to repeat.
A change to an existing table comes as a file in `migrations/`, run once
on your database before deploying the Worker that needs it; each file
says how. If your login may not use `wrangler d1 execute --file` (it needs an
API permission of its own), run each statement with `--command` instead.
`schema.sql` already includes every migration, so a new database
needs none of them (and `db:init` fails on an older database until its
migrations have run).

`wrangler.example.toml` has the two cleanup cron triggers and the four
rate-limit bindings (`RL_IP`, `RL_STRICT`, `RL_KEY`, `RL_NET`); copy both sections
into your `wrangler.toml`. Without the bindings the same limits are
counted in memory per machine. Also add a rate-limiting rule for the
relay's domain in the Cloudflare dashboard (for example 120 requests per
10 seconds per address, tighter on `/fleet*` and `/f/*`): a request the
Worker refuses still counts toward the daily quota ("Requests", above, says
how far a rule helps). The rule covers your own domain only. With
`workers_dev = true` the Worker also answers on its workers.dev address,
which no such rule covers: set it to `false` if nothing uses that address.

Then put that address in `deploy/operator.conf` (`STRATOSCAN_RELAY_URL`, above)
and cut a release, or run the installer on the radar; units that have opted in start reporting within a few minutes. The
fleet page is at `/fleet`. To move radars that already have a relay, cut the
release with `--new-relay`, and keep the old address answering until every
radar has the release and has restarted.

The free Cloudflare plan covers about 25 to 35 radars and their phones ("Scale
test", below).

## Scale test

`node scale-test.mjs [radars] [phones per radar]` runs a simulated day for a
fleet against the real Worker code and SQL (the D1 stand-in from `test/`),
and prints requests, statements, rows and the worst status. Measured
2026-10-04: a radar with one phone sharing its location costs about 1,750
relay requests a day (1,440 of them location polls, every minute); one with
none sharing about 175. Five radars and fifteen phones: 8,835 requests and
19,205 D1 statements a day, every one answered 200. A hundred radars:
175,308 a day, which is past the Workers free plan's 100,000.

It leaves out what came later. Worked out, not measured, for a radar a day:

| Asked for | Requests a day |
|---|---|
| The simulated day, one phone sharing its location | 1,750 |
| Lists, with `WATCH_ALERTS = "all"` and a phone paired | 144 (every 10 minutes); 720 (every 2) with a phone it accepts |
| Areas for flights on its screen | 120 at most |
| **With all of these** | **about 2,600** |
| The network's aircraft around it, with health reports on and a page open all day | up to 1,440 more, about 4,000 in all |

So the free plan's 100,000 requests fit about 38 such radars, or 25 when all of
them also show the network's aircraft all day. With no phone sharing its
location a radar comes to about 1,000, or 2,500 with those aircraft. What the
phones ask while the app is open comes on top. A larger fleet needs the $5 paid plan.

## Test

```bash
npm test
```

The tests run the Worker and its real SQL (Node's built-in SQLite behind a
D1 stand-in). They include a request signed by the Python unit client, so
the two sides can't silently drift apart.
