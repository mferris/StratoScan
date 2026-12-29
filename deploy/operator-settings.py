#!/usr/bin/env python3
"""The operator's own settings: the relay address and the release signing keys.

The source carries neither, so nobody who builds from it uses another
operator's relay or takes another operator's updates. They come from
deploy/operator.conf, which git ignores (start from operator.example.conf), or
from the file STRATOSCAN_OPERATOR_CONF names. scripts/release.sh, the installer
and image/build.sh read it through this program, so the rules are in one place.

The file is parsed, never run, and any line that is not exactly right is an
error: these values decide what a radar talks to and whose code it installs.

  relay                      print the relay ("" when none is set, or it is "none")
  signers                    print the keys as an allowed_signers file
  fingerprints [FILE]        print the fingerprints of the keys set, or of FILE's
  write OUT                  make a settings file from the environment's
                             STRATOSCAN_RELAY_URL and STRATOSCAN_SIGNERS (one
                             public key a line), for the image workflow
  stamp HEARTBEAT            write the relay into a copy of heartbeat.py
  check-bundle TGZ ORIGINAL  prove that a release's heartbeat.py is ORIGINAL
                             with that one line changed
  bundle-relay TGZ           print the relay a past release has in it
  unit OPT OUT               what the installer is to put in OPT (/opt/stratoscan):
                             written to OUT, nothing on the radar is touched

This file is installed on no radar.
"""
import base64
import binascii
import hashlib
import os
import re
import sys
import tarfile

HERE = os.path.dirname(os.path.abspath(__file__))
# Both names a key goes by in allowed_signers: ota.py takes either, and
# updaters from before 2026-09-30 know only the second.
SIGNER_IDS = ("stratoscan-release", "flightradar-release")
# Public key types, and how many fields the encoded key holds, its type included.
KEY_FIELDS = {
    "ssh-ed25519": 2, "sk-ssh-ed25519@openssh.com": 3, "ssh-rsa": 3,
    "ecdsa-sha2-nistp256": 3, "ecdsa-sha2-nistp384": 3, "ecdsa-sha2-nistp521": 3,
    "sk-ecdsa-sha2-nistp256@openssh.com": 4,
}
HOST = r"(?=[^/:]{1,253}(?::|$))[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+"
RELAY = re.compile(rf"https://{HOST}(?::([1-9][0-9]{{0,4}}))?", re.I)
NONE = "none"          # the setting that says "no relay", where a blank one says nothing
# What a radar already has is kept even if this file would not take it now, as
# long as it can be written between quotes.
KEPT = re.compile(r"""https?://[^\s"'\\]+""")
STAMP = re.compile(r'^RELAY_DEFAULT = "([^"\\\n]*)"$', re.M)
NO_RELAY = ("no relay: this radar has no phone alerts, routes or network aircraft, unless its services' own"
            " environment names one. To set one, put STRATOSCAN_RELAY_URL"
            " in deploy/operator.conf (see deploy/operator.example.conf) and run the installer again.")
NO_KEY = ("no release key: this radar takes no updates. To set one, put STRATOSCAN_SIGNER"
          " in deploy/operator.conf (see deploy/operator.example.conf) and run the installer again.")


class Bad(Exception):
    pass


# ---- the values -------------------------------------------------------------

def relay_ok(value):
    m = RELAY.fullmatch(value)
    if not m or int(m.group(1) or 443) > 65535:
        raise Bad("STRATOSCAN_RELAY_URL must be https:// and a host name, with no path, such as https://relay.example.com")
    return value.lower()


def key_of(kind, blob64):
    """(type, base64) of a public key that is well formed, or Bad."""
    fields = []
    try:
        blob = base64.b64decode(blob64, validate=True)
        at = 0
        while at < len(blob):
            size = int.from_bytes(blob[at:at + 4], "big")
            field = blob[at + 4:at + 4 + size]
            if at + 4 > len(blob) or len(field) != size:
                raise Bad("cut short")
            fields.append(field)
            at += 4 + size
    except (binascii.Error, ValueError, Bad):
        fields = []
    if (kind not in KEY_FIELDS or len(fields) != KEY_FIELDS[kind] or fields[0] != kind.encode()
            or not all(fields) or ("ed25519" in kind and len(fields[1]) != 32)):
        raise Bad("not a whole ssh public key")
    return kind, blob64


def fingerprint(key):
    """As `ssh-keygen -lf` prints it."""
    return "SHA256:" + base64.b64encode(hashlib.sha256(base64.b64decode(key[1])).digest()).decode().rstrip("=")


def pub_line(value):
    """The key in the line of a .pub file."""
    parts = value.split()
    if len(parts) < 2:
        raise Bad("STRATOSCAN_SIGNER must be the whole line of a .pub file, such as: ssh-ed25519 AAAA... my releases")
    try:
        return key_of(parts[0], parts[1])
    except Bad:
        raise Bad("STRATOSCAN_SIGNER is not a whole ssh public key. Give the line of the .pub file, such as:"
                  " ssh-ed25519 AAAA... my releases") from None


def signers_text(keys):
    return "".join(f"{name} {kind} {blob}\n" for kind, blob in keys for name in SIGNER_IDS)


def signers_keys(text):
    """The keys in an allowed_signers file. Bad when a line is not a key."""
    keys = []
    for line in text.splitlines():
        parts = line.split()
        if not parts or parts[0].startswith("#"):
            continue
        at = next((i for i, t in enumerate(parts) if t in KEY_FIELDS), None)
        if at is None or at + 1 >= len(parts):
            raise Bad("a line is not a key")
        key = key_of(parts[at], parts[at + 1])
        if key not in keys:
            keys.append(key)
    return keys


# ---- the file -----------------------------------------------------------------

def settings():
    """(relay, keys) from the operator's file: ("", []) when there is none.
    The relay is NONE when the file says there is to be none."""
    named = os.environ.get("STRATOSCAN_OPERATOR_CONF")
    path = named or os.path.join(HERE, "operator.conf")
    if not named and not os.path.lexists(path):
        return "", []
    try:
        with open(path, "rb") as f:
            text = f.read(1 << 16).decode("ascii")
    except OSError as e:
        raise Bad(f"{path}: {e.strerror}") from None
    except UnicodeDecodeError:
        raise Bad(f"{path}: not plain text (ASCII)") from None
    relay, keys, seen = "", [], False
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        name, eq, value = line.partition("=")
        value = value.rstrip()
        try:
            if not eq or name not in ("STRATOSCAN_RELAY_URL", "STRATOSCAN_SIGNER"):
                raise Bad("not a setting. The settings are STRATOSCAN_RELAY_URL= and STRATOSCAN_SIGNER=, with no spaces before the =")
            if name == "STRATOSCAN_RELAY_URL":
                if seen:
                    raise Bad("STRATOSCAN_RELAY_URL is there twice")
                seen = True
                relay = relay_ok(value) if value and value != NONE else value
            elif value:
                key = pub_line(value)
                if key not in keys:
                    keys.append(key)
        except Bad as e:
            raise Bad(f"{path} line {n}: {e}") from None
    return relay, keys


def named_relay():
    relay = settings()[0]
    return "" if relay == NONE else relay


# ---- heartbeat.py ---------------------------------------------------------------

def stamped(text, relay):
    """heartbeat.py's text with its relay line set, and nothing else changed."""
    if len(STAMP.findall(text)) != 1:
        raise Bad("heartbeat.py does not have exactly one RELAY_DEFAULT line (a commit from before it had one can't be used)")
    if relay and not KEPT.fullmatch(relay):
        raise Bad("the relay address can't be written into heartbeat.py")
    out = STAMP.sub(lambda m: f'RELAY_DEFAULT = "{relay}"', text)
    compile(out, "heartbeat.py", "exec")
    return out


def read(path):
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


def check_bundle(bundle, original, relay):
    """The release's heartbeat.py is the commit's with the relay's line changed."""
    if not relay:
        raise Bad("no relay is set")
    want = read(original)
    with tarfile.open(bundle) as t:
        if not all(m.isfile() or m.isdir() for m in t.getmembers()):
            raise Bad("the bundle has a link in it, which every radar refuses")
        names = t.getnames()
        if any(os.path.basename(n) in ("allowed_signers", "operator.conf") for n in names):
            raise Bad("the bundle has a file that belongs to one operator or one radar in it")
        got = t.extractfile("deploy/heartbeat.py").read().decode()
    a, b = want.split("\n"), got.split("\n")
    changed = [(x, y) for x, y in zip(a, b) if x != y]
    if len(a) != len(b) or changed != [('RELAY_DEFAULT = ""', f'RELAY_DEFAULT = "{relay}"')]:
        raise Bad("heartbeat.py in the bundle is not the commit's with only its relay line filled in")
    compile(got, "heartbeat.py", "exec")


def relay_in(text):
    """(relay, the fingerprints it is for, or None for any radar) in the text of
    a heartbeat.py of any age, or None when it says nothing recognisable."""
    m = STAMP.findall(text)
    if not m:
        # From before the RELAY_DEFAULT line. The first form had the address as
        # the environment's default.
        m = re.findall(r'^RELAY_URL = os\.environ\.get\("(?:STRATOSCAN|FLIGHTRADAR)_RELAY_URL", "([^"\\\n]*)"\)$', text, re.M)
    if len(m) == 1 and (not m[0] or KEPT.fullmatch(m[0])):
        return m[0], None
    if not m:
        # The second had it in a line of its own, with the keys it was for.
        m = re.findall(r'^MAINTAINER_RELAY_URL = "([^"\\\n]+)"$', text, re.M)
        known = re.search(r"^MAINTAINER_KEYS = (.*)$", text, re.M)
        if len(m) == 1 and known and KEPT.fullmatch(m[0]):
            return m[0], set(re.findall(r"SHA256:[A-Za-z0-9+/]{43}", known.group(1)))
    return None


def bundle_relay(bundle):
    with tarfile.open(bundle) as t:
        found = relay_in(t.extractfile("deploy/heartbeat.py").read().decode())
    if found is None:
        raise Bad("the relay in that release can't be read")
    return found[0]


# ---- the radar --------------------------------------------------------------------

def unit_keys(opt):
    """(file is there, its keys, or None when a line of it can't be read)."""
    path = os.path.join(opt, "allowed_signers")
    if not os.path.lexists(path):
        return False, []
    try:
        return True, signers_keys(read(path))
    except (OSError, ValueError, Bad):
        return True, None


def unit_relay(opt):
    """The relay the radar's own heartbeat.py uses when none is named, "" for
    none. The file is read, never run. Bad when it says nothing recognisable, or
    is gone from a radar that is otherwise installed: a radar must not lose its
    relay because a file was damaged."""
    path = os.path.join(opt, "heartbeat.py")
    if not os.path.lexists(path) and unit_keys(opt)[1] == []:
        return ""
    try:
        text = read(path)
    except (OSError, ValueError):
        text = ""
    found = relay_in(text)
    if found is None:
        raise Bad(f"{path} is missing, damaged or changed by hand, so the relay this radar uses can't be read from it."
                  f" Name it in deploy/operator.conf (STRATOSCAN_RELAY_URL), or put STRATOSCAN_RELAY_URL={NONE} there to go on without one")
    relay, only_for = found
    if only_for is None:
        return relay
    # Used by a radar that trusts one of the keys beside it, or whose
    # allowed_signers left any doubt; one that clearly trusts only other keys
    # had none.
    prints = {fingerprint(k) for k in unit_keys(opt)[1] or ()}
    return relay if not prints or prints & only_for else ""


def unit(opt, out, rotate):
    """Settles the radar's relay and trust root, before anything is installed:
    the operator's values, else what the radar has, else none."""
    relay, keys = settings()
    there, have = unit_keys(opt)
    notes = []
    if keys:
        trusted = {fingerprint(k) for k in have or ()}
        new = [fp for fp in map(fingerprint, keys) if fp not in trusted]
        # A key a radar trusts installs anything on it, as root (security
        # review 2026-11-03, SR-32). So a radar that has one takes another
        # only when the new one is also named by hand.
        if (trusted or have is None) and set(new) - set(re.split(r"[\s,]+", rotate)):
            raise Bad("this radar trusts another release key than " + ", ".join(new) + ", which the settings name. To change"
                      " the key on purpose, give the new key's fingerprint as ROTATE_SIGNERS=")
        with open(os.path.join(out, "allowed_signers"), "w") as f:
            f.write(signers_text(keys))
        print("  release key: " + ", ".join(map(fingerprint, keys)) + " (the operator's settings)")
        gone = trusted - {fingerprint(k) for k in keys}
        if gone:
            print("  no longer trusted: " + ", ".join(sorted(gone)))
    elif there and have is None:
        print("  release key: allowed_signers is kept as it is, though not every line in it can be read")
    elif have:
        print("  release key: " + ", ".join(map(fingerprint, have)) + " (kept: the radar's own)")
    else:
        notes.append(NO_KEY)
    if relay == NONE:
        relay = ""
        notes.append(NO_RELAY)
    elif relay:
        print(f"  relay: {relay} (the operator's settings)")
    else:
        relay = unit_relay(opt)
        # The key says whose radar this is. One that trusts none of the keys in
        # the settings had another operator, and so may its relay.
        if relay and keys and not {fingerprint(k) for k in have or ()} & {fingerprint(k) for k in keys}:
            raise Bad("this radar trusts none of the keys the settings name, so the relay it has may be another operator's."
                      f" Name yours as STRATOSCAN_RELAY_URL, or put STRATOSCAN_RELAY_URL={NONE} for none")
        if relay:
            print(f"  relay: {relay} (kept: the radar's own)")
        else:
            notes.append(NO_RELAY)
    with open(os.path.join(out, "heartbeat.py"), "w", encoding="utf-8", newline="") as f:
        f.write(stamped(read(os.path.join(HERE, "heartbeat.py")), relay))
    with open(os.path.join(out, "notes"), "w") as f:
        f.writelines(f"  {n}\n" for n in notes)
    for n in notes:
        print("  " + n)


# ---- the command line ------------------------------------------------------------

def write(out):
    relay = os.environ.get("STRATOSCAN_RELAY_URL", "").strip()
    keys = [pub_line(l) for l in os.environ.get("STRATOSCAN_SIGNERS", "").splitlines() if l.strip()]
    text = f"STRATOSCAN_RELAY_URL={relay_ok(relay) if relay else ''}\n"
    text += "".join(f"STRATOSCAN_SIGNER={kind} {blob}\n" for kind, blob in keys)
    with open(out, "w") as f:
        f.write(text)


def main(args):
    cmd, rest = (args[0] if args else ""), args[1:]
    if cmd == "relay" and not rest:
        print(named_relay())
    elif cmd == "signers" and not rest:
        sys.stdout.write(signers_text(settings()[1]))
    elif cmd == "fingerprints" and len(rest) < 2:
        keys = signers_keys(read(rest[0])) if rest else settings()[1]
        print(" ".join(sorted(map(fingerprint, keys))))
    elif cmd == "write" and len(rest) == 1:
        write(rest[0])
    elif cmd == "stamp" and len(rest) == 1:
        relay = named_relay()
        if not relay:
            raise Bad("no relay is set")
        text = stamped(read(rest[0]), relay)
        with open(rest[0], "w", encoding="utf-8", newline="") as f:
            f.write(text)
    elif cmd == "check-bundle" and len(rest) == 2:
        check_bundle(rest[0], rest[1], named_relay())
    elif cmd == "bundle-relay" and len(rest) == 1:
        print(bundle_relay(rest[0]))
    elif cmd == "unit" and len(rest) == 2:
        unit(rest[0], rest[1], os.environ.get("ROTATE_SIGNERS", ""))
    else:
        raise Bad("usage: operator-settings.py relay | signers | fingerprints [FILE] | write OUT | stamp HEARTBEAT"
                  " | check-bundle TGZ ORIGINAL | bundle-relay TGZ | unit OPT OUT")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (Bad, OSError, SyntaxError, KeyError, ValueError, tarfile.TarError) as e:
        sys.exit(f"operator settings: {e}")
