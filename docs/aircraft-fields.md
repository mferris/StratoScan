# What an aircraft shows

One aircraft is described the same way on the radar's own screen
(`index.html`) and in the app (`ios/`): the same lines on its tag, the same
fields in its details, in the same order, with the same words (#77).
`tests/test_aircraft_fields.py` reads both sides and fails if they drift.

## The tag

Beside the blip, top to bottom:

| Line | Example | When |
|---|---|---|
| Callsign, in its altitude color | `DAL54` | always |
| Operator badge | `Delta Air Lines`, `Private Aircraft` | always |
| Seen before | `SEEN ×14` | when seen more than once |
| Type | `Airbus A330-200` | when known |
| Altitude · speed | `33,000 ft · 495kt` | always (`On ground`, `--` for no speed) |
| Route | `Atlanta → Lagos`, `… (unconfirmed)` in the warning color | when known |
| Owner | `WHEELS TO WINGS LLC (United States)` | private aircraft, when known |

The app's compact label setting (callsign and altitude only, until tapped) is
the phone's own. The app also puts the airline's logo in the badge; the radar
does not, as that would have every public visitor's browser ask Google and
DuckDuckGo for icons.

## The details

| Field | Example |
|---|---|
| Photo | planespotters.net, with its credit. With no photo of this aircraft: a picture of its type, by ICAO type code, from `shared/type-photos.json` (Wikimedia Commons, each under its own free licence), badged "Type photo" and credited "<type> · type photo, not this aircraft · Photo: <author> · <licence> · Wikimedia Commons" (a QR code of its Commons page on the kiosk). With none of its type either: a drawn outline of its kind (`shared/aircraft-outlines.json`), captioned "<type or kind> · drawing (no photo)" and named for a screen reader. The same on the radar's screen, the public page and the app (#216) |
| Callsign | in its altitude color |
| Operator badge | as on the tag |
| Type · registration | `Airbus A330-200 · N851NW` (`Unknown type` when not known) |
| Owner | `Registered to …` (private aircraft) |
| Route | as on the tag |
| Altitude | `33,000 ft`, `On ground`, `—` |
| Speed | `495 kt` |
| Heading | `112°`, or `—` when none is reported |
| Vert. rate | `↑ 1200 ft/min`, `↓ 800 ft/min`, `Level` |
| Squawk | `1200` |
| Distance | `12.3 nm · 245°`; `—` in the app with neither a radar nor a location to measure from |
| Heard on | `1090 MHz`, `978 MHz (UAT)`, `978 MHz, re-sent on 1090` (heard by this radar only) |
| Notable | `US military`, `Boeing 747`, `Never seen here before`, or the plane-alert-db category and who flies it (when notable) |
| Sightings | `14` |
| Within 2 mi | `3` |
| ICAO | `ICAO A1B2C3`, last |

Notable is the strongest reason, in this order: listed in plane-alert-db, a
military operator, a rare type, first time here (once the radar has seen
2,000 aircraft). The radar works it out once (`labels.rare_reason`) for the
core feed and the phone alerts. A well-known person's name appears only on the
owner's own screens: the kiosk and the app at home read it from the radar's
`/data/notable-people.json`, which the public address refuses.

Each side's own controls are not fields: the kiosk's Follow; the app's Follow,
Compass and Find in the sky. The app also says plainly when an aircraft came
from the network (FlyItalyADSB) rather than this radar's antenna.

## Where the data comes from

The core feed (`deploy/core-feed.py`, `/api/aircraft`) carries every field the
app needs: `operator`, `type`, `reg`, `owner`, `route`, `squawk`, `vrate`,
`band`, `rare` and `sightings` (the sighting store's counts, refreshed once a
minute). The radar's page reads the sighting store and its own lists directly.

`rare` is the notable reason: `kind`, `label` and `operator`, with two more
that the watches go by. `rare.group` is which notable group the aircraft is
in (`shared/notable-groups.json`), or `null`. `rare.private` is true when it
is listed in a category about private people: it is shown, and never alerted
on or watched.

## Hidden aircraft

An operator can ask the FAA to limit its aircraft's tracking data (LADD), or
fly under a privacy address (PIA). Such an aircraft is hidden: drawn and
counted, and nothing more. It has no notable mark, raises no alert, and
can't be watched or followed.

Every aircraft in the feed carries `dbFlags`: 0, 4 (PIA), 8 (LADD) or 12
(both). A hidden one has `rare` and `notable` both `null`. The radar joins
the number from three places (`labels.hidden_flags`):

- the aircraft's own record (the relay's, for an aircraft the network
  reports);
- the tar1090 database the radar was installed with, which is as old as the
  install;
- the radar's own list of hidden addresses, which `deploy/aircraft-flags.py`
  fetches weekly from tar1090-db. Only the addresses are kept, in a file
  outside the web root.

The answer's `flags` says which of the last two the radar has: `installed`,
`weekly`, `both` or `none`. With `none` it can't tell who is hidden:
`dbFlags` is then `null` for an aircraft whose own record has none, and
notable alerts are held.

`GET /api/flags?hex=a00001,a00002` answers `{"flags": {"a00001": 8, ...},
"source": "both"}` for aircraft no longer in the feed (a screen's rewind
list), at most 50 addresses a request. The public address answers it too.
