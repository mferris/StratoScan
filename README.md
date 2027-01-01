<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/logo-on-dark.svg">
    <img src="assets/brand/logo-on-light.svg" alt="StratoScan" width="420">
  </picture>
</p>

# StratoScan

A live ADS-B flight radar on a round display, built on a
Raspberry Pi and a cheap SDR dongle — no subscription and no API keys on the
radar. It needs nothing but its own receiver and a browser; an optional iPhone
app brings it to your pocket.

![The StratoScan radar display](docs/screenshots/kiosk.png)

<sub>Map: OpenFreeMap © OpenMapTiles, data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright).</sub>

To build one, start with [Getting started](#getting-started) and the
[parts list](docs/SHOPPING.md). To run the whole thing yourself, phone alerts
included, see [Running your own version](#running-your-own-version). Plans and
design decisions are in [docs/ROADMAP.md](docs/ROADMAP.md), tracked as
[issues](https://github.com/mferris/StratoScan/issues).

| Part | What it is |
|---|---|
| The radar | A Raspberry Pi with an ADS-B receiver and a round display. Works on its own; updates itself from signed releases |
| The apps | iPhone, iPad and Apple Watch, optional. They also work without a radar |
| The relay | A Cloudflare Worker with a D1 database, optional. Pairs phones, sends alerts, and fetches routes and the public network's aircraft |
| The factory image | A ready-to-flash SD card image, built by a GitHub workflow |
| The cases | Printable OpenSCAD designs: Retro and Kitten, each with or without dials |

## What it does

Point an RTL-SDR dongle and a small antenna at the sky, and StratoScan turns
whatever ADS-B traffic it hears into a live circular radar display: bearing,
range, altitude, speed, heading, airline, aircraft type, route, and (when
available) a real photo of the airframe. It's designed to run unattended,
full-screen, on a small round touch panel — on a wall, or in the printed desk
cradle — but it's also just a web page, so it runs fine in a normal browser
too.

- **Live tracking** — polls a local [`readsb`](https://github.com/wiedehopf/readsb)
  instance every second; altitude-coded blips, smooth interpolation between
  polls, a "NO SIGNAL" banner on connection loss
- **Touch** — drag the picture anywhere; zoom with a pinch, the + and − buttons
  beside the dial, or a wheel, double-click or the + − 0 keys on a laptop,
  from about 2 nm across the dial to the whole world; the lock beside them keeps
  a view, and FOLLOW on an aircraft's details keeps it in the middle, zoomed in.
  Beyond the ring, where the antenna's picture ends, the network's aircraft
  appear round the middle of the view, out to about 500 nm (a wide view is
  a grid of up to nine circles). The radar asks the StratoScan relay for
  them, and only for its own screens and the owner's app at home: the
  radar's public address shows the antenna's aircraft and nothing else. The map
  follows, the sweep turns about the radar out to its 20 nm ring, and after 45
  seconds without a touch the view comes home by itself. The antenna's
  picture ends at its ring, and the display says so when you look past it
- **Flights and aircraft, on the radar and its phones** — tap an aircraft for
  "Follow on map", "Track this flight" or "Alert me when it's near". What is
  saved on a phone shows on its own radar, and what is saved at the radar shows
  on the phones that have it as their radar, where the relay allows it; never
  one phone's on another. The flights a phone tracks and shows on this radar
  appear on its screen as they do in the app: a row each with when it lands, a
  tap to follow one anywhere in the world, and "Show all" to fit them all in.
  An estimated place or path is dashed, and turbulence ahead is a colored band
  on it, as in the app. Only the radar's own screen shows them,
  never its public page or another browser
- **Airline & route lookup** — badges each flight with its airline and shows
  its route where one's known, including multi-stop regional rotations: the
  airport codes on the map ("ATL → RDU"), the cities with them in the
  details ("Atlanta (ATL) → Raleigh/Durham (RDU)")
- **Aircraft type & photo** — human-readable type names ("Bombardier Regional
  Jet CRJ-900") and a real photo when one exists, falling back to a
  photo of the type (marked as the type, with its licence and credit), and
  then to a drawing of its kind
- **Background map** — real terrain and roads, and runway outlines from the
  radar's own table, darkened and centered on the receiver, with NOAA's
  quality-controlled weather radar under the aircraft in the US: rain and snow
  only, no clutter (looked at every 5 minutes; the Iowa Environmental
  Mesonet's radar stands in while NOAA is down)
- **Approach visualization** — a real density heatmap of your home airport,
  built from actually observed landings over time rather than a canned
  flight-path overlay — busier stretches of the corridor read as more
  visually distinct than lightly-used ones, and it keeps sharpening the
  longer the receiver runs
- **Altitude-scaled blips** — a blip grows with altitude, from 0.68x on the
  ground to 1.30x at cruise, so height reads at a glance alongside the
  existing altitude color. Deliberately not perspective: a higher aircraft
  is further away and would be smaller if this were about distance
- **Sighting counts** — every aircraft tracks how many distinct times this
  receiver has picked it up, and how many of those came within the
  nearby-alert radius; shown as a "SEEN ×N" badge once it's more than one,
  and as fields in the detail panel always
- **Registered-owner lookup** — for aircraft confirmed private (a real
  callsign, just not an airline one), the detail panel on the radar's own
  screens shows who the plane is registered to, from adsbdb
- **Nearby-aircraft alert** — auto-pops flight details (with a chime) for
  anything passing within 2 miles of the receiver
- **Rare aircraft alert** — a chime and an auto-popped panel for something
  worth walking outside for: an airframe on a military/government ICAO
  address, or an unusual type (747, A380, C-17, warbirds). Once the receiver
  has met enough traffic to know what normal looks like locally, it also
  flags aircraft it has never seen before
- **Emergency squawk alert** — an unmistakable alert (distinct chime + a red
  auto-popped panel) for 7500 (hijack), 7600 (radio failure), or 7700
  (general emergency)
- **Landing/takeoff highlight** — a bright green ring around the blip and
  label of anything currently landing or departing at your home airport, plus
  an optional quiet chime
- **Volume, mute, and a choice of alert sound** — every chime above goes
  through one master gain, adjustable up to 300% (with a limiter, so louder
  never means distorted) plus mute, and can play the original synth tones or
  real CC0-licensed recordings: cat sounds for a kitten-cased unit, or a real
  airline cabin chime for anyone — see `sounds/*/CREDITS.md` for what was
  recorded and how
- **Night dimming** — the display darkens between sunset and sunrise,
  computed from the receiver's own coordinates so it tracks the seasons
  without any configuration; alerts can optionally undim it
- **Screensaver** — the panel genuinely powers off after a configurable idle
  period (see [`deploy/`](deploy/)) and wakes on touch, or on an alert if
  you've enabled that
- **Settings menu** — a gear icon opens a menu grouped into short screens
  (Alerts, Map overlays, Display, Statistics, Phone & Watch, Device setup) rather than one
  long list; every setting is one tap from the top, and the panel scrolls by
  dragging anywhere on it. Choices persist per-device
- **Configurable home airport** — 3,269 airports worldwide are bundled, so
  a radar can be moved and re-pointed at a different field. The
  landing highlight, approach heatmap and ATC link all follow it
- **Set up entirely from the touchscreen** — WiFi (with an on-screen
  keyboard), receiver location, home airport, remote access and a factory
  reset, all without a phone or a shell. This is also the recovery path if
  the admin password is ever forgotten
- **First-run provisioning for a device you did not configure** — a unit with
  no known network raises its own `StratoScan-Setup` WiFi and displays what
  to join, what address to open and a claim code. A captive portal makes the
  setup page open automatically on a phone
- **Connectivity status** — a pill at the bottom of the display says whether
  the radar is actually working: online, on a network that is not reaching
  the internet, running its own setup WiFi, or receiving no aircraft data.
  On the device it reports what NetworkManager concludes about the
  connection, and a touch on it opens Device setup, where WiFi is; viewed
  remotely it falls back to whether data is still flowing
- **Restart from the screen** — a Restart row under Device setup, so a stuck
  unit does not need someone to find and pull the plug
- **Frozen-display watchdog** — the radar reports each painted frame to a
  local endpoint, and the device restarts the kiosk if the panel is powered
  on but nothing has been drawn for two and a half minutes. Chromium can
  lose its GPU context and stop painting while the page stays alive by every
  other measure, which otherwise leaves a stale radar on screen until
  somebody walks up to it. A blanked screen is not a fault: the watchdog
  checks the panel's real power state first
- **Statistics** — a Settings section that reads the accumulated flight
  history back: how many distinct aircraft have been heard and how many
  separate passes they made, how many came within two miles, and how much
  of it the antenna heard versus only saw through the network comparison.
  Broken down by operator (commercial / private / military — military
  recognized from the address block, so a military aircraft flying a
  civil-looking callsign still counts) and by airframe (heavy jets, jets,
  propeller, helicopters), using the same type database that decides each
  blip's shape. Plus all-time records — farthest contact, closest approach,
  highest, fastest — the busiest hour of the day and the busiest day of the
  week, and the most frequent visitors. The receiver scorecard lives here too
- **Network comparison** (on by default, and switchable off; needs health
  reports on) — outlines the aircraft a public
  ADS-B network can see in your ring that your antenna did not hear, and
  keeps a scorecard of how you compare: overall coverage, which altitude
  bands and which bearings you are blind in, and position freshness against
  the network's. They are tracked, not just plotted: each keeps its identity
  between polls, is dead-reckoned forward from its last fix, and draws a
  dashed trail. Tap one to see what the network knows about it, clearly
  marked as reported rather than received. Missing mostly low aircraft is the
  signature of a blocked horizon rather than a deaf receiver
- **Touch detail panel** — tap any aircraft for registration, squawk, vertical
  rate, and more
- **"What was that?"** — a rewind button lists the closest passes of the last
  hour and draws the chosen aircraft's track back onto the radar
- **Notable aircraft** — air ambulances, police, military and historic
  aircraft are labeled from [plane-alert-db](https://github.com/sdr-enthusiasts/plane-alert-db),
  refreshed weekly on each unit. Labels are neutral, and private owners'
  names are never shown
- **Empty-sky screen** — after 30 seconds with nothing overhead, a clock,
  the current weather and today's tally
- **Spoken announcements** (off by default) — a local
  [Piper](https://github.com/OHF-voice/piper1-gpl) voice names what is
  passing, generated on the unit with no cloud speech service
- **Year in review** — per-year counts of what the receiver heard
- **FlightAware feeding** (opt-in) — a setup-page card installs PiAware to
  share this receiver's data with FlightAware; it says plainly that the
  antenna's exact location is shared

### The iPhone app

A native SwiftUI app and widget ([`ios/`](ios/)), paired with a radar by
scanning a QR code on its screen:

- **The same radar in your pocket** — live aircraft, tap for details, and
  a label mode that keeps the map readable on a small screen
- **Alerts wherever you are** — emergency squawks, notable aircraft, low
  aircraft overhead and helicopters, pushed through the relay. Choose which
  kinds you want
- **Live Activity** (opt-in) — when the radar predicts a close pass (within
  2 miles in the next 3 minutes), a countdown appears on the lock screen and
  in the Dynamic Island, and closes itself after the pass. It can start by
  distance instead: within 5, 10 or 20 miles. While the app is open, a card
  under its top bar counts down too, until the aircraft is overhead
- **Home-screen and lock-screen widget** — how many aircraft are overhead and
  the nearest few; a radar widget for StandBy
- **Every aircraft, not just the ones the antenna hears** — the aircraft a
  public network (FlyItalyADSB, through the relay) reports are drawn
  half-filled with an outline,
  with a "not heard" count; one switch covers everything the network adds
- **The whole screen, anywhere** — the map fills the screen, with the radar's
  ring a line on it. Pinch from about a mile out to a continent, drag
  anywhere in the world: inside the ring the aircraft are your radar's,
  beyond it the network's around wherever you look. Away from your radar
  the view centers on you by itself. Follow an aircraft, or center on yourself
- **Trails** — where each aircraft has been, fading with age, as on the radar
- **Airline marks** (off by default) — an airline's logo beside its name on
  labels, in the details and on its alerts, so a commercial flight reads at a
  glance (fetched through Google's icon service when first seen; none ships
  in the app)
- **Alerts that read** — "Boeing 737-800 · Raleigh → Boston · Delta · 1,200 ft
  · 2 mi NE", the callsign last; tap one and the app opens on that aircraft
- **Compass** — turn and the needle points at an aircraft, with which way it's
  coming from and going
- **Sky view** — hold the phone up and each aircraft's label sits where it is
  in the sky; tap one for its details. Away from home, or with no radar, it
  shows the aircraft around you (with the public network on; see [privacy](docs/privacy.md))
- **Logbook** — what your radar has seen: today, all-time totals, records
  (farthest, closest, highest, fastest), what flies over, when, and the
  regulars
- **Sky view tracks and Find in the sky** — each aircraft's path drawn
  across the sky; from any aircraft on the radar, a big arrow guides you to
  it in the camera view
- **Approaching you** (opt-in) — alerts for aircraft about to pass over
  where *you* are, not just the radar; your location is end-to-end
  encrypted to your own radar
- **Weather and themes** — NOAA's rain and snow radar on the map in the US, and the
  radar's four color themes (Daylight by default)
- **iPad** — a big radar with details alongside, and a wall mode that
  keeps the screen on, at the iPad's own brightness
- **No radar yet?** — see live aircraft around you from the public
  network, on the map and in Sky view, or play the demo; the app
  says what a radar adds (its own antenna, alerts, the logbook, widgets)
- **Home and away** — on your WiFi the app talks to the radar directly; away
  from home it switches to the radar's public HTTPS page by itself. The away
  address is learned from the radar
- **Demo mode** — a few minutes of recorded traffic, so the app can be
  tried without a radar

## How it works

```
[Antenna] → [RTL-SDR dongle] → [readsb] → aircraft.json (local)
[978 MHz antenna] → [second radio] → [dump978] ─┘  (US units; UAT aircraft join the same list)
                                                 │
                                                 ▼
                                   [StratoScan: fetch + render]
                                                 │
                                                 ▼
                              [Chromium kiosk, full-screen] → [round display]

 Optional, for the phone app:

 [events.py on the unit] ──signed──▶ [relay: Cloudflare Worker + D1] ──APNs──▶ [iPhone]
        (what's worth an alert)        (pairing, push, fleet health)     (alerts, Live Activity)
```

The **relay** ([`relay/`](relay/)) is the only server StratoScan uses. Units send it
signed events and health reports (asked at first setup, on pre-selected;
on from setup on a radar built as managed, see [docs/privacy.md](docs/privacy.md)); it pairs phones with units and holds
Apple's push key, so no unit ever carries a secret that can act for the whole
fleet; and it is the one cache through which reporting radars get the public
network's aircraft and owners (see *Data sources*). The radar never
depends on it: a unit that cannot reach the relay works exactly as before.
What it stores, and for how long, is in [relay/README.md](relay/README.md).

`readsb` decodes raw ADS-B signals and writes `aircraft.json` to disk.
`index.html` is a single self-contained page — plain HTML/CSS/JS, Canvas for
the radar itself, [MapLibre GL JS](https://maplibre.org/) for the background
map — that polls that file and renders everything. No build step, no
framework, no server-side code beyond a couple of tiny same-origin proxies
(see [`deploy/`](deploy/)) for things browsers can't do directly, like
setting a custom User-Agent.

## Getting started

**Hardware and receiver setup** (Pi, RTL-SDR dongle, antenna, `readsb`
installation) is covered in [`docs/project-spec.md`](docs/project-spec.md),
including a suggested two-wave purchase plan so you can confirm reception
before buying a display.

One thing worth doing before you chase any reception problem: install
[`deploy/blacklist-rtlsdr.conf`](deploy/blacklist-rtlsdr.conf) to
`/etc/modprobe.d/`. The RTL2832U is sold as a TV tuner, so without it the
kernel's DVB-T driver claims the dongle on every plug and fights readsb for
it, producing `error -71` and constant disconnects.

**Running the web app locally**, against a receiver on your network:

```bash
python3 dev-server.py
```

Then open `http://localhost:8000/index.html`. `dev-server.py` proxies
`/tar1090/*` requests to your receiver so the page can be tested with the
exact same relative paths it uses once deployed — edit `PI_HOST` at the top
of the file to point at your own receiver. It's dev-only and isn't part of
the deployed app.

**Deploying as a kiosk**: `index.html` is a static file — copy it to your
receiver's web server docroot (same origin as `readsb`'s own web UI, to avoid
CORS). [`deploy/`](deploy/) has a systemd unit for launching Chromium in
kiosk mode on boot, plus small same-origin services: aircraft photos, the
shared approach-track store, the shared sighting-count store, the display-wake
endpoint, the optional network-comparison proxy, and (only relevant if you
expose the page to the public internet,
e.g. via Tailscale Funnel) a filtering gateway that rounds the receiver's
exact coordinates before they leave your network — see
[Security](#security) below.

**Device setup (optional)**: everything above works on a receiver you
configured yourself. If you want a unit someone *else* can set up, install
the setup server:

```bash
sudo sh deploy/install-setup-server.sh
```

That adds a web setup page at `http://<device>/setup`, the same screens on the
radar's own touchscreen, and the pieces that make a device with no network
recoverable. The installer refuses to finish unless it can prove the public
gateway is refusing `/setup`, since that page accepts a WiFi password and a
Tailscale auth key.

How a fresh unit behaves:

1. It finds no known WiFi, so after ~45s it raises `StratoScan-Setup`
2. Its screen shows that network's name and password, the address to open,
   and an 8-character claim code
3. A phone joining that network gets the setup page automatically, via the
   captive portal
4. WiFi, receiver location, home airport and an admin password are set; the
   setup screen disappears

The same things can be done on the touchscreen instead, which is the only
route if the admin password is ever forgotten. **Erase everything** clears the
WiFi, the Tailscale identity, the password, the coordinates *and* the
accumulated flight history and approach heatmap — the last two are a record of
what flew over the previous owner's house — then raises the hotspot so the
next person can claim it.

Two services run as `systemctl --user` rather than system units (the
screensaver and display-wake endpoint) because they need the graphical
session's `WAYLAND_DISPLAY`. The `stratoscan-netwatchdog` service (its own two-minute loop) rolls back any
unconfirmed network change at boot and raises the hotspot when there is no
usable connection — so a mistyped WiFi password reverts itself rather than
stranding the device.

**The 4am restart, and why it is a workaround.** Chromium on this platform
leaks unlinked `/dev/shm` mappings at roughly 200–300 MB/h of daytime
rendering. Left alone it fills the 4GB tmpfs in five to twelve hours, GPU
allocations start failing with `TransferBuffer::Initialize() failed`, and the
panel freezes on a stale frame — twice in one 34-hour test.
`stratoscan-kiosk-restart.timer` restarts the kiosk at 04:00, when the panel
is already blanked and the sky is empty, returning `/dev/shm` from ~2GB to
~200MB. The frozen-display watchdog in `wake-listener.py` stays as the
backstop.

A second timer, `stratoscan-shmguard`, closes the gap the daily restart
leaves: it samples every five minutes and acts on the measurement rather than
the clock. **It reloads the page before it restarts the browser.** Tearing
down the document releases a third to a half of the accumulated shared memory
(151MB → 72MB and 124MB → 79MB, measured) without killing Chromium — no black
screen, no risk of coming back windowed — and the restart is kept as the
escalation for when a reload is not enough. The marks differ because a restart is only free when nobody
is looking: at **600MB it restarts while the panel is blanked**, so most
restarts happen invisibly, and at **1400MB it restarts regardless**, which is
the one that actually prevents the freeze. On a Pi with 4 GB they are 350MB
and 800MB. It measures both `/dev/shm` usage
and the sum of Chromium's renderer shm mappings and acts on whichever is
larger, because the two diverge: `/etc/chromium.d/dev-shm` adds
`--disable-dev-shm-usage` when `/dev/shm` has under 3.8GB free at launch, so
after one bad day Chromium moves its backing to `/tmp` and the `df` number
stops tracking the leak. On a 4 GB Pi that is always so. Restarts are rate-limited to one per 30 minutes — if
something other than the leak fills the arena, a guard that restarts forever
is worse than the freeze it was written to prevent. The 04:00 restart runs
through the same script (with `SHMGUARD_FORCE=1`) so both share that one rate
limit.

**Chromium must not be restarted while the panel is blanked.** It comes up
windowed — tab bar, address bar, desktop wallpaper — even with `--kiosk` on
its command line, because it cannot take an output that is off and does not
retry when the output returns. Reproduced both ways on the device: panel off
gives a windowed browser every time, panel on gives fullscreen every time.
This mattered most for the 04:00 restart, which by design runs when the
screensaver has blanked the panel, so it would have left the display windowed
every morning. The guard now wakes the panel, restarts, waits for Chromium to
take the display, and only then puts the panel back as it found it.

It also **repairs a windowed browser however it happens**, not just when the
guard itself caused it — that is a failure an owner would simply live
with. Every run it grabs the screen and measures the top-left corner:
fullscreen reads 0 on this panel, windowed reads 232, so the threshold sits
at 60 with a wide margin. Verified by breaking it deliberately and watching
the guard put it back.

**A reload cannot be delivered while the panel is blanked**, and that took
two wrong diagnoses to see. The instruction rides the paint heartbeat, and
`reportPainted()` is driven by `requestAnimationFrame` — with nothing being
composited there are no frames, so the page never posts `/wake/alive` and
never collects the flag. Six attempts told the story cleanly: five with the
panel off freed 0MB each, with the listener logging no delivery at all, while
the one with the panel on freed **597MB of 700MB**.

The apparent pattern before that — "reloads stop working above ~600MB" — was
an artifact: every failed attempt happened to be panel-off. Memory level was
never the variable.

So the guard reloads only when the panel is on (at 700MB), and when the panel
is off it restarts outright at 600MB, which is invisible precisely because
the panel is off. A restart at 1400MB remains the backstop with the panel on.
On a Pi with 4 GB these are 400, 350 and 800MB.

The reload is requested without any control channel of its own. The page
already POSTs `/wake/alive` every 20 seconds as the frozen-display heartbeat;
the guard drops a file in `$XDG_RUNTIME_DIR`, and the listener answers that
next heartbeat with `{"reload":1}` instead of `204`. So there is no debug
port, no key-injection helper and no new listener: only a local process
running as the kiosk user can ask for a reload. Nothing is lost by reloading —
sightings, statistics and the approach heatmap all live in the server-side
stores — beyond trails and ghost tracks, which rebuild within a sweep.

It is a workaround and not a fix, because the cause is not in this codebase:
a blank page leaks the same way, the mappings are invisible to Chromium's own
`memory-infra` accounting, and a critical memory-pressure signal reclaims
none of them. Removing the map, the weather overlays and the canvas render
loop each failed to stop it. One caveat worth keeping in view: the observed
time-to-freeze was as short as 5.2 hours, so a single daily restart is not
guaranteed to cover a long, busy day on its own.

**The enclosure**: [`enclosure/`](enclosure/) has two printable cases for the
same hardware — the original ship's-instrument look, and one shaped like a
sitting cat with the round display as its face, printed in two colors. The
instrument case also comes [with dials](enclosure/Retro%20Radar%20with%20Dials/):
a control arc carrying a RANGE dial, a SCREEN button and a STATUS lamp; and
the cat [wears the same three controls](enclosure/Kitten%20with%20Dials/) in
a collar under its chin. Both are parametric OpenSCAD,
everything deriving from the measured values at the top of each file. Each
folder's README covers how to export the parts, the interference checks, and
the dimensional mistakes that are easy to repeat.

**iOS app**: `ios/` is an [XcodeGen](https://github.com/yonaskolb/XcodeGen)
project (app plus widget extension, iOS 17.2 or later). Run `xcodegen generate`
inside `ios/` if you change `project.yml`, then open `StratoScan.xcodeproj` in
Xcode. To build your own, set your signing team, bundle id and App Group in
`project.yml`. On the radar, open Settings › Phone & Watch to show a pairing
code, then scan it from the app. Push alerts need your own relay and an APNs
key (see [relay/README.md](relay/README.md)); without them the app still
shows the live radar.

**Relay**: a Cloudflare Worker that fits the free plan. From `relay/`: copy
`wrangler.example.toml` to `wrangler.toml` and fill in your own values, then
`npm test`, then `npm run db:init && npx wrangler deploy`. Apple's `.p8` key
goes in with `wrangler secret put APNS_KEY`, never into the repo.

## Running your own version

A fork is welcome. This repository is the source code only: it names no relay
and no release key, so a build from it uses nobody else's services and takes
nobody else's updates. Bring your own.

For the radars, copy `deploy/operator.example.conf` to `deploy/operator.conf`,
which git ignores, and put your relay's address and your public signing key in
it. `scripts/release.sh`, the installer and `image/build.sh` read it there.
When the installer runs without that file, a radar that already has a relay
and a key keeps them, and a new radar has none: it shows what its antenna
hears and takes no updates.

- **Relay.** Run your own ([relay/README.md](relay/README.md)) and point both
  halves at it. The app takes its address from `STRATOSCAN_RELAY_HOST` in
  `ios/Config/Team.xcconfig`, the host name only, such as `relay.example.com`.
  Radars take theirs from `STRATOSCAN_RELAY_URL` in `deploy/operator.conf`,
  such as `https://relay.example.com`: the installer and each release write it
  into the radar's `heartbeat.py`. Without a relay there are no phone alerts,
  routes or network aircraft.
- **FlyItalyADSB key.** Get your own from [flyitalyadsb.com](https://flyitalyadsb.com):
  a key is for one product. Without one, only what the antenna hears shows.
- **Signing key.** Make your own (`ssh-keygen -t ed25519 -f
  ~/.ssh/stratoscan-signing`, with a passphrase) and put the line of its
  `.pub` file in `deploy/operator.conf` as `STRATOSCAN_SIGNER`. Set `REPO` in
  `deploy/ota.py` to your repository, where your radars look for releases.
- **Factory image.** The workflow takes the same two values from the
  repository secrets `STRATOSCAN_RELAY_URL` and `STRATOSCAN_SIGNERS` (one
  public key a line). Without them the image builds with a warning, has no
  relay and takes no updates, and can't be published.
- **Apple.** Your own team, bundle ID, App Group and push key.
- **Name and icon.** Your own ([assets/brand/LICENSE](assets/brand/LICENSE)).
- **Terms.** Each data source has its own:
  [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Project structure

```
index.html      the whole web app — single file, no build step
dev-server.py   local-only dev proxy (not deployed)
deploy/         systemd units, same-origin services, events, pairing and the setup server
docs/           roadmap, spec, privacy policy, managed radars, screenshots
enclosure/      parametric OpenSCAD source for the printed cases (two designs)
tests/          regression tests for the security-critical paths
vendor/         vendored MapLibre GL JS (self-hosted, no CDN dependency)
sounds/         CC0 audio for the alert sound themes (see sounds/*/CREDITS.md)
ios/            native SwiftUI app, widget and Live Activity
relay/          Cloudflare Worker: pairing, push, fleet health
scripts/        signed release script
image/          factory SD-card image build (run in CI)
```

See [CHANGELOG.md](CHANGELOG.md) for release notes.

## Data sources

Radars and phones use only sources that are free and need no key, like
[tar1090](https://github.com/wiedehopf/tar1090) (GPL-2.0-or-later; it inspired
several of these choices, but no code is shared). The relay needs a key for
two, FlyItalyADSB and AeroDataBox, both optional:

- **[readsb](https://github.com/wiedehopf/readsb)** — ADS-B decoding
- **[dump978](https://github.com/flightaware/dump978)** — 978 MHz (UAT) decoding, for the FlyCatcher's second radio; its aircraft are merged into readsb's
- **[MapLibre GL JS](https://maplibre.org/)** (BSD-3-Clause, vendored under [`vendor/`](vendor/) — self-hosted, no CDN dependency) + **[OpenFreeMap](https://openfreemap.org/)** — background map tiles/style
- **[Virtual Radar Server standing data](https://github.com/vradarserver/standing-data)** (CC0) — route (city-pair) lookups. Route data: Virtual Radar Server standing data (CC0), contributed by VRS users. Fetched by the StratoScan relay only, never by radars or phones. [`deploy/flight-routes.tsv.gz`](deploy/flight-routes.tsv.gz), for the radar's own search by route, is made from it by [`scripts/flight-routes.py`](scripts/flight-routes.py)
- **[NOAA National Weather Service](https://www.weather.gov/)** (public domain) — the live weather radar overlay in the US: quality-controlled NEXRAD base reflectivity (MRMS) from NWS's map service, so only rain and snow show. While NOAA's tiles fail, the overlay comes from the **[Iowa Environmental Mesonet](https://mesonet.agron.iastate.edu/)** (Iowa State University; public domain) instead: NOAA's raw NEXRAD n0q composite as map tiles
- **[planespotters.net](https://www.planespotters.net/)** — aircraft photos
- **[Wikimedia Commons](https://commons.wikimedia.org/)** — type photos when no tail-specific one exists, chosen beforehand (`shared/type-photos.json`) and credited with author and licence
- **[adsbdb.com](https://www.adsbdb.com/)** — registered-owner lookups for confirmed-private aircraft. adsbdb credits [PlaneBase](http://planebase.biz/) for its aircraft data and states no license for it
- **[Protomaps](https://protomaps.com)** OpenStreetMap builds (© OpenStreetMap contributors, ODbL) — the per-unit offline fallback map built by [`deploy/offline-map.py`](deploy/offline-map.py)
- **[OurAirports](https://ourairports.com/data/)** (public domain) — the bundled airport table in [`deploy/airports.json`](deploy/airports.json), and the app's copy of it, cut by [`scripts/app-airports.py`](scripts/app-airports.py), which the app searches on the phone; and the runway table in [`deploy/runways.tsv`](deploy/runways.tsv) and the app, written by [`scripts/runways.py`](scripts/runways.py)
- **[plane-alert-db](https://github.com/sdr-enthusiasts/plane-alert-db)** (ODbL) — the notable-aircraft list
- **[tar1090-db](https://github.com/wiedehopf/tar1090-db)** — aircraft type and registration from the ICAO address, read from the unit's own tar1090 install. Aircraft types and registrations: Mictronics aircraft database via tar1090-db, ODC-By 1.0. Privacy flags (FAA LADD and PIA): ADS-B Exchange, via tar1090-db; no licence stated. The flags say an operator asked not to be tracked; StratoScan reads them from the same install and uses them only to leave that aircraft alone (no notable mark, no alert, no watch, no follow) whenever the unit knows the flag. An install's flags are as old as the install, so each unit also fetches the list of flagged addresses weekly from tar1090-db and keeps only those addresses, in a file nothing serves
- **[Open-Meteo](https://open-meteo.com/)** — current weather on the empty-sky screen (free for non-commercial use)
- **[FlyItalyADSB](https://flyitalyadsb.com)** — the aircraft other people's receivers hear, for the network comparison, views beyond the ring, and the app away from home. Flight data: FlyItalyADSB (flyitalyadsb.com), CC BY-SA 4.0. Asked by the StratoScan relay only, never by radars or phones
- **[AeroDataBox](https://aerodatabox.com)** — flight times and flight search, for the relay runner's own phones only, and off in the app since 2026-12-31 ([docs/flight-lookups.md](docs/flight-lookups.md)). Its free plan is not for commercial use. Asked by the relay only
- **[NOAA Aviation Weather Center](https://aviationweather.gov/)** (public domain) — turbulence forecasts and pilots' reports for a flight you follow. Asked by the relay only

**One service asks for everyone.** Radars and phones get the network's
aircraft only from the relay ([`relay/src/aircraft.js`](relay/src/aircraft.js)),
which asks FlyItalyADSB with the relay's own key. A question names a place rounded to half a degree
(the relay refuses a finer one) and how far out to look. The relay fetches a
circle about 500 km in radius, for most views one of a fixed grid, keeps it
up to two minutes for everyone who asks about that area, and keeps nothing
about who asked. FlyItalyADSB's plan allows so many questions a month for
all radars and phones together, so the relay serves older copies as that
runs ahead, and says it is busy rather than go over. The screens then say so,
and nothing else is asked.

A radar needs health reports on for this: with them off it shows no network
aircraft and no comparison. Registered owners also come through the relay
([`relay/src/netcache.js`](relay/src/netcache.js)), which asks adsbdb once
for every radar and keeps the answer a week; a radar with reports off, or in
its first two days, or whose relay is unreachable, asks adsbdb itself.

Routes come only from the relay too (#118): radars and the app (for
aircraft its radar didn't send a route for, or with no radar at all) send
it callsigns, never positions, to its `POST /v1/routes`
([`relay/src/routes.js`](relay/src/routes.js)), which answers from Virtual
Radar Server's standing data, fetching each airline's file and each airport
file from GitHub at most once a day (airports once a week) for everyone.
Each radar and phone works out for itself whether a route fits where the
aircraft is. There is no route fallback: a radar shows no routes until the
relay answers, which it does from the radar's first report.

Every obligation these carry, and how each is met, is in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Please respect each
service's own terms if you build on this; Open-Meteo and AeroDataBox's free
plans in particular are not for commercial use.

## Security

If you expose this beyond your own LAN (e.g. a Tailscale Funnel URL), a few
things are worth knowing before you do:

- **The receiver's exact coordinates are not something you want publicly
  reachable.** `readsb`'s own `receiver.json` endpoint returns
  survey-precision lat/lon, and by default that's reachable by anyone who
  finds the URL. [`deploy/funnel-gateway.py`](deploy/funnel-gateway.py) sits
  in front of whatever you expose publicly and rounds those coordinates to
  ~0.7 mile precision for public traffic only — your LAN/kiosk always sees
  the exact value, which `readsb` itself needs for its own signal-range math.
  Point your public tunnel at this gateway instead of at `readsb`/lighttpd
  directly. The gateway also strips each aircraft's distance and bearing
  *from the antenna* (`r_dst`, `r_dir`) out of the public `aircraft.json`:
  with two or three aircraft positions, those fields pinpoint the receiver, which undid the rounding entirely.
- **readsb writes more than the page needs, and the rest locates the
  antenna.** `aircraft.binCraft.zst`, the binary feed tar1090 prefers,
  carries the receiver's position *unrounded* in its header, and
  `outline.json` (the range outline, drawn around the antenna), the
  `history_*.json` files and `chunks/` are past snapshots. Under
  `/tar1090/data/`, `/tar1090/chunks/` and `/tar1090/globe_history/` the
  gateway now serves only the two files it rewrites and two counters-only
  ones, and the public `receiver.json` tells tar1090 not to ask for the rest.
  [`tests/test_funnel_gateway_tar1090.py`](tests/test_funnel_gateway_tar1090.py)
  pins it. The lesson, twice over now: anything readsb writes is a candidate
  for leaking the position, so the public rule is an allowlist, not a list
  of known offenders.
- **External data (route text, photo credits, aircraft type) is escaped
  before it touches the DOM.** Some of it — a photographer's display name on
  planespotters.net, for instance — is third-party user-submitted content
  this app doesn't control.
- **The shared same-origin stores are read-only for public traffic.**
  `deploy/approach-store.py` and `deploy/sighting-store.py` have no
  authentication of their own, which was fine while only the LAN could reach
  them. Once the page is exposed through a tunnel they become writable by
  anyone holding the URL — confirmed by injecting a fake sighting through it
  — so the gateway now refuses any non-GET to `/sightings` and `/approaches`
  from public traffic (`READ_ONLY_PUBLIC_PATHS`). Reads stay open, because
  public viewers need them; the kiosk and LAN still write normally. They also
  cap request body size and validate input shape.
- **Privileged endpoints are refused for public traffic**, and the check
  normalizes the path first. `/wake` (which powers the kiosk's panel on) and
  `/setup` are listed in `LOCAL_ONLY_PATHS` in
  [`deploy/funnel-gateway.py`](deploy/funnel-gateway.py) and 404 for anything
  arriving through the tunnel. The normalizing matters: an earlier version
  compared the raw path, and because lighttpd percent-decodes and collapses
  traversal before routing, `/./wake`, `/x/../wake` and `/%77ake` all reached
  the endpoint anyway. [`tests/test_funnel_gateway_paths.py`](tests/test_funnel_gateway_paths.py)
  pins the behavior — run it after touching that filter.
- **The setup server is split across a privilege boundary.** The HTTP tier
  runs unprivileged and can only ask a small root helper
  ([`deploy/setupd.py`](deploy/setupd.py)) to perform a closed list of verbs
  over a unix socket — there is no "run nmcli" passthrough, so compromising
  the HTTP parser does not yield arbitrary root. The root helper re-validates
  every parameter rather than trusting the caller, uses no shell, and keeps
  secrets out of argv (where any local user could read them from `/proc`).
  [`tests/test_setupd_validation.py`](tests/test_setupd_validation.py) pins
  the validation table and the `/etc/default/readsb` rewriter, which is a
  root-sourced shell file and therefore a command-execution sink.
- **On-device setup deliberately needs no password**, and the endpoint behind
  it is bound to loopback and not proxied, so reaching it means already being
  on the device. That is the same physical assumption every appliance makes,
  and it has to be true: it is the only way back in for someone who has
  forgotten the admin password. The web route, which *is* reachable across
  the LAN, still requires it.
- **Erasing a unit removes the accumulated data too.** The flight history
  and approach heatmap are a record of which aircraft passed over the
  previous owner's house — and the history now carries each aircraft's
  callsign and classification alongside its counts, which makes it more
  identifying than a bare tally, not less — so a full reset clears them
  along with the credentials and coordinates. It also deletes the kiosk
  browser's whole profile and cache (its page keeps the radar's position and
  the settings chosen on the screen) and the public page's visitor counts, and
  the system log, which names the owner's WiFi (the fault history goes with it),
  then restarts the screen. If the power goes half way, the radar finishes the erase
  when it next starts; if something can't be cleared, the answer, the journal
  and the setup screen say so. A settings-only reset keeps the accumulated data
  and the network, so it is safe to run remotely; it does clear the kiosk
  browser, for the position and settings kept there.
- **The network comparison is on by default and sends only a rounded
  position.** The radar asks the StratoScan relay, never an aircraft network
  itself, and only with health reports on. It names a place rounded to half
  a degree, which the relay insists on, and cuts the answer to its ring
  itself. The device-side proxy makes no request of its own: it asks only
  while a page or the app at home, with its setting on, asks it to. With
  that setting off everywhere, nothing is asked. Asking "what is near me"
  with survey-precision coordinates would undo the rounding the rest of this
  project does deliberately.
- **The network's aircraft never go out on the public address.** They are
  FlyItalyADSB's, shared for this project's own radars and app, not to be
  published again. `/network` answers a public request with the scorecard
  and no aircraft, `/network/around` refuses it, `/api/aircraft` and
  `/api/trails` leave network aircraft out, and the gateway strips them a
  second time. Nobody holding the URL can make the radar ask the relay for
  them.
- **The display-wake endpoint answers only the device itself.** lighttpd
  refuses `/wake` from anything but `127.0.0.1` and `::1`, so a LAN device
  cannot power the panel on or fake the frozen-display heartbeat.
- **SSH is key-only.** The installer drops
  [`deploy/10-stratoscan-ssh.conf`](deploy/10-stratoscan-ssh.conf) into
  `sshd_config.d`: no passwords, no root login, no X11 forwarding. It
  validates the config with `sshd -t` before reloading.
- **Downloaded code is pinned.** The Piper speech engine installs with
  `pip --require-hashes` from
  [`deploy/tts-requirements.txt`](deploy/tts-requirements.txt), and its voice
  model is checked against [`deploy/tts-voice.sha256`](deploy/tts-voice.sha256).
- **Units and phones prove who they are to the relay.** Every unit request is
  signed with the unit's own Ed25519 key, and every phone request with a key
  generated on the phone. Pairing takes a one-time code shown on the radar's
  screen, which expires in 10 minutes and holds 128 random bits, so wrong
  guesses get nowhere (and can't void it). Only a hash of it is stored.
- **No service keys in the repository or on units.** The sources a radar asks
  itself need no key (see [Data sources](#data-sources) above). The relay's
  keys (Apple's push key, FlyItalyADSB's and, if used, AeroDataBox's and
  Tailscale's) are Cloudflare secrets. The release signing key is on neither.
  A radar does hold its own identity key, made on it.

## License

StratoScan™ and the StratoScan logo are trademarks of Michael Ferris.
© 2026 Michael Ferris.

The code is MIT — see [LICENSE](LICENSE). The StratoScan name, logo and icons are not:
they identify the project, so a fork should use its own (see
[assets/brand/LICENSE](assets/brand/LICENSE)). Third-party components and data sources keep
their own licenses and terms; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Setting one up somewhere else

Early versions assumed the continental US in more places than was obvious,
and each one was a hard stop rather than a rough edge:

- **Coordinates were forced into the northern and western hemispheres.** The
  setup page and the touchscreen both "helpfully" made latitude positive and
  longitude negative, on the reasoning that a sign left off a US coordinate is
  unambiguous. It is — and it silently moved a receiver in the Netherlands
  (4.49°E) to 4.49°W, in the Atlantic, while making the entire southern
  hemisphere unreachable. `setupd` agreed, rejecting anything outside
  24–49.5°N and 66.5–125°W as "outside the continental US".
- **The airport list was 433 US airports.** Now 3,269 worldwide (large and
  medium fields with scheduled service, from OurAirports), so Schiphol and
  San Carlos are both a search away.
- **Time zone and WiFi region were baked into the image** as
  America/New_York and US, with no way to change either from setup. A unit
  abroad timestamped every sighting wrongly and ran its radio on the wrong
  channel set.
- **The weather radar is NOAA's NEXRAD**, from NOAA's own map service (or
  the Iowa Environmental Mesonet while NOAA is down), which covers the US
  only (the lower 48, Alaska, Hawaii, Puerto Rico and Guam). Elsewhere there
  is no weather layer,
  and the setting says the radar covers the US.

**Location is entered as an address by default.** Nobody knows their
coordinates; everybody knows their address. The lookup runs on the *device*
rather than in the browser, because during first-time setup the phone is
joined to the device's own hotspot and has no route to the internet, while
the Pi was put on WiFi in the previous step — a browser-side lookup would
fail exactly when it is needed. The address goes to OpenStreetMap's
Nominatim and nowhere else, the position it returns stays on the device, and
typing coordinates by hand remains one tap away for anyone who would rather
not send an address anywhere.

Picking the home airport sets the country, which seeds the time-zone step
with the one or two zones that country actually uses instead of all 485, and
sets the WiFi regulatory region to match. Both the phone page and the
touchscreen can complete setup on their own.

**The WiFi region only takes effect after a restart**, and both UIs say so.
Two things about `raspi-config nonint do_wifi_country` were found by running
it on the device rather than reading about it:

- **It exits non-zero on success.** Its NetworkManager and `wpa_cli` steps try
  to reach a session message bus, which does not exist when the call comes
  from a daemon, so it prints an error and returns 1 *after* writing the
  setting. Judging it by its exit code reports failure for a change that
  worked, so the result is judged by reading the value back instead.
- **The running regulatory domain does not change.** The Pi's Broadcom radio
  registers a custom regulatory table — `phy#0` reports `country 99` — so the
  driver overrides `iw reg set` and the global domain reads `98` until the
  next boot, when `cfg80211.ieee80211_regdom` on the kernel command line
  applies it for real.

The change is safe to make over WiFi: tested on a live link, the SSID, IP
address, connectivity, channel and an active SSH session were all unaffected
throughout.

Because it needs a restart, both surfaces offer one — but **only when the
region actually changed**. `set_wifi_country` reads the country before and
after and reports `changed`, so re-saving the same region never sends anyone
to power-cycle a working device. The prompt says the setting is stored, that
the radio still follows the old region until then, and that nothing else is
waiting on it, so leaving it until the next power-on is a legitimate choice
rather than an unfinished step.

## Updating radars

A radar in someone else's house cannot be fixed by SSH, so it can update
itself — carefully.

**Signed, or refused.** A release is accepted only if its manifest carries an
Ed25519 signature (`ssh-keygen -Y`) from the key in the radar's own
`/opt/stratoscan/allowed_signers`, which the installer put there from the
operator's settings (`deploy/operator.conf`). A radar with no key there takes
no updates, and its settings screen says so. The private
half lives on the machine that signs releases and never touches a device, GitHub, or
CI. GitHub is delivery, not trust: a compromised account or token could
publish a release, it could not sign one. `ssh-keygen` rather than minisign or
gpg because it is already installed — no new dependency on a box nobody can
log into.

**Newer, or refused.** The device compares an integer serial, not a version
string. An old release stays correctly signed forever, so without this a unit
could be walked backwards onto a build whose bugs are already fixed.

**It undoes itself.** After installing, the display must paint a frame within
90 seconds or the previous files go back and the kiosk restarts again. This
reuses the heartbeat the frozen-display watchdog already depends on, so an
update that blanks the screen is caught by the thing already watching the
screen — with nobody in the room. Verified by signing and applying a build
that throws before rendering: it was staged, installed, failed to paint, and
rolled back, and the previous `index.html` came back byte-identical.

**It cannot install anywhere it likes.** Only an allowlisted set of
destinations is writable, which excludes `allowed_signers` itself — an update
must not be able to replace the key that vouches for it, or one bad release
owns the device forever. To change the key, run the installer on each radar
with both keys in `deploy/operator.conf` and the new one's fingerprint as
`ROTATE_SIGNERS=SHA256:...`; without that, a radar that trusts one key refuses
another. Sign with the new key only once every radar has it.

Checking is a timer (twice a day, randomized). **Installing is a deliberate
act** from the settings screen or the setup page: a unit that silently
replaced its own software overnight would be a different thing to live
with. Neither surface ever claims "up to date" for a device that has
simply never looked.

The manifest carries each file's **executable bit** as well as its hash, and
only that bit — a manifest that could set arbitrary permissions on root-owned
files would be a much larger thing to sign off on than one that can say "this
is a program". It is there because an early update installed a new
`ota.py` without its executable bit and broke its own updater; the services
survived only because their units run `python3 <script>` rather than exec'ing
it.

The paint check refuses to run at all if the heartbeat file is missing, rather
than rolling back every update. That, too, is from experience: the stamp
originally lived in `/run/stratoscan`, which is setupd's `RuntimeDirectory=`
— systemd recreates it root-owned whenever the root helper restarts, so the
kiosk user silently lost the ability to write it, and a perfectly good release
was reverted because nothing could record that the screen was painting. It now
lives in the kiosk user's own runtime directory.

To cut a release: `sh scripts/release.sh <version>`. It needs your relay and
your public key in `deploy/operator.conf`, and refuses to build without them:
the relay is written into the bundle's `heartbeat.py`, so a release without
one would cut every radar that installs it off its relay. It also refuses a
relay other than the latest release's, unless given `--new-relay`. It builds the bundle
from the commit's tree (never the working tree: a hotfix once shipped with
three unrelated changes that happened to be sitting in it), writes a manifest
of per-file hashes, signs it, **verifies its own output with the public key
the devices carry**, and only then publishes to GitHub Releases. It refuses a
dirty tree, a commit that is not on GitHub, and a serial that is not above
the last release's. `--commit <ref>` builds an older commit, which is how a
fix goes out without whatever else has landed since.

**A release reaches units in rings.** Each release carries a signed
`rollout.json` saying how far it may go: ring 0 is
your own test radar, 1 a few trusted ones, 2 early adopters, 3 everyone. A unit's ring is in
`/etc/stratoscan/ring` (the installer's `RING=`; a managed unit starts in
ring 1, a unit with no file is in ring 3; a factory image is built for one
ring, 3 unless its workflow's `ring` input says 1 or 2), and the updater installs a newer
release only when the policy names it, is not paused, and covers the unit's
ring — otherwise the settings screen says the release is rolling out in
stages and has not reached this device yet. A new release starts at ring 0;
after a day on the test radar, `sh scripts/release.sh rollout <version> --ring 1`
lets the next ring in (the script refuses to widen sooner unless told
`--force`), `--pause` stops the spread, and a unit that already has the
release keeps it: there is no downgrade, a fix is the next release. The
policy is signed in its own namespace, so a manifest can never pass as a
policy or a policy as a manifest, and a release with no policy reaches no
unit — a hand-made release cannot go everywhere by accident.

**Changed services are restarted.** A long-running service keeps its old code
until it restarts, and the updater originally restarted only the kiosk — so a
security fix to `funnel-gateway.py` was reported installed while the old
gateway kept running for hours. It now compares each file with the one it
replaces and restarts exactly the services whose code changed (and restarts
them again on a rollback). Like any change to `ota.py`, that behavior starts
with the release *after* the one that installs it.

The serial is the commit count, so two releases cut from the same commit carry
the same serial and the second is refused as "not newer" — the script now
checks this against the last release before it builds anything.

## Built to run for ten years

Measured on a Pi 5 and reviewed for a decade of unattended running at
busy sites (SFO, Schiphol) as well as quiet ones:

- **SD card wear.** The stores keep their data in memory and write at most
  every 10 minutes and on shutdown; they used to rewrite the whole file on
  every sighting (3.5 GB in 17 hours, ~100 GB/day at a busy site once full).
  Chromium's HTTP cache lives in RAM, and it keeps no shader cache on disk.
  Dirty pages are batched for two minutes before writeback, and the root
  filesystem is mounted `lazytime,commit=60`. The history store evicts the
  aircraft seen *least recently*, so daily regulars survive a full store, and
  their counts stay in the all-time totals. Routine "all is well" log lines
  are gone: each journal line costs the card ~60 KB of writes. Measured in
  steady state: 0.81 GB/day, about 3 TB over ten years, a small
  share of a high-endurance card's rating. Everything that grows has a
  ceiling (the journal 200 MB, the history ~6 MB, old kernels are removed),
  so a 64 GB card stays about 15% full.
- **Recovery without a person.** The hardware watchdog reboots a hung kernel;
  `kernel.panic=10` reboots a panicked one. `net-watchdog.py` also restarts
  `readsb` when its output goes stale and reboots after repeated failed
  restarts, and reboots when the frozen-display watchdog's browser restarts
  keep failing — never more than once every 6 hours, so a fault a reboot
  cannot fix degrades to a few reboots a day, not a loop.
- **A hung radio is power-cycled, not just rebooted.** The Pi 5 keeps USB
  power on through a reboot, so a wedged SDR stays wedged. Before rebooting,
  the watchdog cuts USB power with [uhubctl](https://github.com/mvp/uhubctl)
  for a few seconds and turns it back on (at most once every 30 minutes).
- **Security updates** via unattended-upgrades (Debian security and point
  releases, the Raspberry Pi archive, Tailscale), holding Chromium, the
  kernel and firmware — a bad unattended update to those strands a unit.
- **An offline map.** When the location is set or changed, the unit
  downloads its own area (2–7 MB) from [Protomaps](https://protomaps.com)'
  OpenStreetMap builds into `/offline-map/`, and the page falls back to it
  whenever OpenFreeMap can't be reached — so a dead tile service or a boot
  before WiFi is up shows a real map, not a blank disc.

These system-level pieces (unattended-upgrades, sysctl, unit files) are
installed by `deploy/install-setup-server.sh`, never by an update — re-run it
when they change. What remains is hardware: an RTC
battery (ML-2020, with `dtparam=rtc_bbat_vchg`) keeps the clock across power
cuts, and a high-endurance SD card or an NVMe drive is the better medium for
a decade.
