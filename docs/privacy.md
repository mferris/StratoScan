# StratoScan privacy policy

*Last updated 2026-11-17.*

StratoScan is an open-source radar for the aircraft flying over your home,
built around a receiver you own. This page covers the StratoScan radar, the
StratoScan iPhone app, and the small StratoScan relay service that connects them.
The code for all three is public at
[github.com/mferris/StratoScan](https://github.com/mferris/StratoScan).

## The short version

- Your radar's exact location never leaves it. Its public page shows its
  position rounded to about 1 km, and nothing on it is measured from the
  exact spot: no count of close passes or of the aircraft in its ring, and
  the farthest and closest contacts only in whole nautical miles, at most a
  day fresh, without the aircraft or the time (since 2026-10-26). The
  radar's own screen and the app at home show all of it.
- The app uses your phone's location only if you ask it to show you on the
  radar, and only on the phone. One exception: with the public network on
  (Settings › Public network, one switch, on by default), away from your
  radar, beyond its 20 nm, or with no radar, the app asks for the aircraft
  around you, with your location rounded to about 5 km: from the StratoScan
  relay's shared copy when a radar is paired and the relay has them, else
  from adsb.lol. It doesn't track you and shows no ads.
- The relay keeps the minimum it needs to deliver alerts, and deletes it
  when it's no longer needed.

## The radar

The radar receives aircraft broadcasts with its own antenna and keeps that
data on the device. It sends data off the device only for features you
turn on:

- **Phone alerts** (on when you pair a phone): short messages about notable
  aircraft, emergencies, helicopters and low aircraft nearby. Each message
  names the aircraft and gives its distance rounded to half a nautical
  mile with a compass direction, and the direction the aircraft is
  traveling (which it broadcasts itself). It never includes a position.
  The text of an alert passes through the relay (kept up to 48 hours) and
  Apple's push service in the clear, as push notifications do. When the
  alert is about a well-known person's aircraft, that text names the person
  (from the list kept on the radar), so the name passes through too.
- **The radar's name** (from its home airport's city unless you choose one)
  stays on your home network. It's in the pairing code on the radar's
  screen, so a phone you pair shows it, and a paired phone reads it again
  when it's home. It's not on the public page and doesn't go to the relay.
- **Visitor counts for the public page** (when the radar has one): how many
  page views and visitors, by hour, device type and referring site, kept
  90 days on the radar for its owner. No cookies. A visitor is recognized
  for one day by a code made from their address with a key that is thrown
  away at midnight and never written down; only counts are saved. Nothing
  identifies a visitor, and the counts don't leave the radar unless it's in
  a fleet (roadmap 1.13).
- **Health reports** (off unless you turn them on): software version,
  receiver health, storage wear, temperature, how many times the power
  dipped. No location, no network details, nothing about what flew over.
  With them on, the radar also asks adsb.lol and adsbdb *through the
  StratoScan relay*, which asks once for every radar that wants the same
  thing (one 250 nm disc of the network's aircraft, an aircraft's
  registered owner) and serves it to all of them. Flight routes come only
  from the relay (#118): the radar sends it flights' callsigns, never a
  position, and the relay looks them up in Virtual Radar Server's standing
  data, files it fetches from GitHub itself; nothing goes to adsb.im. With
  reports off the radar shows no routes; a new radar gets them from its
  first report, without the shared cache's two-day wait. A private
  aircraft's registered owner, from public aircraft registries, is shown on
  the radar's own screens and in the app at home, never on the radar's
  public page. The relay
  sees which disc, flight or aircraft was asked about and keeps none of it
  against the radar: the discs are fixed areas of the world, not centered on
  anyone's radar. With reports off, the radar asks those services itself.
- **Network comparison** (on by default; off in the radar's Map overlays):
  the radar asks adsb.lol for the aircraft near it, sending its location
  rounded to about 1 km, whenever a screen that shows the network's aircraft
  is open: its own, the public page, or the app with the public network on.
  Asked at most once every few seconds however many screens are open. The
  ring it compares, its counts and the scorecard's bearings are worked out
  from that rounded location too.
- **Its public web address, checked** (only while the public address is on):
  every ten minutes the radar asks a public DNS service whether its public
  name still resolves. It asks over HTTPS (DNS over HTTPS), Cloudflare's
  service with Google's as the fallback, so a router can't answer for it.
  Then it fetches a small file from its own public page. The question names
  the radar's public address, which is public anyway; nothing else is sent.
  If the address stays down for half an hour, the radar puts it back the
  way the setup page's switch does (since 2026-10-25, #82).
- **Share with FlightAware** (off unless you turn it on): runs FlightAware's
  own feeder software, which sends them what the antenna hears and the
  antenna's exact location, which their multilateration needs. FlightAware
  shows feeder sites on its public stats pages; how precisely is set in your
  FlightAware account, not here.
- **Map tiles, photos and weather** are fetched from the public
  services credited on the radar and in the app. Like any web request,
  they see an IP address and the area or aircraft being looked up. The
  area is the radar's location rounded to about 5 km (0.05°), never the
  location itself. The weather radar (in the US only, since #130) is map
  tiles of NOAA's NEXRAD radar from the Iowa Environmental Mesonet (Iowa
  State University), which sees the area the map shows, in tiles many
  kilometers across; only while IEM's tiles fail do they come from NOAA's
  National Weather Service instead. The app also asks IEM for one tile about
  600 km across round the map's center every 5 minutes, to tell whether IEM
  is answering. Nothing asks for lightning any more (#132). The radar's own
  screen and browsers at home load the page's two typefaces from Google Fonts, which sees their IP address; the public
  page doesn't load them, and tells the services it uses nothing about the
  page that asked (no referrer).
- **Runway outlines** (since 2026-10-26): about once a month the radar asks
  OpenStreetMap's Overpass service for the runways and taxiways in a box
  about 45 nm across, centered on its location rounded to about 5 km. It
  keeps them and hands them to its own screen, its public page and the app,
  so none of those asks Overpass. Overpass sees that area and the radar's
  IP address, like any web request.
- **Aircraft photos.** The radar's screen gets a photo through the radar,
  which asks planespotters.net; a browser looking at the radar's page, and the
  app, ask planespotters.net directly, so planespotters sees that browser's
  address, as with any site that shows their photos. Nothing else is sent.
- **The radar's own screen, looked beyond its ring.** Zoom the panel out past
  the ring, or pan it elsewhere, and the radar asks for the aircraft round
  the middle of the view: with health reports on, for the fixed 250 nm
  disc or discs of the world that cover the view, from the StratoScan
  relay's shared cache (above); with them off, from adsb.lol, round the
  middle of the view rounded to about 5 km, a place on a map, not anyone's
  location. The app (below) can do the same, so the
  radar answers at most one such question every five seconds (a view wider
  than one disc is up to nine questions, a second apart, nine in any twenty
  seconds in all), and nothing about these aircraft is recorded or counted.
  A visitor at the radar's public address can do it only near the radar
  (since 2026-11-15): a visitor can look at the network's aircraft only in a view whose
  middle is within 100 nm of the radar, and all visitors together have the
  radar ask at most one new question every 30 seconds. The radar's own
  screen and the owner's app at home are not limited this way.

## The iPhone app

The app reads your radar directly on your home network. To deliver alerts
it gives the StratoScan relay:

- a random key it generates (so your radars can recognize your phone);
- Apple's push-notification address for your phone, and the addresses of
  its lock-screen countdowns;
- your alert choices: which kinds of alert you want, and whether the nearby
  ones are about your radar or where you are;
- a name for the phone, so a radar can list the phones paired with it: its
  model (for example "iPhone 16 Pro"), or a name you type in Settings.
  iOS doesn't give apps the name you gave the phone itself.

It collects nothing else: no contacts, usage analytics or advertising
identifiers, and no location except as the sections below say (sealed for
your own radar when you turn on alerts about where you are; rounded to
about 5 km for the public network).

**Your location.** If you tap the location button to see yourself on the
radar, iOS asks whether the app may use your location while it's open. It
is used on your phone, to place a "YOU" marker, center the view and aim the
compass and Sky view. It is never sent to your radar or the relay. You can
turn it off at any time in the iPhone's Settings.

**Alerts for aircraft approaching you** (off unless you turn on
"Approaching me" in the app's alert settings, or set the nearby alerts to
"Where I am" or "Both"). So your radar can warn you of
an aircraft near or about to pass over where *you* are, the app tells your paired
radar where your phone is when it moves significantly (iOS's
significant-change service: roughly every 500 m or more, which needs the
"Always" location permission). The location is **end-to-end encrypted to
your radar**: the app seals it with your radar's own key, which it checks
against the identity it learned when you paired, so the StratoScan relay
that carries it only ever stores an unreadable blob, for at most 6 hours.
Only radars this phone paired itself get it: if the relay ever lists a
radar the phone didn't pair, no radar gets the location until you settle
it in Settings (since 2026-10-26). The pairing question says so.
Your radar decrypts it, keeps it in memory to run the prediction, and
never writes it down, logs it or sends it on. The alert itself names the
aircraft and when it will pass, not how far or which way from you; but an
aircraft's track is public, so an alert does hint where you were, to
anyone who could read it on its way through the relay (it is kept only
briefly). Turning these off withdraws your location from every radar.

**The public network in the app** (Settings › Public network: one switch,
on by default, since 2026-10-08). At home it adds the aircraft your radar
didn't hear, which the radar itself fetches (above): nothing about you is
sent. Away from your radar, beyond its 20 nm, or with no radar at all, the
app shows the aircraft around you from adsb.lol, centered on where you are,
and the one thing about you that leaves the phone is your location **rounded
to about 5 km** (0.05°), asked every 5 seconds while that view is open.
Pan the map somewhere else and the app asks adsb.lol about that place
instead, the same way. adsb.lol sees the rounded place and your IP address,
like any web request. With a radar paired, the app asks the StratoScan
relay first, for the copy the radars share (above): it
names the fixed 250 nm disc of the world that holds the view and the same
rounded place, so the relay sends back only the aircraft in view. The relay
sees that place and which phone asked (by the phone's random key), keeps
neither, and refuses a place given more precisely than 0.05°. When no radar
has fetched that disc in the last few seconds, which today is most of the
world, the app asks adsb.lol as above and leaves the relay alone for half a
minute. When you look at the map near your radar (the middle of the view
within 100 nm of it, and the view no wider than one disc) and the app can
reach the radar, it asks your radar for the network's aircraft in that view
instead (since 2026-10-26), at home or through its public address: it sends
your own radar only the middle of the view, rounded to 0.05°, and how far
the view reaches, and the radar answers from the copy it keeps for its own
screen (above). Elsewhere, or when the radar can't answer, the app asks the
StratoScan relay, then adsb.lol, as before. Your phone's position never goes
to the radar: a view centered on you is asked of the relay and adsb.lol
only. The map is centered on your exact position on the phone only. Turning the switch off
stops all of it: the view then shows your radar's aircraft, and nothing
beyond its ring.

**Routes.** The app shows the route your radar sends. For an aircraft
without one (a radar from before the core feed, 2026-09-30, or a network
aircraft beyond the ring, or no radar at all) the app asks the StratoScan
relay, at most once every 5 seconds, over HTTPS and signed with the phone's
relay key (#118). It sends flights' callsigns only: no position, neither
yours nor the aircraft's. The relay answers from Virtual Radar Server's
standing data, public files it fetches from GitHub itself; your phone never
asks GitHub, and nothing goes to adsb.im. Whether a route fits where the
aircraft is gets worked out on the phone.

**Runway outlines** on the map come from your radar, which keeps a copy from
OpenStreetMap's Overpass service (above). Only when the app can't reach your
radar and has no copy of its own does it ask Overpass itself: for the area
round your radar, with its middle rounded to about 5 km. It keeps the
outlines on the phone and asks again at most once a month. Overpass then
sees that area and your IP address, like any web request.

**Airline logos** (since 2026-10-08). To show an airline's mark beside its
name, the app (and the small extension that dresses an alert before it is
shown) fetches that airline's own site icon the first time the airline is
seen, through Google's favicon service (`google.com/s2/favicons`) with
DuckDuckGo's as the fallback, and keeps it on the phone. The request names
the airline's web domain and nothing else; those services see your IP
address, like any web request. Logos are the airlines' trademarks and none
is shipped in the app or the repository.

**Sky view away from home, or with no radar** (with the public network on). When the phone is more than 3 nm from the radar, or no radar is set up, Sky view shows the aircraft around the phone, asked for the same way as above (from the relay's shared copy when it has them, else from adsb.lol): your location rounded to about 5 km, every 5 seconds while Sky view is open.

### Setting up a radar from the app

Scanning a new radar's first-run code lets the app set it up:
- It joins the radar's own setup network.
- It sends the radar **this phone's location** (you are standing next to it), time zone and region.
- It sends a name and your home WiFi password, over that network straight to the radar.
- It claims the radar with an admin password that it makes and keeps in this phone's Keychain.

Pairing needs no second code. The phone makes a one-time secret and gives the radar only a fingerprint of it, which the radar hands the relay once it's online. Nothing from setup is kept in the app beyond the paired radar and that password.

### Fleets

A radar can join a **fleet**, a group of radars looked after by one person (the relative who gave it to you, say), but only when its owner enters the fleet's invite code on the setup page. It can leave at any time from the same place.

While it's in one:
- health reports are on;
- its administrator sees the radar's health, its name and its public page's daily visit counts;
- the administrator never sees its location (reports carry none), its phones or its alerts.

Leaving puts health reports back the way they were. The relay keeps only fingerprints of invite codes and administrator links, never the secrets themselves.

## The relay

The relay is a small service run by the StratoScan maintainer on Cloudflare.

| What | Kept for |
|---|---|
| Which phones are paired with which radar, and the name each phone gives (its model, such as "iPhone 16 Pro", or one typed in the app), which the radar's settings show | Until either side unpairs, or neither has used the relay for 90 days |
| A phone's push address and alert choices, and the push addresses of its Live Activities | Until it is no longer paired with any radar (a Live Activity's, until it ends) |
| A phone's location, if it shares one with its radar for approach alerts: sealed so only that radar can read it | At most 6 hours |
| Alerts waiting to be delivered | At most 48 hours (500 per radar) |
| Health reports (only if turned on), and, for a radar in a fleet, its name and its public page's daily visit counts | About 30 days |
| A one-time pairing code's fingerprint (never the code itself), and a fingerprint of the network block it came from (its /24 or /48, never the address), used only to limit how many codes one network can have open | Until used, or 10 minutes |
| How many changes new radars and phones made today from one address: a fingerprint of the address's /64 (an IPv4 address itself) or IPv6 /48, mixed with the date, never the address, used only to cap what new keys can write in a day | Until the day is over |
| Fingerprints of fleet invite codes and administrator links (never the codes) | Until replaced or the fleet is removed |
| Aircraft positions, routes and registered owners fetched for radars and phones (the shared cache), never kept against whoever asked. An owner comes from public aircraft registries and, for a private aircraft, can be a person's name | Positions seconds, route files a day and airport files a week (public Virtual Radar Server data, nothing about who asked), owners 7 days |

The relay doesn't store IP addresses. To stop floods it counts requests per
address, a minute at a time; those counts are never written down. The one
daily count above is kept against a fingerprint, never the address. Cloudflare,
which runs it, sees them
when it delivers requests, under
[Cloudflare's own privacy policy](https://www.cloudflare.com/privacypolicy/).

A factory reset of a radar unpairs its phones and gives it a new identity.
Nothing on the relay is sold or shared, or used for advertising or
tracking.

## Contact

Questions or requests:
[github.com/mferris/StratoScan/issues](https://github.com/mferris/StratoScan/issues).
