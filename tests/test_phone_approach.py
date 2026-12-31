#!/usr/bin/env python3
"""
Checks for alerts about aircraft approaching a phone (roadmap 2.7) in
deploy/events.py: the unit's box key, decrypting a phone's location, and the
approach rule run against that location.

The phone's side of the encryption is CryptoKit; tests/fixtures/
phone-location.json holds a blob made by the real Swift code
(ios/Shared/LocationBox.swift) for a known unit key, so the two can't drift.

Run: python3 tests/test_phone_approach.py
"""
import base64
import gzip
import importlib.util
import json
import math
import os
import sys
import tempfile

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

HERE = os.path.dirname(os.path.abspath(__file__))
failures = []
checks = 0


def check(label, condition):
    global checks
    checks += 1
    if not condition:
        failures.append(label)


tmp = tempfile.mkdtemp()
os.environ["STRATOSCAN_RELAY_STATE"] = os.path.join(tmp, "relay")
os.environ["STRATOSCAN_RELAY_URL"] = "https://relay.example"
os.environ["STRATOSCAN_TAR1090_DB"] = os.path.join(tmp, "db-*")
os.environ["STRATOSCAN_NOTABLE_JSON"] = os.path.join(tmp, "notable.json")
os.environ["STRATOSCAN_FLAGS_JSON"] = os.path.join(tmp, "no-hidden.json")
# The installed aircraft database: two helicopters whose operators asked not
# to be tracked, "0001" (the FAA's limited-data list) and "0010" (a privacy
# address), and one that did not (#152).
os.makedirs(os.path.join(tmp, "db-test"))
for name, obj in (("icao_aircraft_types2", {"B407": ["BELL 407", "H1T", "L"]}),
                  ("A", {"000A1": ["N12345", "B407", "0001", None], "000A2": [None, "B407", "0010", None],
                         "000A3": ["N54321", "B407", "00", None]})):
    with open(os.path.join(tmp, "db-test", name + ".js"), "wb") as f:
        f.write(gzip.compress(json.dumps(obj).encode()))
os.environ["STRATOSCAN_EVENTS_RUN"] = os.path.join(tmp, "run")
spec = importlib.util.spec_from_file_location("events", os.path.join(HERE, "..", "deploy", "events.py"))
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)


class _AtHome(ev.Detector):
    """A detector whose readsb has said where the antenna is: RDU airport, 18 nm
    south of the test phone, so every phone below is within reach unless a check
    says otherwise."""
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.home = (35.8776, -78.7875)


ev.Detector = _AtHome

b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()
raw = lambda k: k.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def seal(box_pub_raw, phone, fix):
    """The phone's side, in Python: what LocationBox.swift does."""
    eph = X25519PrivateKey.generate()
    eph_pub = raw(eph.public_key())
    shared = eph.exchange(X25519PublicKey.from_public_bytes(box_pub_raw))
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
               info=ev.LOCATION_INFO + eph_pub + box_pub_raw).derive(shared)
    nonce = os.urandom(12)
    sealed = ChaCha20Poly1305(key).encrypt(nonce, json.dumps(fix).encode(), phone.encode())
    return b64(eph_pub + nonce + sealed)


# ---- the box key --------------------------------------------------------------------
ed = Ed25519PrivateKey.generate()
box = ev.box_private(ed)
check("the box key is derived the same way every time", raw(ev.box_private(ed).public_key()) == raw(box.public_key()))
check("and differs between units", raw(ev.box_private(Ed25519PrivateKey.generate()).public_key()) != raw(box.public_key()))
ed_raw = ed.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
check("it is not the identity key's own bytes", ev.box_public_raw(box) != raw(ed.public_key()))

# ---- decrypting --------------------------------------------------------------------
PHONE = b64(os.urandom(32))
OTHER = b64(os.urandom(32))
fix = {"lat": 35.9, "lon": -78.6, "ts": 1_800_000_000}
blob = seal(ev.box_public_raw(box), PHONE, fix)
check("a phone's blob decrypts to its position", ev.decrypt_location(box, blob, PHONE) == (35.9, -78.6, 1_800_000_000))
check("but not as another phone's (the phone id is bound in)", ev.decrypt_location(box, blob, OTHER) is None)
other_box = ev.box_private(Ed25519PrivateKey.generate())
check("nor by another unit", ev.decrypt_location(other_box, blob, PHONE) is None)
bad = bytearray(base64.urlsafe_b64decode(blob + "=" * (-len(blob) % 4)))
bad[-1] ^= 1
check("a tampered blob is refused", ev.decrypt_location(box, b64(bytes(bad)), PHONE) is None)
check("garbage is refused", ev.decrypt_location(box, "not-a-blob", PHONE) is None)
check("an impossible position is refused",
      ev.decrypt_location(box, seal(ev.box_public_raw(box), PHONE, {"lat": 95, "lon": 0, "ts": 1}), PHONE) is None)

# The real Swift code's output (see the docstring); made for this fixed key.
fixture = os.path.join(HERE, "fixtures", "phone-location.json")
if os.path.exists(fixture):
    with open(fixture) as f:
        fx = json.load(f)
    fixed_ed = Ed25519PrivateKey.from_private_bytes(base64.b64decode(fx["unit_ed25519_seed"]))
    got = ev.decrypt_location(ev.box_private(fixed_ed), fx["blob"], fx["phone"])
    check("a blob sealed by the Swift code decrypts here", got == (fx["lat"], fx["lon"], fx["ts"]))
    check("the Swift code derived the same box key", b64(ev.box_public_raw(ev.box_private(fixed_ed))) == fx["box_key"])
else:
    check("the Swift fixture exists (tests/fixtures/phone-location.json)", False)

# ---- the approach rule, against a phone ------------------------------------------------
NOW = 1_800_000_000
# The phone 20 nm north of the antenna; a helicopter 2 nm south of the phone,
# heading north at 90 kt: over the phone in about 80 s.
plat, plon = 36.2, -78.8


def heli(**kw):
    a = {"hex": "a11111", "flight": "N407XX", "lat": plat - 2 / 60, "lon": plon, "gs": 90, "track": 0,
         "alt_baro": 900, "category": "A7", "seen": 1, "r_dst": 18.0, "r_dir": 0}
    a.update(kw)
    return a


d = ev.Detector()
d.set_points({PHONE: (plat, plon, NOW - 60)}, NOW)
out = d.scan({"aircraft": [heli()]}, now=NOW)
mine = [e for e in out if e.get("phone") == PHONE and e["kind"] == "approach"]
check("an aircraft about to pass over the phone is an approach to that phone",
      len(mine) == 1 and mine[0]["kind"] == "approach" and mine[0]["label"] == "Helicopter")
check("the pass is about 80 s away", mine and 70 <= mine[0]["eta_s"] <= 90)
check("with no distance or direction, which would say where the phone is",
      mine and "dist_nm" not in mine[0] and "dir" not in mine[0])
check("no plain position goes anywhere", mine and not ({"lat", "lon"} & set(mine[0])))
check("and the radar itself, 18 nm off, gets no approach of its own",
      not [e for e in out if e["kind"] == "approach" and "phone" not in e])

again = d.scan({"aircraft": [heli()]}, now=NOW + 5)
check("one alert per aircraft per phone", not [e for e in again if e.get("phone") == PHONE and e["kind"] == "approach"])

later = d.scan({"aircraft": []}, now=NOW + 80 + ev.APPROACH_END_AFTER_S + 1)
check("after the pass, its end goes to the same phone",
      [e for e in later if e["kind"] == "approach_end" and e.get("phone") == PHONE and e["hex"] == "a11111"])

# ---- a distance instead of the time (#307) ------------------------------------------------
def to_phone(miles, now=NOW, **kw):
    d = ev.Detector()
    d.set_points({PHONE: (plat, plon, NOW)}, NOW)
    d.approach_mi = {PHONE: miles} if miles else {}
    return [e for e in d.scan({"aircraft": [heli(**kw)]}, now=now) if e.get("phone") == PHONE and e["kind"] == "approach"]


# 90 kt: 8 nm is 320 s out
far_off = to_phone(10, lat=plat - 8 / 60)
check("a phone that chose 10 miles is told of a helicopter 8 nm from it", len(far_off) == 1 and far_off[0]["eta_s"] == 320)
check("such an event names the phone and no rule", "within_mi" not in far_off[0] and "rules" not in far_off[0])
check("without a choice, 8 nm is too far out yet", to_phone(0, lat=plat - 8 / 60) == [])
check("nor is it told by 5 miles", to_phone(5, lat=plat - 8 / 60) == [])
check("its distance is used in place of the time rule, not beside it",
      to_phone(5, lat=plat - 5 / 60, gs=180) == [] and len(to_phone(0, lat=plat - 5 / 60, gs=180)) == 1)

d2 = ev.Detector()
d2.set_points({PHONE: (plat, plon, NOW - ev.LOCATION_MAX_AGE_S - 1)}, NOW)
check("a stale position is ignored", d2.points == {})

d3 = ev.Detector()
d3.set_points({PHONE: (plat, plon, NOW)}, NOW)
far = heli(lat=plat - 2 / 60, lon=plon + 0.2)      # passing 10 nm east of the phone
check("an aircraft passing well clear is not an approach",
      not [e for e in d3.scan({"aircraft": [far]}, now=NOW) if e.get("phone")])
airliner = heli(hex="a90001", category="A3", alt_baro=30000)
check("high traffic passing over is not worth an alert",
      not [e for e in ev.Detector().scan({"aircraft": [airliner]}, now=NOW) if e.get("phone")])

# ---- nearby alerts measured from a phone (#44) ------------------------------------------
dn = ev.Detector()
dn.set_points({PHONE: (plat, plon, NOW)}, NOW)
near = heli(lat=plat - 1 / 60, gs=0)          # hovering a mile south of the phone, 19 nm from the antenna
out = dn.scan({"aircraft": [near]}, now=NOW)
mine = [e for e in out if e.get("phone") == PHONE]
check("a helicopter near the phone is a helicopter alert for that phone",
      any(e["kind"] == "helicopter" for e in mine))
check("with no distance or direction", all("dist_nm" not in e and "dir" not in e for e in mine))
check("the antenna, 19 nm away, raises nothing of its own", not [e for e in out if "phone" not in e])
again = dn.scan({"aircraft": [near]}, now=NOW + 10)
check("not again for the same aircraft and phone", not [e for e in again if e.get("phone") == PHONE and e["kind"] == "helicopter"])
low = heli(hex="a90002", category="A1", alt_baro=1200, lat=plat - 0.5 / 60, gs=0)
d4b = ev.Detector()
d4b.set_points({PHONE: (plat, plon, NOW)}, NOW)
check("anything low within 2 mi of the phone is low overhead",
      any(e["kind"] == "low_overhead" and e.get("phone") == PHONE for e in d4b.scan({"aircraft": [low]}, now=NOW)))
high = heli(hex="a90003", category="A3", alt_baro=30000, lat=plat - 0.5 / 60, gs=0)
d5 = ev.Detector(); d5.set_points({PHONE: (plat, plon, NOW)}, NOW)
check("an airliner high overhead is nothing", not [e for e in d5.scan({"aircraft": [high]}, now=NOW) if e.get("phone")])

# ---- a hidden aircraft raises nothing for a phone (#152) ---------------------------------
# The same two passes as above, an approach to the phone and a hover beside
# it, by aircraft whose operators asked not to be tracked: by the installed
# database (LADD, PIA), by the radar's own list of hidden addresses, and by a
# flag on the aircraft's own record.
def phone_passes(d, **kw):
    d.set_points({PHONE: (plat, plon, NOW)}, NOW)
    return (d.scan({"aircraft": [heli(**kw)]}, now=NOW)
            + d.scan({"aircraft": [heli(lat=plat - 1 / 60, gs=0, **kw)]}, now=NOW + 5)
            + d.scan({"aircraft": [heli(lat=plat - 0.5 / 60, gs=0, alt_baro=1200, category="A1", **kw)]}, now=NOW + 10))


seen = phone_passes(ev.Detector(), hex="a000a3")
check("an aircraft that is not hidden: an approach to the phone, then a helicopter beside it",
      sorted(e["kind"] for e in seen if e.get("phone") == PHONE) == ["approach", "helicopter"])
for what, kw, det in (("the FAA's limited-data list (LADD)", {"hex": "a000a1"}, ev.Detector()),
                      ("a privacy address (PIA)", {"hex": "a000a2"}, ev.Detector()),
                      ("the radar's own list of hidden addresses", {"hex": "a0f001"},
                       ev.Detector(hidden=ev.HiddenDb(os.path.join(HERE, "fixtures", "hidden-sample.json")))),
                      ("a flag on its own record", {"hex": "a000a3", "dbFlags": 8}, ev.Detector())):
    out = phone_passes(det, **kw)
    check(f"an aircraft hidden by {what} raises nothing for a phone, or for the radar", out == [])
    check(f"  and nothing is remembered about it ({what})", det.fired == {} and det.approaching_me == {})

# ---- talking to the relay ----------------------------------------------------------------
os.makedirs(ev.hb.STATE_DIR, exist_ok=True)
unit_key = ev.hb.load_key(create=True)
unit_box = ev.box_private(unit_key)
calls = []


def relay(method, path, payload=None):
    calls.append((method, path, payload))
    if path == "/v1/unit/boxkey":
        return 200, {"ok": True}
    return 200, {"locations": [{"phone": PHONE, "blob": seal(ev.box_public_raw(unit_box), PHONE, {"lat": plat, "lon": plon, "ts": NOW}), "updated": NOW},
                               {"phone": OTHER, "blob": "rubbish", "updated": NOW}]}


locs = ev.PhoneLocations(call=relay)
d4 = ev.Detector()
said = locs.tick(d4, now=NOW)
pub = [c for c in calls if c[1] == "/v1/unit/boxkey"]
check("the box key is published first", calls and calls[0][1] == "/v1/unit/boxkey")
ed_pub = unit_key.public_key()
sig = base64.urlsafe_b64decode(pub[0][2]["sig"] + "==")
try:
    ed_pub.verify(sig, (ev.BOX_KEY_CONTEXT + pub[0][2]["key"]).encode())
    signed_ok = True
except Exception:
    signed_ok = False
check("signed by the unit's identity key", signed_ok)
check("good blobs become points; bad ones are dropped", set(d4.points) == {PHONE})
check("the log says how many phones, never where", said and "1 phone" in said and "36." not in said)
calls.clear()
locs.tick(d4, now=NOW + 10)
check("not polled again before its interval", calls == [])
locs.tick(d4, now=NOW + ev.LOCATION_POLL_S + 1)
check("then polled, without republishing the key", [c[1] for c in calls] == ["/v1/unit/locations"])

# Nobody sharing a location: ask far less often (it was every minute regardless).
quiet_calls = []
def quiet_relay(method, path, payload=None):
    quiet_calls.append(path)
    return 200, ({"ok": True} if path == "/v1/unit/boxkey" else {"locations": []})
quiet = ev.PhoneLocations(call=quiet_relay)
d6 = ev.Detector()
quiet.tick(d6, now=NOW)
check("with no phone sharing, the next poll is the idle interval",
      quiet.next_poll == NOW + ev.LOCATION_IDLE_POLL_S and ev.LOCATION_IDLE_POLL_S >= 10 * ev.LOCATION_POLL_S)
quiet_calls.clear()
quiet.tick(d6, now=NOW + ev.LOCATION_POLL_S + 1)
check("so a minute later it doesn't ask", quiet_calls == [])
quiet.tick(d6, now=NOW + ev.LOCATION_IDLE_POLL_S + 1)
check("and asks again once the idle interval is up", quiet_calls == ["/v1/unit/locations"])

# What the phones chose comes with the same answer (#307).
said_mi = [(200, {"locations": [], "approach_mi": {PHONE: 10}})]
chosen = ev.PhoneLocations(call=lambda m, path, p=None: (200, {}) if path == "/v1/unit/boxkey" else said_mi[-1])
d7 = ev.Detector()
at = NOW


def ask(reply):
    global at
    said_mi.append(reply)
    at = chosen.next_poll + 1
    chosen.tick(d7, now=at)
    return d7.approach_mi


chosen.tick(d7, now=at)
check("the distances its phones chose are taken, with no location shared", d7.approach_mi == {PHONE: 10})
check("and it is not asked more often for them", chosen.next_poll == NOW + ev.LOCATION_IDLE_POLL_S)
check("an answer that didn't come keeps them", ask((None, None)) == {PHONE: 10} and ask((503, None)) == {PHONE: 10})
check("a distance not known here is left out", ask((200, {"locations": [], "approach_mi": {PHONE: 7, OTHER: 5}})) == {OTHER: 5})
check("a malformed answer means none", ask((200, {"locations": [], "approach_mi": [5]})) == {})
ask((200, {"locations": [], "approach_mi": {PHONE: 10}}))
check("and so does an older relay's, without them", ask((200, {"locations": []})) == {})

old = ev.PhoneLocations(call=lambda *a: (404, None))
d5 = ev.Detector()
check("an older relay without these endpoints is quietly left alone",
      old.tick(d5, now=NOW) is None and old.next_poll >= NOW + 3600 and d5.points == {})

# ---- only within the radar's reach (2026-12-20) ----------------------------------------
HOME = (35.8776, -78.7875)                     # the test antenna, at RDU airport
SFO = (37.6213, -122.3790)
dr = ev.Detector(); dr.home = HOME
dr.set_points({PHONE: (plat, plon, NOW), "far-phone": (SFO[0], SFO[1], NOW)}, NOW)
check("a phone 20 nm from the antenna is within reach; one across the country is not",
      set(dr.points) == {PHONE} and ev.PHONE_IN_RANGE_NM == 100)
edge = ev.Detector(); edge.home = HOME
edge.set_points({"in": (HOME[0] + 99 / 60, HOME[1], NOW), "out": (HOME[0] + 101 / 60, HOME[1], NOW)}, NOW)
check("the reach is 100 nm, measured on the globe", set(edge.points) == {"in"})
blind = ev.Detector(); blind.home = None
blind.set_points({"far-phone": (SFO[0], SFO[1], NOW), PHONE: (plat, plon, NOW)}, NOW)
check("while readsb says nothing of where the antenna is, no phone counts as within reach", blind.points == {})
check("the distance is a great circle", abs(ev.distance_nm(HOME[0], HOME[1], SFO[0], SFO[1]) - 2060) < 40)

squawk = heli(hex="a90007", squawk="7700", r_dst=40.0)
de = ev.Detector(); de.home = HOME
de.set_points({PHONE: (plat, plon, NOW), "far-phone": (SFO[0], SFO[1], NOW)}, NOW)
out = [e for e in de.scan({"aircraft": [squawk]}, now=NOW) if e["kind"] == "emergency"]
check("an emergency goes out once for the radar and once to each phone within reach",
      sorted(e.get("phone", "radar") for e in out) == sorted(["radar", PHONE]))
mine = [e for e in out if e.get("phone") == PHONE]
check("the phone's copy carries no distance or direction from the antenna",
      mine and "dist_nm" not in mine[0] and "dir" not in mine[0] and mine[0]["squawk"] == "7700")
again = [e for e in de.scan({"aircraft": [squawk]}, now=NOW + 60) if e["kind"] == "emergency"]
check("and neither again within its cooldown", again == [])
far_only = ev.Detector(); far_only.home = HOME
far_only.set_points({"far-phone": (SFO[0], SFO[1], NOW)}, NOW)
check("a phone out of reach gets nothing about where it is, from any aircraft",
      not [e for e in far_only.scan({"aircraft": [heli(lat=SFO[0], lon=SFO[1]), squawk]}, now=NOW) if e.get("phone")])

rj = os.path.join(tmp, "receiver.json")
with open(rj, "w") as f:
    json.dump({"lat": HOME[0], "lon": HOME[1], "version": "x"}, f)
check("receiver.json gives the antenna", ev.read_home(rj) == HOME)
for bad in ({"lat": 0, "lon": 0}, {"lat": "35", "lon": -78}, {"lat": 95, "lon": 0}, []):
    with open(rj, "w") as f:
        json.dump(bad, f)
    check("a receiver.json that says nothing usable gives none: %r" % (bad,), ev.read_home(rj) is None)
check("nor does a missing one", ev.read_home(os.path.join(tmp, "nope.json")) is None)

print(f"{checks - len(failures)}/{checks} phone approach checks passed")
for f in failures:
    print("  FAILED:", f)
sys.exit(1 if failures else 0)
