#!/usr/bin/env python3
"""
Checks for deploy/pairing.py (pairing a phone with this unit).

What matters:
- the relay only ever sees the secret's hash; the secret stays in /run and
  in the QR code;
- a spent or withdrawn code stops showing;
- events are on exactly while a phone is paired;
- a factory reset leaves nothing that can reach the previous owner's
  phones, even when the relay can't be reached.

The relay's side is relay/test (npm test). Signing needs the `cryptography`
package (present on Raspberry Pi OS); key-dependent checks are skipped
without it.

Run: python3 tests/test_pairing.py
"""
import hashlib
import importlib.util
import json
import os
import stat
import sys
import tempfile
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
failures, checks, skipped = [], 0, 0


def check(label, cond):
    global checks
    checks += 1
    if not cond:
        failures.append(label)


tmp = tempfile.mkdtemp()
os.environ["STRATOSCAN_RELAY_STATE"] = os.path.join(tmp, "relay")
os.environ["STRATOSCAN_RELAY_URL"] = "https://relay.example"
os.environ["STRATOSCAN_PAIRING_RUN"] = os.path.join(tmp, "run")
os.environ["STRATOSCAN_EVENTS_RUN"] = os.path.join(tmp, "events-run")
os.environ["STRATOSCAN_EVENTS_STATE"] = os.path.join(tmp, "events-state")
os.makedirs(os.environ["STRATOSCAN_EVENTS_STATE"])
spec = importlib.util.spec_from_file_location("pairing", os.path.join(HERE, "..", "deploy", "pairing.py"))
pairing = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pairing)

try:
    import cryptography  # noqa: F401
    have_crypto = True
except ImportError:
    have_crypto = False


class FakeRelay:
    def __init__(self):
        self.calls, self.offer_hash, self.phones, self.down, self.old = [], None, [], False, False

    def __call__(self, method, path, payload=None):
        self.calls.append((method, path, payload))
        if self.down:
            raise pairing.RelayError("Could not reach the StratoScan service. Is this radar online?")
        if path == "/v1/unit/pairing":
            self.offer_hash = payload["secret_hash"]
            return {"ok": True, "expires": 2_000_000_600}
        if path == "/v1/unit/pairing/cancel":
            open_ = self.offer_hash is not None and payload.get("secret_hash") in (None, self.offer_hash)
            self.offer_hash = None if open_ else self.offer_hash
            return {"ok": True, **({"unused": True} if open_ and not self.old else {})}
        if path == "/v1/unit/phones":
            return {"phones": [{"phone": p, "name": "iPhone", "created": 1} for p in self.phones],
                    "offer": {"expires": 2_000_000_600} if self.offer_hash and pairing.time.time() < 2_000_000_600 else None}
        if path == "/v1/unit/unpair":
            if payload.get("all"):
                self.phones = []
            else:
                self.phones = [p for p in self.phones if p != payload.get("phone")]
            return {"ok": True, "phones": len(self.phones)}
        raise AssertionError(path)


relay = FakeRelay()
pairing._call = relay

# events.py stand-in: pairing turns it on and off.
ev_state = {"on": False}


spec = importlib.util.spec_from_file_location("events_for_pairing", os.path.join(HERE, "..", "deploy", "events.py"))
real_events = importlib.util.module_from_spec(spec)
spec.loader.exec_module(real_events)


class FakeEvents:
    issue_pair_key = staticmethod(real_events.issue_pair_key)
    drop_pair_key = staticmethod(real_events.drop_pair_key)
    forget_pair_keys = staticmethod(real_events.forget_pair_keys)
    note_pair_phones = staticmethod(real_events.note_pair_phones)
    forget_watches = staticmethod(real_events.forget_watches)
    unname_phones = staticmethod(real_events.unname_phones)

    @staticmethod
    def enabled(): return ev_state["on"]

    @staticmethod
    def set_enabled(v): ev_state["on"] = bool(v)


pairing._events = lambda: FakeEvents

PHONE = "P" * 43

if have_crypto:
    real_time = pairing.time.time
    pairing.time.time = lambda: 2_000_000_000
    offer = pairing.start()
    q = parse_qs(urlparse(offer["link"]).query)
    check("the link is a stratoscan:// pairing link", offer["link"].startswith("stratoscan://pair?"))
    unit = pairing.hb.unit_id(pairing.hb.load_key(create=False))
    check("it names this unit", q.get("u") == [unit])
    secret = q["s"][0]
    check("the secret has 128 bits", len(secret) >= 22)
    check("the relay got the secret's hash, never the secret",
          relay.offer_hash == hashlib.sha256(secret.encode()).hexdigest()
          and secret not in json.dumps(relay.calls))
    key = q["k"][0]
    kept = lambda: [e["k"] for e in real_events._pair_keys()[0].values()]
    check("it holds a second secret of 128 bits, unlike the first", len(key) == 22 and key != secret and kept() == [key])
    check("of which the relay is told nothing, not even a hash",
          key not in json.dumps(relay.calls) and hashlib.sha256(key.encode()).hexdigest() not in json.dumps(relay.calls))
    check("the screens get the link and its end, and no more", set(offer) == {"link", "expires"})
    mode = stat.S_IMODE(os.stat(pairing.OFFER).st_mode)
    check("the open code is readable by root only", mode == 0o600)
    check("the open code is kept in /run, not on storage", pairing.OFFER.startswith(os.environ["STRATOSCAN_PAIRING_RUN"]))

    st = pairing.status()
    check("an open code shows while the relay still holds it", st["offer"] and st["offer"]["link"] == offer["link"])
    check("no phone yet: events stay off", ev_state["on"] is False and st["phones"] == [])

    # A phone uses the code: the relay spends it and lists the phone.
    relay.offer_hash = None
    relay.phones = [PHONE]
    st = pairing.status()
    check("a spent code stops showing", st["offer"] is None and not os.path.exists(pairing.OFFER))
    check("the new phone is listed", [p["id"] for p in st["phones"]] == [PHONE])
    check("pairing a phone turns events on", ev_state["on"] is True)
    check("the key waits for the phone's proof", kept() == [key] and "key" not in json.dumps(st))

    for bad in ("", "x" * 42, "../" + "x" * 40, None, 7):
        try:
            pairing.remove(bad)
            check(f"remove refuses {bad!r}", False)
        except ValueError:
            pass
    check("a malformed phone id never reaches the relay",
          not any(c[1] == "/v1/unit/unpair" for c in relay.calls))
    pairing.remove(PHONE)
    check("removing the last phone turns events off", ev_state["on"] is False)
    check("and forgets the key", kept() == [])

    relay.phones, relay.down = [PHONE], False
    pairing.start()
    relay.down = True
    try:
        pairing.remove(PHONE)
    except pairing.RelayError:
        pass
    check("with the relay out of reach the radar forgets the phone all the same, but not the code on its screen",
          real_events.watch_phones() == frozenset() and kept() == [e["k"] for e in real_events._pair_keys()[0].values() if "not" not in e] and len(kept()) == 1)
    relay.down = False
    pairing.remove_all()

    # One phone in another's place, in either order.
    OLD, NEW = "O" * 43, PHONE
    relay.phones = [OLD]
    pairing.start()
    pairing.status()
    old_key = next(iter(real_events._pair_keys()[0]))
    relay.offer_hash = None
    pairing.status()
    real_events.PairProofs.write({OLD: old_key}, {old_key})
    link = pairing.start()["link"]
    pairing.remove(OLD)
    relay.phones, st = [], pairing.status()
    check("an old phone unpaired while a code is on the screen: the code still shows, and its key is still good, to any phone",
          st["offer"]["link"] == link and [link.endswith("&k=" + k) for k in kept()] == [True]
          and "not" not in next(iter(real_events._pair_keys()[0].values())) and real_events.watch_phones() == frozenset())
    relay.phones, relay.offer_hash = [OLD, NEW], None
    pairing.status()
    pairing.remove(OLD)
    keys = real_events._pair_keys()[0]
    check("unpaired just after the new one read the code: the key stays, but not for the phone unpaired",
          len(keys) == 1 and [e["not"] for e in keys.values()] == [[OLD]] and link.endswith("&k=" + kept()[0]))
    name = next(iter(keys))
    real_events.PairProofs.write({OLD: name}, set())
    check("even if it were written down as proved", real_events.watch_phones() == frozenset())
    real_events.PairProofs.write({NEW: name}, set())
    check("and the new one can prove it", real_events.watch_phones() == {NEW})
    pairing.remove_all()
    pairing.start()
    relay.phones, relay.offer_hash = [OLD, NEW], None
    pairing.status()
    now_was, pairing.time.time = pairing.time.time, lambda: 2_000_001_000
    pairing.remove(OLD)
    check("a key not used within minutes goes with any phone unpaired", kept() == [])
    pairing.time.time = now_was
    pairing._drop_offer()
    relay.phones, relay.down, relay.offer_hash = [], False, None

    # Unpaired on the phone: the radar's next look says so.
    pairing.start()
    relay.phones, relay.offer_hash = [PHONE], None
    pairing.status()
    name = next(iter(real_events._pair_keys()[0]))
    real_events.PairProofs.write({PHONE: name}, set())
    check("(proved)", real_events.watch_phones() == {PHONE})
    pairing.status()
    check("a look changes nothing while it is paired", real_events.watch_phones() == {PHONE})
    relay.phones = []
    pairing.status()
    check("a phone that unpaired itself is forgotten", real_events.watch_phones() == frozenset() and kept() == [])

    # A code withdrawn, and one withdrawn just after a phone used it.
    pairing.start()
    relay.offer_hash = None
    pairing.cancel()
    check("the key of a code already used is kept", len(kept()) == 1)
    pairing.remove_all()
    check("removing all phones forgets every key", kept() == [])

    # A code nobody used, that ran out or was replaced: its key goes. Not one
    # a phone may have used.
    now_was = pairing.time.time
    later = lambda: 2_000_000_601
    pairing.start()
    pairing.time.time = later
    pairing.status()
    check("a code that ran out unused takes its key along", kept() == [] and relay.offer_hash is None and not os.path.exists(pairing.OFFER))
    pairing.time.time = now_was
    pairing.start()
    pairing.start()
    check("so does one replaced by the next", len(kept()) == 1)
    first = kept()
    relay.phones, relay.offer_hash = [PHONE], None
    pairing.start()
    check("one a phone used is kept when the next is shown", len(kept()) == 2 and first[0] in kept())
    pairing.remove_all()
    pairing.start()
    relay.phones, relay.offer_hash = [PHONE], None        # used in its last second
    pairing.time.time = later
    pairing.status()
    check("and when it has run out since", len(kept()) == 1)
    pairing.time.time = now_was
    pairing.remove_all()
    pairing.start()
    relay.phones, relay.offer_hash, relay.down = [PHONE], None, True
    for ask in (pairing.cancel, pairing.start, pairing.status):
        try:
            ask()
        except pairing.RelayError:
            pass
    check("with the relay out of reach no key goes", len(kept()) == 1)
    relay.down = False
    pairing.remove_all()
    relay.old = True
    pairing.start()
    pairing.cancel()
    check("nor when the relay doesn't say whether it was used", len(kept()) == 1)
    relay.old = False
    pairing.remove_all()
    pairing.offer_hash("cd" * 32, "BBECAwQFBgcICQoLDA0ODw")
    check("a code only the phone holds is not shown", pairing.status()["offer"] is None and len(kept()) == 1)
    pairing.time.time = later
    pairing.status()
    check("its key goes too once it has run out unused", kept() == [])
    pairing.time.time = now_was
    relay.offer_hash = None

    # A code made while a look waits for the relay is not the one it asked about.
    def meanwhile(path, act, ask):
        """Ask, with `act` done just after the relay answered `path`."""
        def slow(method, p, payload=None):
            r = relay(method, p, payload)
            if p == path and pairing._call is slow:
                pairing._call = relay
                act()
            return r
        pairing._call = slow
        try:
            return ask()
        finally:
            pairing._call = relay
    HASH = "ef" * 32
    for path in ("/v1/unit/phones", "/v1/unit/pairing/cancel"):
        for old in ("run out", "used"):
            for new in ("shown", "from the app"):
                pairing.start()
                made = {}
                if old == "used":
                    relay.phones, relay.offer_hash = [PHONE], None
                else:
                    pairing.time.time = later
                def act():
                    pairing.time.time = now_was
                    made["offer"] = pairing.start() if new == "shown" else pairing.offer_hash(HASH, "BBECAwQFBgcICQoLDA0ODw") and None
                    made["hash"], made["key"] = relay.offer_hash, pairing._read_offer()["key"]
                st = meanwhile(path, act, pairing.status)
                left = pairing._read_offer() or {}
                check(f"a code ({new}) made while a look at one {old} waits for {path} is left alone",
                      made and st["offer"] == made["offer"] and relay.offer_hash == made["hash"] == left.get("hash")
                      and made["key"] in real_events._pair_keys()[0])
                pairing.time.time = now_was
                pairing.remove_all()
                relay.offer_hash = None

    # A phone root named by hand is accepted no more once it is unpaired here.
    relay.phones = [PHONE, "Q" * 43]
    real_events.set_watch_phones([PHONE, "Q" * 43])
    pairing.remove(PHONE)
    check("a phone named by hand is taken out when it is unpaired", real_events.named_phones() == {"Q" * 43})
    relay.down = True
    try:
        pairing.remove_all()
    except pairing.RelayError:
        pass
    relay.down = False
    check("all are, with the relay out of reach too", real_events.named_phones() == frozenset())
    if os.path.exists(real_events.WATCH_SWITCH):
        os.remove(real_events.WATCH_SWITCH)
    pairing.remove_all()
    check("nothing is written when none is named", not os.path.exists(real_events.WATCH_SWITCH))

    # A radar set up from the app: the phone makes both secrets.
    MADE = "AAECAwQFBgcICQoLDA0ODw"
    calls = len(relay.calls)
    pairing.offer_hash("ab" * 32, MADE)
    pairing.offer_hash("ab" * 32, MADE)
    check("the phone's own key is kept once, and never sent on", kept() == [MADE] and MADE not in json.dumps(relay.calls[calls:]))
    pairing.offer_hash("ab" * 32)
    check("an older app sends none", kept() == [MADE])
    for bad in ("", "A" * 21, "A" * 23, "A" * 22 + "\n", 7, ["A" * 22]):
        try:
            pairing.offer_hash("ab" * 32, bad)
            check(f"a key like {bad!r} is refused", False)
        except ValueError:
            pass
    pairing.remove_all()

    # Without the events code it still pairs.
    was, pairing._events = pairing._events, lambda: None
    check("with no place for a key the link has none", "&k=" not in pairing.start()["link"])
    pairing._drop_offer()
    pairing._events = was

    pairing.start()
    pairing.cancel()
    check("a withdrawn code's key goes too", kept() == [])
    check("a withdrawn code is gone locally and at the relay",
          not os.path.exists(pairing.OFFER) and relay.offer_hash is None)

    # Factory reset with the relay unreachable.
    relay.phones = [PHONE]
    ev_state["on"] = True
    pairing.start()
    relay.down = True
    pairing.forget_everything()
    check("a reset retires the unit key even when the relay is down",
          not os.path.exists(pairing.hb.KEY_PATH))
    check("and turns events off", ev_state["on"] is False)
    check("and drops any open code", not os.path.exists(pairing.OFFER))
    check("and every key", not os.path.exists(real_events.PAIR_KEYS) and not os.path.exists(real_events.PAIR_PROVED))
    relay.down = False
    new_unit = pairing.hb.unit_id(pairing.hb.load_key(create=True))
    check("the unit comes back as a new identity", new_unit != unit)
    pairing.time.time = real_time
else:
    skipped += 58

relay.down = True
try:
    pairing.cancel()
    check("a relay failure is reported, not swallowed", False)
except pairing.RelayError as e:
    check("a relay failure says what to check", "online" in str(e))

if failures:
    print(f"{len(failures)} of {checks} pairing checks FAILED:")
    for f in failures:
        print("  -", f)
    sys.exit(1)
extra = f" ({skipped} key checks skipped: no cryptography package here)" if skipped else ""
print(f"{checks}/{checks} pairing checks passed{extra}")
