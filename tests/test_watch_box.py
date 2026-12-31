#!/usr/bin/env python3
"""The radar's side of the watch alerts' two seals (#158): deploy/watchbox.py.

tests/fixtures/watch-seal.json holds one list and one alert, byte for byte,
made from the primitives alone; the phone's side is held to the same file by
tests/test_app_watch_box.py. This opens the list, seals the alert to the same
bytes, and refuses everything else: a changed byte, another phone, radar, key
or `auth`, one message taken for the other, an unknown format, and above all
a list that is sealed correctly but is not signed by the phone it is said to
be from, for this radar.

And what holds the file in place: it reads no clock and logs nothing, an
update may deliver it and the installer copies it, and nothing imports it yet.

Needs the cryptography package, as the radar has. Nothing here asks a network.

Run: python3 tests/test_watch_box.py
"""
import base64
import hashlib
import importlib.util
import json
import pathlib
import re

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

ROOT = pathlib.Path(__file__).resolve().parent.parent
D = ROOT / "deploy"
fails = passed = 0


def check(ok, what):
    global fails, passed
    if ok:
        passed += 1
    else:
        fails += 1
        print("FAIL " + what)


def load(name):
    spec = importlib.util.spec_from_file_location(name, D / (name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


wb, rules = load("watchbox"), load("watchrules")
fx = json.loads((ROOT / "tests/fixtures/watch-seal.json").read_text())
where = json.loads((ROOT / "tests/fixtures/phone-location.json").read_text())
b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()
un = lambda s: base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
pub = lambda k: k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
R, PH, LI, AL = fx["radar"], fx["phone"], fx["list"], fx["alert"]
UNIT, PHONE = R["unit"], PH["id"]
box = X25519PrivateKey.from_private_bytes(un(R["box_private"]))
signer = Ed25519PrivateKey.from_private_bytes(un(PH["seed"]))
alert_key = X25519PrivateKey.from_private_bytes(un(PH["alert_private"]))
TO = {"pub": PH["alert_pub"], "auth": PH["auth"]}
P = LI["plain"].encode().ljust(LI["padded"])

# ---- the fixture says what it says -------------------------------------------------------------
check(all("notsecret" in line for line in (ROOT / "tests/fixtures/watch-seal.json").read_text().splitlines()
          if re.search(r'"(seed|\w*private|auth|secret|derived_key)"', line)), "every line of the fixture with a made-up secret says notsecret")
check(UNIT == where["unit"] and R["box_key"] == where["box_key"] == b64(pub(box)), "the radar is phone-location.json's")
ev_seed = base64.b64decode(where["unit_ed25519_seed"])
check(un(R["box_private"]) == HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b"stratoscan-box-v1").derive(ev_seed),
      "and its box key is the one deploy/events.py derives")
check(b64(pub(signer)) == PHONE and b64(pub(alert_key)) == PH["alert_pub"], "the phone's keys are its own")
for part in (LI, AL):
    check(hashlib.sha256(part["blob"].encode()).hexdigest() == part["sha256"], "a blob is the one its hash says")


# ---- a phone, made here from the primitives ------------------------------------------------------
def seal(plain, to=None, phone=PHONE, unit=UNIT, sig=None, signed_by=signer, signed_for=None, signed_as=None, info=b"stratoscan-watch-list-v1",
         first=b"\x01", salt=None, aad=None):
    eph, nonce = X25519PrivateKey.generate(), bytes(range(12))
    to = to or pub(box)
    if sig is None:
        sig = signed_by.sign(("stratoscan-watch-list-sig-v1\n" + (signed_for or unit) + "\n" + (signed_as or phone) + "\n").encode() + plain)
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=info + pub(eph) + to).derive(eph.exchange(X25519PublicKey.from_public_bytes(to)))
    return b64(first + pub(eph) + nonce + ChaCha20Poly1305(key).encrypt(nonce, sig + plain, aad or (phone + "\n" + unit).encode()))


def opened(blob, unit=UNIT, phone=PHONE, key=box):
    return wb.open_list(key, unit, phone, blob)


# ---- the list ------------------------------------------------------------------------------------
want = json.loads(LI["plain"])
check(opened(LI["blob"]) == want, "the fixture's list opens, and is the phone's")
check(len(LI["blob"]) == 2898 and wb.LIST_CHARS == (2898, 5628, 8359, 11090, 13820, 16551, 19282, 22012) and wb.ALERT_CHARS == 764,
      "the lengths a blob can have")
check(opened(seal(P)) == want, "so does one sealed afresh")
for n in range(1, 9):
    check(opened(seal(P.ljust(2048 * n))) == want, "a list of %d blocks opens" % n)
check(opened(seal(P.ljust(2048 * 9))) is None and opened(seal(P[:2047])) is None and opened(seal(P + b" ")) is None,
      "one longer than the most, or of any other size, does not")
raw = un(LI["blob"])
for i in (0, 1, 32, 33, 44, 45, 45 + 63, 45 + 64, 400, len(raw) - 1):
    bad = bytearray(raw)
    bad[i] ^= 1
    check(opened(b64(bytes(bad))) is None, "a list with byte %d changed is refused" % i)
other = Ed25519PrivateKey.generate()
check(opened(LI["blob"], phone=b64(pub(other))) is None, "another phone's id with it is refused")
check(opened(LI["blob"], unit=b64(pub(other))) is None, "another radar's id is refused")
check(opened(LI["blob"], key=X25519PrivateKey.generate()) is None, "another box key is refused")
# sealed as they should be, by somebody who knows the format and both ids
check(opened(seal(P, sig=b"")) is None and opened(seal(P.ljust(2048 + 64), sig=b"")) is None, "a list with no signature is refused, whatever its length")
check(opened(seal(P, sig=bytes(64))) is None and opened(seal(P, signed_by=other)) is None, "one signed wrongly, or by another key, is refused")
check(opened(seal(P, signed_for=b64(pub(other)))) is None, "one the phone signed for another radar is refused")
check(opened(seal(P, signed_as=b64(pub(other)))) is None, "one signed in another phone's name is refused")
moved = LI["plain"].replace("1768604800", "1799999999").encode().ljust(2048)
check(opened(seal(moved, sig=un(LI["sig"]))) is None and opened(seal(P[:-1] + b"\n", sig=un(LI["sig"]))) is None,
      "a real signature with other dates, or other padding, is refused")
check(opened(seal(P, phone=b64(pub(other)), signed_by=other), phone=b64(pub(other))) == want, "(another phone may send its own)")
# another format, another message
check(opened(seal(P, first=b"\x02")) is None and opened(seal(P, first=b"\x00")) is None, "an unknown first byte is refused")
check(opened(seal(P, info=b"stratoscan-watch-alert-v1")) is None and opened(AL["blob"]) is None and opened(where["blob"]) is None,
      "an alert or a location is not a list")
check(opened(seal(P, aad=(UNIT + "\n" + PHONE).encode())) is None and opened(seal(P, salt=bytes(range(32)))) is None, "nor one tied to anything else")
# a public key that gives everybody the same secret
for low in (bytes(32), b"\x01" + bytes(31)):
    check(opened(b64(b"\x01" + low + raw[33:])) is None, "a key with no secret in it is refused")
# signed, and still no list
for text in (b"", b"[]", b"{}", b'{"v":2}', b'{"v":true}', b'{"v":1.0}', b"null", b'{"v":1', b'{"v":1,"at":NaN}', b'{"v":1,"at":-Infinity}', b"\xff\xfe",
             b"[" * 16000, b'{"v":1,"x":' + b"[" * 16000, b'{"v":1,"at":' + b"9" * 9000 + b"}"):
    got = opened(seal(text.ljust(-(-max(1, len(text)) // 2048) * 2048)))
    check(got is None or (text.endswith(b"9}") and isinstance(got.get("at"), int)), "signed but no list: %r" % text[:24])
for junk in (None, "", 7, b"x", "A" * 2898, LI["blob"][:-1], LI["blob"] + "=", "+" + LI["blob"][1:], LI["blob"][:-1] + "\n", "\u00e9" * 2898, [LI["blob"]]):
    check(opened(junk) is None, "junk is refused: %r" % (junk if not isinstance(junk, str) else junk[-8:]))
# The last character of a list's blob carries two spare bits: another
# spelling of the same bytes is another blob, and is refused.
alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
spare = LI["blob"][:-1] + alphabet[alphabet.index(LI["blob"][-1]) + 1]
check(un(spare) == raw and opened(spare) is None, "one blob has one spelling")
check(opened(LI["blob"], phone="") is None and opened(LI["blob"], phone=None) is None and opened(LI["blob"], phone=PHONE + "A") is None,
      "a phone's id that is no key is refused")

# ---- the alert -----------------------------------------------------------------------------------
ALERT = json.loads(AL["plain"])
eph, nonce = X25519PrivateKey.from_private_bytes(un(AL["ephemeral_private"])), un(AL["nonce"])
check(wb.alert_plain(ALERT) == AL["plain"].encode().ljust(512), "an alert is written as the fixture has it, padded to 512 bytes")
check(wb.alert_plain(dict(reversed(list(ALERT.items())))) == AL["plain"].encode().ljust(512), "whatever order its fields came in")
check(wb._seal_alert(UNIT, TO, AL["key"], wb.alert_plain(ALERT), eph, nonce) == AL["blob"], "and sealed to the fixture's bytes")
check(want["alert"] == TO, "the list says who to seal it to")
check(rules.moment_key(want["watches"][0]["secret"], "landed", "a00001", ALERT["at"]) == AL["key"], "and its key is the moment's own")


def phone_opens(blob, key=AL["key"], unit=UNIT, private=alert_key, auth=PH["auth"]):
    raw = un(blob)
    me = pub(private)
    k = HKDF(algorithm=hashes.SHA256(), length=32, salt=un(auth), info=b"stratoscan-watch-alert-v1" + raw[1:33] + me).derive(
        private.exchange(X25519PublicKey.from_public_bytes(raw[1:33])))
    try:
        return json.loads(ChaCha20Poly1305(k).decrypt(raw[33:45], raw[45:], (unit + "\n" + key).encode()))
    except Exception:
        return None


one, two = wb.seal_alert(UNIT, TO, AL["key"], ALERT), wb.seal_alert(UNIT, TO, AL["key"], ALERT)
check(phone_opens(one) == phone_opens(two) == ALERT and one != two and un(one)[1:45] != un(two)[1:45] and len(one) == len(two) == 764,
      "sealed twice, the phone opens both and they share no key and no nonce")
check(un(one)[33:45] != un(two)[33:45], "nor a nonce alone")
flip = AL["key"][:-1] + ("Q" if AL["key"][-1] != "Q" else "A")
check(phone_opens(one, key=flip) is None and phone_opens(one, unit=PHONE) is None and phone_opens(one, private=X25519PrivateKey.generate()) is None
      and phone_opens(one, auth=b64(bytes(32))) is None, "it opens with no other key, radar, phone or auth")
# what is in it
read = lambda a: json.loads(wb.alert_plain(a))
near = {"id": ALERT["id"], "kind": "aircraft", "moment": "near", "at": 1, "sent": 2, "name": "N12345", "hex": "a00001", "nm": 3.5, "place": "radar"}
check("nm" not in read(dict(near, place="me")) and read(dict(near, place="radar"))["nm"] == 3.5, "how far away is never said of the person's own place")
check("title" not in read(dict(near, title="made up", body="made up")) and "body" not in read(dict(near, body="made up")), "no wording goes in it")
check(read(dict(near, name="N" * 40))["name"] == "N" * 12 and read(dict(ALERT, certain=False))["certain"] is False and read(dict(near, v=9))["v"] == 1,
      "a name is at most 12 characters; a landing that is not certain says so")
check(read({"moment": "test", "at": 1, "sent": 2}) == {"v": 1, "moment": "test", "at": 1, "sent": 2}, "a test names nothing")
full = dict(near, moment="landed", kind="flight", origin="QQAA", destination="KRDU", certain=False, timeEstimated=True, over=True, etaS=99999,
            nm=49.99, place="radar", home=True, reg="N12345", callsign="XXX12345", at=1768075200, sent=1768075204)
check(read(full) == dict(full, v=1), "every field at once fits")
longest = dict(full, moment="approach", at=wb.TIME_MAX, sent=wb.TIME_MAX, etaS=wb.ETA_MAX_S, nm=1.2345678901234567e-100, over=False, timeEstimated=False,
               home=False, **{k: "\"" * 12 for k in ("name", "origin", "destination", "reg", "callsign")})
check(read(longest) == dict(longest, v=1), "even with each at its longest: nothing is ever dropped to make room")
for value in (float("nan"), float("inf"), 10 ** 400, True, "3"):
    check("nm" not in read(dict(near, place="radar", nm=value)), "a distance that is no distance is left out: %r" % str(value)[:9])

# What both sides hold an alert to: the phone runs the same cases, and opens
# what is sealed here (tests/test_app_watch_box.py).
for c in fx["alerts"]["cases"]:
    try:
        got = read(c["alert"])
    except ValueError:
        got = None
    want_alert = None if c["left_out"] is None else {k: v[:12] if k == "name" else v for k, v in dict(c["alert"], v=1).items() if k not in c["left_out"]}
    check(got == want_alert, "an alert, %s: %r" % (c["name"], got))
bad = [lambda: wb.alert_plain(None), lambda: wb.alert_plain(dict(ALERT, at=True)),
       lambda: wb.seal_alert(UNIT, {}, AL["key"], ALERT), lambda: wb.seal_alert(UNIT, {"pub": TO["pub"]}, AL["key"], ALERT), lambda: wb.seal_alert(UNIT, {"auth": TO["auth"]}, AL["key"], ALERT),
       lambda: wb.seal_alert(UNIT, None, AL["key"], ALERT), lambda: wb.seal_alert(UNIT, "to", AL["key"], ALERT), lambda: wb.seal_alert(UNIT, TO, None, ALERT),
       lambda: wb.seal_alert(UNIT, dict(TO, auth="AAAA"), AL["key"], ALERT), lambda: wb.seal_alert(UNIT, dict(TO, pub=b64(bytes(32))), AL["key"], ALERT),
       lambda: wb.seal_alert(UNIT, TO, "landed", ALERT), lambda: wb.seal_alert(UNIT, TO, AL["key"] + "=", ALERT)]
for i, f in enumerate(bad):
    try:
        f()
        check(False, "case %d of what cannot be sealed was sealed" % i)
    except ValueError:
        check(True, "")

# ---- the flights added at the radar's screen (#212) ------------------------------------------------
SH = fx["shown"]
FLIGHTS = json.loads(SH["plain"])["flights"]
AT = json.loads(SH["plain"])["at"]
check(wb.shown_plain(AT, FLIGHTS) == wb.shown_plain(AT, FLIGHTS[::-1]) == SH["plain"].encode().ljust(6144), "they are written as the fixture has them, in one order, padded to 6,144 bytes")
eph, nonce = X25519PrivateKey.from_private_bytes(un(SH["ephemeral_private"])), un(SH["nonce"])
check(wb._seal_shown(UNIT, TO, PHONE, wb.shown_plain(AT, FLIGHTS), eph, nonce) == SH["blob"] and hashlib.sha256(SH["blob"].encode()).hexdigest() == SH["sha256"], "and sealed to the fixture's bytes")


def shown_opens(blob, unit=UNIT, phone=PHONE, auth=PH["auth"], info=b"stratoscan-radar-flights-v1"):
    raw, me = un(blob), pub(alert_key)
    k = HKDF(algorithm=hashes.SHA256(), length=32, salt=un(auth), info=info + raw[1:33] + me).derive(alert_key.exchange(X25519PublicKey.from_public_bytes(raw[1:33])))
    try:
        return json.loads(ChaCha20Poly1305(k).decrypt(raw[33:45], raw[45:], (unit + "\n" + phone).encode()))
    except Exception:
        return None


one, two = wb.seal_shown(UNIT, TO, PHONE, AT, FLIGHTS), wb.seal_shown(UNIT, TO, PHONE, AT, [])
check(shown_opens(one) == json.loads(SH["plain"]) and shown_opens(two) == {"v": 1, "at": AT, "flights": []} and len(one) == len(two) == wb.SHOWN_CHARS == 8274, "the phone opens them; none and some are one size")
check(shown_opens(one, unit=PHONE) is None and shown_opens(one, phone=UNIT) is None and shown_opens(one, auth=b64(bytes(32))) is None
      and shown_opens(one, info=b"stratoscan-watch-alert-v1") is None, "with no other radar, phone or auth, nor as an alert")
extra = [dict(FLIGHTS[0], hex="a00001", state="airborne", secret="notsecret", to=dict(FLIGHTS[0]["to"], city="Town"))]
check(json.loads(wb.shown_plain(AT, extra))["flights"] == FLIGHTS[:1], "only the known fields go in it")
most = [{"id": "00000000-0000-4000-8000-%012d" % i, "number": '"' * 12, "callsign": '"' * 12, "date": "2026-01-10", **{k: {"code": '"' * 12, "pos": [-89.99994, -179.99994]} for k in ("from", "to")}} for i in range(21)]
check(len(wb.shown_plain(wb.TIME_MAX * 1000, most[:20])) == 6144, "twenty at their longest fit")
# the aircraft and types saved there, beside them
PLANES = [{"id": "00000000-0000-4000-8000-000000000009", "hex": "a00001", "reg": "N12345", "nm": 10}, {"id": "00000000-0000-4000-8000-000000000010", "type": "A388", "nm": 50}]
three = wb.seal_shown(UNIT, TO, PHONE, AT, FLIGHTS, PLANES)
check(shown_opens(three) == dict(json.loads(SH["plain"]), aircraft=PLANES) and len(three) == 8274, "with aircraft the blob has the same size, and the flights are as they were")
check(shown_opens(wb.seal_shown(UNIT, TO, PHONE, AT, [], []))["aircraft"] == [] and "aircraft" not in shown_opens(two), "none is said; not known is left out")
check(json.loads(wb.shown_plain(AT, [], [dict(PLANES[0], created=5, here=True, lat=1)]))["aircraft"] == PLANES[:1], "only the known fields go in it")
# the longest each can be as the screen takes them: a number of 12, a callsign of 8, airport codes of 4; a tail number of 10
real = [dict(m, number="X" * 12, callsign="XXX12345", **{k: {"code": "XXXX", "pos": [-89.99994, -179.99994]} for k in ("from", "to")}) for m in most[:20]]
craft = [{"id": "00000000-0000-4000-8000-%012d" % (i + 500), "hex": "a00001", "reg": "N-12345678", "nm": 50} for i in range(21)]
full = json.loads(wb.shown_plain(wb.TIME_MAX * 1000, real, craft[:20]))
check(len(full["flights"]) == len(full["aircraft"]) == 20, "twenty flights and twenty aircraft at their longest fit")
check("aircraft" not in json.loads(wb.shown_plain(wb.TIME_MAX * 1000, most[:20], craft[:20])) and len(wb.shown_plain(wb.TIME_MAX * 1000, most[:20], craft[:20])) == 6144, "if they didn't, the flights go and nothing is said of the aircraft")
for i, rows in enumerate([craft, [PLANES[0]] * 2, [dict(PLANES[0], id="1")], [dict(PLANES[0], type="A388")], [{"id": PLANES[0]["id"], "nm": 10}], [dict(PLANES[0], nm=0)], [dict(PLANES[0], nm=True)], [dict(PLANES[0], hex="A00001")], [dict(PLANES[0], reg="N\n")]]):
    try:
        wb.shown_plain(AT, [], rows)
        check(False, "what the phone would refuse of the aircraft is not sealed (%d)" % i)
    except ValueError:
        check(True, "")
wrong = [most, [FLIGHTS[0], FLIGHTS[0]], [dict(FLIGHTS[0], id="1")], [dict(FLIGHTS[0], number="")], [dict(FLIGHTS[0], callsign="X" * 13)], [dict(FLIGHTS[0], callsign="X\n")], [dict(FLIGHTS[0], date="10 Jan")],
         [dict(FLIGHTS[0], to=None)], [dict(FLIGHTS[0], to={"code": "QQA", "pos": [91, 0]})], [dict(FLIGHTS[0], to={"code": "QQA", "pos": [float("nan"), 0]})], [dict(FLIGHTS[0], to={"code": "QQA", "pos": [True, 0]})]]
for i, rows in enumerate(wrong):
    try:
        wb.shown_plain(AT, rows)
        check(False, "what the phone would refuse is not sealed (%d)" % i)
    except ValueError:
        check(True, "")

# ---- the proof that a phone read the pairing code ------------------------------------------------
K = bytes(range(16))
check(wb.pair_proof(K, "U" * 43, "P" * 43) == "s8QRnvM9WgNr97D-7-spMned3sypeYkEo2Q5UM7prbQ", "the proof's bytes, the same as the app's (tests/test_app_watch_box.py)")
check(wb.proves(wb.pair_proof(K, UNIT, PHONE), K, UNIT, PHONE), "a proof proves")
check(not any((wb.proves(wb.pair_proof(K, UNIT, PHONE), bytes(16), UNIT, PHONE), wb.proves(wb.pair_proof(K, PHONE, UNIT), K, UNIT, PHONE),
               wb.proves("", K, UNIT, PHONE), wb.proves(None, K, UNIT, PHONE))), "and only with its key, for its radar and its phone")
check(b"scan" not in wb.shown_plain(1, []) and json.loads(wb.shown_plain(1, [], scan=7))["scan"] == 7 and len(wb.shown_plain(1, [], scan=7)) == wb.SHOWN_SIZE,
      "a phone that is to scan the code is told so in a copy of the same size")
try:
    wb.shown_plain(1, [{}], scan=7)
    check(False, "never with a flight")
except ValueError:
    pass
try:
    wb.shown_plain(1, [], [], scan=7)
    check(False, "nor with a word about the aircraft")
except ValueError:
    pass

# ---- the file itself -----------------------------------------------------------------------------
src = (D / "watchbox.py").read_text()
code = "\n".join(line.split("#")[0] for line in src.split('"""', 2)[2].splitlines())
imports = set(re.findall(r"^\s*(?:import|from) (\w+)", code, re.M))
check(imports == {"base64", "hmac", "json", "os", "re", "cryptography"} and set(re.findall(r"\bos\.\w+", code)) == {"os.urandom"}, "watchbox.py imports only what it works with: %s" % sorted(imports))
check(not re.search(r"\bprint\(|\blogging\b|\bopen\(|sys\.|time\.", code), "it prints, logs and opens nothing, and reads no clock")
ota, inst = (D / "ota.py").read_text(), (D / "install-setup-server.sh").read_text()
allowed = ota[ota.index("DEPLOY_ALLOWED = {"):ota.index("# Deliberately NOT installable")]
check('"watchbox.py"' in allowed and re.search(r'"watchbox\.py":\s+\("system", "stratoscan-events\.service"\)', ota[ota.index("SERVICE_FOR = {"):]) is not None,
      "an update may deliver it, and restarts the events service, which runs it")
loop = inst[inst.index("for f in setupd.py"):]
check("watchbox.py" in loop[:loop.index("; do")].split() and inst.count("watchbox.py") == 1, "the installer copies it to a new unit")
users = [f.name for f in sorted(D.iterdir()) if f.suffix in (".py", ".sh", ".service", ".timer", ".html")
         and f.name not in ("watchbox.py", "ota.py", "install-setup-server.sh", "events.py", "watchrules.py") and "watchbox" in f.read_text(errors="replace")]
check(not users, "nothing on a radar uses it but the events service: %s" % users)

print("%d checks passed, %d failed" % (passed, fails))
raise SystemExit(1 if fails else 0)
