# Roadmap: the five phases

**Baseline:** [v2.0.0](https://github.com/mferris/StratoScan/releases/tag/v2.0.0),
identical to OTA release `2026.09.27.15`. It is the revert point for
everything below.

Progress is tracked as GitHub
[milestones](https://github.com/mferris/StratoScan/milestones) and
[issues](https://github.com/mferris/StratoScan/issues). This file holds
the design decisions those issues depend on.

## Ground rules

- **Open source, license-clean.** Nothing is added without checking its
  license and terms first, and recording it in
  [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md). Anything
  non-commercial-only (such as Open-Meteo) is labeled as such.
- **The radar never depends on a cloud service.** The relay (below) adds
  push and fleet health. A unit that can't reach it keeps working exactly
  as it does today.
- **Privacy by default.** The exact home location never leaves the device.
  Anything sent off-device is opt-in, minimal and rounded.
- **No secrets on units.** Gifted units are in other people's houses. Keys
  that can act for the whole fleet (such as Apple's push key) live only in
  the relay.
- **Every fix is verified on the running device**, not just installed.
- **Every feature names who it is for.** [PERSONAS.md](PERSONAS.md) names
  the kinds of user and the moments they care about. Every new issue has a
  `Serves:` line at the top of its body, with persona and moment names
  from that page.

## What to buy

The parts each item needs are in [SHOPPING.md](SHOPPING.md).

## Architecture: the relay

One small **Cloudflare Worker** (`relay/`) with a D1 database. It is the
only server the project runs.

```
unit ──(signed heartbeat, events)──▶ relay ──(APNs)──▶ iPhone / Watch
unit ◀────(nothing: units only ever call out)──────────┘
phone ──(pairing, notification rules)──▶ relay
```

- **Unit identity:** each unit generates an Ed25519 keypair at install, and
  signs every request with it. The relay stores public keys only. Nothing
  shared or fleet-wide is baked into images.
- **Pairing:** the unit's screen shows a QR code with its ID plus a
  one-time pairing secret (valid 10 minutes). The phone scans it, and the
  relay links that phone's push token to the unit.
- **Heartbeat (opt-in):** every 6 h the unit sends its version, uptime,
  receiver health, SD wear estimate and last-error class. **No location.**
  A fleet page shows the maintainer every unit's health.
- **Events:** the unit decides locally what matters (notable aircraft,
  emergency squawk, low overhead…) and posts a small event. The relay fans
  it out to paired devices over APNs. Payloads carry aircraft data only,
  never the home location: identity, type, altitude, and distance rounded
  to half a nautical mile with a compass direction. That still hints where
  a unit is, so events are off until the owner pairs a phone, and the relay
  keeps them only 48 hours. A factory reset turns them off.
- **Failure mode:** if the relay is down, units keep a short queue, drop it
  on overflow, and the radar is unaffected.

## Phase 1: reliability you can see

| # | Item | Done when |
|---|---|---|
| 1.1 | RTC battery support: installer sets `dtparam=rtc_bbat_vchg` when a rechargeable cell is fitted; clock health in status | A unit keeps correct time across a power cut with no network |
| 1.2 | Storage off the SD card: NVMe boot via the Pi 5 M.2 HAT+ (or CM5 eMMC). Migration script, enclosure fit, installer checks | A unit boots and runs from NVMe; the enclosure fits |
| 1.3 | Relay foundation: Worker, D1 schema, signed-request auth, heartbeat endpoint, fleet status page | Deployed; tests pass; RDU's heartbeat shows on the fleet page |
| 1.4 | Unit side: keypair generation, opt-in heartbeat (setup toggle), sent every 6 h | RDU reports; turning it off stops it |
| 1.5 | Factory image: pi-gen build in GitHub Actions (Arm runner); first boot runs the installer; GPL source offer for readsb/tar1090 included | A fresh SD flashed from the release boots to the setup hotspot |
| 1.6 | Re-measure SD writes after the storage fixes (scheduled 2026-09-28) | Result recorded; any remaining large writer fixed |
| 1.7 | Recover a hung radio without a human: the watchdog power-cycles USB (uhubctl) before it reboots, since a Pi 5 reboot keeps USB powered | A hung SDR comes back on its own on a real unit |
| 1.8 | Core feed on the device: one service merges the antenna's and the network's aircraft, labels them once (operator, type, route, owner, notable), caches the lookups, and serves `/api/aircraft` to every screen; no antenna-relative fields | Live on RDU; labels match the kiosk's on a recorded sample |
| 1.9 | Kiosk and public page read the core feed; route and owner lookups move off visitors' browsers onto the unit | Same picture as before; public visitors no longer contact adsb.im or adsbdb |
| 1.10 | ~~`events.py` reads the core feed;~~ the copied classification tables are deleted. **Done 2026-09-30:** the tables are shared from `labels.py`; `events.py` stays on readsb's `aircraft.json` on purpose (it needs the antenna-relative fields, and alerts shouldn't depend on the core feed) | Same alerts from the same fixtures, with no tables of its own |
| 1.11 | Cut the radar's drawing cost: static layers drawn once, the sweep rotated by the compositor, only moving things redrawn | Measured on RDU: the GPU process well under half its current ~94% of a core, and cooler |
| 1.12 | Visitor counts for each radar's public page, for its owner: views, unique visitors (a daily-salted hash, never stored), the owner's app counted apart, hour of day, device type, referring site; no cookies, no stored addresses; on the radar's screen, setup page and app (#50) | Visits from a phone on mobile data show within a minute; nothing stored holds an address |
| 1.13 | Fleets with their own administrators on the relay: radars join by their owner's invite code and can leave any time; administrators see health and visit counts per radar and in total, never locations, phones or alerts; per-administrator sign-in (#51) | The family fleet with RDU in it; a second fleet sees none of it |
| 1.14 | Security review follow-ups (2026-10-04): an events-service user, per-address login throttling, rotating administrator links, a quieter watchdog, a CSP, gift-unit firewall rules, socket timeouts, a narrow sudo rule, TLS for the setup page | 1–4 shipped; the rest before the first sale |

| 1.15 | Before the first sale: the services whose free terms are personal or non-commercial move to paid or commercial terms, or out (#62) | Every service a sold unit touches is used within its terms |
| 1.16 | Staged releases: a release reaches units in rings (the maintainer's own, family, early adopters, everyone), carries a signed rollout policy, can be paused, soaks a day on the canary before it widens; a release is built from a commit, never the working tree (#63) | A release held at ring 0 reaches RDU and no other unit; widening lets the next ring in |
| 1.17 | One cache for every radar: the network's aircraft (FlyItalyADSB since 2026-12-11, adsb.lol before; radars near each other share one fetch), routes (VRS standing data, #118) and owners (adsbdb) through the relay, for units that report and phones; only owners still fall back to the service itself (#64) | Two radars looking at the same sky cost the network one fetch; a route asked by one radar costs nothing when another asks |
| 1.18 | Enrollment and quotas on the relay in place of the fixed unit cap: a radar joins only through an enrollment the maintainer controls, can be revoked, and has its share of events, pushes and the cache (#65) | The fixed cap gone; RDU enrolled without being touched |
| 1.19 | The relay at hundreds of radars: D1 read replicas, release files on R2, self-hosted map tiles, each at its trigger (#66) | Each done at its trigger, or deferred with a note |
| 1.20 | Fewer questions per radar: the ring comparison every 60 s or by feeding adsb.lol, the location poll only while a phone shares, a slower away poll in the app (#67) | Requests per day measured on RDU before and after |
| 1.21 | Boot straight to StratoScan: the StratoScan picture from power-on to the radar, with no Raspberry Pi splash, kernel text or desktop (#72) | A power-on on RDU shows only the StratoScan picture, then the radar |
| 1.22 | OS updates: Chromium, the kernel and firmware (held from automatic updates) updated on a tested path through the release rings; a quiet weekly restart after patches; each radar's patch state in its heartbeat (#73) | RDU takes a Chromium and a kernel update through ring 0 and still paints; the heartbeat shows its patch state |
| 1.24 | Quieter logs: the routine chatter (relay connections, the screensaver's start and stop lines, Chromium's errors, a line per alert) kept out of the journal (#78) | A day's journal lines on RDU roughly halved |
| 1.25 | WiFi settings that survive a power cut: keyfiles, not netplan YAML; the setup hotspot at once when no network is saved (#80) | A power cut soon after boot leaves the radar on its WiFi, or offering its hotspot |
| 1.26 | The radar notices when its public web address stops working: a check from outside now and then, a warning on its screen, in the app and on the fleet page, and a Repair beside it (#82) | With the public name made to disappear on a test unit, the warning shows within one check, and Repair clears it |
| 1.27 | WiFi keeps trying after a router outage: the radar's network profiles never run out of NetworkManager's reconnect attempts (`autoconnect-retries 0`), set by setupd and the installer (#83) | With the router off 15 minutes or more, the radar rejoins by itself within a few minutes of it coming back |
| 1.28 | Nothing waits without a time limit: every outside call in the app, the radar, its pages and the relay has one, and nothing a person waits on (the app's launch and connection, the kiosk's first picture, a setup button, an alert) waits on a third party (#86) | With the internet cut at the router, the kiosk draws the radar from boot and the app at home connects at once |
| 1.29 | The radar keeps the runway outlines and hands them out: it asks OpenStreetMap's Overpass about once a month, for a box round its position rounded to 0.05°, and serves them at `/api/runways` to the kiosk, the public page and the app; no viewer asks Overpass, and the kiosk no longer sends it the antenna's exact position (#87) | RDU serves `/api/runways`, and every screen draws its runways from it |
## Phase 2: the pocket

| # | Item | Done when |
|---|---|---|
| 2.1 | Relay push: APNs token auth, fan-out, per-phone rules, rate limits | A test event reaches a real iPhone |
| 2.2 | Unit events: notable / emergency / low overhead / helicopter, decided on the unit and queued to the relay | Events arrive for real traffic at RDU |
| 2.3 | QR pairing on the device screen, and in the app | Pair and unpair with a phone, end to end |
| 2.4 | iOS app v2: notification rules, home and lock-screen widgets, Live Activity (inbound overhead), StandBy radar | Each feature working on a real phone |
| 2.5 | iOS app v2: away mode (community feed when not home), logbook/collection, AR sky view fed by the unit | Each feature working on a real phone |
| 2.7 | Location-aware app: a "You" marker relative to the antenna and a center-on-me map; opt-in alerts for aircraft approaching the phone, its location end-to-end encrypted to the paired radar, which runs the prediction | Alerts for aircraft near the phone arrive on a real iPhone away from home, within the radar's coverage |
| 2.8 | App shows the network's aircraft too (the kiosk's "not heard" ghosts from `/network`), marked distinctly, with matching counts and the source's credit; setting to turn off | The app and the kiosk show the same sky on a real iPhone |
| 2.9 | Zoom in the app: pinch from 20 nm to about 1 nm, centered on the radar, the phone, or a followed aircraft; optionally the same on the kiosk, returning to full view by itself | A real aircraft sits on the right street at full zoom on a real iPhone |
| 2.10 | Logo and app icon: a round radar-sweep mark with a nod to altitude, legible at 16 px and in one color; app icon (with dark and tinted variants), favicons, README header, repo social preview; logo files under their own notice, not MIT | Claude | The icon on a real iPhone home screen, and favicons everywhere the project shows its face |
| 2.11 | iPad app: a big radar with details, logbook and settings in a side panel; landscape and portrait; optional full-screen wall mode | On a real iPad, both orientations, nothing changed on the iPhone |
| 2.12 | Sky view tracks: a fading line where each aircraft has been and a dotted one where it's going, projected across the sky like the labels | Outdoors on a real iPhone, the lines follow the aircraft's real path |
| 2.13 | The app without a radar: live aircraft around the phone from the public network (on by default, rounded location; a first-launch screen explains it and offers the demo, #119), radar view and Sky view; alerts and the logbook stay radar-only | On a real iPhone with no radar: real aircraft around you; pairing later switches cleanly |
| 2.14 | Weather in the app: the kiosk's precipitation radar (NOAA, in the US) on the iPhone and iPad map, with the same switch | On a real iPhone, rain shows where the kiosk shows it |
| 2.15 | The kiosk's four color themes in the app, Daylight by default (the kiosk's default too, from 2026-10-01), and a lighter map | Each theme matches the kiosk on a real iPhone; new installs open in Daylight |
| 2.16 | Alerts about where I am, the radar, or both: low overhead, helicopter and notable alerts measured from the phone's (encrypted) location as well as the antenna, by the owner's choice; within the radar's reach first | Away from home, a helicopter near the phone alerts "near you"; one over the house doesn't |
| 2.17 | Radar names: set during setup (default from the place), shown on the radar and carried to phones by the pairing link; a rename on the radar reaches phones that haven't named it themselves | A new radar pairs and shows its own name on the phone |
| 2.18 | Set up a new radar from the app: one QR code on the first-boot screen, the app joins the setup hotspot, sends home WiFi, the phone's location, time zone and name, and pairs in the same session; the browser and on-screen setup stay | A radar fresh from the factory image is set up and paired from the app alone |
| 2.19 | Public web address during first setup: nothing to type or renew; proposed: the relay mints a one-time `tag:stratoscan` Tailscale key for a radar being set up (Cloudflare Tunnel the alternative) | A radar set up from the app is reachable away from home, and can reach nothing on the tailnet |
| 2.20 | CarPlay, within what Apple allows without an entitlement: the approach Live Activity in CarPlay (iOS 26) and a text-only nearest-aircraft widget; alerts already reach CarPlay. No CarPlay app: a radar isn't one of Apple's CarPlay categories | In a CarPlay car or the CarPlay simulator: the Live Activity, the widget, an alert |
| 2.21 | One switch for the public network: at home it fills in what the radar missed; away from the radar, beyond its range, or with no radar it shows the sky around you, by itself | Clear on a real iPhone at home, in flight and in another city |
| 2.22 | The map fills the screen; the ring is a line on it, not the edge of the picture | On a real iPhone and iPad |
| 2.23 | Pan and zoom anywhere: out past the ring to the region and the world, the network's aircraft around wherever the view is, a note where no radar data reaches; zoom at every scale; the kiosk gets the same touch pan and zoom | Swipe from RDU to New York on a real iPhone and see its traffic |
| 2.24 | Network aircraft you can see: a marker that reads on a phone in daylight, and on the kiosk | Beside heard aircraft on a real iPhone and on RDU |
| 2.25 | Trails in the app: where each aircraft has been, as on the kiosk | On a real iPhone |
| 2.26 | Alerts lead with what it is and where it's going: type and destination, then the callsign | A real alert on a real iPhone and Watch |
| 2.27 | Airline marks on labels and alerts: the airline's logo (fetched, never shipped) beside its name, so a commercial flight reads at a glance | In a label and a notification on a real iPhone |
| 2.28 | An alert opens the app on that aircraft, on the phone and the Watch | Tap a real alert on a real iPhone and Watch |

| 2.29 | The app through the relay's shared cache: the network's aircraft and routes (#68) | A view away from home loads from the cache on the owner's iPhone |
| 2.30 | The app opens with the radar's trails: the core feed keeps a short trail per aircraft (antenna and network) and serves it once to a screen that has just opened (#84) | On a real iPhone, an aircraft in range for ten minutes shows ten minutes of trail at once |
| 2.31 | The app's network view through the radar when looking near home: the radar's `/network/around` first, then the relay; Sky view's "around me" stays off the radar (#88) | A view near RDU past the ring fills from the radar at home, and from the relay away; with the radar off, it falls back within seconds |
| 2.32 | iPhone Duo: the app folded, unfolded and sideways; folding mid-use loses nothing (details, Compass), Sky view's labels land on both displays, and Sky view and the Compass measure from the screen they are on (#101) | On a real iPhone Duo, fold and unfold mid-use; Sky view on real aircraft folded and unfolded; nothing changed on other iPhones or the iPad |

**Watches (#149).** One model for a flight you are taking or meeting, one
aircraft or type you keep an eye on, and the notable groups you chose.
Who each row serves is in [PERSONAS.md](PERSONAS.md); the rules are in
[watch-rules.md](watch-rules.md). The rows are in build order, in stages.
A stage is built and checked as a whole before the next starts:

| Stage | What it gives | Needs a relay deploy | Needs a radar release |
|---|---|---|---|
| A0 | The privacy review, written before anything it covers is built; the personas page | no | no |
| A | Type in a flight on the phone; it is found, followed anywhere, drawn with its trail and path, and its moments are told while the app is on screen | no | one after it, before C |
| B | A sealed alert can reach one phone; the relay can hold a sealed list | yes | no |
| C | The chosen radar gets the watches and alerts a closed app for what its antenna hears | uses B | yes |
| D | The radar looks beyond its antenna; its screen shows and follows a watched flight | no | yes |
| E | Live Activity, Sky view and the Compass, Track me on board | no | no |
| F | Share a flight; open a shared flight | yes | no |
| G | The privacy audit before release | no | no |
| H | Apple Watch (Phase 3) | no | no |
| I | Phase 4, mostly the phone | no | for 4.10 and 4.17 |
| J | Phase 4, the radar and its screen | no | yes |
| K | Phase 4, with the relay | yes | for 4.31 and 4.29 |
| L | The Phase 4 audit, then the epic closes | no | no |

Until the audit in 2.67 is read, every watch release stays on the first
ring and every app build with watches stays a test build. The same holds
for the Phase 4 rows until 4.33 is read.

| # | Item | Done when |
|---|---|---|
| 2.34 | Watches: one model for flights, aircraft and notable groups (the epic, #149) | Every row below is closed, or moved |
| 2.35 | docs/PERSONAS.md, and these rows (#148; stage A0) | The page is in the repo and linked, and every watch issue has a row here |
| 2.36 | Audit: watches privacy design review, before the code it covers (#150; stage A0) | Written up with no personal details; each finding is a change in an issue or a new issue; read by the owner |
| 2.37 | Radar: know which aircraft the antenna hears are hidden, LADD and PIA (#151) | A placeholder hex flagged in a test database shows the flag on `/api/aircraft`; the file loads on a test radar and its card-write cost is measured |
| 2.38 | Hidden aircraft never raise a notable alert or a watch, on the radar too (#152) | Hidden fixtures that are also military or rare raise no alert in any engine; nothing chimes for them on a test radar |
| 2.39 | Watch model on the phone: flights, aircraft and groups in one saved list (#153) | Each kind of watch survives a restart and expires on time; nothing is sent when one is saved |
| 2.40 | Notable groups: one plain list shared by the radar, the relay and the app (#155) | Python, JS and Swift give the same group for each fixture; the app shows the group on the Notable row |
| 2.41 | One set of watch rules, checked the same way on the phone and the radar (#154; stages A and C) | Both engines agree on the same fixtures for matches, estimates and moments; a hidden fixture never matches |
| 2.42 | Keep route airport coordinates in the app (#162; stage A) | A routed aircraft carries its destination's coordinates, and the route text is unchanged |
| 2.43 | App: one look for anything you keep an eye on, on the map and in a banner (#161; stage A) | Placeholder watches of each kind show the same mark and banner; an estimated one is hollow; VoiceOver reads each one |
| 2.44 | My flights: add a flight by hand (#163; stage A) | On a real iPhone, a flight entered by hand survives a restart, shows the right callsign, and can be deleted; a code two airlines share asks which airline |
| 2.45 | Find a watched flight: search the right areas and pick the right aircraft (#164; stage A) | A placeholder flight a few hundred nm away is found within two searches; with two candidates the person is asked; a real flight is matched to the right aircraft on a real iPhone |
| 2.46 | Projected path from a watched flight to its destination (#165; stage A) | On a real iPhone the path ends at the destination, and in the last half hour the estimated time is within a few minutes of the landing |
| 2.47 | Watched-flight alerts: took off, heard by your radar, on approach, landed (#166; stages A and C) | A replayed placeholder flight fires each moment once; with the app closed they arrive through the radar; a moment raised by both the phone and the radar shows once |
| 2.48 | Follow a watched flight through coverage gaps, shown as an estimate (#170; stage A) | A watched aircraft silent for 20 minutes stays on screen as estimated, then snaps back when it is heard again |
| 2.49 | Keep the whole trail of a watched flight (#171; stages A and D) | On a real iPhone, a flight followed for over an hour, with the app closed and reopened, shows one trail, and its saved file is small |
| 2.50 | Relay: one watch alert kind, sent to one phone, nothing readable kept (#156; stage B) | On the live relay: a `watch` event is accepted; a second paired phone gets nothing; two events with one key show as one alert; nothing is left in the database; older apps still register |
| 2.51 | Relay: keep a phone's sealed watch list for the one radar it chose (#157; stage B) | A test phone's sealed list is kept until its expiry and then removed; one over the size cap is refused; another radar can't read it |
| 2.52 | App: open sealed watch alerts on the phone, with one shared seal format (#158; stage B) | One test vector passes in Swift and Python; on a real iPhone with the app closed a sealed alert shows the right text, and a corrupt one shows the fallback text |
| 2.53 | Your chosen radar gets your watches, sealed, and checks them on what it hears (#159; stage C) | On a test radar a sealed placeholder list raises one alert for a replayed aircraft; a second paired phone gets nothing; the radar keeps watching after the phone goes offline |
| 2.54 | Radar: every watch path stays off the public address (#160; stage C) | A public-address request for each path is refused, in tests and on a test radar; the panel still reads them at home; a watch not chosen for the screen is in none of them |
| 2.55 | Choose notable groups and distances on the phone (#178; stage C) | On a real iPhone with only display teams chosen, other notable alerts stop, a replayed display-team aircraft alerts a closed app, and the radar's screen chimes as before |
| 2.56 | Keep an eye on one aircraft or type: tell me when it is near (#179; stages A and C) | A placeholder aircraft replayed on a test radar alerts once inside the distance; a type watch alerts once per aircraft; hidden and private-person fixtures can't be watched |
| 2.57 | Alerts at a saved place: the pickup airport, a spotting spot (#180; stage C) | With the app closed, a placeholder place near RDU raises "near" from the radar for a replayed aircraft; the relay's record can't be read |
| 2.58 | Radar-side watcher: look beyond the antenna for your watches (#167; stage D) | On a test radar a replayed placeholder flight 500 nm away raises "took off" and "on approach" on a closed app; fetches per hour and the relay's cost per fetch are measured and written up |
| 2.59 | Radar screen: one banner and mark for watch hits, network aircraft included (#168; stage D) | A replayed watched flight beyond the ring raises the banner; one not chosen for the screen raises nothing; the public page shows nothing new |
| 2.60 | Radar screen: show and follow a watched aircraft anywhere, beyond the ring (#169; stage D) | On a test radar a placeholder watched flight 500 nm away can be shown, and followed until it comes into the ring |
| 2.61 | Live Activity for a watched flight, started from the app (#172; stage E) | On a real iPhone a watched flight shows on the Lock Screen and in the Dynamic Island while the app runs, and ends cleanly at landing |
| 2.62 | Sky view and the Compass point at your watched flight (#173; stage E) | On a real iPhone, with a placeholder watched flight in a test feed, Sky view rings it and the Compass points at it |
| 2.63 | Track yourself on board with the phone's GPS (#174; stage E) | On a real iPhone in airplane mode with simulated GPS, the dot, the trail and the path all update; a proxy log shows the phone's position in no request |
| 2.64 | Share links open in the app: universal links, details after the # (#175; stage F) | On a real iPhone a test link opens the app; the relay's logs show no part after the #; no team ID or real domain is in git |
| 2.65 | Share your flights: one flight or the whole trip, expiring and revocable (#176; stage F) | After revoke or expiry a test follower's next check removes the flight and the link opens to "this share has ended"; a proxy log shows no flight detail and no phone id |
| 2.66 | Open a shared flight: follow it, get its moments, send it to your radar (#177; stage F) | A second test phone follows the flight while its app is open; the flight reaches the follower's own radar and stays off its screen until chosen; a long follow with no radar is measured against the relay's allowance |
| 2.67 | Audit: watches privacy before release (#181; stage G) | Written up with no personal details; each finding fixed or filed; the privacy declarations updated wherever the app is distributed |
| 2.68 | Say what StratoScan is for, flight tracking or aircraft spotting: asked once at first setup, with a way past, and changed later in the app's Settings or the radar's Device setup (#242) | With nothing said, or "Aircraft spotting", the app and the radar are as before; on a test radar set to "Flight tracking" the screen names the next arrival at the home airport, and the line fits the round screen |

## Phase 3: the wrist

| # | Item | Done when |
|---|---|---|
| 3.1 | watchOS app: nearest-plane complication, glance radar | Complication live on a real Watch |
| 3.2 | Distinct wrist taps per alert type; Smart Stack Live Activity | Felt on a real Watch |
| 3.3 | "Look up" mode: a compass arrow toward the aircraft, and a countdown to overhead | Arrow points correctly outdoors |
| 3.4 | Approach compass on the phone as well as the Watch: where the aircraft is, where it is coming from and heading, in the notification, a north-up dial on the Live Activity, and a live compass in the app | The needle points at a real aircraft outdoors, on a phone and a Watch |
| 3.5 | Apple Watch: notable aircraft, and the ones you keep an eye on, marked on the Watch radar (#183; watches stage H) | On a real Watch, both marks show on placeholder aircraft |
| 3.6 | Apple Watch: wrist taps for flight and aircraft alerts (#182; watches stage H) | On a real Watch, "on approach" and "landed" each tap the wrist once, and the tap opens the flight |

## Phase 4: delight

| # | Item | Done when |
|---|---|---|
| 4.1 | "What was that?": the unit keeps a rolling hour of tracks in RAM; tap to rewind and see what passed overhead | Rewind works on the kiosk and in the app |
| 4.2 | Notable aircraft from plane-alert-db (**license check first**) | Categories show and alert; notices updated |
| 4.3 | Empty-sky mode: clock, weather (source license checked), today's tally | Shows when nothing is in range, and leaves when traffic returns |
| 4.4 | Spoken announcements with offline TTS (Piper; **voice license checked**, permissive only) | Announces real traffic with no internet |
| 4.5 | Yearly "Wrapped" from the sighting store, shareable from the app | Generated from RDU's real history |
| 4.6 | Opt-in feeding to FlightAware / FR24 (their feeder licenses checked; precise-location sharing is explicit) | A unit feeds; the perk account activates |
| 4.7 | Quiet hours: silence the unit's alert sounds (chimes and speech) in a set window or sunset to sunrise; alerts still show on screen; emergencies can still sound | No sound inside the window on RDU, and sound returns on time |
| 4.8 | One nearby alert per half hour per plane on the panel, as on the phone (#79) | A plane flying circuits lights the panel at most once every half hour |

**Watches in Phase 4 (#149).** Stages I to L of the table in Phase 2.
Three rows are held until the owner takes them up again.

| # | Item | Done when |
|---|---|---|
| 4.10 | Watched-flight extras: diverting, holding, go-around, emergency (#184; stage I) | A replayed placeholder flight fires each extra once, and never fires one on a normal arrival |
| 4.11 | A Home and Lock Screen widget for your next watched flight (#186; stage I) | On a real iPhone a placeholder watched flight shows in the widget and moves through its phases on replay |
| 4.12 | Add flights from pasted or shared text (#187; stage I) | On a real iPhone a placeholder confirmation text adds the right flights |
| 4.13 | Add a flight from a boarding-pass barcode (#188; stage I) | On a real iPhone a test barcode adds the right flight, one that crosses the new year included; a test shows the discarded fields are never written to disk |
| 4.14 | Closed app, no radar coverage: a best-effort "took off" through background refresh (#189; stage I) | A forced background refresh raises "took off" for a placeholder flight |
| 4.15 | Meeting a flight: a "leave by" time and a nudge (#192; stage I) | A replayed placeholder flight shows the "leave by" time and moves it when the estimate moves; the nudge fires once |
| 4.16 | Explain this: short cards for what the app's screens mean (#196; stage I) | On a real iPhone every card opens and is read by VoiceOver |
| 4.17 | Altitude colors that color-blind users can tell apart, on the radar and in the app (#198; stage I) | Each theme passes the check on the radar and in the app, and the legend still matches |
| 4.18 | Rewind in the app, with replay and export (#205; stage I) | On a real iPhone a pass is replayed, and the exported CSV opens in Files and holds no network positions |
| 4.19 | Your flight log: flights you took, kept on the phone, with file import (#206; stage I) | On a real iPhone a placeholder import and an export both round-trip |
| 4.20 | Logbook: mark a sighting as seen or photographed (#209; stage I) | On a real iPhone a mark survives a restart and shows in the Logbook |
| 4.21 | Radar screen: the watched flight's whole trail and projected path (#194; stage J) | On a test radar a placeholder flight followed for an hour shows one trail and a path ending at its destination |
| 4.22 | Notable aircraft the network sees, on the radar's screen and in the app (#195; stage J) | A placeholder notable network aircraft beyond the ring shows a hollow mark with an estimated time, on the screen and in the app; a hidden fixture does not |
| 4.23 | Radar screen: a larger text setting (#197; stage J) | On a test radar each size is readable from across a room and nothing overlaps |
| 4.24 | Radar screen: choose notable groups and distances (#199; stage J) | On a test radar with only giants chosen, a placeholder warbird is silent and a placeholder giant alerts |
| 4.25 | Notable: display-team callsigns and missing types (#200; stage J) | Placeholder fixtures for each new rule get the right group, in Python, JS and Swift |
| 4.26 | Radar says your watched flight is arriving (#203; stage J) | On a test radar a placeholder flight is announced once, and never during quiet hours |
| 4.27 | Runway in use now, from what the antenna heard (#208; stage J) | On a test radar replayed placeholder movements show the right runway, and an old answer says how old it is |
| 4.28 | Live Activity for a watched flight: start from the radar, and long flights (#185; stage K) | On a real iPhone with the app closed the radar's in-range event starts the Live Activity; a proxy log shows no callsign or route in the push |
| 4.29 | Send a flight to a radar you don't own, for a family's screen (#204; stage K) | On a test radar a placeholder flight sent by code shows on the screen, and a second use of the code is refused |
| 4.30 | Share a watch: an aircraft, type or group by link or QR code (#207; stage K) | A second test phone adds a placeholder aircraft watch from a QR code, and a private placeholder can't be shared |
| 4.31 | Coming up: a schedule file of display teams and launches, and an empty-sky card (#201; stage K; **license check first**) | A placeholder event near RDU shows on a test radar's card, and no request carries a location |
| 4.32 | Coming up: alerts and a Watch complication (#202; stage K) | On a real iPhone a placeholder event raises each alert once |
| 4.33 | Audit: watches privacy before the Phase 4 watch features ship (#210; stage L) | Written up with no personal details; each finding fixed or filed; the privacy declarations updated |
| 4.34 | Held: watch alerts for phones with no radar (#190) | The owner has decided |
| 4.35 | Held: watch alerts far from any radar with the app closed, a relay job (#191) | The owner has decided |
| 4.36 | Held: schedule data for watched flights, times, gates and delays (#193) | The owner has decided |

## Phase 5: hardware v2

| # | Item | Done when |
|---|---|---|
| 5.1 | Control arc on the retro case ("Retro with Dials"), replacing the rotating bezel: a RANGE dial (turn to zoom, push for home), a SCREEN button (press on/off, hold for always on) and a STATUS jewel lamp (green, amber, red); design in `enclosure/Retro Radar with Dials/`, software in `deploy/controls.py` | The three controls work on a printed, wired unit |
| 5.2 | Presence wake (LD2410 mmWave over UART, or PIR) replacing the 20-min idle timer | The screen wakes on approach and sleeps when the room is empty |
| 5.3 | 978 MHz UAT receiver for US units (dump978 into readsb) | UAT-only GA aircraft appear on the radar |
| 5.4 | Retro stand: ridges all the way round the plinth, standing out ~4 mm so the slicer supports them (as the case ribs were fixed) | Printed, with clean ridges on all four sides |
| 5.5 | Ambient light sensor: dim the display with the room, with an adjustable darkest level; a sensor window on both cases; first find a real backlight control (the panel's HID report 9, or DDC) | The display follows the room on RDU, down to the owner's floor |
| 5.6 | Key the back plate so it seats only upright (antenna at the top): a key on each shell's bore wall and a matching gap in one arc of the plate's locating rib; checks prove the seven wrong orientations are blocked | The plate goes in only upright, on both cases |
| 5.7 | Power: the display's power through the Pi's USB (Waveshare's bridge arrangement) plus the receiver puts the 5 V at the Pi at 4.9 V, with under-voltage warnings a few times an hour (71 in 29 h on RDU). A second inlet for the display now; a 12 V input with two regulators in the custom board | A week at `0x0` with no under-voltage messages |

## Work order (agreed 2026-09-30)

The open items are done in this order, chosen so the display is never
at risk for long.

**Rules**

- **One change to the unit at a time.** Each goes out as a small signed
  update, which rolls itself back if the screen stops painting. Leave 2–3 days
  on RDU between updates.
- **Add, then switch, then delete.** A new service runs alongside the old
  path with nothing depending on it. Screens move onto it one at a time,
  riskiest last. Old code goes only once the new path has proved itself.
- **The phone app goes first.** App changes cannot break the radar, so the
  app is where a new foundation is tested for real.
- **Hardware features change nothing without the part.** A unit without the
  sensor, bezel or receiver behaves exactly as it does today.

| Step | Items | Why here | Risk to the display |
|---|---|---|---|
| 0. Quick wins, anytime | 5.4 stand ridges, 5.6 back-plate key (CAD only); 4.7 quiet hours (off by default); 1.1 RTC cell and 1.7 radio recovery (confirm when the cell arrives or a hang happens) | Small and independent | None, or minimal |
| 1. Measure, then cool it down | **1.11** drawing cost | Its measurement script is how every later step is checked. It changes only drawing, not data | Low: screenshot comparison |
| 2. Core service, alongside | **1.8** core feed | Nothing reads it yet. Run for days with a live comparison against the kiosk's labels | None |
| 3. First user: the app | 2.8 network aircraft in the app | Real use; a bug only affects the app, which falls back to the old feed | None |
| 4. Alerts, trial run first | 1.10 `events.py` | Run the old and new logic side by side for days, logging disagreements, then switch | Alerts only |
| 5. The kiosk, last | 1.9 kiosk and public page | Riskiest change, after a week or more of the feed. Tried on the public page first; the old path kept for one release | Medium, contained |
| 6. App features | 2.9 zoom, the map part of 2.7, 3.4 (phone), the rest of 2.4/2.5, then the alerts part of 2.7 | Map parts are app-only; 3.4's direction of travel and 2.7's alerts need step 4 | None (app); low (alerts) |
| 7. Watch | 3.1 → 3.2 → 3.3 / 3.4 (Watch) | Straightforward once there is one feed to read | None |
| 8. Hardware v2 | 5.5 light sensor, 5.1 bezel, 5.2 presence, 5.3 978 MHz | As parts arrive: case, print, then software that changes nothing without the part. 5.5's first step (finding a real backlight control) is read-only and can be done anytime | Low |
| Factory image | 1.5 | Test-flash today's image soon, to prove the pipeline; rebuild after step 5 so gifted units carry the new architecture | None |

**Next, agreed 2026-10-03** (after the radar names and app setup work):
1. **Releases to RDU**: done 2026-10-04 (2026.10.04.1–.3), at the owner's call rather than 2–3 days apart: the polling fix, 2.18's radar side, 1.12, 1.13 and 1.9's switch to the core feed.
2. **1.12** visitor counts (#50).
3. **1.13** fleets (#51). Moved ahead of CarPlay because the family gift units need them.
4. **2.20** CarPlay (#49).

**Dependencies** (still true within the order above)

- 1.8 comes before 1.9, 1.10 and 2.8. 1.11 is independent.
- 2.7's alerts and 3.4's direction of travel need 1.10.
- 3.x needs 3.1 first; 3.4 extends 3.3.
- 1.5's final image comes after 1.9.

## Status

**Where we are (2026-10-09).** Phases 1, 2 and 4 are built apart from the
items below; what keeps most issues open is a check on the owner's iPhone,
iPad, Watch or car (label `needs-device-check`), a decision or action only
the owner can take (`needs-owner`), or parts (`needs-parts`). The audits are
tracked as issues: performance and scalability #69 (open), security #70 and
legal #71 (fixes done; open work in #52 and #62). Audit findings are filed
into their phase and scheduled, not built the day they are found, unless
they are security fixes.


| Item | State | Waiting on |
|---|---|---|
| 1.1 RTC battery | Software done: the installer reports the battery; `RTC_RECHARGEABLE=1` enables charging, and the factory image's `rtc_rechargeable` switch does the same | Fitting a cell and checking the clock survives a power cut |
| 1.3 Relay | **Done.** Live at relay.stratoscan.io (D1 attached; the old workers.dev address still answers); RDU reporting; fleet page password-protected | — |
| 1.4 Health reports | **Live**; RDU opted in and reporting every 6 h | — |
| 1.6 SD re-measure | **Done.** 2.25 GB/day in steady state (was 8.8): about 8 TB over 10 years against a rough 40–70 TB ceiling for a 128 GB card. Last fixes: 2-minute writeback batching, no Chromium shader disk cache. Remaining: journald ~1 GB/day, kept on purpose (logs that survive a crash are worth more) | — |
| 1.2 Storage off the SD card | **Not needed**, from the 1.6 measurement. Gift units use high-endurance SD cards. The fleet page flags any unit writing over 5 GB/day | Reopen #2 if a unit is ever flagged |
| 4.1 "What was that?" | Done: rewind button, closest passes from tar1090's in-RAM hour, track on radar | — |
| 4.2 Notable aircraft | Done: plane-alert-db weekly on each unit; neutral labels; no private names; PIA dropped | — |
| 4.3 Empty-sky screen | Done: clock, weather (Open-Meteo), today's tally after 30 s of empty sky | — |
| 4.4 Spoken announcements | Done: Piper + LJSpeech voice on the unit; setting off by default | — |
| 4.5 Year in review | Done: per-year counters; RDU's history carried over (44,332 visits in 2026) | — |
| 4.6 FlightAware feeding | Done: opt-in setup-page card; PiAware relays readsb; remote updates off; FR24 linked, not automated | Owner turns it on and claims the feeder |
| 2.2 Unit events | **Done.** `deploy/events.py` service on RDU; relay `POST /v1/events` live. First real events 2026-09-28: a US Army helicopter (ZEUS11), sent as notable + helicopter. Off by default on new units until a phone pairs (2.3) | — |
| 2.3 QR pairing | **Done.** A real iPhone paired with RDU from its screen (2026-09-28); RDU listed it and switched its events on. Unpairing from either side verified in the simulator | — |
| 2.1 Relay push | **Done.** Token-based APNs from the relay. Verified in the simulator, then on a real iPhone paired with RDU: the test notification arrived (2026-09-28) | — |
| 2.4 Widgets, Live Activity, StandBy | Widget done. **Live Activity done** and verified on a real iPhone (2026-09-28): RDU predicts a close pass (low, helicopter or notable, within 2 mi in the next 3 min), the relay starts a lock-screen / Dynamic Island countdown by push-to-start and ends it after the pass. Opt-in (Settings › Alerts › Approaching aircraft). Also: tap-for-details, compact labels, demo mode. **StandBy radar built** (181c308): a Radar widget (small and large) for StandBy and the home screen | A real-iPhone check of the StandBy widget |
| 2.5 Away mode, logbook, AR sky view | Away mode done and verified on a real iPhone (2026-09-28): the app and widget switch between the radar's home address and its public HTTPS page (Tailscale Funnel) as the phone leaves and rejoins home WiFi; the away address is learned from the radar. **Sky view verified on a real iPhone** (2026-09-30): hold the phone up and each aircraft's label (callsign, type, altitude, range) sits where it is in the sky, upright however the phone is held; tap for details, sideways too. Motion sensors plus the camera picture (ARKit never started on the phone). Away from the radar, opt-in: the aircraft around the phone from adsb.lol, location rounded to ~5 km. **Logbook built** (2fbf5cd) and installed on the owner's iPhone: today, all-time totals, records, what flies over, arrivals by hour, the regulars, this year | Sky view's "around me" away from home; the owner's look at the logbook |
| 1.8 Core feed | **Live on RDU** (2026-09-30, release 2026.09.30.8 plus the installer): `deploy/core-feed.py` serves `/api/aircraft`, labeled by `deploy/labels.py`, the one shared copy; `?network=1` adds the network's aircraft. Read-only on the public address (POST refused). 23 service checks, 14 parity checks | — |
| 2.8 Network aircraft in the app | Built (c8e25d9): the app reads the core feed, draws the network's aircraft hollow, counts "not heard", falls back to aircraft.json on radars without the feed. **Verified on a real iPhone with RDU** (2026-09-30): hollow network blips and the "not heard" count | — |
| 4.7 Quiet hours | **Done** (2026-09-30): Settings › Alerts › Quiet hours silences chimes and speech in a set window (default 22:00–07:00, half-hour steps) or sunset to sunrise; alerts still show; emergencies can sound; sounds you trigger in Settings still play. Off by default | — |
| 4.8 One nearby alert per half hour (#79) | **Done** (2026-10-23, release 2026.10.23.3): a plane flying circuits had lit RDU's panel 26 times in two and a half hours; the panel's nearby alert now waits 30 minutes per plane, like the phone's, and remembers across reloads | — |
| 1.7 Hung-radio recovery | **Done: recovered a real failure on RDU** (2026-09-30): the FlyCatcher dropped off USB at 16:50 ("Cannot enable", error -71; no under-voltage); the watchdog restarted readsb three times, then power-cycled USB at 16:57 and the radio came back, data flowing again within a minute. About 7 minutes of "No signal" in all | — |
| 2.10 Logo and app icon | **Done** (2026-09-30): the Climb mark in Stratosphere colors. App icon (light, dark, tinted) verified on a real iPhone; Watch icon. The logo on the radar's start-up and empty-sky screens, its settings and the setup page (live on RDU); in the app's header and Settings, the Watch glance, the widget and the Live Activity. Favicons; README header; social preview ("Window to the Sky"). Files in `assets/brand/`, all rights reserved, not MIT | The social preview uploaded on GitHub; the fleet page favicon with the next relay deploy |
| 2.11 iPad app | First version built (38352db): scaled-up radar and controls, details in a side panel, wall mode. Simulator only | A real iPad; landscape layout with the panel; wall mode at the iPad's own brightness, no dimming of its own (#214) |
| 2.7 Approaching me | **Live** (2026-10-01): relay deployed, RDU on 2026.10.01.1, the owner's phone opted in; RDU decrypts its location and watches for approaches to it. One countdown per aircraft per phone (3b46f89) | A real "approaching you" alert |
| 2.13 App without a radar | Built (45cf2ff): live aircraft around the phone from adsb.lol (one switch, on by default; rounded location), centered on you; radar view, Sky view, weather, themes; logbook and alerts explained as radar-only. 2026-11-15: Sky view no longer empty without a radar, the header and a refused location say what is happening, the demo's logbook shows, and "What a radar adds" is reached from the radar screen, Settings and the logbook; the screen names whose aircraft it shows; widgets say "No radar yet". 2026-12-11, built, not released: the aircraft come from FlyItalyADSB through the relay, asked about an area within about 30 miles of the phone | On a real iPhone with no radar paired |
| 2.14 App weather | Built (b7a5f81): rain and storms on the app's map, with a switch. Since #130 the radar is NOAA's, in the US only, replacing RainViewer (personal-use only). Since #134, on the app and the radar's screen alike, it is NOAA's quality-controlled weather radar: rain and snow only, without the speckle the raw radar showed on dry days (looked at every 5 minutes; the Iowa Environmental Mesonet's tiles only while NOAA is down). Lightning (RealEarth) was removed everywhere in #132, with no switch left | Seen with real rain in view |
| 2.15 App color themes | Built (826a16e): the kiosk's four themes, Daylight by default; map filter and labels follow; logo light/dark | The owner's look on the real phone |
| 2.16 Alerts about where I am | Built and live (relay 5b11035 deployed, unit release 2026.10.01.4 on RDU, app 9276216): Settings › Alerts › "Nearby alerts are about" My radar / Where I am / Both. Low overhead, helicopter and notable alerts measured from the phone's encrypted location, titled "near you"; emergencies still go to every phone. Within the radar's reach only. Since 2026-12-20 "Where I am" means within about 100 nm of the radar only: the radar measures nothing for a phone farther away, sends emergencies to each phone within reach, and the radar's own lock-screen countdown and emergencies no longer go to a "Where I am" phone | Away from home: an alert near the phone, none for the house |
| 2.17 Radar names | **Verified** on a real iPhone and RDU (2026-10-02): a Name setting on the radar (its screen and the setup page), suggested from the home airport's city; carried in the pairing code; a paired phone follows a rename when it's home, unless it was named on the phone. LAN only: not on the public page, not on the relay | — |
| 2.18 Set up from the app | Built: one QR code on the first-run screen; the app joins the setup network, claims the radar (admin password kept in the Keychain), sets location, airport, time zone, region and name from the phone, sends the home WiFi (the radar joins and confirms in the background), and pairs with a code only the phone holds. Tested in the simulator against the real setup server with a stand-in for setupd; also fixed the setup page's time-zone and update buttons, which had never saved | A real first-time setup: needs a radar that hasn't been set up (a gift unit) |
| 1.11 Radar drawing cost | **Done** (2026-09-30, release 2026.09.30.12): GPU process 96% → 37% of a core, Chromium total 128% → 52%. Aircraft canvas at 5 fps with the sweep on the compositor (smooth), and labels that touch the page only when something changed. Measurements on #35 | — |
| 1.12 Visitor counts | **Live on RDU** (2026.10.04.1/.2): counts in the public gateway (daily-salted hash, kept in memory only; counts saved 90 days); Funnel passes the visitor's address, so visitors are counted, not just views; the owner's app counted apart; on the radar's Statistics, the setup page and the app | The owner's look at the counts |
| 1.13 Fleets | **Live** (relay 2026-10-03, RDU 2026.10.04.1): fleets created on /fleet with a shown-once invite code and administrator link; administrators' page at /f; radars join or leave on their setup page | Create the family fleet and join RDU |
| 1.9 Kiosk and public page on the core feed | **Done** (2026.10.04.3): the default on both, checked live (no visitor contacts adsb.im or adsbdb; same aircraft, routes and owners as the old path). **The old path was removed on 2026-10-08** after a quiet week: the page reads only `/api/aircraft`; no `aircraft.json`, adsb.im or adsbdb from a visitor's browser (pinned by `tests/test_kiosk_core_only.py`) | — (live on RDU since 2026.10.08.3) |
| 2.20 CarPlay | Built: the approach countdown's small layout (already declared for the Watch) is what iOS 26 shows on CarPlay, so it is there; its minutes are now large enough to read at a glance. The text "Aircraft overhead" widget is offered for CarPlay; the radar-drawing widget is kept off it. No CarPlay app (not one of Apple's categories) | In a CarPlay car on iOS 26: the countdown during an approach, and the widget on the CarPlay screen |
| 2.9 Zoom | **Verified on a real iPhone** (2026-09-30): pinch from 20 nm to 1 nm on any spot (it stays under the fingers), double-tap to zoom in on a spot, drag to move, follow an aircraft, center on the phone. The app's map is now at the radar's true scale (63e21ed; it had been drawn at twice it) | Kiosk zoom (optional) |
| 2.7 Location-aware app | Map part **verified on a real iPhone** (2026-09-30): a "You" marker where the phone is, and center-on-me; location stays on the phone. The alerts near the phone are 2.7 Approaching me and 2.16, both live | — |
| 3.4 Approach compass | Built: the approach alert says where the aircraft comes from and heads (258778f, relay deployed 2026-09-30); a live compass in the app (a165624, **verified on a real iPhone** 2026-09-30: it points at the aircraft); a north-up dial on the Live Activity | A real approach alert with the new wording; the Watch |
| 3.1 watchOS app | Built (037b07a): a glance radar and complications, fed by the phone; runs in the Watch simulator. The maintainer's Watch can't be reached by Xcode (2026-09-30): not listed after re-pairing, Bluetooth off, the iPhone's hotspot, and everything on one Wi-Fi; the Watch never offers itself for pairing on the network, so Developer Mode never appears. A development build is refused without it | Install through TestFlight once the App Store Connect record exists |
| 3.2 Wrist taps, Smart Stack | Smart Stack Live Activity built (4853ebc); distinct taps not started | A real Watch |
| 5.4, 5.5 | Planned 2026-09-29 as issues #26, #27 | — |
| 1.14 Security follow-ups (#52) | **All nine built 2026-10-08**: the events service as its own user; per-address sign-in throttle; fleet administrator links that rotate (relay live); the watchdog as a long-running service; a hash-based Content-Security-Policy for the public page, with violations counted; a managed unit's firewall (SSH over the tailnet only), write rule, narrow sudo rule and per-fleet key (installer, MANAGED=1); socket timeouts on every service; the app's setup flow over https pinned to the radar's own certificate (its first cut was inert: the certificate directory was closed to the setup server; fixed 2026-10-09, with the app refusing plain http when the radar reports a certificate) | All live on RDU (2026.10.08.3, and the watchdog service and events user switched by hand on 2026-10-08). CSP enforced since 2026-10-12 (a visitor's session through the gateway reported nothing; `CSP_ENFORCE=0` returns it to report-only); items 6, 8 and the pinning handshake checked on the first managed unit |
| 1.16 Staged releases (#63) | **Live on RDU** (2026.10.09.4): each release carries a signed `rollout.json` (ring 0–3, paused); a unit installs only inside its ring (`/etc/stratoscan/ring`, RDU 0, installer `RING=`, managed units 1, none means 3); `release.sh rollout <version> --ring N` widens after a 24 h canary soak, `--pause` stops the spread; releases are built from the commit (`--commit REF` for a hotfix) and refused unless pushed, clean and newer than the last | — |
| 1.17 Shared cache (#64) | **Live** (relay 2026-10-09, RDU 2026.10.09.6): `/v1/net/disc`, `/v1/net/routes`, `/v1/net/owner` on the relay; `network-compare.py` and `core-feed.py` use them when health reports are on, adsb.lol/adsb.im/adsbdb directly otherwise. The app's side is 2.29 (#68). Since 2026-12 (#118) routes come from `POST /v1/routes`, answered from VRS standing data (CC0) that only the relay fetches; `/v1/net/routes` answers 503. 2026-12-11, built, not released: the network's aircraft come from FlyItalyADSB (CC BY-SA 4.0) instead of adsb.lol, asked only by the relay (`GET /v1/net/aircraft`, for a place rounded to 0.5°, a copy shared for up to 2 minutes, paced to the plan's monthly limit). A radar with health reports off has no network aircraft, and none go out on a radar's public address. `/v1/net/disc` stays for radars and apps from before | — |
| 5.3 978 MHz receiver (#24) | **Done** (2026-10-20): the FlyCatcher's second radio, decoded by dump978 and fed into readsb, so UAT aircraft join every screen; radios picked by USB product name since both halves share a serial (live on RDU since 2026-10-10; installer, image and updater carry it). The first 978 aircraft came on 2026-10-18, once the 978 whip's connection was re-made, and nine by 2026-10-20. Some are on both bands, but on 2026-10-20 a small private plane at 6,400 ft showed on the radar from 978 alone: readsb had only the messages it makes from the 978 reports, about three per report, and none of its own from 1090. The power safeguard pauses the decoder while the 5 V dips (#53) | — |
| 1.22 OS updates (#73) | **Done** (2026-10-17): the held packages move on a tested path through the release rings (RDU took Chromium 154 and kernel 6.18.50 on 2026-10-13, the kernel through a tryboot trial); a weekly quiet restart after patches; each radar's patch state in its heartbeat; the relay flags a radar that stops patching or has security updates waiting a week | — |
| 5.7 Power (#53) | **On RDU** (2026-10-17): a 12 V USB-C trigger board and a 5.2 V regulator, into the Pi's own USB-C through a short pigtail, with `usb_max_current_enable=1` from the installer ([docs/power-fix.md](power-fix.md)). No under-voltage since; through the panel-mount extension it was about nine an hour. Case parts drawn: `power_trigger_mount` and `power_regulator_tray` | A week at `0x0`, and the parts fitted in the case |
| 1.5 Factory image | Built: CI produces a 1.6 GB image that passes its checks (working unit, no per-unit secrets, GPL sources attached). Rebuilt as StratoScan several times since 2026-10-13; the latest, 2026.10.18, carries the screensaver's start-up fix, full USB current for the power fix and the speakers' 70% start. Not yet published | A test flash on a spare SD card |
| 2.21–2.28 App batch (2026-10-08) | **Built, all eight** (ac6e235, 5b24eb2, b80e494, and the kiosk's touch pan/zoom): one network switch, full-screen map, pan and zoom anywhere with the network's aircraft around the view, visible network aircraft (kiosk too, release 2026.10.08.1), trails, alerts by type and route (relay and unit live), airline logos on labels, details and alerts, alerts that open the app on the aircraft (phone and Watch). Verified in the iPhone and iPad simulators against RDU and with a simulated alert | The owner's iPhone and Watch: a real alert with its logo, and the view away from home |
| 2.12 Sky view tracks (#40) | Built (ea51dcf, 2026-10-01): a fading line through each aircraft's last couple of minutes and a dotted one along its track for the next minute, projected like the labels; for the nearest five, and the one tapped or being found | Outdoors on a real iPhone: the lines follow the aircraft's real path |
| 2.29 The app through the shared cache (#68) | Built (2026-10-23): with a radar paired, the network's aircraft come from the relay's discs when one disc holds the view, and the relay sends only the aircraft in it (`near`: a few hundred bytes, not the ~100–400 KB disc); a phone never fetches for the others, so on a miss it asks adsb.lol as before and leaves that disc alone for 30 s. Routes through the relay too. 2026-12-11, built, not released: every phone, paired or not, asks the relay's `/v1/net/aircraft` and nothing else. Tested in the simulator against the new relay code run locally (`wrangler dev`): hits, misses and an unreachable relay | Relay deployed and the app on the owner's iPhone (2026-10-27); left: the iPhone away from home |
| 1.24 Quieter logs (#78) | **Done** (2026-10-25): 3,041 journal lines a day on RDU (2026-10-22) down to 982 (2026-10-24), about 120 MB a day less written to the card. Releases 2026.10.23.4–.5 plus hand-installed unit files (kiosk --log-level=3, screensaver LogLevelMax=notice, a tailscaled LogFilterPatterns drop-in), which the installer carries | — |
| 1.25 WiFi survives a power cut (#80) | **Done**: released in 2026.10.27.1, and on 2026-10-28 a power cut 85 s after a boot left the profile and password intact (the radio's slow rejoin that boot is #92); a0d3262, 0572645: the installer moves netplan-backed WiFi profiles to NetworkManager keyfiles and drops their YAML; the watchdog raises the setup hotspot at once when no WiFi network is saved at all. RDU's own WiFi is already a keyfile, and its two empty netplan files were removed by hand | The installer on the next hand-built unit |
| 1.26 Public address self-repair (#82) | **Released** in 2026.10.27.1 (RDU, 2026-10-27); d5c56d8: every 10 minutes the radar checks its public name in public DNS (over HTTPS) and fetches receiver.json through Funnel; after 30 minutes down it re-applies Funnel the way the setup switch does (only an address the owner turned on, gateway guard first, at most hourly and four a day). The panel's pill and the app at home say so | A test on RDU with Funnel turned off by hand (the first check after the release read ok) |
| 4.9 Take-off sound at power-on (#81) | **Released** in 2026.10.27.1 (RDU, 2026-10-27); 818a668, with the cc53c46 fix: the radar reports whether this boot was a power-on (PM_RSTS HADPOR), and the panel plays a synthesized take-off once, through the usual volume, mute and quiet hours | The owner's plug-in test, and a reboot that must stay silent |
| 1.27 WiFi keeps trying (#83) | **Done**: released in 2026.10.27.1 (dff1a54) and set on RDU's saved network by hand, 2026-10-27: setupd and the installer set `autoconnect-retries 0` on the radar's WiFi profiles, so NetworkManager never gives up after a router outage. A router-off test will show it |
| 2.30 Trails at open (#84) | **Done**: released in 2026.10.27.1 and confirmed on the owner's iPhone 2026-10-28; 6e07f5c: the core feed keeps 15 minutes of trail per aircraft at `/api/trails`, and the app seeds each aircraft's trail from it when it opens. Tested end to end in the simulator against a local core feed |
| 1.28 No unbounded waits (#86) | **Released** in 2026.10.27.1 (RDU, 2026-10-27), the relay deployed the same night (built 2026-10-26; 28876c4, 480e6ee, 0a81b23, fee0f54, 79d37f4, 630627a, 7d79842): an audit of every outside call found 99 waits, 14 of them on something a person waits on. Now every request has a limit (the app's capped sessions, `AbortSignal.timeout` in the pages and the relay, timeouts on every urlopen and subprocess on the radar); the app's network view runs beside the radar poll, not inside it; the core feed and network-compare answer from their caches and refresh behind; the kiosk draws before its config and position answer; pushes to different phones no longer wait on each other. Tests scan each area for a call without a limit. Checked in a browser with the radar unreachable: the kiosk draws within seconds. On the first night the radar gave up on a slow Overpass after 30 s, as meant. Waits for a router-off test and the app at home and away |
| 1.29 Runways from the radar (#87) | **Released** in 2026.10.27.1 (RDU, 2026-10-27) (built 2026-10-26; 5aa80fa, 375cb6e, 3bd99c0): offline-map.py writes `runways.geojson` (Overpass, 0.05° rounded box, a 2-minute limit since 2026-10-28, monthly); core-feed serves `/api/runways` with an ETag; the pages read it and no longer contact Overpass (gone from the CSP); the app asks its radar first and Overpass only without a radar or a copy. docs/privacy.md and THIRD_PARTY_NOTICES updated. That night a busy Overpass took 44 s to start answering, past the first 30 s limit; the 02:20 retry got through, and RDU serves its runways. The limit is 2 minutes from the next release |
| 2.31 Network view through the radar (#88) | **Released** in 2026.10.27.1 (RDU, 2026-10-27), app only (built 2026-10-26; e574024, 364e95c): with the radar answering and the view's middle within 100 nm of it (and no wider than one disc), the app asks the radar's `/network/around` first, with the middle rounded to 0.05°, and falls back to the relay, then adsb.lol, on no answer, a refusal, an old or empty pending answer; never for a view centered on the phone or, away from home, one the phone is inside. 2026-12-11, built, not released: at home only, with the relay as the one fallback; the radar's public address no longer has the network's aircraft, so away from home the app asks the relay. Tested against a stand-in radar; near home confirmed on the owner's iPhone 2026-10-28; waits for the fall-back with the radar off |
| 2.34 to 2.67, 3.5, 3.6, 4.10 to 4.36 Watches (#149) | Built: hidden aircraft known and never alerting (2.37, 2.38), the saved watch list (2.39) and notable groups (2.40). Built and not yet tried on a phone: the rules (2.41) as two engines, the phone's and a copy for the radar, which agree on the same fixture cases for matches, estimates and moments (nothing on a radar runs its copy yet); route airport coordinates (2.42); one look on the map and a banner (2.43); adding a flight by hand (2.44); finding it and asking which aircraft when unsure (2.45); the estimated path (2.46); the moments as banners while the app is open (2.47); following through gaps (2.48); the flight's trail on the phone (2.49); and the phone's part of keeping an eye on one aircraft (2.56). All of it works only while the app is on screen. The owner has read the privacy review (2.36) and answered its questions, so three of the build's four switches are on: asking the relay for the route of a flight that is not on screen (scheduled airlines only, once when the number is finished, retried at most hourly and six times a day), the app's own questions to the network within its budget (about 20 an hour and at most 120 a day with a radar, 10 and 40 without), and keeping an eye on one aircraft the radar has identified. The fourth, a timed landing notice, stays off. Everything else is not started | Device checks for the built rows (#161 to #166, #170, #171, #179), counting the questions on a phone; a check that request logging is off for the relay (the review's F6); one radar release carrying the radar's copy of the rules before stage C |
