# Watch alerts on a radar

Alerts for the flights and aircraft a phone watches, while the app is closed
(#156, #157). The phone signs its list and seals it to one radar. That radar
runs the [watch rules](watch-rules.md) on what its own antenna hears, and
seals an alert back. The relay passes both along and can open neither
([relay/README.md](../relay/README.md), "Watch alerts").

**It is off** until the relay allows the phone, the radar accepts it, and it is
switched on in the app, which shows it only when the relay allows that phone.
Showing flights and aircraft on the radar's screen has no such switch: it needs
only the relay's leave and the radar's acceptance, and is then on for each item
until it is made private. Items saved before that radar became the phone's main
one wait until the person has said, once, that they may show.
This page is the radar's half: "watch alerts" in `deploy/events.py`.

**What a relay can hold back.** The radar knows only what the relay hands it.
One that kept back a change could keep an item on the radar's screen for up to
seven days, a list's longest life, after it was made private or removed.

## Which phones a radar accepts

The relay says which phones are paired, and the radar doesn't take its word
for it. A phone is accepted only when it has **proved that it read this
radar's own pairing code**, or when root named it (below).

- The pairing code holds a second secret, `k`: 128 random bits, unlike the
  one that pairs. The relay is never given it in any form, a hash included.
- The phone keeps `k` in its keychain, on that phone only. Its list, signed
  and sealed to the radar as before, carries `proof`: an HMAC-SHA256 with `k`
  of the radar's id and the phone's (`pair_proof` in `deploy/watchbox.py`).
  The relay can't read it, make one, or use it for another phone or radar.
- One key confirms one phone, and is then used up. One that waits for its
  proof is good for a year, as a phone may be paired long before the relay lets
  it share. The newest 20 are kept.
- The key of a code that nobody used goes when the code is withdrawn, replaced,
  or seen to have run out. The relay deletes a code when a phone uses it, so
  one it still had was not used. When the relay can't say so, the key stays:
  a phone may hold it.
- A radar set up from the app shows no code. There the phone makes `k` and
  hands it to the radar on the connection they set it up over.
- **A phone paired before this**: open the pairing code on the radar's screen
  and scan it again in the app. It keeps its name, settings and lists. The app
  says so on that radar's page in Settings, once the radar itself has said, in
  a sealed answer with no flight in it, that it doesn't accept the phone. The
  answer names the list it is about, by the time that list was made, so one
  from before the scan is not taken for news.
- **"Sent to your radar"** is said of a flight only when the radar's own last
  sealed answer was not a refusal. That the relay handed a list over says only
  that the radar looked: it looks at the lists of phones it doesn't accept too.
  An app from before this goes by the relay alone, so with such a radar it can
  say so of a list the radar refused. Updating the app puts that right.
- **Forgetting.** Unpairing a phone at the radar, "remove all" and a factory
  reset forget it, and every key not used yet, and take it out of the phones
  root named by hand (below). Only when one phone of several
  is unpaired does a key from the last 15 minutes stay, as it may be that of
  the phone taking its place; it is no good to the one unpaired. A phone that unpairs itself is
  forgotten, though not as one named by hand, when the radar next sees its list gone and the relay says it isn't
  paired, or when somebody opens the radar's list of phones. Paired again, it
  proves itself again. Taking a phone's word away is the most the relay can do.

**Who may write what.** The keys are root's: the pairing code is made by the
root helper (`setupd.py`, through `pairing.py`). The events service checks the
proofs. It runs without rights, may read the keys, can't change them, and
writes down in its own directory which phone proved which. A phone counts only
while its key is still in root's file, so root takes a phone away by removing
the key, and nothing the service writes can bring one in.

With a phone paired and none accepted, the radar looks for lists every ten
minutes; every two when one is accepted or a code was shown in the last hour.

### On a radar installed before watch alerts

The events service needs a directory of its own and the right to stay out of
swap, which are in its systemd unit, and an update can't bring unit files. So
the root helper adds those lines itself when it starts
(`repair_events_unit` in `deploy/setupd.py`): fixed lines, as a drop-in beside
the unit, only what is missing, then one restart of the service. A radar that
is current is not touched, and running the installer takes the drop-in away.
Flights added at such a radar's screen before that restart were in memory only
and are lost with it; those added after are kept.

An update brings only the files that the updater already on the radar allows.
One from before watch alerts gets `watchbox.py` and `watchrules.py` with the
**second** update; until then it accepts no list. One that has them needs one.

### Naming a phone by hand

```sh
sudo python3 /opt/stratoscan/events.py watch-alerts on <phone id>
sudo python3 /opt/stratoscan/events.py watch-alerts            # is it on, for how many phones
sudo python3 /opt/stratoscan/events.py watch-alerts off        # or: off <phone id>
```

- This works without scanning a code. `off` also forgets a phone that proved
  itself, which must then scan the code again.
- Copy the 43-character id from the phone itself, never from a list the
  relay gave: the relay could name a phone of its own.
- It takes effect within seconds, with no restart. The first list can take two
  minutes, or an hour if the relay had last said it was off.
- A factory reset turns it off and deletes what is below.

## What it keeps

| File | Holds | Until |
|---|---|---|
| `/var/lib/stratoscan-relay/watch-alerts.json` | the accepted phones' ids. Root writes it; the service can only read it | turned off, or unpaired at the radar |
| `/var/lib/stratoscan-relay/pair-keys.json` (0600) | the keys of this radar's pairing codes, and the ids of the phones last listed as paired. Root writes it; the service can only read it | the phone is unpaired; its code ends unused; or a year without a proof |
| `/var/lib/stratoscan-events/proved.json` (0600) | the ids of the phones that proved themselves, and by which key (its name, not the key) | the phone is unpaired |
| `/run/stratoscan-events/watches.json` (0600, in memory) | the open lists, what the radar has worked out, and alerts waiting | the phone's list goes or ends, or the radar restarts |
| `/run/stratoscan-events/network-looks.json` (0600, in memory) | how many questions the network was asked today for the screen, and when the last was. No flight | the radar restarts |
| `/var/lib/stratoscan-events/screen-removed.json` (0600) | what was removed at the radar's screen: the random ids of those entries and when each can go. No flight | they are put back, the phone stops showing them, or the list ends |
| `/var/lib/stratoscan-events/screen-flights.json` (0600) | the flights added at the radar's screen: number, day and route, and once one has landed, how it ended and its aircraft. Never a position | removed there, an hour after it lands, or three and a half days after its day if it is never found (ten at most) |
| `/var/lib/stratoscan-events/screen-aircraft.json` (0600) | the aircraft and types saved at the radar's screen: registration, address or type, and the distance, twenty at most. Never a position or when one came by | removed there or on one of its phones |
| `/var/lib/stratoscan-events/seen.json` (0600) | per phone, when its last list was made and whether it is over. No flight | 7 days after that list was made |

The service locks its memory, and the copy in `/run`, so that neither is swapped
to the card. If it can't, it accepts no list and says so in the journal; a
flight added at the screen still shows.
That promise is the events service's. A flight shown on the radar's screen
(below) also passes through the core feed and the screen's browser, which are
not locked, so on a radar that swaps to its card it could end up there.

`seen.json` is what refuses a list that comes back after the phone deleted
it, even after a restart. A radar that can't write it accepts nothing.

The journal gets counts only.

## What it can say

| Moment | Only when |
|---|---|
| Took off | first heard in the air within 10 nm of the origin, or worked out to be at most 30 minutes ago |
| Heard | the antenna heard it. Not told when the takeoff was seen in the same moment: that says both |
| Near | an aircraft inside the watch's distance |
| On approach | within 50 nm of the destination and descending |
| Landed | heard on the ground within 5 nm of the destination |
| Probably landed | heard by this radar, and last heard within 10 nm, under 200 kt, descending or on approach, then five minutes of silence, or fifteen when it was last heard above 2,000 ft or with no altitude. The time given is when it was last heard, or, from higher up, when it was due. That last position may be the phone's, if it is at most a minute later than this radar's. The radar must still be hearing another aircraft, so at a quiet airfield this waits for the next one to come by |

It says nothing while it can't tell which aircraft are hidden, not even an
alert already waiting (a test names no aircraft, and still goes); nothing about
hidden or private aircraft, and nothing when it isn't sure of the aircraft.

## Flights on the radar's screen

The phone marks each flight the radar's screen may show (`show` in the list;
a flight without the mark is not shown). The events service works out where
those are (`ShownFlights` in `deploy/events.py`), and the screen asks for them
at `/api/watch-positions` every few seconds (#168).

- **One flight once**, however many phones watch it, until the last of them
  removes it or makes it private. No answer says whose it is, or how many
  phones there are.
- **Where the antenna can't hear it**, the radar asks the public network,
  through `network-compare.py`, about the area it should be in. The relay sees
  an area rounded to half a degree and a time, never a flight. It needs health
  reports on, and is only for a scheduled airline's flight. About 20
  questions an hour, a few more when a flight is first looked for, and 120 a
  day for all flights together (watch rules, section 11). A flight more than an
  hour from both ends is asked about every ten minutes. While one is in the air,
  those not found yet, or lost, get no more than the day's first 60.
  One answer serves every flight in it. Past the day's limit, or with health
  reports off, the place is worked out and says it is an estimate.
- **Its trail** starts with what the antenna heard in the last six hours. The
  part from the network goes when the service restarts.
- **Hidden and private aircraft** never appear, checked at every look against
  the aircraft's own record and everything the radar has. While the radar can't
  tell who is hidden, nothing is shown. Some are known only to the public
  network, so a flight the antenna isn't hearing waits for its first answer
  before it is shown, 30 seconds at most. There is no wait with health reports
  off, once a question fails or is refused, or for a flight the network is
  never asked about.
- **Estimated** is said when the app says it: the flight's state is
  `estimated` or `lost`. Silence counts after a minute inside the antenna's
  20 nm ring. Beyond it, it counts once the network was asked and didn't have
  the flight, when nothing will ask, or after twelve minutes. Between two
  answers the place is moved on and still says where it came from.
- **Turbulence ahead** is the app's (watch rules, section 16): `ahead` and
  `cover`, below. The radar reads the relay's one forecast for everyone
  (`/v1/net/turbulence`) every ten minutes, only while a flight on the screen
  has a known path, height and landing time, and only with health reports on.
  The question names no flight and no place. With no answer it asks again
  after a minute, then less often. A forecast is used for an hour.
- **It changes no alert.** It works on its own copies, in its own thread, and
  what the network says is only drawn.

A list goes from the screen within about two minutes of the phone taking it
back or being unpaired. While the relay can't be reached the radar can't know,
so the flights stay until the list's own end, seven days at most.

### "My flights"

The screen lists every flight it may show, in the air or not: to come, on the
ground and landed too. One not in the air says the day the person gave and
how it stands, never the airline's times.

**Hide here** takes a phone's flight off this radar's screen, for every phone that shows
it, and the radar stops asking the network about it. The phones' lists and
their alerts stay as they are, and the phones aren't told. **Show hidden** brings
back all that were hidden. So does switching a flight off and on again in the
app. Another phone that adds the flight later shows it again. An aircraft the
antenna hears is still on the map, as any other is. A flight added at this
screen (below) is the exception: Remove ends it for good, on every phone that
got it too, also when a phone shows it as well.

Saved aircraft are in the same list and go by the same rules (below).

A phone's flight flown by an aircraft that may not be shown is not listed at
all, not even as one not found. One added at the screen (below) stays, and
looks in everything like one never heard.

`list`, beside `flights`, has a row for each: `id` (what this screen calls it,
made anew at each start of the service), `hex` (only when it is in `flights`),
`name`, `state` (as below, or `waiting`, `ground`, `elsewhere`, `landed` or
`probably_landed`), `date`, `landedAt`, `from` and `to`. `removed` is how many
were removed here. `addedAt` is when a phone added one, for a quarter of an
hour: the screen says so once ("Added from a phone"), unless this radar had it
too. The screen removes one with
`POST /api/watch-remove` and `{"id": …}`, and puts all back with
`{"putBack": true}`. Both answer this radar's own screen alone, as below.

**Add a flight** puts one on this radar's screen without a phone: its number,
typed on the screen or found by its route (Search, below), the day it leaves, and which airline or part of the
flight where that isn't clear. It works on any radar, with watch alerts off
and no phone paired. The accepted phones get it too (below). It gives no alert
unless one of them asks for one. Its row says "Added here", a phone's "From a phone"
(`here` in the list). Removed, it is gone, with nothing to put back. A flight
that a phone shows too is one row, "Added here and on a phone" (`shared` says
that Remove ends one added here). Twenty can be added.

The route comes from the relay's route records (`POST /v1/routes`, with the
callsign alone), so it needs health reports on. A flight with no route on
record can't be added: the watch rules find none without one. The airline's
times are never asked for here. So one that leaves within an hour of midnight
is taken for this one when it left on its day by the sun at its origin; where
the clock differs from that, a flight just after midnight can be missed. One
whose aircraft may not be shown stays to its end as not found, with nothing of
the aircraft: if it went when that aircraft came, that would tell that a hidden
one flies it. While the flight is on the list it is followed as a
phone's is, with the same limits on what is asked and shown.

The screen asks `POST /api/watch-add`, answered as `/api/watch-remove` is:
`{"number": …}` for the callsigns it can mean (`choices`, or a `problem`),
`{"route": callsign}` for its stops (`route` is `asking`, `known`, `none`,
`failed`, `off` or `norelay`), then `{"add": {"number", "callsign", "date", "leg"}}`.
"Track this flight" on an aircraft on the map adds it with that one tap:
`add` then has `seen` (its `hex`, `lat` and `lon`) in place of `date`, and the
day is worked out from there. That aircraft is asked for first, where it was
tapped, and is taken only while it is heard flying that flight; `seen` is kept
in memory alone, for 3 minutes. The form opens only when there is something to
choose or it can't be added. One already on the list says "Stop tracking".

`add` in the answer below says that this radar can, and `routes` whether it can
look up a route: `on`, `off` (health reports are off) or `norelay`. When it
can't, the screen says why as soon as "Add a flight" is touched, and with health reports
off leads to Device setup.

### Search

The magnifier on the radar's screen finds three things (#291). The screen asks
`POST /api/watch-find`, answered as `/api/watch-remove` is. `find` in the
answer below says that this radar can.

- **A place**, `{"place": text}`: airports by code, name or city, from
  `deploy/airports.json`, in the app's order. The map goes there and stays
  until Home.
- **An aircraft**, `{"aircraft": text}`: one on the map is followed at once,
  and the radar isn't asked. Otherwise a tail number or an address is asked of
  the relay (`GET /v1/net/find`), so it needs health reports on: `state` is
  `asking`, `found`, `unseen`, `busy`, `off` or `norelay`. One that may not be
  shown is `unseen`, and so is every one until the radar has its lists of who
  may not be. A flight's number is only read (`callsigns`), and "AA 1234" is
  never an address: one not on
  the map can be added as a flight.
- **A flight by its route**, `{"route": [from, to]}`: the flight numbers on
  record without a stop between, from `deploy/flight-routes.tsv.gz`
  (`scripts/flight-routes.py`, from Virtual Radar Server's standing data).
  Those on the map come first; any other opens "Add a flight", filled in.
  The records can be out of date, and the screen says so. A radar without the
  file answers `norecords`.

**Add a flight** is the same search without the place, as in the app: "By its
number", where a flight number opens the form at once and a tail number is
looked for as above, or "By its route". A flight chosen there always opens the
form, also one on the map now. Cancel goes back to the list of flights. A
radar whose service has no search asks for the number at once.

Nothing typed is kept or logged.

### Flights added here, on the phones

A flight added at the screen is the radar's, one for all (#212). The radar
seals all of them to each phone whose list it holds and says `gone`, even an
empty one: an app that doesn't say it can't show them (`AddedFlights`). That
is `POST /v1/unit/shown`, 5 to 20 seconds after a person's change, one phone at a time.
The seal is in `deploy/watchbox.py`: number, callsign, day and route, always
6,144 bytes. Never the aircraft or where it is, and never a phone's own flight.
The relay keeps the last one beside the phone's list, and the app asks for it
when it is opened, and every minute while My flights is on screen.

- **On the phone** it says "Added on" the radar's name, and asks for no alert.
  One turned on there goes in that phone's list as any other, with `own`: the
  radar's id for the flight.
- **Removed on a phone**, its id goes in that list's `gone`. The radar drops
  the flight, and with it every phone's alerts for it.
- **Removed at the radar**, the alerts stop at once and the phones drop it when
  they next ask. One that is over goes with the next copy: a copy sent then
  would tell the relay when it landed. A phone ends it by itself meanwhile.
- The person's own flight of the same callsign and day stands for it on that
  phone, and takes over the alerts asked for.
- A relay without this answers 404: nothing is given for an hour, and the
  lists and alerts go on.

### Saved aircraft, on the screen and the phones

An aircraft or a type saved at the screen is kept by the events service
(`SavedAircraft`), as the flights added there are, and shared the same way,
between the radar and its own phones only.

- **From a phone**: its own aircraft go in the list with `show`, as flights do,
  with no moments when they are only shown. The screen marks and announces
  them as its own, at the distance the phone chose. A type is only ever saved
  at the radar.
- **To the phones**: `aircraft`, beside `flights` in the same sealed copy: `id`,
  `hex`, `reg` or `type`, and `nm`. Only what was saved at this screen. The key
  is left out while the radar can't tell who is hidden, and by an older radar;
  that says nothing, and the phone keeps what it has. An older app passes it over.
- **When a copy goes**: only when a person saves, changes or removes something,
  and when the service starts. A flight that is over, an address the radar learns by hearing an
  aircraft saved by its tail number, and one it drops because it is hidden wait
  for the next such copy: else the time of one would tell the relay that the
  aircraft had just come on the air.
- **Alerts for one saved here**, turned on at a phone, go in that phone's list
  as `nears`: `id`, `own` (the radar's id for it) and `secret`, nothing of what
  it is. It is the radar's to say what that is and how near is near. An older
  radar passes `nears` over. A type is told of at most every half hour. What is
  there already when a distance is made longer is no news, as on the screen.
  `nears` goes even when empty: it tells the radar that this app shows what is
  saved there.
- **Removed** as flights are: one saved here goes for good, wherever it is
  removed (`gone` carries its id too); a phone's own leaves this screen only,
  and "Show hidden" brings it back.
- **Saved on both sides**, by address, or by tail number while an address isn't
  known, it is one row here, one entry on that phone, and one alert.
- **The sealed copy keeps its one size.** Twenty flights and twenty aircraft
  with real numbers and codes fit. If they ever don't, the flights go and the
  key is left out, so no phone takes that for a removal.
- **Hidden or private** ones are never listed, marked, announced, given to a
  phone or told of. One saved here that becomes so is dropped. The exception is
  one that was only typed, by its tail number, and that the radar has never
  said it knows: that row stays as it was typed ("Not heard now"), here and on
  the phones, and no address is learned for it. If it went when the aircraft
  came, that would tell that the tail is hidden, and near.
- **Typed as it is painted**: A0B0C0 is a tail number that could be an address
  too. It is kept as typed, and matched by tail number first, else by address.

The screen adds one with `POST /api/watch-add` and `{"aircraft": {"hex", "reg", "nm"}}`
or `{"aircraft": {"type", "nm"}}`, changes its distance with
`{"reach": {"id", "nm"}}`, and removes it as a flight. In the answer below
`aircraft` has a row for each (`id`, `name`, `type`, `hex`, `reg`, `nm`,
`here`, `shared`), and `sharesAircraft` says whether any phone shows what is
saved here (`shares` says it of flights, which an older app has alone).
A list the screen kept by itself before this is handed over once, and dropped
there only when the service has it. With an older service (an answer with `list`
and no `aircraft`) the screen goes on keeping its own. With the service away the
core feed's answer has neither, and the screen leaves the list as it was.

### The answer

It holds, for each flight, `hex`, `name`, `callsign`, `state`, `how`
(`antenna`, `network` or `estimated`), `lat`, `lon`, `at`, `heardAt`, `altFt`, `gs`,
`track`, `etaS`, `from`, `to`, `dest`, `path`, `trail` (at most 200
points of `[lat, lon, altFt, at]`), `ahead` and `cover`. `name` is the number
as typed, spaced as in the app. `ahead` lists the rough stretches on its way:
`kind` (`turbulence` or `storms`), `level` (`light`, `moderate` or `severe`),
`reported` (by pilots, not forecast), `from` and `to` (times) and `points`.
`cover` is how much of the way the forecast covers: `whole`, `part`, `none`,
`unread`, or null when nothing was worked out. `forecastAt`, beside `flights`,
is when the forecast was read, or null. `at` is the time of the position given: when
it was heard, or now for one that is worked out; `heardAt` is when it was
last heard, which is how old `altFt` and `gs` are. What the screen's own view
of the network has of a flight is drawn when it is newer. `etaS` counts from the
answer's `now`, worked out as the app does.

Only this radar's own screen is answered. The core feed looks at who is
calling, as the setup server does, and gives any other device 404. The events
service, on loopback port 8092, answers only a question signed with the
radar's own key. That is no wall against other programs on the radar: one that
runs there can ask through the web server and the core feed, as the screen does.

## Ordinary alerts come first

Watch alerts run in a thread of their own, started only when they are on. A
slow relay or a fault there delays no emergency, and no watch alert is sent
while an ordinary one is due to go.

## The public address

`/api/watch-` is refused to the public by the gateway, by lighttpd and by the
core feed. What answers there, at home, is about every aircraft the antenna
heard in a block of 65,536 addresses, and never says what is watched
(`docs/aircraft-fields.md`); `/api/watch-positions` does, and answers the
radar's own screen alone. The lighttpd part reaches a radar
with its installer; the other two with an update.
