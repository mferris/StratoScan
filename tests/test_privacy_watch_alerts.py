#!/usr/bin/env python3
"""docs/privacy.md on watch alerts with the app closed (#181) agrees with the
code: how long things are kept, what the relay sees, and that it is off.

The radar's and the app's halves (#157, #159) are checked where they are in
the tree; each says "not here yet" until then.

Run: python3 tests/test_privacy_watch_alerts.py
"""
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


page = (ROOT / "docs/privacy.md").read_text()
flat = " ".join(page.split())
part = flat[flat.index("### Watch alerts with the app closed"):flat.index("### Setting up a radar from the app")]
relay = flat[flat.index("## The relay "):]
limits = (ROOT / "relay/src/limits.js").read_text()
watches = (ROOT / "relay/src/watches.js").read_text()
apns = (ROOT / "relay/src/apns.js").read_text()

# ---- it is off, and the exception is said wherever the list is said to stay ----
check("WATCH_ALERTS === 'owner' || env.WATCH_ALERTS === 'all' ? env.WATCH_ALERTS : null" in watches
      and re.search(r'^# WATCH_ALERTS = "owner"$', (ROOT / "relay/wrangler.example.toml").read_text(), re.M) is not None
      and "**This is off until you turn it on in the app, and the app offers it only where the relay allows your phone.** Where it doesn't, the relay refuses it" in part,
      "it is off unless the relay is told otherwise, and the page says so")
check(not re.search(r"for their own phones|every phone but the maintainer|which must be told your phone's id|only on a radar that has been told|relay's maintainer (allows|has turned)", flat)
      and "Only where the relay allows your phone**, and only between that phone and its one main radar, once that radar has confirmed the phone: by its pairing code, which the phone scanned, or by the phone's id, entered by hand on the radar." in flat
      and "the relay allows your phone, the radar has confirmed it (by its pairing code, or by its id entered by hand), and the switch in the app is on" in part
      and "| Only for a phone the relay allows, with a radar paired: its list" in relay,
      "for whichever phones the relay allows, and only with a radar that confirmed the phone")
link = "(#watch-alerts-with-the-app-closed)"
short = flat[flat.index("## The short version"):flat.index("## The radar ")]
flights = flat[flat.index("**Flights you watch**"):flat.index("**Flight times.**")]
shown = "(#your-flights-on-your-radars-screen)"
check(link in short and shown in short and "on until you make a flight or an aircraft private (you are asked first about those you saved before)" in short and "off unless you turn them on" in short
      and link in flights and shown in flights
      and "never leaves your phone" not in flat,
      "the short version and the watched flights both name the exception")

# ---- the relay ------------------------------------------------------------------
check("WATCH_TTL_S = 7 * 86400;" in limits and "7 days after its last update, then deleted within the hour" in part
      and "7 days from its last update, then deleted within the hour" in relay, "a list: 7 days, then within the hour")
check("WATCH_SENT_KEEP_S = 86400;" in limits and "Unused after 24 hours, then deleted within the hour" in part
      and "| 24 hours, then deleted within the hour |" in part and relay.count("24 hours, then deleted within the hour |") == 2,
      "an alert and its code: 24 hours, then within the hour")
check("WATCH_CRON = '47 * * * *'" in watches, "the hourly cleanup is what makes it within the hour")
check("WATCH_PUSH_TTL_S = 6 * 3600;" in limits and "Apple may hold the alert for up to 6 hours" in part
      and "body: 'A flight or aircraft has news'" in apns and '"A flight or aircraft has news"' in part
      and "stratoscan: { kind: 'watch', key, blob }" in apns, "what Apple gets, and for how long")
check("phone_watches (phone, unit, blob, rev, expires, updated, collected)" in watches
      and "when it changes, when the radar collected it, and the time of each alert" in part,
      "what the relay can see")
check("**Our relay can probably work out which flight it is.**" in part and "Those questions come from the same phone" in part,
      "and that its other questions can connect a flight to a phone")
check("asks it for missed alerts each time you open the app" in part
      and "UPDATE watch_sent SET blob = NULL WHERE phone = ? AND blob IS NOT NULL AND key IN" in watches,
      "the relay sees when the app is opened and which alerts it has")
check("DELETE FROM watch_sent WHERE phone NOT IN (SELECT phone FROM pairings)" in watches
      and "If you unpair at the radar and your phone has another radar" in part,
      "unpaired at the radar with another radar left: the alerts go later than the list")
check(part.count("history for up to 30 days") == 1 and relay.count("history for up to 30 days") == 1,
      "deleted rows stay in Cloudflare's own history of the database, and the page says so")

# ---- the radar --------------------------------------------------------------------
events = (ROOT / "deploy/events.py").read_text()
if "WATCH_SWITCH" in events:
    check("WATCH_LIFE_S = 7 * 86400" in events and "7 days after that list was made" in part, "the radar's note: 7 days")
    check('WATCH_COPY = os.path.join(RUN_DIR, "watches.json")' in events and "The radar, in memory only" in part,
          "the open list is in memory only")
    check("in (WATCH_SWITCH, WATCH_COPY, WATCH_SEEN, SHOWN_AWAY, SHOWN_OWN, SAVED_OWN, PAIR_KEYS, PAIR_PROVED)" in events[events.index("def forget_watches("):events.index("# ---- who paired")] and "_events().forget_watches()" in (ROOT / "deploy/pairing.py").read_text()
          and "Those that scanned its pairing code: until unpaired. Those named by hand on the radar: until unpaired there, or this is turned off there. A factory reset deletes both" in part
          and "PAIR_KEY_LIFE_S = 365 * 86400" in events and "one never used, until the radar learns that its code ran out or was withdrawn, a year at most" in part,
          "the accepted phones' ids and the pairing codes' keys: until unpaired, turned off or reset")
else:
    print("--   the radar's half is not here yet")
check("A flight you removed at the radar's screen" in part, "and what was removed at its screen")
check("The ids of the phones it accepts | The radar's card" in part, "the page says the radar's card keeps the phones' ids")
check('"phones": sorted(phones)' in events and "The ids of the phones last listed as paired with the radar, whether or not it accepts them | The radar's card, in the same file as those keys" in part,
      "and those last listed as paired")
check("stay on the radar's screen for up to seven days after you made it private or removed it: if the relay is dishonest, or simply while your phone or the radar is offline" in part,
      "what is made private can stay on the screen while the new list can't get there, seven days at most")
check("Saving an aircraft asks nothing, but if it was found through Search the radar had just asked the relay for it" in part, "an aircraft found through Search was asked about")
setup = flat[flat.index("### Setting up a radar from the app"):flat.index("### Fleets")]
check('"pairKey": k' in (ROOT / "ios/StratoScan/Setup/RadarSetup.swift").read_text() and "a second key and hands that to the radar itself, never to the relay" in setup
      and "keeps that key in its Keychain, not in backups, until the radar is unpaired" in setup, "setting a radar up hands it a second key, which the phone keeps")

# ---- the app ----------------------------------------------------------------------
listed = ROOT / "ios/StratoScan/Models/WatchAlertList.swift"
if listed.exists():
    box = (ROOT / "ios/Shared/WatchAlertBox.swift").read_text()
    entry = box[box.index("struct List: Encodable"):box.index("static func seal(_ list: List")]
    names = set(re.findall(r"^\s*(?:var|let) (\w+)", entry, re.M))
    check(names and not names & {"note", "terminal", "gate", "status", "lookup", "role", "trail", "name"} and {"last", "rejected", "fired", "reg", "callsign", "created"} <= names,
          "the list has no field for a note, a role or a trail")
    keep = re.search(r"static let keepS = 6 \* 86_400", (ROOT / "ios/StratoScan/Models/FlightSearch.swift").read_text())
    check(keep and "until = s.fetchedAt + FlightSearch.keepS" in listed.read_text() and "lists.drop_times(self.clock())" in events
          and "scheduled or expected departure and arrival times" in part and "six days after the relay got them" in part,
          "the airline's two times go, and the radar drops them after six days")
    screen = flat[flat.index("### Your flights on your radar's screen"):flat.index("### Watch alerts with the app closed")]
    rules = (ROOT / "ios/StratoScan/Models/WatchRules.swift").read_text()
    check("**every flight and aircraft you add shows on your radar's screen until you make it private**" in screen
          and "target.kind == .flight || target.kind == .aircraft\n    }" in rules and "showFlightsOnce(in: .standard)" in (ROOT / "ios/StratoScan/App/StratoScanApp.swift").read_text()
          and "Those you saved before that radar became your main one show only if you say so" in screen,
          "flights show on the radar until made private, the ones from before once the person says so, and the page says so")
    words = listed.read_text()
    check('"Show your saved flights and aircraft on ' in words and 'showNo = "Keep them private"' in words
          and '"Show your saved flights and aircraft on" that radar\'s screen? Until you answer, the list for that radar names nothing you saved. "Keep them private" makes all of them private' in screen
          and "answered: [String]?" in (ROOT / "ios/StratoScan/Location/WatchListReporter.swift").read_text() and "which radars you have answered the question above for" in part,
          "the question asked first, what goes until it is answered, and that the answer is kept")
    check("var show: Bool? = nil" in box and "show: shows ? true : nil" in listed.read_text() and "without the mark that lets it be shown" in screen,
          "a private flight never says it may be shown")
    check("listMostWatches = 20" in box and "up to 20 at a time" in part, "at most 20 go")
    inbox = (ROOT / "ios/Shared/WatchAlertInbox.swift").read_text()
    check("usedKeepS = 87_000" in inbox and "keepS = 604_800" in inbox and "previousKeepS = 86_400" in inbox
          and "AfterFirstUnlockThisDeviceOnly" in inbox and "otherwise 7 days" in part,
          "what the phone keeps: about a day, 7 days at most, never in a backup")
    reporter = (ROOT / "ios/StratoScan/Location/WatchListReporter.swift").read_text()
    check("renewAfterS = 43_200" in reporter and "at most every 12 hours" in part and "var on = false" in reporter,
          "off until turned on, and renewed at most every 12 hours")
else:
    print("--   the app's half is not here yet")

print("%d failed" % fails if fails else "all ok")
sys.exit(1 if fails else 0)
