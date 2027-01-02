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
| Operator badge | `Delta Air Lines`, `Other operator` (a company's callsign, not an airline in the table), `Private Aircraft` | always |
| Seen before | `SEEN ×14` | when seen more than once |
| Type | `Airbus A330-200` | when known |
| Altitude · speed | `33,000 ft · 495kt` | always (`On ground`, `--` for no speed) |
| Route | `Atlanta → Lagos`, `… (unconfirmed)` in the warning color | when known |
| Owner | `WHEELS TO WINGS LLC (United States)` | private aircraft and other operators, when known |

The app's compact label setting (callsign and altitude only, until tapped) is
the phone's own. The app can also put the airline's logo in the badge ("Airline
marks" in Settings, off by default); the radar does not, as that would have
every public visitor's browser ask Google for icons.

## The map's colors

A tag's left edge and callsign, the aircraft's mark and its trail all take
its altitude color. Both sides change color at the same heights and use the
same colors in every theme (`tests/test_page_colour_key.py` holds them
together):

| Band | Color in Daylight |
|---|---|
| Ground | blue `#1d5fa8` on the radar's screen; gray in the app |
| Under 10,000 ft | `#b45f06` |
| 10,000–25,000 ft (to just under 25,000) | `#0f7a6c` |
| 25,000 ft and up | `#6b3fa0` |
| Altitude unknown | gray `#5c6b6e` |

### The key on the radar's screen

The radar's screen, a browser at home and the public page carry a color key
inside the circle at the lower left (#222). It is folded to a chip, `KEY`
and the four altitude colors, until a tap or click opens it; the page
remembers whether it was open. Open, it is headed "What the colors and marks
mean". Its rows come from `ALT_BANDS`, the same table the map's `altColor`
reads, in the theme in use. They list only what the page draws:

- the altitude bands above, and altitude unknown;
- `Ring: landing or taking off`, in the airport color;
- `Half filled, dashed trail: from the public network, not heard by this radar`, only
  while some of the network's aircraft are drawn (Settings, never on the
  public page);
- `Badge: the airline's colors`, while a tag with a badge is shown;
- `Pulsing ring: the aircraft you are following`, only while following one,
  in the follow color: the app's, no altitude's (Classic `#ff4fd8`, Daylight
  `#d4127a`, High Contrast `#f0e442`, Retro Radar white). The followed
  aircraft's ring and its tag's outline are drawn in it too;
- the shapes, every one the map draws: airliner, wide-body, business jet,
  turboprop, propeller, twin prop, helicopter, military jet, glider, balloon,
  drone, and the arrow for a kind not known; and a note that higher aircraft are
  drawn bigger (both left out on a small screen).

While a phone's flights are on the screen a row says how they are drawn: a
ring and a trail in the follow color, dashed where it is an estimate. The
radar's screen draws no other predicted paths, and no other hollow marks.

Each aircraft's mark is the drawing of its kind, the same on the radar's
screen and in the app (`shared/aircraft-outlines.json`, sizes in
`shared/aircraft-marks.json`), in its altitude's color. The kind comes from its
type code when `aircraft-marks.json` lists it, else from its type's
description, wake class and ADS-B category (`tests/fixtures/aircraft-kinds.json`).
A known airline's flight whose type says no more than "a jet, not a big one",
or nothing, is drawn as an airliner; not the charter companies'. The network's
are half filled, with an outline; a half-filled dot when its direction is not
known.


While a band of turbulence is on the dial three rows, in the app's words,
name its colors: light, moderate, and severe or thunderstorms.
The page has no metres setting, so heights are in feet. The
key sits right of the zoom, home and lock buttons, is sized by the screen,
and tags keep off it. While an aircraft is followed, the open card moves up
off its tag, blip and ring, but never with its top past the middle of the
dial; where there is no such room it folds back to the chip, and opens again
by itself when there is. It steps aside, not over, for Settings, an
aircraft's details, the empty-sky clock, setup, the keyboard and night
dimming. A tap on it never picks the aircraft under it.
Under the card of a phone's flights it is cut off at that card's foot, and
scrolls.

### The count at the top

It counts what the dial shows, each aircraft once, whether the antenna, the
network or a phone tells of it. `2 AIRCRAFT WITHIN 20 NM` are heard by this
radar's antenna; `1 NOT HEARD` is drawn but not heard, one of the network's or a
phone's flight. `ON 978` says how many of the heard came in on 978 MHz.

- Round the radar it counts everything inside the ring, also what a zoom has
  put off the dial, since the tags still name it.
- Beyond the ring (following a flight far off, `Show all`, a view moved away
  or zoomed out) it counts only what is on the dial there, as one number,
  since "not heard" says nothing there. It names no distance there either;
  the app's count is of the circle in view, and does: `9 AIRCRAFT WITHIN 50 NM`.
- A screen under 960 pixels wide has no room for the distance.

So the flights' card can have more rows than the count: it lists them
wherever they are. `NO LOCAL DATA HERE` shows only where nothing is drawn.

### Turbulence on a phone's flight

The radar sends what lies ahead of each flight with its place (`ahead`,
`cover` and `forecastAt` of `/api/watch-positions`), and the screen shows it
as the app does (`Turbulence.swift`): a wide band with an edge on the dashed
path, yellow, orange or red, the worst on top; `TURBULENCE AHEAD` beside the
key while one is on the dial; the next moderate or severe stretch as a line
in the flight's row; and the rest, with its source, in its details. A radar
that sends none of these shows nothing of it.

### The key in the app

The app's key sits at the lower left of the map, folded to the same chip. It
names the altitude bands (from `Palette.altBands`), the network's
half-filled marks, the airline badge, the follow ring, and a watched one's
ring, an estimate's dotted outline and a watched flight's dashed path only
while one is drawn on the screen. With no band of turbulence drawn, one row
says where to find it: `Turbulence ahead: only on flights you track, in the
US`. The key moves up above the words at the bottom of the screen wherever it
would be over them.

## The details

| Field | Example |
|---|---|
| Photo | planespotters.net, with its credit. With no photo of this aircraft: a picture of its type, by ICAO type code, from `shared/type-photos.json` (Wikimedia Commons, each under its own free licence), badged "Type photo" and credited "<type> · type photo, not this aircraft · Photo: <author> · <licence> · Wikimedia Commons" (a QR code of its Commons page on the kiosk). With none of its type either: a drawn outline of its kind (`shared/aircraft-outlines.json`), captioned "<type or kind> · drawing (no photo)" and named for a screen reader. The same on the radar's screen, the public page and the app (#216) |
| Callsign | in its altitude color |
| Operator badge | as on the tag |
| Type · registration | `Airbus A330-200 · N851NW` (`Unknown type` when not known) |
| Owner | `Registered to …` (private aircraft) |
| Route | as on the tag; in the app right under the callsign, as `From` and `To` (#267) |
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

`GET /api/watch-heard?prefix=a0` answers `{"now": ..., "heard": {"a00001":
1798000000, ...}}`: when the antenna last heard each aircraft whose address
starts with those two digits, for the app's list of saved
aircraft. The time is when a visit began, or now for one being heard. The app asks
for the whole block, so the question doesn't name an aircraft. Hidden aircraft
and those in a category about private people are left out, and with `flags`
`none` everybody is. The public address refuses it.

`GET /api/watch-trails?prefix=a0` answers `{"now": ..., "everyS": 45, "trails":
{"a00001": [{"flight": "XXX123", "points": [[seconds ago, lat, lon, alt], ...]},
...]}}`: where the antenna heard each of those aircraft in the last six hours
(less when the sky is very busy), for the trail of a flight the app follows. A new callsign begins a new entry;
the ground is 0 ft. It is asked by the block, leaves out the same aircraft and
is refused to the public address, as above.
