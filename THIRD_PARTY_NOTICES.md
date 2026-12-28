# Third-party notices

StratoScan's own code, enclosure designs and documentation are MIT-licensed
(see [LICENSE](LICENSE)). This file lists everything else the project ships
or uses, under what terms, and how each obligation is met. Reviewed
2026-09-27 and audited 2026-10-09 against each service's current terms;
re-check it whenever a dependency or data source is added.

## Shipped in this repository

| Component | Where | License | How the obligation is met |
|---|---|---|---|
| [MapLibre GL JS](https://github.com/maplibre/maplibre-gl-js) 6.14.0 | `vendor/maplibre-gl.mjs`, `maplibre-gl-worker.mjs`, `maplibre-gl.css` | BSD-3-Clause | The license header is kept intact at the top of the vendored file. |
| [MapLibre Native (iOS distribution)](https://github.com/maplibre/maplibre-gl-native-distribution) | `ios/` (Swift package, resolved at build time) | BSD-2-Clause | Not vendored. The iOS app's About/credits must carry its notice when the app ships. |
| Sound effects (kitten, plane themes) | `sounds/` | CC0 1.0 | No obligation. Sources and processing are still credited in each theme's `CREDITS.md`. |
| [OurAirports](https://ourairports.com/data/) airport table | `deploy/airports.json`, and the app's shorter copy of it, `ios/StratoScan/App/Assets.xcassets/Airports.dataset/airports.tsv` (written by `scripts/app-airports.py`) | Public domain | None required; credited in the README, the app's Credits and the first line of its copy. |
| [Chakra Petch](https://github.com/m4rc1e/Chakra-Petch) typeface (outlined in the wordmark) | `assets/brand/logo-*.svg`, `social-preview.png` | SIL Open Font License 1.1 | The license travels with the outlines as `assets/brand/FONT-OFL.txt`. The font itself is not shipped. |
| Screenshot | `docs/screenshots/kiosk.png` | Map is an OpenStreetMap-derived work (ODbL) via OpenFreeMap / OpenMapTiles | Credited under the image in the README. Centered on RDU airport, not a private address. |

The StratoScan logo and icons (`assets/brand/`, the app icons, the favicons)
are the project's own, all rights reserved rather than MIT: see
[assets/brand/LICENSE](assets/brand/LICENSE).

Airline names and colors in `index.html` are factual identification of the
operator, not logos or artwork.

## The relay (`relay/`)

| Component | License / terms | Notes |
|---|---|---|
| [Cloudflare Workers + D1](https://www.cloudflare.com/terms/) | Cloudflare's Terms of Service | Runs on the maintainer's own account. Units call it only if their owner opts in. |
| [Wrangler](https://github.com/cloudflare/workers-sdk) | MIT OR Apache-2.0 | A development and deploy tool (`devDependencies`); not shipped to units or deployed. |

On the unit, health reports are signed with
[python3-cryptography](https://github.com/pyca/cryptography) (Apache-2.0 OR
BSD-3-Clause), installed from Debian, not vendored here.

## Fetched at runtime (not redistributed)

These are called by a running unit or browser. The project redistributes
none of their content; each is used within its published terms.

| Service | Used for | Terms | How we comply |
|---|---|---|---|
| [OpenFreeMap](https://openfreemap.org/) | Basemap style and tiles | Free, including commercial use. Attribution "OpenFreeMap © OpenMapTiles Data from OpenStreetMap" is required. | Shown in the map's attribution control on the radar's screen and public page (from the style's own source attribution); in the iPhone/iPad app, as a credit line on the map ("MAP © OPENSTREETMAP · OPENMAPTILES · OPENFREEMAP") that opens About & credits. |
| [Protomaps daily builds](https://maps.protomaps.com/builds/) | The per-unit offline fallback map (`deploy/offline-map.py`) | ODbL Produced Work of OpenStreetMap. Free; "© OpenStreetMap" must be visible. | The offline style's attribution reads "© OpenStreetMap contributors · Protomaps". Only this unit's own area is extracted, on the device. |
| [Protomaps basemaps-assets](https://github.com/protomaps/basemaps-assets) fonts | Offline map labels (Noto Sans) | SIL Open Font License 1.1 | Downloaded to the device, not redistributed by this repo. |
| [OpenStreetMap](https://www.openstreetmap.org/copyright) via [Overpass API](https://overpass-api.de/) | Runway and taxiway outlines | ODbL | Covered by the map's OpenStreetMap attribution, and the radar's stored copy names its source and license. Asked by the radar itself (`deploy/offline-map.py`) about once a month, for a box round it centered to ~5 km, with a descriptive User-Agent and backing off after a failure; its screen, its public page and the app read that copy (`/api/runways`). The app asks Overpass directly only when it can't reach its radar and has no copy of its own. Well within fair use. |
| [Nominatim](https://nominatim.org/) | Geocoding the address typed during setup | [Usage policy](https://operations.osmfoundation.org/policies/nominatim/): ≤1 request/s, identifying User-Agent, attribution | Setup-only and user-initiated, one request per address, with a descriptive User-Agent (`deploy/setupd.py`). |
| [NOAA National Weather Service](https://www.weather.gov/disclaimer) | Weather radar overlay in the US: NEXRAD base reflectivity, quality controlled (MRMS), from NWS's `radar_base_reflectivity` map service, so only rain and snow show | US government work: public domain, free for any use including commercial; NOAA asks to be credited as the source. | Credited "Weather radar: NOAA National Weather Service" in the map's credits while its tiles show (in the iPhone/iPad app, "Radar: NOAA National Weather Service" in the map's credit line), and in the app's About. Asked for map tiles only, every 5 minutes at most, and only where the radar covers (the US). (Replaced RainViewer, which was personal-use only, in #130; the main source since #134, because its quality control removes the clear-air speckle of the raw radar.) |
| [Iowa Environmental Mesonet](https://mesonet.agron.iastate.edu/disclaimer.php) (Iowa State University) | The same NEXRAD radar, raw: its n0q composite as map tiles (`/cache/tile.py/1.0.0/nexrad-n0q-900913`), used only while NOAA's tiles fail | Public domain, "may be used freely by anyone for any lawful purpose"; attribution "would be appreciated"; use at your own risk. No published rate limit. | Credited "Weather radar: NOAA NEXRAD via Iowa Environmental Mesonet" in the map's credits while its tiles show (in the iPhone/iPad app, "Radar: Iowa Environmental Mesonet (NWS NEXRAD)"), and listed in the app's About. Asked only while NOAA does not answer, for 30 minutes before NOAA is tried again, once per 5-minute mosaic at most. |
| [Open-Meteo](https://open-meteo.com/en/terms) | Current weather on the empty-sky screen | **Free for non-commercial use** (≤10,000 calls/day); data CC BY 4.0 | Credited "Weather: Open-Meteo.com" on screen. Asked every 20 min at most, only while the screen is showing, with the position rounded to ~1 km. **A commercial product must use their paid API or another source.** |
| [planespotters.net](https://www.planespotters.net/photo/api) | Aircraft photos | Photo API terms (read 2026-10-09): free, no key; the photographer credited in text beside the image; the thumbnail must lead to the photo's page (a plain link in a browser; on a kiosk "an NFC tag or a QR code", not a URL as text); images loaded straight from their CDN by the browser or device that shows them, URLs unchanged, nothing stored; API JSON cached at most 24 h; a device must send a descriptive User-Agent with a contact; re-exposing the API through your own API is prohibited. | The kiosk (a device) asks through the unit's photo proxy, which sends `StratoScan/1.0 (+contact; ADS-B radar display)` (the contact from `STRATOSCAN_CONTACT`), caches JSON 24 h, and returns a QR code of the photo's page that the panel shows beside the credit. A browser -- the public page, the LAN, the iPhone app -- asks their API itself (CORS, with Origin or a contact User-Agent), so the unit's proxy is local-only (the gateway refuses `/photo` on the tunnel). Images come from their CDN unchanged; the thumbnail and the credit link to the photo's page. |
| [Wikimedia Commons](https://commons.wikimedia.org/) and [Wikidata](https://www.wikidata.org/) | A "type photo": a picture of the aircraft's type, marked as the type and not this aircraft, shown when there is no photo of the aircraft itself (#216). The pictures are a curated table, `shared/type-photos.json`, keyed by ICAO type designator and built by `scripts/type-photos.py` from each type's Wikidata item (its image, P18, or a file picked by hand from its Commons category); the same table serves the radar's screen and the app, with or without a paired radar | Per-file licences. Only CC0, public domain, CC BY 2.0-4.0, CC BY-SA 2.0-4.0 (any port) and the UK Open Government Licence are kept, with empty Commons Restrictions, and only photos (no drawings). GFDL-only files are left out: that licence wants its full text beside the picture. Wikidata itself is CC0 | The table holds links and credit lines only; no image is copied into this repository. Images come from upload.wikimedia.org / thumb.wikimedia.org at Commons' standard 330 px width, unchanged and uncropped: the radar's screen and browsers at home get them through the unit's photo service (`deploy/photo-proxy.py`, `/photo/type?code=`), which fetches each once with its descriptive User-Agent and keeps it, and the public page loads them from Wikimedia itself. Each is shown with its credit, "<type> · type photo, not this aircraft · Photo: author · licence · Wikimedia Commons", linked to its Commons file page (which carries the full licence) in a normal browser, and with a QR code of that page on the kiosk. The build script asks Wikidata and Commons at most once a second with a descriptive User-Agent and keeps their answers in a local cache, so it is about one request per type, ever; re-run it now and then so deleted or relicensed files drop out. A type with no table entry gets a drawn outline, the project's own (it replaces the Material Icons glyph the frame used to show). Nothing searches Wikipedia any more: the unit's live lookup by type name (#33) is gone. |
| [plane-alert-db](https://github.com/sdr-enthusiasts/plane-alert-db) | Notable-aircraft list (air ambulances, police, military, historic…) | ODbL 1.0 (database), DbCL 1.0 (contents) | Fetched weekly by each unit (`deploy/notable-db.py`), never copied into this repository, so no share-alike obligation attaches to it. Credited "Notable list: plane-alert-db (ODbL)" wherever an entry is shown. PIA aircraft are dropped, and names are kept only for military, government and police. |
| [FlyItalyADSB](https://flyitalyadsb.com) | The aircraft other people's receivers hear: the network comparison ("ghost" aircraft, receiver scorecard), views beyond the ring, and the app away from its radar or with none | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). One API key per product, kept on our own server; our relay may cache for our own radars and apps; republishing the data as a feed or API for others is not allowed. | Fetched only by the StratoScan relay (`relay/src/aircraft.js`, since 2026-12-11), within the plan's monthly and per-minute limits, and kept 2 minutes. Only signed radars and phones are answered, and network aircraft never go out on a radar's public address. Changes made: cut to the area asked for and to the fields shown. Credited "Flight data: FlyItalyADSB (flyitalyadsb.com), CC BY-SA 4.0" in every relay answer, on the radar's scorecard, and in the app's details and Credits, with "DATA: FLYITALYADSB (CC BY-SA 4.0)" on the app's map. |
| [adsb.lol](https://www.adsb.lol/privacy-license/) | The same, for radars and apps from before 2026-12-11 only | ODbL 1.0 | Nothing current asks it. Until they are updated, older radars and apps do, with rounded coordinates, and share answers through the relay's old `/v1/net/disc`; they show "Network data © ADSB.lol contributors, ODbL 1.0". |
| [Virtual Radar Server standing data](https://github.com/vradarserver/standing-data) | Flight routes (the airports a flight number serves) and those airports' names and places | CC0 1.0 (public domain) | Fetched only by the StratoScan relay (#118), from raw.githubusercontent.com with jsDelivr as the fallback: route files cached 24 h, airport files 7 days, a failed file not asked for again for 2 minutes. Radars and phones never fetch it themselves; they ask the relay's `POST /v1/routes` with callsigns only, no positions. Credited "Route data: Virtual Radar Server standing data (CC0), contributed by VRS users". VRS does not endorse StratoScan, and nothing says it does. |
| [adsbdb](https://www.adsbdb.com/) | Registered owner of private aircraft | Free public API (MIT code; "be reasonable"); its aircraft data comes from PlaneBase, a members-only database whose terms are not public | Looked up once per aircraft by the unit, with failures backed off. Owner names are personal data: the audit of 2026-10-09 recommends showing them only on the owner's own screens, never the public page, and sourcing US tails from the FAA's public registry before any sale. |
| [Google Fonts](https://fonts.google.com/) | JetBrains Mono and Inter | SIL Open Font License 1.1 | Loaded from Google's CDN, not redistributed. |
| Google's favicon service (`www.google.com/s2/favicons`) | The iPhone app's airline marks (#60): an airline's own site icon beside its name on labels, details and alerts | An undocumented endpoint with no published terms; free today, revocable without notice. The marks are the airlines' trademarks, used only to identify the airline (nominative use). | Fetched by the phone and kept there; nothing about the owner is sent. Behind the "Airline marks" switch in Settings, off by default (`AirlineLogos.defaultOn`) until marks with clear rights exist; the name alone is shown without them. DuckDuckGo's icon service, the fallback until 2026-12-28, was removed: its [acceptable use policy](https://duckduckgo.com/acceptable-use) bars showing its services inside another service. |
| [python-qrcode](https://github.com/lincolnloop/python-qrcode) (Debian `python3-qrcode`) | Draws the phone-pairing QR code on the unit | BSD-3-Clause | Installed from Debian on the unit; not copied into this repository. |
| [uhubctl](https://github.com/mvp/uhubctl) (Debian `uhubctl`) | Lets the watchdog cut USB power to revive a hung radio | GPL-2.0 | Installed from Debian on the unit and run as a separate program; not copied into this repository. Source via Debian (image `MANIFEST.txt`). |
| [tar1090 aircraft database](https://github.com/wiedehopf/tar1090-db) (the Mictronics aircraft database, with privacy flags from [ADS-B Exchange](https://www.adsbexchange.com/)) | Aircraft type and registration from the ICAO hex. Also each aircraft's privacy flags: whether its operator asked the FAA to limit its tracking data (LADD) or flies under a privacy address (PIA). StratoScan uses those two flags only to leave such an aircraft alone: no notable mark, no alert, no watch, no follow | Types and registrations: ODC-By 1.0, as the sdr-enthusiasts projects credit it; upstream's README names Mictronics as the source and states no license itself. Privacy flags: they originate with ADS-B Exchange and reach tar1090-db through its database; no license is stated for them, by ADS-B Exchange or by tar1090-db | Read from the device's own tar1090 install at runtime, never copied: the flags are element 2 of each aircraft's row there, as old as that install, and no list of flagged aircraft is kept in this repository. So that an aircraft flagged since the install is left alone too, each unit also fetches tar1090-db's `aircraft.csv.gz` weekly (`deploy/aircraft-flags.py`) and keeps from it only the addresses flagged LADD or PIA: no registration, type or owner, in a file outside its web root that nothing serves. A radar's feed gives each aircraft's two flags as a number (`dbFlags`), which the same install already serves for all but the aircraft flagged since. Credited "Aircraft types and registrations: Mictronics aircraft database via tar1090-db, ODC-By 1.0. Privacy flags (FAA LADD and PIA): ADS-B Exchange, via tar1090-db; no licence stated." on the kiosk's statistics screen and in the app's Credits. |
| [GitHub Releases API](https://docs.github.com/) | Signed OTA update delivery | GitHub Terms of Service | Unauthenticated, twice-daily checks per unit. |

## Software the device image depends on (installed, not shipped here)

`readsb` (GPL-3.0-or-later), `tar1090` (GPL-2.0-or-later), `dump978`
(GPL-2.0-or-later, the 978 MHz decoder, built from
[flightaware/dump978](https://github.com/flightaware/dump978)), Raspberry
Pi OS / Debian packages, Chromium, Tailscale, and lighttpd are installed on the
device from their own distributions. This repository contains no code from
them. **A pre-built device image would redistribute these**, and must then
include their licenses and offer the GPL components' source. See the
factory-image work in [docs/ROADMAP.md](docs/ROADMAP.md).

## Spoken alerts (installed by the installer, not shipped here)

| Component | License | Notes |
|---|---|---|
| [Piper](https://github.com/OHF-voice/piper1-gpl) `piper-tts` 1.8.0 | GPL-3.0-or-later | Installed from PyPI into its own virtualenv, and run as a separate program (`deploy/tts-service.py` talks to it); not linked into or shipped with this MIT code. It bundles espeak-ng data (GPL-3.0). |
| [ONNX Runtime](https://github.com/microsoft/onnxruntime) | MIT | Piper's dependency, installed from PyPI. |
| [LJSpeech voice](https://huggingface.co/rhasspy/piper-voices/tree/main/en/en_US/ljspeech) `en_US-ljspeech-medium` | Trained on the public-domain LJ Speech dataset | Chosen because many Piper voices come from non-commercial datasets. Downloaded by the installer. |

A pre-built device image would redistribute these, and must then include
the GPL source offer (see the factory-image item in the roadmap).

## Opt-in FlightAware feeding (installed only when the owner turns it on)

| Component | License / terms | Notes |
|---|---|---|
| [PiAware](https://github.com/flightaware/piaware) | BSD-2-Clause | Installed from FlightAware's own apt repository, via their `flightaware-apt-repository` package, pinned by SHA-256 in `deploy/feeding.py`. Not shipped here, and must not be baked into a device image. |
| [FlightAware](https://www.flightaware.com/about/termsofuse) data sharing | FlightAware's terms of use | The owner accepts them by turning the option on. The setup page says plainly that the antenna's exact location is shared. |
| [Flightradar24 feeder](https://www.flightradar24.com/build-your-own) | Proprietary | **Not installed or automated by this project.** The setup page links to FR24's own instructions. |

## Not a license issue, but worth knowing

- **Trademark.** "Flightradar24" is a registered trademark of Flightradar24 AB.
  This project was called "FlightRadar" until 2026-09-28 and was renamed
  "StratoScan" to stay clear of it. Some internal identifiers (the
  `/opt/flightradar` install path, `flightradar-*` service names,
  `FLIGHTRADAR_*` settings) keep the old name so units already in service
  update cleanly; none of them is shown to people using the device.
- **Registered-owner names** shown for private aircraft come from public
  national registries (via adsbdb). They are shown on the device, never
  stored in this repository.
