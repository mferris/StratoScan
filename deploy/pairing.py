#!/usr/bin/env python3
"""
Pairing a phone with this unit (roadmap 2.3). Runs as root, inside setupd,
because it signs with the unit key (heartbeat.py owns it).

  1. The owner taps "Pair a phone" on the radar's own screen. start() makes a
     one-time secret, tells the relay only its SHA-256, and returns a link the
     screen shows as a QR code:  stratoscan://pair?u=<unit id>&s=<secret>&k=<key>
  2. The phone scans it (the Camera app opens the StratoScan app), and presents
     the secret to the relay with its own signed request. The relay links the
     two and spends the code; it expires anyway after 10 minutes.
  3. status() sees the new phone and turns this unit's events on
     (events.py). With no phones left, events go off again: a unit never
     sends events nobody will receive.

k is a second secret, just as random, that the relay is never told, not even
as a hash: the phone uses it to prove to this radar, inside a sealed list, that
it read this code (events.py, "who paired"). So the relay, which says who is
paired, can't pass off a phone of its own. Apps from before it ignore it. The
keys given out are kept until the relay says their code ran out, was replaced
or was withdrawn unused, the radar's phones are unpaired, or a year has gone.

The secret only ever exists here (in /run, never on storage), in the QR code
on this unit's own screen, and in the phone that scanned it. The screen's
channel to this code is loopback-only and not reachable from the network
(setup-server.py's onboarding listener); the setup page, behind the owner's
password, can ask for a link too.

  pairing.py status       phones paired with this unit, and any open code
  pairing.py start        open a code (prints the link)
  pairing.py cancel       withdraw it
  pairing.py remove ID    unpair one phone
  pairing.py remove-all   unpair every phone
"""
import hashlib
import importlib.util
import json
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
RUN_DIR = os.environ.get("STRATOSCAN_PAIRING_RUN", "/run/stratoscan")
OFFER = os.path.join(RUN_DIR, "pairing-offer.json")
TIMEOUT_S = 10
LINK = "stratoscan://pair"
RE_ID = re.compile(r"^[A-Za-z0-9_-]{43}$")


def _load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


hb = _load("heartbeat")


class RelayError(Exception):
    pass


def _call(method, path, payload=None):
    """A request signed with the unit key. Returns the decoded JSON reply."""
    if not hb.RELAY_URL:
        raise RelayError("No StratoScan service is configured on this radar.")
    key = hb.load_key(create=True)
    body = b"" if method == "GET" else json.dumps(payload or {}, separators=(",", ":")).encode()
    headers = {"User-Agent": "StratoScan-unit/1 (+https://github.com/mferris/StratoScan)"}
    if method != "GET":
        headers["Content-Type"] = "application/json"
    headers.update(hb.sign_headers(key, method, path, body))
    req = urllib.request.Request(hb.RELAY_URL.rstrip("/") + path, data=body if method != "GET" else None,
                                 headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            return json.loads(r.read(65536) or b"{}")
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read(4096)).get("error")
        except Exception:
            msg = None
        raise RelayError(msg or f"HTTP {e.code}")
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise RelayError("Could not reach the StratoScan service. Is this radar online?")


def _events():
    try:
        return _load("events")
    except Exception:
        return None


def _sync_events(phones):
    """Events on exactly while a phone is paired."""
    ev = _events()
    if ev is not None and ev.enabled() != (phones > 0):
        ev.set_enabled(phones > 0)


def _forget(phone=None, showing=None):
    """Forget that a phone, or any, proved it read a code here, and the keys
    not used yet. Before the relay is asked: it can't hold this up."""
    ev = _events()
    if ev is not None:
        ev.forget_pair_keys(phone, showing)


def _unname(phone=None):
    """One root named by hand is accepted no more either."""
    ev = _events()
    if ev is not None:
        ev.unname_phones(phone)


def _read_offer(over=False):
    """The code last shown, if it is still open; `over`: also one that isn't."""
    try:
        with open(OFFER) as f:
            o = json.load(f)
        return o if isinstance(o, dict) and (over or o.get("expires", 0) > time.time()) else None
    except (OSError, ValueError):
        return None


def _withdraw(offer):
    """Take that one code back at the relay, and drop its key if no phone used
    it. The relay deletes a code when a phone uses it, so one it still had was
    not used. When it doesn't say so the key stays: a phone may have it."""
    h = offer.get("hash")
    r = _call("POST", "/v1/unit/pairing/cancel", {"secret_hash": h} if h else {})
    ev = _events()
    if h and r.get("unused") is True and offer.get("key") and ev is not None:
        ev.drop_pair_key(offer["key"])


def _replace():
    """A new code is coming: the last one's key goes if nobody used it. The new
    one never waits for this to work."""
    last = _read_offer(over=True)
    if last:
        try:
            _withdraw(last)
        except (RelayError, OSError):
            pass
        _drop_offer()


def _write_offer(offer):
    os.makedirs(RUN_DIR, exist_ok=True)
    tmp = OFFER + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(offer, f)
    os.replace(tmp, OFFER)


def _drop_offer():
    try:
        os.remove(OFFER)
    except OSError:
        pass


def link_for(unit, secret, key=None):
    return f"{LINK}?u={unit}&s={secret}" + (f"&k={key}" if key else "")


def _public(offer):
    """The open code as the screens get it; one only a phone holds is not shown."""
    return {"link": offer["link"], "expires": offer.get("expires")} if offer and offer.get("link") else None


def start():
    unit = hb.unit_id(hb.load_key(create=True))
    secret = secrets.token_urlsafe(16)          # 128 bits
    _replace()
    h = hashlib.sha256(secret.encode()).hexdigest()
    r = _call("POST", "/v1/unit/pairing", {"secret_hash": h})
    name = key = None
    try:
        name, key = _events().issue_pair_key()
    except Exception:
        pass            # it pairs all the same, for alerts from this radar
    offer = {"link": link_for(unit, secret, key), "expires": int(r.get("expires") or time.time() + 600), "key": name, "hash": h}
    _write_offer(offer)
    return _public(offer)


RE_HASH = re.compile(r"^[0-9a-f]{64}\Z")
RE_KEY = re.compile(r"^[A-Za-z0-9_-]{22}\Z")


def offer_hash(secret_hash, key=None):
    """Open a code whose secret only the PHONE holds (roadmap 2.18).

    Setting up from the app, the phone makes the secret and hands this unit
    only its SHA-256, over the setup network. The unit offers that hash to
    the relay as soon as it is online, and the phone, back on its own WiFi,
    pairs with the secret it kept. So the secret never exists here at all,
    and nothing has to find this unit on the new network first.

    `key` is the second secret (k, above), which the phone makes here and
    hands over with the hash. It stays on this radar.
    """
    if not isinstance(secret_hash, str) or not RE_HASH.match(secret_hash):
        raise ValueError("not a SHA-256")
    if key is not None and (not isinstance(key, str) or not RE_KEY.match(key)):
        raise ValueError("not a key")
    last = _read_offer(over=True) or {}
    name = last.get("key") if last.get("hash") == secret_hash else None       # the same one, offered again
    if name is None:
        _replace()
    r = _call("POST", "/v1/unit/pairing", {"secret_hash": secret_hash})
    if key is not None:
        try:
            name = _events().issue_pair_key(key)[0]
        except Exception:
            pass        # as in start()
    expires = int(r.get("expires") or time.time() + 600)
    _write_offer({"expires": expires, "key": name, "hash": secret_hash})
    return {"offered": True, "expires": expires}


def unit():
    """This unit's public id (its Ed25519 key): what a phone pairs with."""
    return {"unit": hb.unit_id(hb.load_key(create=True))}


def cancel():
    offer = _read_offer(over=True) or {}
    _drop_offer()
    _withdraw(offer)
    return {"cancelled": True}


def status():
    key = hb.load_key(create=False)
    if key is None:
        return {"unit": None, "phones": [], "offer": None}
    # Read before asking: a code made while the relay answers isn't the one it
    # spoke of, and is left alone.
    last = _read_offer(over=True)
    r = _call("GET", "/v1/unit/phones")
    phones = [{"id": p.get("phone"), "name": p.get("name"), "created": p.get("created")}
              for p in r.get("phones") or [] if isinstance(p, dict)]
    # The relay is the authority on whether the code is still open: once a
    # phone has used it, it is gone there and the screen should stop showing it.
    gone = last if last and not r.get("offer") else None
    if gone and _read_offer(over=True) == gone:
        try:
            _withdraw(gone)         # used, or run out?
            if _read_offer(over=True) == gone:
                _drop_offer()
        except (RelayError, OSError):
            pass                    # asked again at the next look
    local = _read_offer()
    if local == gone:
        local = None
    _sync_events(len(phones))
    try:
        _events().note_pair_phones([p["id"] for p in phones])
    except Exception:
        pass            # said again at the next look
    return {"unit": hb.unit_id(key)[:10], "phones": phones, "offer": _public(local)}


def remove(phone):
    if not isinstance(phone, str) or not RE_ID.match(phone):
        raise ValueError("not a phone id")
    try:
        _unname(phone)
    finally:
        try:
            _forget(phone, (_read_offer() or {}).get("key"))
        finally:
            r = _call("POST", "/v1/unit/unpair", {"phone": phone})
    _sync_events(int(r.get("phones") or 0))
    if not r.get("phones") and _read_offer() is None:
        _forget()       # no phone is left whose key one could be
    return {"phones": int(r.get("phones") or 0)}


def remove_all():
    _drop_offer()
    try:
        _unname()
    finally:
        try:
            _forget()
        finally:
            try:
                _call("POST", "/v1/unit/unpair", {"all": True})
            finally:
                _sync_events(0)
    return {"phones": 0}


def forget_everything():
    """For a factory reset: unpair every phone, then retire this unit's identity.

    The relay call can fail (no network at reset time), so the key is replaced
    too: whatever the relay still holds belongs to an id this unit no longer
    uses, and nothing it sends from now on can reach the previous owner's phones.
    """
    try:
        remove_all()
    except Exception:
        pass
    try:
        os.remove(hb.KEY_PATH)
    except OSError:
        pass
    # The phones whose watch lists this radar accepts, and what it kept of
    # those lists (#157), were the previous owner's too.
    try:
        _events().forget_watches()
    except Exception:
        pass


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "status"
    try:
        if cmd == "status":
            out = status()
        elif cmd == "start":
            out = start()
        elif cmd == "cancel":
            out = cancel()
        elif cmd == "remove" and len(argv) > 2:
            out = remove(argv[2])
        elif cmd == "remove-all":
            out = remove_all()
        else:
            print("usage: pairing.py status|start|cancel|remove ID|remove-all", file=sys.stderr)
            return 2
    except (RelayError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
