# StratoScan privacy policy

*Last updated 2026-12-31.*

StratoScan is an open-source radar for the aircraft flying over your home,
built around a receiver you own. This page covers the StratoScan radar, the
StratoScan iPhone app, and the small StratoScan relay service that connects them.
The code for all three is public at
[github.com/mferris/StratoScan](https://github.com/mferris/StratoScan).

## The short version

- Your radar's exact location stays at home, on the radar and the screens and
  phones that use it there, unless you do one of two things. If you type an
  address when you set the radar up, that address goes to OpenStreetMap to be
  looked up ([below](#the-radar)). If you turn on sharing with FlightAware,
  they get the antenna's location. A radar someone looks after for you can
  also be opened by that person ([below](#who-carries-the-public-page-and-remote-support)).
- The radar's public page, if it has one, shows its position rounded to about
  1 km. It leaves out how far each aircraft is from the antenna and in which
  direction, the count of close passes and of the aircraft in its ring; the
  farthest and closest contacts are only in whole nautical miles, at most a
  day fresh, without the aircraft or the time (since 2026-10-26). It shows
  only the aircraft the radar's own antenna hears (since 2026-12-11). From
  the first radar release after 2026-12-28 its aircraft list carries only the
  fields on a fixed list. The radar's own screen and the app at home show
  all of it.
- The app uses your phone's location only if you allow it. The app doesn't
  track you and shows no ads. With your location on:
  - the map and weather services see your IP address and the area on screen,
    which is around you when the map is centered on you;
  - with the public network on (Settings › Public network, one switch, on by
    default), away from your radar, beyond its 20 nm, or with no radar, the
    app asks the StratoScan relay for the aircraft in an area: your location
    rounded to half a degree, so the place named is within about 30 miles of
    you. The relay doesn't keep it;
  - alerts about where you are, if you turn them on, send your location
    locked so only your own radar can read it;
  - setting up a radar from the app gives that radar your location, as its
    own, if you choose "Use this phone's location".

  The app works without your location too: say no, or turn off "Use my
  location" in its Settings, and you can still look around the map.
- The flights you watch in the app stay on your phone: the list, your
  notes and each flight's trail go to no one. One exception, with a radar
  paired and only where the relay allows it: that radar can [show your flights
  and aircraft on its screen](#your-flights-on-your-radars-screen), on until you
  make a flight or an aircraft private (you are asked first about those you
  saved before), and send you [watch alerts with the app closed](#watch-alerts-with-the-app-closed),
  off unless you turn them on. A locked copy of the list, without your notes,
  then goes through our relay to your one radar, which can read it.
  Adding a flight asks the StratoScan relay for that flight's route, by
  its callsign: the relay sees which flight a phone asked about, and its
  code keeps and logs none of it.
  Looking for it asks the relay about areas along the flight's route:
  places rounded to half a degree, from which the relay could work out
  the route. Its code keeps and logs none of them.
- The relay keeps what [this table](#the-relay) lists, for the times it gives.

## The radar

The radar receives aircraft broadcasts with its own antenna and keeps that
data on the device. This is what it sends or asks for. Some of it is on from
the start, and each item says so or says what turns it on:

- **Finding your address at setup** (only if you type one). The radar sends
  the address you type to OpenStreetMap's address search, Nominatim
  (nominatim.openstreetmap.org), which also sees the radar's IP address. If
  nothing is found it asks once more without the apartment number. The answer
  stays on the radar. To send no address, use the phone's location or type
  coordinates instead: neither goes to Nominatim.

- **Phone alerts** (on when you pair a phone): short messages about notable
  aircraft, emergencies, helicopters and low aircraft nearby. Each message
  names the aircraft and gives its distance rounded to half a nautical
  mile with a compass direction, and the direction the aircraft is
  traveling (which it broadcasts itself). It never includes a position.
  The text of an alert passes through the relay (kept up to 48 hours) and
  Apple's push service in the clear, as push notifications do. No alert
  names a person: aircraft in the categories about private people, and
  aircraft whose operators asked not to be tracked (FAA LADD and PIA),
  raise no alert at all. A well-known person's name shows only in the
  aircraft's details on your own screens.
- **Watch alerts with the app closed** (off until turned on in the app, and
  only between a radar and a phone that scanned its pairing code, or that was
  named by hand on the radar): your radar reads the flights and aircraft you watch, and tells
  your phone when its antenna hears them, in a locked message. The flights
  also show on that radar's screen, unless you make one private, and it asks
  the public network where they are when its antenna can't hear them. See
  [below](#watch-alerts-with-the-app-closed).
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
- **Health reports** (asked at first setup, on the radar's screen, its
  setup page or the app, with on pre-selected and what goes out said
  beside the switch. Your answer is kept either way, and a radar already
  set up is never asked or changed. A copy of the app from before this
  question sets a radar up without asking: its reports then stay off, or
  on for a managed radar, until changed under Device setup. On a managed radar
  (one built to be set up and looked after by someone else) they are
  on from its first setup, and its owner can turn them off right there.
  They go to the StratoScan relay's maintainer, as every radar's do, not
  to whoever set up the radar for you. You see them, with these words, on the
  radar's screen under Device setup and on its setup page, where you can
  turn them off. Once off they stay off until the radar is erased, which
  makes it a new radar: its next setup asks again): software version,
  receiver health, storage wear, temperature, how many times the power
  dipped, the weather layer's source and fallbacks. No location, no network details, nothing about what flew over.
  With them on, the radar also asks the StratoScan relay for three things:
  the aircraft other people's receivers hear (next item), a private
  aircraft's registered owner (the relay asks adsbdb once for every radar),
  and flight routes. For routes (#118) it sends flights' callsigns, never a
  position, and the relay looks them up in Virtual Radar Server's standing
  data, files it fetches from GitHub itself; nothing goes to adsb.im. The
  relay sees which area, aircraft or flight was asked about and keeps none
  of it against the radar. With reports off the radar shows no routes and
  none of the network's aircraft, and asks adsbdb for owners itself. A new
  radar gets routes and the network's aircraft from its first report; owners
  come through the relay after two days of reports, and from adsbdb
  directly until then. A registered owner comes from adsbdb, which credits
  PlaneBase for its aircraft data. adsbdb sees the aircraft's address and who
  asked: the relay, or the radar's IP address when the radar asks itself.
  Owners show on the radar's own screens and in the app at home, never on the
  radar's public page. From the first build after 2026-12-28, the app given
  out through TestFlight or the App Store names no owner.
- **Network comparison** (on by default, off in the radar's Map overlays; it
  needs health reports): shows the aircraft near the radar that other
  people's receivers hear and yours doesn't. While a screen at home that
  shows them is open, the radar asks the relay about once a minute, naming
  a place rounded to half a degree (within about 30 miles of the radar) and
  how far out to look, which is the same wherever in that area the radar
  is. It picks out the aircraft in its ring itself. The
  ring it compares, its counts and the scorecard's bearings are worked out
  from its location rounded to about 1 km.
  With health reports off there is no comparison and nothing is asked.
- **FlyItalyADSB** ([flyitalyadsb.com](https://flyitalyadsb.com)) is where
  those aircraft come from (since 2026-12-11). Only the relay asks it, for a
  circle about 500 km in radius: for most views one of a fixed grid over the
  world, for wide ones centered on the rounded place. FlyItalyADSB sees the
  relay and that circle, never your radar or phone, or their IP addresses.
  One answer is kept up to two minutes and shared by everyone who asks about
  that area. A search for one aircraft by its tail number is different
  ([below](#the-iphone-app)). A radar or app not yet updated to this still asks adsb.lol, a
  public network, itself when the relay has no copy: for a place rounded to
  about 1 km (a radar's ring) or 5 km (the app, or a view beyond the ring),
  and adsb.lol sees its IP address.
- **The public address shows only your radar's own aircraft** (since
  2026-12-11). The network's aircraft are never sent there: not on the page,
  in its data or in the trails, and a visitor can't make the radar ask for
  any. A visitor still sees how the antenna compares, as totals that name no
  aircraft. A radar not yet updated still shows them there.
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
- **The map** comes from OpenFreeMap (tiles.openfreemap.org), in squares, the
  smallest about a mile across. Whoever shows the map, be it the radar's
  screen, a browser or the app, asks for the squares on screen. OpenFreeMap
  sees that IP address and that area: around the radar on the radar's page, and
  around you in the app when the map is centered on you. It is not told the
  exact spot in the middle. So that the radar still has a map without it, the
  radar also downloads the area around it from Protomaps, about once a year
  and when its location changes; Protomaps sees the radar's IP address and
  that area.
- **Weather.** The temperature on the radar's empty-sky screen comes from
  Open-Meteo, asked for the radar's location rounded to about 5 km (0.05°). It
  sees that and the IP address of the screen or browser. The weather radar (in the US only, since #130) is map
  tiles of NOAA's quality-controlled radar from NOAA's National Weather
  Service (since #134), which sees your IP address and the area the map shows,
  around you when the map is centered on you; only while NOAA's tiles fail do they come from the
  Iowa Environmental Mesonet (Iowa State University) instead, which then sees
  the same. The app also asks
  NOAA for one tile about 600 km across round the map's center every 5
  minutes, to tell whether NOAA is answering. Nothing asks for lightning any more (#132). The radar's own
  screen and browsers at home load the page's two typefaces from Google Fonts, which sees their IP address; the public
  page doesn't load them, and tells the services it uses nothing about the
  page that asked (no referrer).
- **Runway outlines** come from a table on the radar itself. Nothing is asked
  of any service for them (until 2026-12-29 the radar asked OpenStreetMap's
  Overpass service about once a month).
- **Two lists of aircraft, weekly.** Once a week the radar downloads two
  public files from GitHub: the list of notable aircraft (plane-alert-db),
  and the aircraft database tar1090 uses (tar1090-db). From the second it
  keeps one thing: the addresses of aircraft whose operators asked not to be
  tracked (FAA LADD and PIA), so that it can leave them alone: no notable
  mark, no alert, no watch, no follow. It keeps no registration, type or
  owner from that file, and the list of addresses is not on the radar's
  pages, public or at home. The radar does answer, for an address it is
  asked about, whether that aircraft is hidden (see
  `docs/aircraft-fields.md`); the public address answers that too. GitHub
  sees the radar's IP address, like any web
  request; nothing about the radar or what flew over is sent.
- **Updates.** The radar asks GitHub twice a day whether there is a new
  release, and Debian's and Raspberry Pi's servers for system updates. They
  see its IP address.
- **Aircraft photos.** The radar's screen gets a photo through the radar,
  which asks planespotters.net; a browser looking at the radar's page, and the
  app, ask planespotters.net directly. It sees that IP address and which
  aircraft was asked about.
- **Type photos** (since #216). With no photo of the aircraft itself, the
  page shows a picture of its type, chosen beforehand from Wikimedia Commons
  and listed in the page by ICAO type code: nothing searches for one. The
  radar's own screen and browsers at home get it through the radar, which
  fetches each type's picture from Wikimedia once and keeps it, so Wikimedia
  sees the radar's IP address and which types it has shown, once each (a
  browser at home whose radar can't give it asks Wikimedia itself). The
  public page cannot reach the radar's photo service, so a visitor's browser
  loads the picture from Wikimedia itself, which sees that browser's address
  and the picture asked for, as with any site that shows Commons pictures; the
  page tells it nothing about the page that asked (no referrer). A type with
  no picture gets a drawing made by the project, which loads nothing.
- **The radar's own screen, looked beyond its ring.** Zoom the panel out past
  the ring, or pan it elsewhere, and the radar asks the relay for the
  network's aircraft round the middle of the view (with health reports and
  the network comparison on): a place on a map rounded to half a degree, not
  anyone's location. The app at home (below) can have the radar do the same.
  While the view stays put the radar asks again about every 15 seconds, or every
  minute for a wide one (up to nine circles), and nothing about these
  aircraft is recorded or counted. A visitor at the radar's public
  address can't do this.

### Who carries the public page and remote support

- **The public page** is off unless it is turned on. It is carried by
  Tailscale, through your own account or, on a radar someone else set up and
  looks after for you, through theirs. Tailscale passes visitors' connections, your
  own app's away from home included, to the radar: it can see where they come
  from, which radar's page they go to and when. The connection is encrypted to
  the radar, so Tailscale doesn't see what is on the page. Anyone with the
  address can open the page.
- **Remote support.** A radar someone else set up for you may let the
  person who looks after it reach it over Tailscale to fix it. That person
  can sign in to the radar and see what is on it, its location included. They
  should tell you so; ask them if you aren't sure. Tailscale sees that the two
  are connected and when, not what is sent. "Erase everything" on the radar
  takes it off that network. A radar you built or set up yourself joins no
  one else's.

## The iPhone app

The app reads your radar directly on your home network. To deliver alerts
it gives the StratoScan relay:

- a random key it generates (so your radars can recognize your phone);
- Apple's push-notification address for your phone, and the addresses of
  its lock-screen countdowns;
- your alert choices: which kinds of alert you want, whether the nearby
  ones are about your radar or where you are, and how far away an approaching
  aircraft is when its countdown starts, if you chose a distance (every radar
  paired with this phone is told that distance too);
- a name for the phone, so a radar can list the phones paired with it: its
  model (for example "iPhone 16 Pro"), or a name you type in Settings.
  iOS doesn't give apps the name you gave the phone itself;
- only with a radar paired and where the relay allows it: a locked copy of the
  flights and aircraft your radar shows and, with watch alerts turned on for when the app is
  closed, of the flights and aircraft you watch, which the relay can't read.
  On such a phone it is kept even when it is empty
  ([below](#your-flights-on-your-radars-screen)).

It collects nothing else: no contacts, usage analytics or advertising
identifiers, and no location except as the sections below say (sealed for
your own radar when you turn on alerts about where you are; rounded to half
a degree for the public network).

**Aircraft that asked to be hidden, and owners' names.** From the first build
after 2026-12-28, the app given out through TestFlight or the App Store leaves
out aircraft whose operators asked not to be tracked (FAA LADD and PIA), when
it knows, and names no aircraft's owner.

**Your location.** If you tap the location button to see yourself on the
radar, iOS asks whether the app may use your location while it's open. It
is used on your phone, to place a "YOU" marker, center the view and aim the
compass and Sky view. Centering the map on you makes the app load the map and
weather around you: OpenFreeMap, and in the US NOAA or the Iowa Environmental
Mesonet, then see your IP address and the area on screen, not the exact spot.
The sections below say what the alerts about where you are and the public
network send. Once you
have allowed it, and with the public network on, the app also looks as it
opens whether you are away from your radar, to open the map around you; at
home it stops looking and keeps nothing. You can
turn it off at any time in the iPhone's Settings, or with "Use my location"
in the app's own Settings (since 2026-12-17, on unless you turn it off). With
that switch off the app doesn't ask iOS for your location or use it for any of
this, and forgets at once the one it had. The rounded place the map last
rested on stays (next paragraph), so the map opens near there, and the public
network is asked about that area, until you move the map. The alerts about
where you are, and setting up a radar, ask for themselves and have switches of
their own; this one doesn't change them.

**The map without your location** (since 2026-12-17). With no radar and no
location (refused, turned off, or not found within about 10 seconds), the map
opens where it last was. For that the app keeps one place on your phone: the
middle of the map, or of your radar's or phone's surroundings when the map was
on them, rounded to a tenth of a degree (about 6 nautical miles), never an
exact spot. Each new place replaces the one before, and none is kept while the
map follows an aircraft. The app sends it nowhere (the map and weather around
it load as for any place, above); like any app's settings it
is in the iPhone's own backups, and deleting the app deletes it. Your radar's
position, as the app last read it, is kept and backed up the same way. The first time
there is no such place, and the app picks a large airport from the phone's time
zone and region, on the phone. The screen then says it isn't using your
location, or hasn't found it yet. The public network is asked about the area
round that place exactly as for anywhere else you move the map to (below).

**Search: a place, or a flight by its route.** Both run on your phone, in lists
that are part of the app. "Add a flight" has the second too. What you type is not kept or sent anywhere. If you
choose a flight there, the app asks the relay for its route, by its callsign
(Routes, below). Once
the map is there, the app loads the map there and asks for the aircraft in
that area, as below.

**Find an aircraft.** When you search for one aircraft by its tail number or
address, from the map or under "Add a flight", the app asks the relay where it is, once for each search, and the
relay asks FlyItalyADSB. The relay sees which phone asked for which aircraft.
FlyItalyADSB sees the relay and the tail number or address, never your phone.
The relay keeps the answer for 20 seconds, not who asked. With the public
network off nothing is asked.

**Type photos** (since #216). With no photo of the aircraft itself, the app
shows a picture of its type from the list built into the app, loaded straight
from Wikimedia (thumb.wikimedia.org or upload.wikimedia.org), with or without
a radar. Wikimedia sees the phone's IP address and which type's picture was
asked for, about once per type: the app keeps each picture in memory and in
its URL cache, so seeing the type again asks nothing. The request carries
the app's User-Agent (StratoScan and its project page) and nothing else: no
key, account, location or aircraft address. A type with no picture gets a
drawing that is part of the app, which loads nothing.

**Alerts for aircraft approaching you** (off unless you turn on
"Approaching me" in the app's alert settings, or set the nearby alerts to
"Where I am" or "Both"). So your radar can warn you of
an aircraft near or about to pass over where *you* are, the app tells your paired
radar where your phone is when it moves significantly (iOS's
significant-change service: roughly every 500 m or more, which needs the
"Always" location permission). The location is **end-to-end encrypted to
your radar**: the app seals it with your radar's own key, which it checks
against the identity it learned when you paired, so the StratoScan relay
that carries it only ever stores an unreadable blob, for at most 7 days (6 hours
until 2026-12-20; iOS says where the phone is only when it moves, so a phone at
home all day is still where its last position says). Each move replaces it.
Only radars this phone paired itself get it: if the relay ever lists a
radar the phone didn't pair, no radar gets the location until you settle
it in Settings (since 2026-10-26). The pairing question says so.
Your radar decrypts it, keeps it in memory to run the prediction, and
never writes it down, logs it or sends it on. The alerts themselves can
still show where you are. Each one, a nearby alert or a countdown, names the
aircraft and the time, and aircraft tracks are public, so a few of them
together can place your phone closely for whoever runs the relay, which
passes them on and keeps them only briefly. Turning these off withdraws your
location from every radar.
Your radar uses your location only while you are within about 100 nm of
it (since 2026-12-20): farther away it measures nothing from where you are
and sends you nothing about it, so with the nearby alerts set to "Where I
am" a phone far from home gets no alerts at all, not even an emergency the
radar hears. The app also sends its position again when you open it, if
the last one is more than an hour old, because iOS only says when the
phone moves.

**The public network in the app** (Settings › Public network: one switch,
on by default, since 2026-10-08). At home it adds the aircraft your radar
didn't hear, which the radar itself asks for (above): nothing about you is
sent. Away from your radar, beyond its 20 nm, or with no radar at all, the
app shows the aircraft around you. It asks the StratoScan relay and nobody
else (since 2026-12-11), whether or not a radar is paired, and names only an
**area**: the middle of the view rounded to half a degree, which is within
about 30 miles of the real one, and how far out to look. Your phone cuts the
answer to what is on screen. When the view is centered on you, that rounded
place is all the relay is told about where you are. The map and weather
services see the area on screen (above). Pan the
map somewhere else and the app asks about that place instead. With a flight
in your list the app also asks about areas along that flight's route, which
no screen is showing (Flights you watch, below).

The relay sees the rounded place and which phone asked (by the phone's
random key), keeps neither, and refuses a place given more precisely. It
gets the aircraft from FlyItalyADSB, which sees only the relay and a large
circle (above), never your phone. The app asks every 15 seconds while the
view is open, every 30 once the screen has been left alone for 5 minutes,
and every minute for a wide view. When the relay is busy the app waits and
says so; it asks no other service.

When you look at the map near your radar (the middle of the view within
100 nm of it, and the view no wider than one circle) and the app is on your
home network, it asks your radar for the network's aircraft instead
(since 2026-10-26): it sends your own radar only the middle of the view,
rounded to about 5 km (0.05°), and how far the view reaches. Your phone's
position never goes to the radar: a view centered on you is asked of the
relay only. Away from home the radar's public address has none of the
network's aircraft, so the app asks the relay for the area round your radar
too, rounded the same way. Turning the switch off stops all of it: the view
then shows your radar's aircraft, and nothing beyond its ring.

**Routes.** The app shows the route your radar sends. For an aircraft
without one (a radar from before the core feed, 2026-09-30, or a network
aircraft beyond the ring, or no radar at all) the app asks the StratoScan
relay, at most once every 5 seconds, over HTTPS and signed with the phone's
relay key (#118). It sends flights' callsigns only: no position, neither
yours nor the aircraft's. The relay answers from Virtual Radar Server's
standing data, public files it fetches from GitHub itself; your phone never
asks GitHub, and nothing goes to adsb.im. Whether a route fits where the
aircraft is gets worked out on the phone.

One request is different. When you add a flight to your list (below), the
app asks the relay for that flight's route once, when you have finished
typing its number or have chosen it in the search, and only for a flight of a scheduled airline the app
knows. Every other callsign the app sends is of an aircraft already in the
sky on your screen; this one tells the relay that this phone asked about
that flight, often hours before it leaves. The request carries the callsign
alone: no date, no position, no note, nothing else from your list. It is
signed with the phone's relay key, like the others. The relay's code keeps
and logs nothing about it. If no route comes back the app asks again when
it is next opened, at most once an hour and six times a day for one flight.
With the public network off it asks nothing.

**Flights you watch** ("My flights and aircraft" in the app). You can add a
flight you are taking or meeting. The app then looks for it, follows it, and
tells you on its own screen when it takes off, is on approach and lands. All
of that is worked out on your phone, and only while the app is open on
screen. This part describes the app with no radar paired, or where the relay
doesn't let your phone send a list to one. What
changes where it does is below: [your flights on your radar's
screen](#your-flights-on-your-radars-screen) and [watch alerts with the app
closed](#watch-alerts-with-the-app-closed).

- **Your list stays on your phone.** The list, your notes and the
  trails go to no one: not the relay, not your radar, not another phone.
  What the relay is asked on a flight's behalf is its callsign, for its
  route, and areas along that route (below), and, on the relay
  maintainer's own phones, its number and day (Flight times, below);
  nothing else from the list.
  The app raises no notification for a watched flight and asks for no
  permission.
  It gives nothing about one to the Apple Watch app, widgets, Spotlight or
  Siri, and names no flight, aircraft or note in the phone's logs.
- **How a flight is found.** Among the aircraft the app already has: your
  radar's, and the network's aircraft that the map or Sky view has already
  asked for (above).
  That costs no request. For a flight of a scheduled airline the app knows,
  the app also asks the relay for the aircraft in areas the map isn't
  showing: round the airport the flight leaves from while it waits; once
  round the airport it flies to and at up to ten places along the route;
  and, once it is found, round where it was last heard or should be by
  now. Each is a place rounded to half a degree, never an exact point,
  asked the same way as any view (above), except that it accepts a copy up
  to two minutes old, where the map wants a newer one. So the relay can
  tell these questions apart from the map's. The app asks only while it is
  open on screen with the public network on. With a radar paired that is
  at most about 20 times an hour for all your flights together, and never
  more than 120 in a day; with none, about 10 an hour and never more than
  40 in a day. In the first hours after flights are added, or looked for
  again, a few more go out: never more than 29 in an hour with a radar,
  or 16 with none. It always asks the relay, never your radar.
  These places follow the flight, not you. But the relay can see which
  areas a phone asks about and when, and an airport asked about again and
  again, then another airport and a line of places between them, is a
  route: with the day, that narrows to a few flights. The same phone key
  signs the app's questions about the area round you, so the relay could
  put the two together. The relay's code keeps and logs none of this; it
  counts the request (the table below), and Cloudflare, which runs it,
  sees the request as it delivers it. FlyItalyADSB sees only the relay
  and a large circle.
  From each answer the app takes the watched aircraft alone; the rest is
  not shown or kept. A flight that isn't a scheduled airline's is never
  searched for: it is found only when it is already on your map.
  Following it once it is found is described below.
- **Turbulence ahead.** While a flight in your list is in the air, the app
  asks the relay about every ten minutes (sooner for a few tries when there
  is no answer) for all the turbulence forecast in the
  US. The question names no flight and no place, and everyone gets the same
  answer; your phone finds what is on the flight's way. The forecast is the
  US National Weather Service's, which sees only the relay.
- **Where it flies from and to.** When you have finished typing a flight's
  number, or have chosen the flight in the search, the app asks the relay for its route, by its callsign (Routes,
  above). That is the one thing about a watched flight the app sends by
  name: the relay sees which flight this phone asked about. Choosing a
  partner airline for the flight asks for that one callsign as well. The
  flight number as you typed it, the date and your note are never sent.
  With the public network off, or for a callsign that isn't a scheduled
  airline's, nothing is asked and you choose the two airports yourself,
  from a list that is part of the app.
  Or you tap an aircraft on the map and choose "Track this flight", which
  uses the route the app already has for that aircraft and sends nothing.
- **What is kept on your phone.** One file holds the list: the flight number
  as you typed it, its callsign, the date, whether you are on it, meeting it
  or just following it, the airports, your note and, once the flight is
  found, the aircraft's address and registration, where it was last heard,
  what has happened so far and when, any aircraft you said was not the
  one, and a random code made on the phone that tells its on-screen notices
  apart. A second file for each flight holds its trail: the positions heard
  while the app was open and, once the phone is home, those your radar heard
  while it was closed. The app asks the radar for a whole block of 65,536
  addresses and picks out its own, so the question doesn't say which flight
  is on your list. For this the radar keeps where its antenna heard every
  aircraft, for at most six hours, in memory only. Its public address refuses it.
  A third, small file says which of your flights the map was following, so
  the follow can pick up again; it holds no position, address or flight
  number.
  All of them are in a folder that is left out of the
  iPhone's backups (iCloud and a computer's) and is unreadable until the
  phone has been unlocked once after a restart. So a new or restored phone
  starts with an empty list. Someone holding your unlocked phone can read the
  list in the app. The app's settings, which are in backups, hold one more
  thing: how many of these questions it has asked today, as a day, a
  number and the time of the last one, with nothing about any flight
  beside them.
- **When it is removed.** A flight and its trail are deleted when you delete
  it, and otherwise on their own: an hour after it landed (or after the
  airline says it arrived, on a phone that may look up flight times), a day
  after the airline cancelled it, two days after it was last heard if it was
  never seen to land, or three and a half days after its date if it was never
  found. The app does that when it is opened, and every five minutes while it
  stays open.
  Deleting the app deletes all of it.
- **Following a watched flight** works as following any aircraft does, with
  two differences. The app keeps asking for as long as the flight should
  still be on its way and the app is open, about once a minute, where
  another follow is given up after half an hour; it stops once the flight
  has landed or has had time to arrive and has not been heard since. And it
  picks the follow up again when the app is reopened while the flight
  should still be on its way. While the aircraft is outside what the app
  already has, the app asks the relay
  for the aircraft in the area round where it is, or should be by now: a
  place rounded to half a degree, as for any view (above). That place is the
  aircraft's, not yours. The relay sees which areas a phone asks about and
  keeps none of them; over a long follow the areas line up along the
  aircraft's path. An aircraft you follow that is not a watched flight has
  its last position kept in the app's settings, which are in the iPhone's
  backups, so the follow can pick up again; a watched flight's last position
  is kept only in the folder above.
- **An aircraft you want alerts for.** In the details of an aircraft your
  radar has identified you can choose "Alert me when it's near". The app then
  tells you, on its own screen and while it is open, when that aircraft
  comes within 10 nm of your radar, once each visit, and with a quieter
  note when your antenna hears it farther out. Nothing is asked of the
  network for it and nothing about it is sent, with two exceptions: one you
  looked for by its tail number in Search was asked about then (Find an
  aircraft, above), and where the relay allows it, it goes locked to your main
  radar. The list keeps its address
  and registration, when it was last near, when your radar last heard it and
  how many visits there have been; never a position, and no trail. When your
  radar last heard it comes from the alerts your radar sent this phone and,
  at home only, from the radar itself. The app asks it for a whole block of
  65,536 addresses and picks out its own, so the question doesn't say which
  aircraft is on your list. It stays until you delete it. An
  aircraft whose operator asked not to be tracked, or one in a category
  about private people, can't be watched; if one you watch becomes either,
  it is taken off your list, and the app says only that an aircraft was
  removed. A phone with no radar can't have alerts for an aircraft. Where the
  relay allows it, the aircraft also shows on that radar's screen
  ([below](#your-flights-on-your-radars-screen)).
- **Aircraft that are left alone.** An aircraft whose operator asked not to
  be tracked (FAA LADD and PIA), or one your radar marks as being in a
  category about private people, is never offered as your flight and never
  matched to one. If the aircraft
  matched to your flight turns out to be one of these, the app forgets it,
  its address and its trail, and goes back to looking. "Track this flight" is
  offered only for the flights of scheduled airlines the app knows.

**Flight times.** The app no longer looks these up, and clears any it had
saved. Versions before 2026-12-31 can, as this paragraph says. Flight times are only for the relay maintainer's own
phones. Every other phone is told they are not available, and adds flights
with the route from VRS as before. On the maintainer's phones, searching for
a flight sends what you searched for, a flight number and a day, or two
airport codes and a day, to the relay, signed with your phone's key. The
relay asks AeroDataBox, a flight-data service, through the maintainer's own
free, non-commercial account on RapidAPI. AeroDataBox and RapidAPI see the
relay, the flight number and the day, never your phone, your location or
your note. The relay keeps nothing of the answer: it passes on only the
fields the app shows (never a registration, an aircraft's address or a
position), and forgets the rest at once. It stores no flight, no
airport and no time, and does not store who asked. It counts how many
lookups each phone made today, under a code only the relay can work out,
and deletes the counts the next day; and it keeps the month's total of
lookups, as numbers only. While StratoScan is open, a saved flight's times
are checked again, more often near departure and landing, and not while the
flight is in the air until shortly before it lands. On your phone the
times are kept with the flight in the watch file (not in backups) and shown
in the list of flights, the search and the flight's own page, never on the
map, and nothing of them decides which aircraft on the map is your flight:
only its callsign, or your own "Track this flight", does. If your radar
shows the flight or watches for it with the app closed (below), its departure
and arrival times also go to that one radar, locked, so it knows which day's
flight it hears; that radar deletes them by the same six days. They are deleted
six days after the relay got them, whatever you chose ("I'm on it", "I'm
meeting it" or "Just following"), also when the app has been closed all
that time (they are gone when it next opens, before the list shows), and
fetched again when needed. They are also deleted with the flight, on any unpairing,
and if your phone stops being allowed flight times. What you typed into the
search field is not saved. Turn this off under Settings, "Look up flight
times". The flight is then added with the route from VRS as before.

**Runway outlines** on the map come from a table inside the app. Nothing is
asked of any service for them.

**Airline logos** (since 2026-10-08; off unless you turn on "Airline marks"
in Settings). To show an airline's mark beside its name, the app (and the
small extension that dresses an alert before it is shown) fetches that
airline's own site icon the first time the airline is seen, through Google's
favicon service (`google.com/s2/favicons`), and keeps it on the phone. The
request names the airline's web domain and nothing else; Google sees your IP
address, like any web request. (Until 2026-12-28 the app asked DuckDuckGo's
icon service when Google had none; versions from before then still do.)
Logos are the airlines' trademarks and none is shipped in the app or the
repository.

**Sky view away from home, or with no radar** (with the public network on). When the phone is more than 3 nm from the radar, or no radar is set up, Sky view shows the aircraft around the phone, asked of the StratoScan relay the same way as above: your location rounded to half a degree, every 15 seconds while Sky view is open.

### Your flights on your radar's screen

**Only where the relay allows your phone**, and only between that phone and its
one main radar, once that radar has confirmed the phone: by its pairing code,
which the phone scanned, or by the phone's id, entered by hand on the radar.
Where the relay doesn't allow a phone no list is sent and the app shows no
switch for it. If the relay stops allowing it, the switch stays while a list
may still be out, so that you can still make anything private.

Where it is on, **every flight and aircraft you add shows on your radar's
screen until you make it private**, alerts or no alerts. Those you saved before
that radar became your main one show only if you say so (next). They go to your own main radar
and to no other radar or phone. Anyone who can see the radar can see the
flight there: its number, where it is and where it is going. "My flights" on
that screen lists them all, those still to come too, with their day, and those
that have landed, with when. Never the airline's times. It is never on
the radar's public page. The radar gets no note, and not whether you are on
the flight or meeting it. An aircraft shows by its registration or address, is
marked on the map, and is announced there when it comes near. One whose
operator asked not to be tracked, or that is about a private person, never is.
A tail number typed at the radar stays in its list as typed even then, and says
only "Not heard now", so that the list doesn't tell which tail is hidden.

- **You are asked first.** When a radar becomes your main one and you have
  flights or aircraft saved, the app asks once: "Show your saved flights and
  aircraft on" that radar's screen? Until you answer, the list for that radar
  names nothing you saved. "Keep them private" makes all of them private; what
  you add later shows, unless you turn off its own switch. With nothing saved
  there is nothing to ask. Another main radar is asked about by itself. A phone
  that already shared with its radar, or had alerts on, before the app asked
  this goes on as it was.
- **To keep one private**, turn off "Show on" your radar when you add a
  flight, or on its or the aircraft's page. It leaves the radar's list with the next one sent, a
  few seconds later with a signal, and its screen a few minutes after. If the
  phone or the radar is offline it can stay longer, for up to seven days
  ([below](#watch-alerts-with-the-app-closed)). Until the relay has the new list
  the app says it isn't sent. A
  private flight with no alerts asked for isn't sent at all. With alerts on,
  the radar still gets it, without the mark that lets it be shown, so that it
  can tell you.
- **Remove, on the radar's screen,** takes a flight or an aircraft off that screen only, and
  anyone at the radar can do it, or put it back. Your phone keeps it
  and its alerts, and isn't told. One added at the radar's own screen is
  different: removed, it goes for good, from the phones too
  ([below](#watch-alerts-with-the-app-closed)).
- **One radar.** It is the first one you paired, until you choose another in
  Settings; pointing the map elsewhere doesn't move what you saved. (On a phone
  that already had several when the app first got this, it is the one the map
  read.) If you unpair it and others are still paired, your flights and aircraft go to none
  of them until you choose one. If none is left, the next one you pair is
  the main one, and you are asked again.
- **How it travels** is the same as for the alerts below: one locked list
  for both, kept as long, that our relay carries and can't read. A flight leaves it once it has
  landed and the app has updated the list.
- **When it is sent.** When you change something; once when a flight that is
  shown is found (again if its aircraft changes), and once when it takes off, if the app is open then; when
  the app leaves the screen, if something else changed; and when you open the
  app and the last one is 12 hours old. A phone that is allowed this keeps a
  locked list at the relay even when it is empty and alerts are off, so that
  flights and aircraft added at the radar can reach it. So the relay sees a new list at about
  the time a flight is found or takes off, another clue to which one it is.
- With a flight or an aircraft to show and a radar paired, an app that hasn't been allowed
  this yet asks the relay whether it may, at most every 12 hours while it
  runs. That names the phone and the radar, and no flight or aircraft.

### Watch alerts with the app closed

**This is off until you turn it on in the app, and the app offers it only where
the relay allows your phone.** Where it doesn't, the relay refuses it and the app
shows no switch for it, so no list and no alert is sent.

**What it does.** Your phone gives one radar (the one above) a locked copy
of the flights and aircraft you watch (the same list as for the radar's
screen, above). When that radar's antenna hears
something you asked about, it sends your phone a locked message. Your phone
unlocks it and shows, for example, "XX123 landed at 3:41 PM". One switch turns
it on for your whole list, up to 20 at a time; flights and aircraft only shown on the
radar take what room is left. You can leave out any one
flight or aircraft on its own page.

It takes three things: the relay allows your phone, the radar has confirmed it
(by its pairing code, or by its id entered by hand), and the switch in the app is
on. When you turn it on, iOS asks
whether StratoScan may send notifications, if it hasn't asked before.

**Your flights on the radar's screen.** The flights and aircraft you save also show on that
radar's own screen, unless you make one private. So anyone in the room can see
the flight, where it is and when it should land. It never says whose flight it is, and
hidden and private aircraft never appear. Only the radar's own screen gets
them: other devices at home, and the radar's public address, are refused. The
flights go through the radar's screen software, which can be swapped to its
card when memory is short.

Where its antenna can't hear a flight, the radar asks the public network
through our relay about the area the flight should be in, a place rounded to
half a degree. Those areas line up along the flight's path. This needs health reports on.

While a flight on its screen is in the air, the radar also asks our relay about
every ten minutes (sooner for a few tries when there is no answer) for all the
turbulence forecast in the US, as the app does. The question names no flight and
no place, and everyone gets the same answer; the radar finds what is on the
flight's way. This too needs health reports on.

**Who knows what**

- **Your phone** knows everything. Your notes stay on it.
- **That radar** can read what is in the copy: each flight's number,
  callsign, day and route; its scheduled or expected departure and arrival
  times, when your phone has them (only the maintainer's phones do); each
  aircraft's address and registration, a flight's too once it is found; the
  last known position of a flight's aircraft; when you added each; what you asked to be told; what has happened
  so far; and any aircraft you said was not the one. It doesn't get
  your notes, a flight's trail, anything else from the airline (such as a gate),
  or whether you are on the flight or meeting it. Anyone who controls that radar could read the copy. An
  aircraft you watch for near *you* is measured from the location your phone
  already shares with that radar, and its alert is left out if it shares none.
- **Our relay can't** read the list or the alerts, or change them without
  being noticed.
- **Our relay can** see that your phone has a list for that radar, roughly how
  big it is, when it changes, when the radar collected it, and the time of
  each alert. While this is on, the app asks it for missed alerts each time
  you open the app, so it also sees when that is and which alerts your phone
  has.
- **Our relay can probably work out which flight it is.** When you add a
  flight, the app asks the relay for its route, and later about areas along
  that route. On the maintainer's phones it also asks for flight times. Those
  questions come from the same phone (Flights you watch and Flight times,
  above), and the time of an alert is a clue too. The relay's code doesn't
  keep them or put them together, but whoever runs the relay could. So the
  lock protects the list and the messages. It doesn't hide which flight you
  care about.
- **Apple** sees that StratoScan sent your phone an alert, a code that means
  nothing to it, "A flight or aircraft has news", and a locked part. If your
  phone can't be reached, Apple may hold the alert for up to 6 hours.
- **Someone looking at your phone**, or at an Apple Watch that shows its
  alerts, can see the name of the flight or aircraft, and where the flight is
  going, on the lock screen, unless previews are hidden in the iPhone's settings.
- **A flight you put on the Lock Screen** (on its page, "Show on the Lock
  Screen") shows its number, airports and landing time there, to anyone who
  can see the phone. Only you start it. The app keeps it up to date by
  itself while it is open, and sends nothing to do so.

**Searching at the radar's own screen.** A place, or a flight by its route, is
looked up in the radar and goes nowhere. An aircraft that isn't on its map is
asked of the StratoScan relay by its tail number or address, and only with
health reports on. The radar keeps no record of what was searched for.

**Flights and aircraft added at the radar's own screen.** On any radar, anyone
at its screen can add a flight there ("Add a flight"), or save an aircraft or a
type. The radar gives them to each phone
that is allowed the above and has it as its main radar: a flight's number, callsign, day
and route, an aircraft's registration, address or type and the distance,
locked so that only that phone can read them. It never gives them
a flight or an aircraft from another phone's list. The phone shows it in "My flights and aircraft" as "Added on" that
radar, with no alert until you turn one on, on that phone. Anyone who removes
it, at the radar or on one of those phones, removes it from the radar and all
of them. Unpaired, the phone drops them, and the radar drops the phone's. A radar
with no such phone keeps them to itself.

The relay carries the locked copy and keeps the last one beside that phone's
list. It is always the same size, however much is in it, and the relay can't
tell a flight from an aircraft. The relay sees
when a copy is made, and that is soon after the radar asks for the route, so
it can probably work out which flight was added. Saving an aircraft asks
nothing, but if it was found through Search the radar had just asked the relay
for it, by its tail number or address. Hearing one makes no new copy, so the relay can't tell when it
flies. While that list is open, the
app asks the relay once a minute whether there is a newer copy.

With health reports on, the radar asks
our relay for the flight's route by its callsign, and then about areas along
the way, as it does for a phone's flights. With them off it asks nothing, and
no flight can be added.

**How long things are kept**

| What | Where | How long |
|---|---|---|
| The locked list | The relay | Until you unpair the radar or choose another, or 7 days after its last update, then deleted within the hour. Opening the app renews it, at most every 12 hours |
| The locked copy of the flights and aircraft added at the radar's screen | The relay | Until the radar gives a newer one, or the locked list goes |
| An aircraft or type added at the radar's screen | Each of those phones, not in backups | Until it is removed anywhere, or the radar is unpaired |
| A flight added at the radar's screen: its number, day and route | Each of those phones, not in backups | Until it is removed anywhere, or as long as a flight of your own |
| The flights on the radar's screen, and their trails | The radar, in memory (its screen's part can be swapped to the card) | Until up to an hour after the flight lands, you make it private or remove it, or the radar restarts |
| Aircraft and types saved at the radar's screen: the registration, address or type, and the distance chosen. Never where one was | The radar's card, with when each last came near its screen. Anyone at the screen can see them | Until removed there or on one of those phones. A factory reset deletes them |
| The aircraft your phone shows on the radar's screen | The radar, in memory (its screen's part can be swapped to the card) | Until you make it private or remove it, the radar is unpaired, or it restarts |
| A flight you removed at the radar's screen, or an aircraft: a random number for it, and when that can go. No flight or aircraft | The radar's card | Until it is put back, your phone stops showing it, or the list it was in would have ended |
| A flight added at the radar's screen: its number, day and route, and once it has landed, when, and its aircraft. Never where it was | The radar's card | Until it is removed there, an hour after it lands, or ten days after its day at most. A factory reset deletes it |
| The unlocked list, and alerts waiting to go | The radar, in memory only. Its log has counts, never a flight | No longer than the locked list. Gone when the radar restarts |
| The ids of the phones it accepts | The radar's card | Those that scanned its pairing code: until unpaired. Those named by hand on the radar: until unpaired there, or this is turned off there. A factory reset deletes both. Turning it off in the app doesn't remove them |
| The keys from the radar's pairing codes, by which a phone proves it scanned one | The radar's card, and each phone's keychain, not in backups. Never the relay | Until the phone is unpaired; one never used, until the radar learns that its code ran out or was withdrawn, a year at most. A factory reset deletes them. After the app is deleted, iOS may keep the phone's; the app deletes them when it is installed again and no radar is paired |
| The ids of the phones last listed as paired with the radar, whether or not it accepts them | The radar's card, in the same file as those keys | Until the radar sees that they are unpaired. A factory reset deletes them |
| A flight's scheduled or expected times, in the unlocked list | The radar, in memory only | Until six days after the relay got them, or the list goes |
| When your phone's last list was made, beside your phone's id. No flight | The radar's card | 7 days after that list was made |
| Each locked alert | The relay | Until you next open the app and it confirms it has the alert. Unused after 24 hours, then deleted within the hour |
| A code for each alert that means nothing by itself, and its time, to stop repeats | The relay | 24 hours, then deleted within the hour |
| Alerts your phone has opened | Your phone's keychain, not in backups | About a day, once the app has added them to your list; otherwise 7 days. They go the next time the app or an alert runs |
| The keys that open alerts | Your phone's keychain, not in backups | While this is on, and about a day after. They go the next time the app runs |
| Which radar that is, what was last sent, which radars you have answered the question above for, and which of the radar's flights and aircraft the phone has had or removed, as codes that name none | Your phone, not in backups | Until you delete the app |

A flight leaves the radar's copy once it has landed and the app has updated
the list, which it does when you use it.

Deleted on the relay means gone from its database. Cloudflare also keeps that
database's history for up to 30 days ([The relay](#the-relay)). A list or an
alert in it is still locked.

**How to stop it.** Turn off the switch in the app: a new list goes, which asks
for no alerts and holds only the flights and aircraft the radar's screen shows, or nothing.
Alerts already waiting at the relay run out within a day. To end all of it, unpair the radar. The
relay deletes the list and the locked alerts, and the radar forgets the list
within a few minutes, as soon as it next reaches the relay. If your phone has
no signal, the app keeps trying whenever iOS lets it run, until it's done or
the list has run out by itself. Turning off all alerts, or notifications for
StratoScan in iOS, stops the alerts the same way, the next time the app runs. If you unpair at
the radar and your phone has another radar, the list goes at once, and the
locked alerts when the app next runs or after 24 hours. If you delete the
app without unpairing first, the relay's list runs out within 7 days,
and iOS may keep the opened alerts and keys in the phone's keychain; the app
deletes them if you install it again.

**What could still go wrong**

- A dishonest relay could hide that you deleted something. The radar would
  then keep watching for up to 7 days, and stop by itself. Only your phone
  could read those alerts.
- In the same way a flight or an aircraft can stay on the radar's screen for up
  to seven days after you made it private or removed it: if the relay is
  dishonest, or simply while your phone or the radar is offline and the new list
  can't get there. Anyone at the radar can take it off its screen.
- Someone who gets your radar's memory card, and had also kept old copies of
  the locked lists, could open them.
- After airplane mode your iPhone may show only one of the alerts, or none.
  The rest appear when you open the app within 24 hours. After that they are
  gone.
- There may be no alert at all. The radar only knows what its antenna hears.
  It often can't see an aircraft on the ground, so expect "probably landed".
  It stays silent when it isn't sure it has the right aircraft, and about
  aircraft whose operators asked not to be tracked.

An app that has the switch asks the relay, when you open its Settings with a
radar paired, whether this phone may use it (and for flights to show, as said
above). That names the phone and the
radar, and nothing you watch. Ordinary alerts don't change: the relay can
still read helicopter, notable and emergency alerts.

### Setting up a radar from the app

Scanning a new radar's first-run code lets the app set it up:
- It joins the radar's own setup network.
- It sends the radar this phone's time zone and region and, if you choose "Use this phone's location", **where the phone is** (you are standing next to it).
- It sends a name and your home WiFi password, over that network straight to the radar.
- It claims the radar with an admin password that it makes and keeps in this phone's Keychain.

Pairing needs no second code. The phone makes a one-time secret and gives the radar only a fingerprint of it, which the radar hands the relay once it's online. It also makes a second key and hands that to the radar itself, never to the relay: with it the phone later proves to the radar that it is the one that set it up. The phone keeps that key in its Keychain, not in backups, until the radar is unpaired. Nothing from setup is kept in the app beyond the paired radar, that key and that password.

### Fleets

A radar can join a **fleet**, a group of radars looked after by one person (the person who set yours up for you, say), but only when its owner enters the fleet's invite code on the setup page. It can leave at any time from the same place.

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
| A phone's location, if it shares one with its radar for approach alerts: sealed so only that radar can read it | At most 7 days, replaced each time the phone moves |
| A record of each alert a radar sent, which can hold what the alert said. It is only counted; alerts go out as they arrive | At most 48 hours (500 per radar) |
| Only for a phone the relay allows, with a radar paired: its list of flights and aircraft, even an empty one, sealed so only its one radar can read it; which radar that is, when the list was written and when the radar collected it | Until that radar is unpaired or another is chosen, or 7 days from its last update, then deleted within the hour |
| Only for such a phone: the flights and aircraft added at its radar's own screen, sealed so only that phone can read them | Until the radar gives a newer copy, or that list goes |
| Only with those on: each alert, sealed so only that phone can read it | Until the app is opened and confirms it, or 24 hours, then deleted within the hour |
| Only with those on: a code for each alert that means nothing by itself, and when it was sent, so none is sent twice | 24 hours, then deleted within the hour |
| Health reports (only while on), and, for a radar in a fleet, its name and its public page's daily visit counts | About 30 days. The latest report, and when the radar first and last reported, stay while it is paired with a phone, in a fleet or named by the maintainer |
| That a radar the maintainer named has stopped sending health reports, and when its last one came, so that the maintainer's own phone can be told once (where the maintainer has this on) | Until it reports again, or loses that name |
| For a managed radar with a public address: its id, that address's name, when it asked, was approved and joined, and what approved it (the start of a phone's id, or the maintainer's page) | Kept, so that each radar gets this only once. An ask nobody approved: 30 days after the last one |
| The signature of each signed change, so that a copy can't be used again | About 10 minutes, then deleted within a day |
| A one-time pairing code's fingerprint (never the code itself), and a fingerprint of the network block it came from (its /24 or /48, never the address), used only to limit how many codes one network can have open | Until used, or 10 minutes |
| How many changes radars and phones made today, by address and by radar or phone, and how many times new ones, and phones with no radar, had the relay fetch the network's aircraft: under a fingerprint of the radar's or phone's id, or of the address's /64 (an IPv4 address itself) or IPv6 /48, mixed with the date, never the id, the address or the place asked about, used only to cap what they can use in a day | Until the day is over |
| Fingerprints of fleet invite codes and administrator links (never the codes) | Until replaced or the fleet is removed |
| How many flight-time lookups each phone made today, under a code only the relay can work out, and the month's total of lookups as numbers. Never a flight, an airport, a time or anything else AeroDataBox sends: answers are passed on and not kept | The day's counts until the next day; the month's totals 13 months |
| Aircraft positions, routes and registered owners fetched for radars and phones (the shared cache), never kept against whoever asked. An owner comes from adsbdb, which credits PlaneBase, and for a private aircraft can be a person's name | Positions up to 2 minutes, route files a day and airport files a week (public Virtual Radar Server data, nothing about who asked), owners 7 days |

These are the times after which the relay deletes things from its database.
Cloudflare keeps that database's history for up to 30 days, so that it can be
put back as it was after a mistake. Until then the maintainer could bring back
something deleted; what was sealed stays sealed.

The relay doesn't store IP addresses. To stop floods it counts requests per
address, a minute at a time; those counts are never written down. The
daily counts above are kept against a fingerprint, never the address. Cloudflare,
which runs it, sees them
when it delivers requests, under
[Cloudflare's own privacy policy](https://www.cloudflare.com/privacypolicy/).

A factory reset of a radar unpairs its phones, forgets which phones' watch
lists it accepts, clears what its own screen's browser had saved and
its system log, and gives it a new identity.
Nothing on the relay is sold, or used for advertising or tracking. What it
passes on is what this page says: alerts to Apple's push service, a circle
of the world or one searched aircraft to FlyItalyADSB, an aircraft's address
to adsbdb, a flight number and day, or two airports and a day, to AeroDataBox,
and the name of a managed radar's public address to Tailscale.

## Children

StratoScan isn't aimed at children under 13. It has no accounts and asks nobody
their age. A parent should set up a radar a child will use, and pair it with the
parent's phone. If you think a child has given the relay something, ask
for it to be deleted, as below.

## Your data: a copy, or deletion

Most of it is on your own radar and phone, and you can delete it there.

- **Unpairing** (in the app or on the radar) deletes from the relay at once:
  the pairing and the name the phone gave, its locked location for that radar,
  and its locked watch list for that radar, with the locked copy of the flights
  added there. When it was the phone's last
  radar, its push address, alert choices, countdowns and locked alerts go too.
  Unpairing every phone at the radar also deletes the relay's record of that
  radar's alerts.
- **It doesn't delete** the radar's health reports, which run out as the table
  above says. Turn health reports off to send no more.
- **Deleting the app doesn't unpair it.** Unpair first, or remove the phone on
  the radar.
- **"Erase everything" on the radar** deletes what it holds: location, WiFi,
  password, flight history and visitor counts. It gives the radar a new
  identity and, if it is online, unpairs every phone at the relay.
- Cloudflare's history of the relay's database keeps deleted things for up to
  30 days ([above](#the-relay)).

For a copy of what the relay holds, or to have the rest deleted, ask as below.
The relay has no accounts and mostly no names, so you may be asked for your
radar's or phone's id to find it.

## Contact

- **Privately** (your data, or a security problem): GitHub's
  [private report form](https://github.com/mferris/StratoScan/security/advisories/new).
  It isn't public. It needs a free GitHub account.
- **Anything else:**
  [github.com/mferris/StratoScan/issues](https://github.com/mferris/StratoScan/issues).
  That page is public, so leave out personal details.
