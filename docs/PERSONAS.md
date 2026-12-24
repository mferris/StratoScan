# Personas: who StratoScan is for

This page names the people StratoScan serves. Use it to check every new
feature. A feature that serves no one here is not built. A feature that
hurts one of them needs a strong reason.

Nobody on this page is a real person. Each is a kind of user.

Three sentences sum up why anyone opens StratoScan, and each is one kind
of user:

| They say | Kind of user | Name to use |
|---|---|---|
| "I just like to know what is up there, what shows up and where it goes." | An aircraft enthusiast | Enthusiast |
| "I'm about to fly." | A person who flies | Traveler |
| "I'm waiting on someone to arrive." | A person waiting for someone who flies | Supporter |

Some issues need a narrower name for one corner of these three: the
Spotter, the Pilot, the Neighbor, the Learner and the Gift recipient. They
are in [Narrower names](#narrower-names).

## How to use this page

1. **Every new issue names its personas and moments.** Put one line at
   the top of the issue body, using only the names in
   [Names to use](#names-to-use):
   `Serves: Supporter (airport); Traveler. Moments: on approach, landed.`
2. **Check the "What not to build" list** for each persona the issue
   names. If the issue is on that list, stop and ask first.
3. **Prefer shared capabilities.** If an issue serves one persona but a
   small change would make it serve three, take the shared version. The
   list is in [Shared capabilities](#shared-capabilities).
4. **Check accessibility on every issue.** It is not a separate feature.
   See [Accessibility](#accessibility).
5. **Keep this page current.** When a feature ships, move it from
   "What's missing" to "What serves them today", and update the fit
   table. When a new kind of user appears, add them here before building
   for them.
6. **Phase order still rules.** This page says *who* a feature is for. The
   [roadmap](ROADMAP.md) says *when* it is built. A strong persona fit
   never moves an item ahead of its phase.

Fit words used below: **core** = they would choose StratoScan for this;
**useful** = they would use it; **—** = it does not matter to them.

## Names to use

**Personas.** One name each:

| Name | Who |
|---|---|
| Enthusiast | An aircraft enthusiast |
| Traveler | A person who flies |
| Supporter | A person waiting for someone who flies. Write **Supporter (airport)** or **Supporter (afar)** when only one of the two cases is meant. |
| Spotter | An enthusiast who goes out to see or photograph one aircraft |
| Pilot | A pilot or student pilot |
| Neighbor | Someone who lives near an airport |
| Learner | A child, a student or a teacher |
| Gift recipient | Someone who was given a radar and will never open Settings |
| Accessibility | Needs that cut across everyone |

**Moments.** The same words are used in alerts, issues and this page:

| Moment | Meaning |
|---|---|
| flight in | A flight gets into the app: typed, pasted, scanned, or from a share. |
| took off | The flight is airborne near its origin. |
| heard by my radar | My own antenna hears it. |
| where is it now | A glance: en route, on board, or out of coverage (estimated). |
| near | Within a set distance of my radar, me, or a saved place. Also "something cool is near". |
| on approach | Close to the destination and descending, with an estimated time. |
| landed | On the ground near the destination. Taxiing is shown; "at the gate" needs schedule data. |
| time to leave | When the person meeting a flight should set off for the airport. |
| coming up | Something expected: a display team or a launch. |
| what was that | Identifying something after it passed. |
| afterwards | A record: logbook, flight log, rewind, export. |

---

## The three kinds of user

### 1. The aircraft enthusiast

**Who.** Loves aircraft. Has a radar at home, often on a desk or a
shelf, and checks it many times a day. Knows types and airlines. Two
sorts are merged here because they want the same tools:

- the **feeder or radio hobbyist**, who cares about range, message
  rates, the second (978 MHz) radio and feeding the networks;
- the **retired aviation person**, with the same goals, who often wants
  simple use and larger text.

**What they want.** To see everything overhead. To never miss something
rare. To know what that was. To keep a record over time.

**Their moments, in order.**
1. A morning glance at the radar (where is it now).
2. An alert: something rare or notable is near (near).
3. Going outside to find it.
4. "What was that?", a few minutes later (what was that).
5. The weekly look at statistics (afterwards).
6. The year in review (afterwards).

**From the radar they want** the live round screen, sounds and speech
for what matters, rewind, and a screen that is worth leaving on.
**From the app they want** the same sky in the pocket, alerts that say
what it is, and a way to find it in the sky.

**What serves them today.** The live round radar; the map, zoomed out
to the whole world; network aircraft beyond the antenna; following one
aircraft anywhere (#147); trails; route, type and photo; notable labels
and rare-aircraft alerts; emergency, low-overhead and helicopter alerts;
the approach countdown; Sky view and the Compass; rewind on the radar;
statistics, the Logbook and the year in review; the approach heatmap;
the coverage scorecard; 978 MHz; feeding; the LiveATC link.

**What's missing.**
- Search by callsign, registration or hex (#126).
- Choosing which notable groups alert, and how far out (#178; on the
  radar's screen, #199). The groups themselves are built (#155).
- Notable aircraft seen only by the network (#195).
- "Keep an eye on" one aircraft or type (#179).
- "Coming up": display teams and launches expected nearby (#201, #202).
- A collection of types seen, with firsts (#11). The Logbook is built;
  firsts are not.
- Rewind in the app (#205).

**What not to build.**
- More statistics screens that repeat the Logbook.
- A social feed.
- A worldwide replacement for the big tracking sites.
- Anything that says who is aboard a government aircraft, or predicts
  where a well-known person will be.

### 2. The person who flies

**Who.** Takes flights for work or family. May or may not own a radar.
Uses the phone and the Watch, not the radar's screen.

**What they want.** To know the flight is on track. To let family follow
it without effort. To see where they are on board, even with no WiFi.

**Their moments, in order.**
1. The booking arrives as an email or a text (flight in).
2. The day before: is it on track?
3. At the gate: is my plane here?
4. Departure (took off).
5. On board: where am I? (where is it now)
6. Landing (landed).
7. Afterwards: a record of the trip (afterwards).

Moments 2 and 3, and the gate at landing, need schedule data, which
StratoScan does not have (#193, held). Everything else is worked out
from what aircraft broadcast, so times are estimates and are worded as
estimates.

**From the radar they want** little for themselves. At home it tells
the family "heard by our radar" when the flight comes back into range.
**From the app they want** almost everything: the flight in one place,
its position on board, and a link to send.

**What serves them today.** The map, zoomed out to the whole world;
network aircraft; following one aircraft anywhere (#147); weather on the
map; widgets and the Watch; an app that works with no radar nearby.
Built, and working only while the app is open on screen: entering a
flight by hand (#163); matching it to the live aircraft among those the
app already shows, or by tapping the aircraft and choosing "This is my
flight" (#154, #164); its trail for the time the app was open, and a
dashed estimated path to the destination (#171, #165). Built, not yet
tried on a phone: the first launch asks what StratoScan is for, and with
"Flight tracking" it begins with adding a flight, and the app opens on the
list on a day that has one (#242).

**What's missing.** Most of what happens with the app closed, and:
- entering a flight from pasted text (#187) or from a boarding-pass
  barcode (#188), and airlines the app's list does not hold;
- the trail for the time the app was closed (#171, from the radar);
- a Live Activity for the flight (#172, #185);
- tracking yourself on board with the phone's own GPS, offline (#174);
- sharing the flight with family, with an expiry and a revoke (#176);
- a log of flights taken (#206).

**What not to build.**
- Seat maps, check-in, lounge guides, fare tracking.
- Gate, delay or schedule times from a source that cannot be named or
  that the project is not allowed to show.
- Reading a calendar or an inbox. Type, paste or scan the flight instead.

### 3. The person waiting for someone who flies

**Who.** Family or friends of the person who flies. Two cases:

- **At the airport** (Supporter (airport)): doing the pickup. Often has
  only a flight number from a text message.
- **Watching from afar** (Supporter (afar)): follows a trip across the
  world. May have no radar, and maybe not even the app.

**What they want.** To know when it left, when it is close, and when it
landed. To leave for the airport at the right time. Not to stare at a
screen.

**Their moments, in order.**
1. Told the flight number (flight in).
2. "Did it leave?" (took off)
3. "Is it on track?" (where is it now)
4. Leaving the house: when to go (time to leave).
5. "It's in range of my radar" (heard by my radar), then "landing in
   about 15 minutes" (on approach).
6. At the airport: "your flight is the dot to the north-east" (near).
7. Landed and taxiing (landed).

**From the radar they want** the thing only a home receiver can say:
"it's in range of your radar". And a screen in the kitchen that shows
the flight coming in without anyone opening an app.
**From the app they want** a few alerts at the right moments, and a
glance that answers "where is it now".

**What serves them today.** Widgets and the Watch; the landing highlight
at the home airport; the approach countdown; network aircraft; following
one aircraft anywhere (#147); alerts that lead with type and destination.
Built, and working only while the app is open on screen: watching a
known flight, with a banner in the app for took off, heard by my radar,
on approach and landed (#166), and the flight kept on the map as an
estimate through a gap in coverage (#170). Built, not yet seen on a real
radar: a radar set to "Flight tracking" names on its screen the next
aircraft its antenna hears arriving at the home airport, with where it is
from and how far it has to go (#242).

**What's missing.**
- Those moments as alerts with the app closed (#166, through the
  radar).
- The chosen radar watching while the app is closed (#159), and beyond
  its own antenna (#167).
- The radar's screen showing the watched flight, with its own label and
  banner (#168, #169).
- Sky view and the Compass pointing at the watched flight (#173).
- A Home and Lock Screen widget for the flight (#186).
- A "time to leave for the airport" nudge (#192).
- Following a flight that someone shared, from a link (#177).
- Alerts on a phone with no radar paired (#189; #190 and #191 are held).
- A follower with no app gets nothing live.

**What not to build.**
- Baggage or gate maps; ride-share links.
- Anything that uses the traveler's own location without their choice.
- A flood of alerts. Default to a few key moments.

---

## Narrower names

Each of these is a corner of the three kinds above that wants something
the others do not. Issues use these names when only that corner is
served.

### Spotter

**Who.** An enthusiast who wants to know when something cool is near:
display teams, military heavies, giants, warbirds, airships. Some go out
to photograph it. Needs lead time, a choice of what counts as cool, and
a place on the ground.

**Their moments, in order.**
1. Plan the day: what is coming up, which runway is in use (coming up).
2. "Something cool is near", with time to get out (near).
3. Get there; a heads-up a few minutes out at the spot (near).
4. Find it in the sky and take the shot.
5. Log it (afterwards).

**Serves them today.** Notable labels and groups (#155); rare-aircraft
alerts; the approach heatmap (which runway); photos; Sky view's arrow;
the Compass.

**Missing.**
- Choosing groups and distances (#178, #199).
- Notable aircraft the network sees, with the time until they arrive
  (#195).
- "Keep an eye on" one aircraft or type (#179).
- Alerts at a saved spot instead of at home or the phone (#180).
- "Coming up": display teams and launches (#201, #202).
- Runway in use now (#208).
- "Seen" and "photographed" marks in the Logbook (#209).

**Not to build.** Photo hosting; a social network; real-time alerts on
government or state transport beyond the antenna.

### Pilot

**Who.** Flies small aircraft from a local field. Cares about general
aviation traffic, the 978 MHz radio and weather.

**Their moments, in order.** Before a lesson (weather, traffic at the
field); after the flight, replay my own track (afterwards); logging
hours elsewhere.

**Serves them today.** 978 MHz traffic; weather; the landing highlight;
the LiveATC link; trails.

**Missing.**
- Keep an eye on my own aircraft across flights (#179).
- Replay and export of a whole flight of my aircraft (#205).

**Not to build.** Anything that looks like traffic avoidance or
navigation, including a live traffic-pattern view. Keep "not for
navigation" visible. No flight-bag features.

### Neighbor

**Who.** Lives under an approach path. Not an enthusiast. Wants to know
"who was that, and why so low?"

**Their moments, in order.** A loud or low aircraft; "who was that?"
(what was that); the pattern over weeks (afterwards).

**Serves them today.** Rewind on the radar; low-overhead alerts; the
approach heatmap; busiest hours.

**Missing.** Rewind in the app, a log of the lowest passes with times,
night-time counts and an export (all in #205).

**Not to build.** Automatic complaint filing. Naming or shaming private
owners.

### Learner

**Who.** A child, a student, or a teacher using the radar for a lesson.

**Their moments, in order.** The first "wow"; questions ("why is that
one hollow?", what was that); a lesson or project; sharing with a class.

**Serves them today.** The screen itself; Sky view; the public page; the
demo; spoken announcements.

**Missing.**
- "Explain this" cards: what ADS-B is, what the colors mean (#196).
- A data export for projects: a day of what the antenna heard (#205).
- A simple mode with fewer controls is not planned. Advanced settings
  are hidden and text kept short instead (#133).

**Not to build.** Accounts, class rosters, or leaderboards with
children's data.

### Gift recipient

**Who.** Was given a radar. Will never open Settings. See
[gifting-a-unit.md](gifting-a-unit.md).

**Their moments, in order.** Unbox; plug in; join WiFi; a working
screen; the first alert; years of no-touch running; a WiFi change or a
move.

**Serves them today.** Touchscreen and app setup; the setup hotspot;
staged updates; watchdogs; health reports; quiet boot; the empty-sky
clock screen; the giver's fleet view.

**Missing.**
- The open setup and WiFi reliability items.
- A watched flight on their screen ("family landing at 3:40") that
  someone else set up: send a flight to their radar with a code (#204).
- Larger text on the radar's screen (#197).

**Not to build.** More settings. Hide advanced ones instead.

### Accessibility

Not a separate user. It applies to everyone above, and it is part of
every feature.

**Needs.**
- A VoiceOver list of aircraft and labels on every control (#129); every
  watch mark and banner read aloud (#161).
- Dynamic Type in the app; a text-size setting on the radar's screen
  (#197).
- Alerts that work without sight or sound: speech on the radar, and
  distinct wrist taps per kind (#14, #182).
- Altitude colors that color-blind users can tell apart (#198).
- A spoken "your flight is arriving" on the radar (#203).

**Rule.** Make the main surfaces accessible. Do not build a separate
accessible app.

---

## Feature-by-persona fit

EN = Enthusiast, TR = Traveler, SU = Supporter; then the narrower names:
SP = Spotter, PI = Pilot, NB = Neighbor, LE = Learner, GR = Gift recipient.
Status: **today** = shipped or built; **partial** = some of it exists;
**planned** = an open issue.

### Seeing aircraft

| Capability | Status | EN | TR | SU | SP | PI | NB | LE | GR |
|---|---|---|---|---|---|---|---|---|---|
| Live round radar on the screen | today | core | useful | useful | useful | useful | useful | core | core |
| Map, zoom to the whole world | today | core | core | core | useful | useful | — | useful | — |
| Network aircraft beyond the antenna | today | core | core | core | useful | useful | — | useful | — |
| Trails | today | core | useful | core | useful | core | useful | useful | — |
| Follow an aircraft, beyond the antenna too (#147) | today | useful | core | core | useful | useful | — | — | — |
| "You" marker on the phone | today | useful | core | useful | useful | — | — | — | — |
| Sky view and "find in the sky" | today | core | useful | useful | core | — | useful | core | — |
| Compass to an aircraft | today | core | — | useful | core | — | — | useful | — |
| Watch glance and complication | today | useful | core | core | useful | — | — | — | — |
| Home, Lock Screen and StandBy widgets | today | useful | useful | core | — | — | useful | — | — |
| App with no radar | today | useful | core | core | useful | useful | — | useful | — |
| iPad big radar and wall mode | today | useful | — | useful | — | — | — | core | useful |
| Search by callsign, registration or hex (#126, not built) | planned | core | core | core | core | core | useful | — | — |
| Rewind on the radar | today | core | — | — | useful | useful | core | useful | — |
| Rewind and history in the app (#205) | planned | core | — | — | useful | useful | core | useful | — |
| Control dials on the case | today | useful | — | — | — | — | — | useful | useful |
| Runway in use now (#208) | planned | useful | — | — | core | useful | useful | — | — |

### Knowing what it is

| Capability | Status | EN | TR | SU | SP | PI | NB | LE | GR |
|---|---|---|---|---|---|---|---|---|---|
| Route and city names | today | core | core | core | useful | — | useful | useful | useful |
| Type name and photo | today | core | useful | useful | core | useful | useful | core | useful |
| Notable labels | today | core | — | — | core | — | useful | useful | useful |
| Squawk, hex, times seen | today | core | — | — | useful | useful | — | — | — |
| Landing and take-off highlight | today | core | useful | core | core | useful | useful | useful | useful |
| LiveATC link | today | core | — | — | useful | core | — | useful | — |
| "Explain this" cards (#196) | planned | useful | — | — | — | — | useful | core | core |

### Alerts

| Capability | Status | EN | TR | SU | SP | PI | NB | LE | GR |
|---|---|---|---|---|---|---|---|---|---|
| Emergency squawk | today | core | — | useful | useful | useful | — | — | — |
| Rare and notable nearby | today | core | — | — | core | — | — | useful | useful |
| Low overhead and helicopters | today | core | — | — | useful | — | core | useful | — |
| Approach countdown, Live Activity | today | core | — | useful | core | — | — | — | — |
| Sounds, speech, quiet hours on the radar | today | core | — | useful | — | — | useful | useful | core |
| Per-kind switches on the phone | today | core | useful | useful | useful | useful | useful | — | — |
| Readable alerts that open the aircraft | today | core | useful | core | useful | useful | useful | useful | useful |
| Distinct wrist taps per kind (#14, #182) | planned | useful | useful | core | useful | — | — | — | — |
| Alerts at a chosen place: home, phone, saved spot, pickup airport (#180) | planned | useful | — | core | core | — | core | — | — |

### Watch a flight

| Capability | Status | EN | TR | SU | SP | PI | NB | LE | GR |
|---|---|---|---|---|---|---|---|---|---|
| Enter a flight; "I'm on it" / "I'm meeting it" (#163: built, typed by hand, for the airlines the app knows) | partial | useful | core | core | — | useful | — | — | — |
| Add from pasted text or a boarding-pass barcode (#187, #188) | planned | — | core | useful | — | — | — | — | — |
| Match to the live aircraft (#154, #164: built, among the aircraft the app already shows, and searching beyond them within a budget while the app is open) | partial | useful | core | core | — | useful | — | — | — |
| Whole-flight trail and projected path (#171, #165: built, for the time the app is open; #194 and the radar's part to come) | partial | useful | core | core | — | core | — | useful | useful |
| Took off, heard by my radar, on approach, landed (#166: built, as banners while the app is open; closed-app alerts to come) | partial | useful | useful | core | — | useful | — | — | useful |
| The next arrival at the home airport on the radar's screen, when it is set to "Flight tracking" (#242: built, not yet seen on a real radar) | partial | — | — | core | — | — | — | — | useful |
| Your chosen radar watches for your flights (#159, #167) | planned | useful | useful | core | — | useful | — | — | core |
| Watched flight on the radar's screen (#168, #169) | planned | useful | useful | core | — | — | — | useful | core |
| Sky view and Compass point at the flight (#173) | planned | useful | — | core | useful | — | — | — | — |
| Live Activity for a watched flight (#172, #185) | planned | — | core | core | — | — | — | — | — |
| Widget for the next watched flight (#186) | planned | — | useful | core | — | — | — | — | — |
| Track yourself on board with the phone's GPS (#174) | planned | useful | core | — | — | useful | — | — | — |
| Share a flight: expiring, revocable (#176, #177) | planned | — | core | core | — | — | — | — | core |
| Send a flight to someone else's radar (#204) | planned | — | useful | useful | — | — | — | — | core |
| Time to leave for the airport (#192) | planned | — | useful | core | — | — | — | — | — |
| Lifetime flight log (#206) | planned | useful | core | — | — | core | — | — | — |
| Wrist taps and spoken "your flight is arriving" (#182, #203) | planned | — | useful | core | — | — | — | — | core |

### Cool aircraft nearby

| Capability | Status | EN | TR | SU | SP | PI | NB | LE | GR |
|---|---|---|---|---|---|---|---|---|---|
| Notable alerts by group, each with a distance (groups: #155, built; choosing them: #178, #199) | partial | core | — | — | core | useful | — | useful | useful |
| Notable aircraft seen only by the network, with arrival time (#195) | planned | core | — | — | core | — | — | useful | — |
| Keep an eye on one aircraft or type (#179) | planned | core | — | useful | core | core | — | — | — |
| "Coming up": display teams and launches (#201, #202) | planned | core | — | — | core | — | — | core | useful |
| Notable on the Watch (#183) | planned | useful | — | — | useful | — | — | — | — |
| Share a watch with someone (#207) | planned | useful | — | — | useful | — | — | useful | useful |
| Collection of types seen, with firsts (#11) | partial | core | useful | — | core | — | — | core | — |
| "Seen" and "shot" marks (#209) | planned | useful | — | — | core | — | — | — | — |

### History, weather, sharing, setup

| Capability | Status | EN | TR | SU | SP | PI | NB | LE | GR |
|---|---|---|---|---|---|---|---|---|---|
| Logbook, statistics, year in review | today | core | — | — | useful | useful | useful | useful | useful |
| Approach heatmap | today | core | — | — | core | useful | core | useful | — |
| Coverage scorecard | today | core | — | — | — | — | — | — | — |
| Export (CSV) of what the antenna heard (#205) | planned | useful | useful | — | useful | core | core | core | — |
| Weather on the radar and the app | today | useful | core | core | useful | core | — | useful | useful |
| Empty-sky clock screen | today | useful | — | useful | — | — | — | — | core |
| Public address for the radar | today | useful | useful | core | — | — | — | core | useful |
| Fleets (the giver's view) | today | useful | — | useful | — | — | — | useful | core |
| Feeding the networks | today | core | — | — | — | — | — | — | — |
| Setup, staged updates, health reports, watchdogs | today | useful | useful | useful | useful | useful | useful | useful | core |
| 978 MHz second radio | today | core | — | — | — | core | — | — | — |

Accessibility is not a column. Every row must pass it: VoiceOver, text
size (#197) and color-blind-safe colors (#198).

---

## Shared capabilities

These serve three or more personas. Build them once, and well, before
features that serve one.

| Capability | Serves | Notes |
|---|---|---|
| Search (#126) | all | A prerequisite for keeping an eye on an aircraft you cannot see right now. Flight watches don't need it. |
| Follow beyond the antenna (#147) | EN, TR, SU, SP, PI | Built. Flights and aircraft watches both stand on it. |
| One "watched thing" with alerts: a flight, an aircraft, a type, a group (#149) | TR, SU, EN, SP, PI | "Watch a flight" and "cool aircraft nearby" share one saved list (#153), one set of rules for matching, estimates and moments (#154), one alert path (#156), and one mark on the screen (#161). Do not build them twice. |
| Hidden flag on the radar's own aircraft (#151, #152) | all | Built. Without it, "hidden aircraft never alert" would hold only for network aircraft. |
| Alerts at a chosen place (#180) | SU, SP, NB, EN | Generalizes "approaching me". |
| Watched things on the radar's screen, with sound and speech (#168, #203) | SU, GR, EN, accessibility | Uses the existing alert, speech and highlight paths. Only for watches whose owner chose it. |
| Share with an expiry and a revoke (#176, #207) | TR, SU, GR, LE | One sharing design for flights and watches. |
| Rewind and history in the app, with export (#205) | EN, NB, LE, PI | Exports hold only what the antenna heard. |
| "Explain this" cards (#196) | LE, GR, NB, accessibility | Also helps new enthusiasts. |
| Setup and WiFi reliability | GR and every owner | Not a new feature, but the gift case depends on it. |
| Accessibility (#129, #14, #197, #198) | all | Part of every feature. |

---

## Rules that hold for every persona

**Privacy.**
- The exact home location never leaves the radar.
- A watched flight or a watch list lives on the phone, and goes sealed
  to the one radar the user picks. The relay never stores a watch in the
  clear. It can see which areas a radar or phone asks about, so watch
  traffic uses only the shared half-degree areas, never a disc on an
  exact point. [privacy.md](privacy.md) says what each request shows.
- One person's watch shows on a shared radar screen only if they chose
  that for it.
- Hidden aircraft (LADD, PIA) never alert, and are never watched or
  followed, in any build. Public app builds also never show them (#125).
- Private-person categories never alert and are never watched, in any
  build.
- No names of private people. Label the airframe, never who is aboard.
- Never predict where a well-known person will be. Government and state
  transport stays antenna-only, silent and off by default.
- Shares expire and can be revoked. They never carry a booking code, a
  seat or a name.
- Tests and issue write-ups use placeholder flights (`XXX123`) and the
  RDU fixture. Never a real flight, date or trip.

**Honesty.**
- An estimate is drawn differently from a heard position. A projected
  path is dashed and says it is an estimate. A time that was not seen is
  never stated as seen.
- Data from the network is labeled as the network's. Spoofed tracks
  exist.
- Use only data sources that can be named and that the project is
  allowed to show.

**Calm.**
- Few alerts by default. Each persona gets its key moments, not every
  possible event.
- The same moment never shows twice, from the phone and the radar.
- The radar keeps working with no relay and no phone.

---

## What StratoScan can say that others cannot

- **Heard by your own antenna.** "It's in range of your radar" is
  something only a home receiver can say.
- **A screen at home.** The family can watch a flight arrive without
  opening anything.
- **Real position on board**, from the phone's GPS, not a guess.
- **Local first.** Watches stay on your own devices. No one else holds a
  list of who watches what.
- **Sky-watching and personal flights in one place.** "Your flight is
  the dot to the north-east" in Sky view.

And what it will not do: show a guessed position as if it were real,
send a flood of alerts, make a share link that never expires, or lock a
person's history inside a service. Data stays on the device, with an
export.
