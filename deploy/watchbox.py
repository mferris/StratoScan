#!/usr/bin/env python3
"""The two sealed messages of watch alerts (#158), the radar's side.

A phone leaves its watch list on the relay for one radar, and that radar
answers with an alert when a watched aircraft reaches a moment. The relay
carries both and can read neither. The phone's side is
ios/Shared/WatchAlertBox.swift; tests/fixtures/watch-seal.json holds both to
the same bytes.

  raw  = 0x01 | ephemeral X25519 public key (32) | nonce (12) | ciphertext | tag (16)
  blob = base64url(raw), no padding
  key  = HKDF-SHA256(X25519 shared secret, salt, info + ephemeral key + recipient key)
  body = ChaCha20-Poly1305(key, nonce, inner, associated data)

                    the list (phone to radar)     the alert (radar to phone)
  recipient key     the radar's box key           the alert key in the list
  info              stratoscan-watch-list-v1      stratoscan-watch-alert-v1
  salt              empty                         `auth` from the list, 32 bytes
  associated data   phone id, "\\n", radar id      radar id, "\\n", once-only key
  inner             signature (64) | P            P
  P                 JSON and spaces to a          JSON and spaces to 512 bytes
                    multiple of 2,048 bytes,
                    at most 16,384

The list is signed with the phone's identity key, the one whose public half is
its id: anyone can seal to a radar, only the phone can sign for itself. The
signature is over "stratoscan-watch-list-sig-v1\\n", the radar's id, "\\n", the
phone's id, "\\n" and P as padded. `auth` is known to the phone and this radar
alone, so an alert that opens came from this radar. The padding keeps a
blob's length from saying what is in it. The first byte picks the format: an
unknown one cannot be opened, and a change of meaning takes a new byte.

Nothing on a radar runs this yet, and it reaches no network. It ships now, as
the watch rules did: an update can only install a file that the updater
already on the unit knows by name.

Nothing here reads a clock, a file or a network, and nothing is printed or
logged. A list holds a person's flights and secrets.
"""
import base64
import json
import os
import re

FORMAT = b"\x01"
LIST_INFO = b"stratoscan-watch-list-v1"
ALERT_INFO = b"stratoscan-watch-alert-v1"
LIST_SIG_CONTEXT = "stratoscan-watch-list-sig-v1\n"
LIST_BLOCK = 2048
LIST_MAX = 16384
ALERT_SIZE = 512
SIG_LEN = 64
OVERHEAD = 1 + 32 + 12 + 16
NAME_MAX = 12
TIME_MAX = 99_999_999_999
ETA_MAX_S = 172_800
NM_MAX = 20_000


def _chars(size):
    """The characters of `size` bytes in base64url without padding."""
    return (size * 4 + 2) // 3


# The only lengths a list's blob can have, and an alert's.
LIST_CHARS = tuple(_chars(OVERHEAD + SIG_LEN + n) for n in range(LIST_BLOCK, LIST_MAX + 1, LIST_BLOCK))
ALERT_CHARS = _chars(OVERHEAD + ALERT_SIZE)

MOMENTS = ("took_off", "heard", "near", "approach", "landed", "test")
# What an alert may hold, in the order it is written. Never any wording.
ALERT_FIELDS = ("v", "id", "kind", "moment", "at", "sent", "name", "hex", "origin", "destination", "certain",
                "timeEstimated", "over", "etaS", "nm", "place", "home", "reg", "callsign")


def b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def unb64(text, size=None):
    """The bytes of a base64url text without padding, or ValueError: only
    its own characters, written the one way, and `size` bytes when given."""
    if not isinstance(text, str) or not re.match(r"[A-Za-z0-9_-]*\Z", text):
        raise ValueError("not base64url")
    raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    if b64(raw) != text or (size is not None and len(raw) != size):
        raise ValueError("not base64url")
    return raw


def _raw_public(private):
    from cryptography.hazmat.primitives import serialization
    return private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def _cipher(private, peer, salt, info):
    """The cipher the two keys share. ValueError for a peer key that gives
    everybody the same secret."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PublicKey
    from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    shared = private.exchange(X25519PublicKey.from_public_bytes(peer))
    if not any(shared):
        raise ValueError("no shared secret")
    return ChaCha20Poly1305(HKDF(algorithm=hashes.SHA256(), length=32, salt=salt or None, info=info).derive(shared))


def signed_text(unit, phone, plain):
    """What the phone signs for a list: `plain` is P, padding included."""
    return (LIST_SIG_CONTEXT + unit + "\n" + phone + "\n").encode() + plain


def _no_constant(_):
    raise ValueError("not a number")


def open_list(box_key, unit, phone, blob):
    """A phone's watch list, or None when it is not one that `phone` signed
    for this radar. `box_key` is the radar's private X25519 key and `unit`
    its id; `phone` is the id the relay gives with the blob. The signature is
    checked before anything in the list is read.

    What comes back is any JSON object with `v` 1: its shape, its dates and
    its size are for the caller to check before a rule sees it."""
    from cryptography.exceptions import InvalidSignature, InvalidTag
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    try:
        if not isinstance(blob, str) or len(blob) not in LIST_CHARS:
            return None
        raw = unb64(blob)
        if raw[:1] != FORMAT:
            return None
        signer = Ed25519PublicKey.from_public_bytes(unb64(phone, 32))
        eph, nonce, sealed = raw[1:33], raw[33:45], raw[45:]
        inner = _cipher(box_key, eph, b"", LIST_INFO + eph + _raw_public(box_key)).decrypt(
            nonce, sealed, (phone + "\n" + unit).encode())
        sig, plain = inner[:SIG_LEN], inner[SIG_LEN:]
        signer.verify(sig, signed_text(unit, phone, plain))
        out = json.loads(plain.decode("utf-8"), parse_constant=_no_constant)
    except (InvalidTag, InvalidSignature, ValueError, RecursionError):
        return None
    return out if isinstance(out, dict) and type(out.get("v")) is int and out["v"] == 1 else None


def _whole(v, low, high):
    return type(v) is int and low <= v <= high


def _short(v):
    """1 to NAME_MAX plain printed characters."""
    return isinstance(v, str) and re.match(r"[ -~]{1,%d}\Z" % NAME_MAX, v) is not None


def alert_plain(alert):
    """An alert as it is sealed: its known fields in one order, padded with
    spaces to ALERT_SIZE. The phone refuses an alert whole when one field is
    wrong, so its rules (WatchAlertBox.Alert.isSound) are kept here: a field
    the alert can do without is left out when the phone would refuse it, and
    ValueError is raised for one it cannot. The fixture holds both to it."""
    if not isinstance(alert, dict) or alert.get("moment") not in MOMENTS:
        raise ValueError("no such moment")
    moment, get = alert["moment"], alert.get
    if not (_whole(get("at"), 1, TIME_MAX) and _whole(get("sent"), 1, TIME_MAX)):
        raise ValueError("a time is not a whole second")
    fields = {"v": 1, "moment": moment, "at": alert["at"], "sent": alert["sent"]}
    if moment != "test":                       # a test names nothing
        name = get("name")[:NAME_MAX] if isinstance(get("name"), str) else None
        if get("kind") != ("aircraft" if moment == "near" else "flight"):
            raise ValueError("the wrong kind for the moment")
        if not isinstance(get("id"), str) or not re.match(r"[0-9A-Fa-f]{8}(-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}\Z", get("id")):
            raise ValueError("no watch's id")
        if not isinstance(get("hex"), str) or not re.match(r"[0-9a-f]{6}\Z", get("hex")):
            raise ValueError("no address")
        if not _short(name):
            raise ValueError("no name")
        if moment == "near" and get("place") not in ("radar", "me"):
            raise ValueError("near to what is not said")
        fields.update(id=alert["id"], kind=alert["kind"], name=name, hex=alert["hex"])
        fields.update({k: alert[k] for k in ("origin", "destination", "reg", "callsign") if _short(get(k))})
        fields.update({k: alert[k] for k in ("certain", "timeEstimated", "over", "home") if isinstance(get(k), bool)})
        if _whole(get("etaS"), 0, ETA_MAX_S):
            fields["etaS"] = alert["etaS"]
        if get("place") in ("radar", "me"):
            fields["place"] = alert["place"]
        # How far from the person is never written down: only from the radar.
        if get("place") == "radar" and type(get("nm")) in (int, float) and 0 <= alert["nm"] <= NM_MAX:
            fields["nm"] = alert["nm"]
    text = json.dumps({k: fields[k] for k in ALERT_FIELDS if k in fields}, separators=(",", ":"), allow_nan=False).encode("ascii")
    if len(text) > ALERT_SIZE:                 # within those limits it always fits
        raise ValueError("the alert is too long")
    return text.ljust(ALERT_SIZE)


def seal_alert(unit, to, key, alert):
    """An alert's blob, for the phone whose list held `to`: {"pub", "auth"}.
    `key` is the moment's once-only key (the watch rules, section 6), sent beside
    the blob and tied to it. Every call uses a new ephemeral key and nonce, so
    a retry is sealed again, with its own `sent`. ValueError when `to`, `key`
    or the alert is no good."""
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    return _seal_alert(unit, to, key, alert_plain(alert), X25519PrivateKey.generate(), os.urandom(12))


def _seal_alert(unit, to, key, plain, ephemeral, nonce):
    """seal_alert with the ephemeral key and nonce given: for it, and for the
    test's vector. Never reuse either."""
    if not isinstance(to, dict):
        raise ValueError("nobody to seal it to")
    pub, auth = unb64(to.get("pub"), 32), unb64(to.get("auth"), 32)
    unb64(key, 16)
    eph = _raw_public(ephemeral)
    sealed = _cipher(ephemeral, pub, auth, ALERT_INFO + eph + pub).encrypt(nonce, plain, (unit + "\n" + key).encode())
    return b64(FORMAT + eph + nonce + sealed)
