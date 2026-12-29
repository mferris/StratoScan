# Watch alerts on a radar

Alerts for the flights and aircraft a phone watches, while the app is closed
(#156, #157). The phone signs its list and seals it to one radar. That radar
runs the [watch rules](watch-rules.md) on what its own antenna hears, and
seals an alert back. The relay passes both along and can open neither
([relay/README.md](../relay/README.md), "Watch alerts").

**It is off** until all three are switched on: the relay's switch, the radar's
and the app's, which the app shows only when the relay allows that phone. This
page is the radar's half: "watch alerts" in `deploy/events.py`.

## Turning it on

The radar needs its installer run once on this version or later. An update
alone can't add the directory below or the right to stay out of swap, and
without them the radar accepts no list.

```sh
sudo python3 /opt/stratoscan/events.py watch-alerts on <phone id>
sudo python3 /opt/stratoscan/events.py watch-alerts            # is it on, for how many phones
sudo python3 /opt/stratoscan/events.py watch-alerts off        # or: off <phone id>
```

- Copy the 43-character id from the phone itself, never from a list the
  relay gave: the relay could name a phone of its own.
- It takes effect within seconds, with no restart. The first list can take ten
  minutes, or an hour if the relay had last said it was off.
- A factory reset turns it off and deletes what is below.

## What it keeps

| File | Holds | Until |
|---|---|---|
| `/var/lib/stratoscan-relay/watch-alerts.json` | the accepted phones' ids. Root writes it; the service can only read it | turned off |
| `/run/stratoscan-events/watches.json` (0600, in memory) | the open lists, what the radar has worked out, and alerts waiting | the phone's list goes or ends, or the radar restarts |
| `/var/lib/stratoscan-events/seen.json` (0600) | per phone, when its last list was made and whether it is over. No flight | 7 days after that list was made |

The service locks its memory, and the copy in `/run`, so that neither is swapped
to the card. If it can't, it accepts no list and says so in the journal.

The last one is what refuses a list that comes back after the phone deleted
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

## Ordinary alerts come first

Watch alerts run in a thread of their own, started only when they are on. A
slow relay or a fault there delays no emergency, and no watch alert is sent
while an ordinary one is due to go.

## The public address

`/api/watch-` is refused to the public by the gateway, by lighttpd and by the
core feed. What answers there, at home, is about every aircraft the antenna
heard in a block of 65,536 addresses, and never says what is watched
(`docs/aircraft-fields.md`). The lighttpd part reaches a radar
with its installer; the other two with an update.
