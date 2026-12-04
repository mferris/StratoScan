#!/usr/bin/env python3
"""Unprivileged HTTP tier for StratoScan device setup.

Runs as a normal user and holds no privileges of its own. Anything that
touches the system is delegated to setupd.py over a unix socket, which
re-validates every parameter. This process only parses HTTP, checks
authentication, and renders the UI -- deliberately, because the HTTP parser
is the part most exposed to hostile input and therefore the part that must
not be root.

Reachable on the LAN at http://<device>/setup via lighttpd. It is listed in
funnel-gateway.py's LOCAL_ONLY_PATHS, so it is refused for anything arriving
through the public tunnel -- which matters, since it accepts a WiFi password
and a Tailscale auth key.

Claiming: on first boot the device is UNCLAIMED and the first person to
reach it sets the admin password. That is a deliberate trade-off, chosen
because a label-printed secret has a manufacturing lead time. The window is
narrowed by requiring a code shown on the device's own screen, so claiming
needs physical sight of the unit rather than merely being on the network.
"""
import contextlib
import hashlib
import ssl
import hmac
import http.server
import json
import os
import re
import secrets
import socket
import sys
import threading
import time
import unicodedata

LISTEN = ("127.0.0.1", 8086)
SOCK_PATH = "/run/stratoscan/setupd.sock"
STATE_DIR = "/var/lib/stratoscan-setup"
STATE_FILE = os.path.join(STATE_DIR, "setup.json")
CLAIM_FILE = "/run/stratoscan/claim-code"
AIRPORTS_JSON = "/opt/stratoscan/airports.json"
READSB_DEFAULT = "/etc/default/readsb"
CONFIG_JSON = "/var/www/html/config.json"
UI_FILE = "/opt/stratoscan/setup-ui.html"

MAX_BODY = 64 * 1024
SESSION_TTL = 8 * 3600
SESSION_IDLE = 30 * 60
MAX_SESSIONS = 8

_sessions = {}          # sha256(token) -> {created, seen}
_lock = threading.Lock()
# Failed sign-ins, PER ADDRESS: one device on the LAN failing on purpose used
# to keep the owner out for up to 15 minutes, because the count was global
# (security review 2026-10-04, item 2). A global backstop remains, so a crowd
# of addresses can't run through passwords together: past FAIL_ALL_LIMIT it
# backs off exponentially, like one address, and is forgotten only after a
# quiet spell, so many addresses guess no faster than one would (2026-11-03).
_fail = {}                      # address -> {"count", "until", "last"}
_fail_all = {"count": 0, "until": 0.0, "last": 0.0}
FAIL_FORGET_S = 15 * 60         # an address's failures are forgotten after this quiet spell
FAIL_MAX_DELAY_S = 900          # nothing ever waits longer than this
FAIL_ALL_WINDOW_S = 15 * 60     # ...and the backstop's, after this quiet spell
FAIL_ALL_LIMIT = 50             # failures from every address together...
FAIL_ALL_DELAY_S = 30           # ...then a wait for everyone new, doubling per failure
# Addresses that have signed in, exempt from the backstop, so a neighbour
# keeping it up slows strangers, never the owner's own devices (SR-25). Kept
# on disk too, so a restart (every OTA) doesn't reopen the lockout; the file
# holds keyed hashes, not the addresses.
_good = {}                      # hash of an address -> when it last signed in
_good_state = {"loaded": False, "salt": None, "saved": 0.0}
GOOD_FILE = "throttle-good.json"   # in STATE_DIR
GOOD_FORGET_S = 30 * 86400      # ...exempt from the backstop for this long
GOOD_MAX = 64
GOOD_RESAVE_S = 86400           # a known address's time is written at most daily (card writes)

# ------------------------------------------------------------------ state

def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except Exception:
        # An unreadable or corrupt state file must read as UNCLAIMED, never
        # as "locked out" -- otherwise a single bad write bricks the owner
        # out of their own device with no way back.
        return {"schema": 1, "claimed": False}


def save_state(st):
    os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(st, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    # 0660, not 0600: the root helper shares this directory by group so both
    # tiers can read it. See share_state_dir() in setupd.py for why.
    os.chmod(tmp, 0o660)
    os.replace(tmp, STATE_FILE)
    dfd = os.open(STATE_DIR, os.O_DIRECTORY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


# hashlib.scrypt needs OpenSSL 1.1+ and is absent from some Python builds.
# Preferred where present, but never depended on: a missing hash function at
# password-creation time would lock the owner out of their own device, which
# is a brick-class failure for the sake of a nicety. The algorithm is
# recorded per-record so existing passwords keep verifying either way.
HAVE_SCRYPT = hasattr(hashlib, "scrypt")


def hash_password(pw, salt=None):
    salt = salt or os.urandom(16)
    if HAVE_SCRYPT:
        h = hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
        return {"algo": "scrypt", "n": 2**14, "r": 8, "p": 1,
                "salt": salt.hex(), "hash": h.hex()}
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, 600_000, dklen=32)
    return {"algo": "pbkdf2", "iters": 600_000,
            "salt": salt.hex(), "hash": h.hex()}


def verify_password(pw, rec):
    if not rec:
        return False
    try:
        salt = bytes.fromhex(rec["salt"])
        if rec.get("algo") == "scrypt":
            if not HAVE_SCRYPT:
                return False
            h = hashlib.scrypt(pw.encode(), salt=salt, n=rec["n"], r=rec["r"],
                               p=rec["p"], dklen=32)
        elif rec.get("algo") == "pbkdf2":
            h = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt,
                                    rec["iters"], dklen=32)
        else:
            return False
    except Exception:
        return False
    return hmac.compare_digest(h.hex(), rec["hash"])


def claim_code():
    """Shown on the device's own screen; never served over HTTP.

    Behind lighttpd's proxy every request appears to come from 127.0.0.1, so
    a 'localhost only' HTTP route would have been readable by the entire LAN.
    The code is read from a file the on-screen console also reads.
    """
    try:
        with open(CLAIM_FILE) as f:
            code = f.read().strip()
    except Exception:
        return None
    if code and code.upper() not in _codes_seen:
        _codes_seen.append(code.upper())
        del _codes_seen[:-4]
    return code


# The codes this process has read. setupd makes a new one each time it starts
# on a radar not yet set up, and the kiosk page keeps the one it was shown
# until it next asks: a change sent with the previous code is stale, not a
# guess, and is not counted against the screen.
_codes_seen = []


# ------------------------------------------------------------- setupd link

def call_setupd(verb, params=None, timeout=120):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(SOCK_PATH)
        s.sendall((json.dumps({"verb": verb, "params": params or {}}) + "\n").encode())
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
        return json.loads(buf or b'{"ok":false,"code":"no_response"}')
    except FileNotFoundError:
        return {"ok": False, "code": "setupd_unavailable"}
    except socket.timeout:
        return {"ok": False, "code": "timeout"}
    except Exception as e:
        return {"ok": False, "code": "setupd_error", "detail": str(e)[:120]}
    finally:
        s.close()


# ------------------------------------------------------------ who is asking
# Both listeners are on loopback, so every caller is 127.0.0.1 and the
# address says nothing about who it is: the kiosk browser, lighttpd passing a
# phone on the LAN through, or any other program on the radar (the public
# gateway, which parses internet traffic, among them). The kernel knows which
# user owns the other end of a loopback connection, and lists it in
# /proc/net/tcp; that is SO_PEERCRED for TCP, and needs no privilege.
PROC_NET_TCP = ("/proc/net/tcp", "/proc/net/tcp6")
LIGHTDM_CONFS = ["/etc/lightdm/lightdm.conf"]


def _proc_addr(host, port):
    """An address as /proc/net/tcp{,6} spells it (32-bit words, host order)."""
    import ipaddress
    ip = ipaddress.ip_address(host)
    packed = ip.packed
    words = "".join("%08X" % int.from_bytes(packed[i:i + 4], sys.byteorder)
                    for i in range(0, len(packed), 4))
    return f"{words}:{port:04X}"


def peer_uid(peer, local, tables=PROC_NET_TCP):
    """The uid owning the far end of the loopback connection peer -> local,
    or None when it can't be found (never a guess)."""
    import ipaddress
    try:
        want = {(_proc_addr(peer[0], peer[1]), _proc_addr(local[0], local[1]))}
        p4 = ipaddress.ip_address(peer[0])
        if p4.version == 4:
            # A dual-stack client lists its end as ::ffff:a.b.c.d in tcp6.
            m = lambda h: "::ffff:" + h
            want.add((_proc_addr(m(peer[0]), peer[1]), _proc_addr(m(local[0]), local[1])))
    except (ValueError, TypeError, IndexError):
        return None
    for path in tables:
        try:
            with open(path) as f:
                next(f, None)
                for line in f:
                    cols = line.split()
                    if len(cols) > 7 and (cols[1], cols[2]) in want:
                        return int(cols[7])
        except (OSError, ValueError):
            continue
    return None


def detect_kiosk_user(confs=None):
    """The desktop user the kiosk runs as, as ota.py finds it: an override,
    then the display manager's autologin user, then uid 1000."""
    override = os.environ.get("STRATOSCAN_KIOSK_USER")
    if override:
        return override
    paths = list(confs or LIGHTDM_CONFS)
    d = "/etc/lightdm/lightdm.conf.d"
    if confs is None and os.path.isdir(d):
        paths += sorted(os.path.join(d, n) for n in os.listdir(d) if n.endswith(".conf"))
    user = None
    for path in paths:
        try:
            with open(path) as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("autologin-user=") and line.split("=", 1)[1].strip():
                        user = line.split("=", 1)[1].strip()
        except OSError:
            continue
    if user:
        return user
    try:
        import pwd
        return pwd.getpwuid(1000).pw_name
    except (KeyError, ImportError):
        return None


def uid_of(name):
    try:
        import pwd
        return pwd.getpwnam(name).pw_uid
    except (KeyError, TypeError, ImportError):
        return None


_uids = {}


def kiosk_uid():
    """The one user allowed on the on-screen listener: the kiosk's."""
    if "kiosk" not in _uids:
        _uids["kiosk"] = uid_of(detect_kiosk_user())
    return _uids["kiosk"]


def proxy_uid():
    """lighttpd's user: the one caller whose X-Forwarded-For is believed."""
    if "proxy" not in _uids:
        _uids["proxy"] = uid_of(os.environ.get("STRATOSCAN_PROXY_USER", "www-data"))
    return _uids["proxy"]


def _ip_or_none(s):
    """An address in one spelling: an IPv4 client that reached an IPv6
    socket (::ffff:a.b.c.d) is the same device as a.b.c.d."""
    import ipaddress
    try:
        ip = ipaddress.ip_address((s or "").strip())
    except ValueError:
        return None
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return str(ip)


def client_key(peer, local, xff, uid=None):
    """Who to count a failed sign-in against.

    Behind lighttpd every caller is 127.0.0.1, so keying on that put the
    whole LAN in one bucket and one device failing on purpose kept the owner
    out (security review 2026-11-03, SR-25). lighttpd adds the real address
    as the LAST X-Forwarded-For entry (anything before it came from the
    client and is ignored), and it is believed only when the connection is
    lighttpd's own: any other local program could write the header itself.

    An IPv6 device is keyed on its whole address, not its /64: on a home LAN
    every device shares one /64, so that would be the one bucket again. One
    device taking many addresses gains a few free tries per address, and no
    more: the global backstop (note_failure) holds every address that has
    never signed in to one address's pace.
    """
    host = peer[0] if peer else ""
    if not host.startswith("127.") and host != "::1":
        return host
    if uid is None:
        uid = peer_uid(peer, local)
    if uid is not None and uid == proxy_uid():
        last = (xff or "").split(",")[-1]
        ip = _ip_or_none(last)
        if ip:
            return ip
        return "proxy"
    return f"local:{uid if uid is not None else '?'}"


# ---------------------------------------------------------------- sessions

def new_session():
    tok = secrets.token_urlsafe(32)
    now = time.time()
    with _lock:
        if len(_sessions) >= MAX_SESSIONS:
            oldest = min(_sessions, key=lambda k: _sessions[k]["seen"])
            _sessions.pop(oldest, None)
        _sessions[hashlib.sha256(tok.encode()).hexdigest()] = {"created": now, "seen": now}
    return tok


def valid_session(token):
    if not token:
        return False
    key = hashlib.sha256(token.encode()).hexdigest()
    now = time.time()
    with _lock:
        s = _sessions.get(key)
        if not s:
            return False
        if now - s["created"] > SESSION_TTL or now - s["seen"] > SESSION_IDLE:
            _sessions.pop(key, None)
            return False
        s["seen"] = now
        return True


def drop_sessions():
    with _lock:
        _sessions.clear()


def _forget_old_failures(now):
    for addr in [a for a, f in _fail.items() if now - f["last"] > FAIL_FORGET_S and now >= f["until"]]:
        del _fail[addr]
    if now - _fail_all["last"] > FAIL_ALL_WINDOW_S and now >= _fail_all["until"]:
        _fail_all.update(count=0, until=0.0)


def _good_path():
    return os.path.join(STATE_DIR, GOOD_FILE)


def _load_good():
    """The signed-in addresses kept on disk, once per process (under _lock)."""
    if _good_state["loaded"]:
        return
    _good_state["loaded"] = True
    try:
        with open(_good_path()) as f:
            d = json.load(f)
        salt = bytes.fromhex(d["salt"])
        keys = {str(k): float(v) for k, v in d.get("keys", {}).items()}
    except Exception:
        return
    if len(salt) >= 16:
        _good_state["salt"] = salt
        for k, v in keys.items():
            _good.setdefault(k, v)


def _good_id(addr):
    """A keyed hash of an address: the file must not be a list of the LAN's."""
    if _good_state["salt"] is None:
        _good_state["salt"] = os.urandom(16)
    return hmac.new(_good_state["salt"], str(addr).encode(), hashlib.sha256).hexdigest()[:32]


def _save_good(now):
    """Write the signed-in list (under _lock). A failure only costs the
    exemption after the next restart, never a sign-in."""
    try:
        os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)
        tmp = _good_path() + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"salt": _good_state["salt"].hex(), "keys": _good}, f)
        os.replace(tmp, _good_path())
        _good_state["saved"] = now
    except Exception:
        pass


def _is_good(addr, now):
    t = _good.get(_good_id(addr))
    return t is not None and now - t <= GOOD_FORGET_S


def forget_good():
    """After an erase: the next owner's devices start as strangers."""
    with _lock:
        _good.clear()
        _good_state.update(loaded=True, salt=None)
        try:
            os.unlink(_good_path())
        except OSError:
            pass


def throttled(addr, backstop=True):
    """Exponential backoff for this address, capped, always self-clearing.

    Never a permanent lockout: the owner forgetting their password must not
    require re-flashing the device. The global backstop does not hold up an
    address that has signed in before (GOOD_FORGET_S), so a neighbour with a
    crowd of addresses slows strangers, never the owner's own devices; and
    backstop=False leaves it out (the radar's own screen, whose caller the
    kernel has already named).
    """
    now = time.time()
    with _lock:
        _forget_old_failures(now)
        f = _fail.get(addr)
        if f and now < f["until"]:
            return True
        if backstop and now < _fail_all["until"]:
            _load_good()
            return not _is_good(addr, now)
        return False


def note_failure(addr, backstop=True):
    now = time.time()
    with _lock:
        _forget_old_failures(now)
        f = _fail.setdefault(addr, {"count": 0, "until": 0.0, "last": now})
        f["count"] += 1
        f["last"] = now
        if f["count"] >= 5:
            f["until"] = now + min(FAIL_MAX_DELAY_S, 2 ** min(f["count"] - 5, 20))
        if not backstop:
            return
        _fail_all["count"] += 1
        _fail_all["last"] = now
        over = _fail_all["count"] - FAIL_ALL_LIMIT
        if over >= 0:
            _fail_all["until"] = now + min(FAIL_MAX_DELAY_S, FAIL_ALL_DELAY_S * 2 ** min(over, 20))


def note_success(addr, remember=True):
    now = time.time()
    with _lock:
        _fail.pop(addr, None)
        if not remember:
            return
        _load_good()
        k = _good_id(addr)
        known = k in _good and now - _good[k] < GOOD_RESAVE_S
        _good[k] = now
        for old in [g for g, t in _good.items() if now - t > GOOD_FORGET_S]:
            del _good[old]
        while len(_good) > GOOD_MAX:
            del _good[min(_good, key=_good.get)]
        if not known:
            _save_good(now)


# -------------------------------------------------------------------- HTTP

SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}


class Handler(http.server.BaseHTTPRequestHandler):
    # A client that connects and then sends nothing (or reads nothing) held a
    # thread for good; now the socket gives up after this many seconds
    # (security review 2026-10-04, item 7).
    timeout = 30
    protocol_version = "HTTP/1.1"

    def version_string(self):
        return "StratoScan"

    def log_message(self, fmt, *args):
        # Never log the query string or body: they carry the WiFi password
        # and the Tailscale auth key.
        path = self.path.split("?", 1)[0]
        print(f"setup {self.command} {path}", flush=True)

    def log_request(self, code="-", size="-"):
        # A read that works is routine: the phone app and the heartbeat ask
        # /setup/api/hello (30 times in 15 minutes on RDU), and each journal
        # line costs the SD card ~60 KB of writes (measured 2026-10-14).
        # Changes and failures are still logged.
        try:
            ok = int(code) < 400
        except (TypeError, ValueError):
            ok = False
        if ok and self.command in ("GET", "HEAD"):
            return
        super().log_request(code, size)

    # -- helpers ---------------------------------------------------------

    def _send(self, code, obj=None, body=None, ctype="application/json"):
        payload = body if body is not None else json.dumps(obj or {}).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(payload)))
        for k, v in SECURITY_HEADERS.items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def _err(self, code, token, message):
        self._send(code, {"error": {"code": token, "message": message}})

    def _body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None
        if n > MAX_BODY:
            return None
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return None

    def _who(self):
        """The throttle's key for this caller (client_key)."""
        local = self.server.server_address[:2]
        if not hasattr(self, "_peer_uid"):     # one lookup per connection
            self._peer_uid = peer_uid(self.client_address, local)
        return client_key(self.client_address, local,
                          self.headers.get("X-Forwarded-For"), uid=self._peer_uid)

    def _authed(self):
        auth = self.headers.get("Authorization") or ""
        return auth.startswith("Bearer ") and valid_session(auth[7:])

    def _public_blocked(self):
        """The gateway marks anything that came from the public tunnel.

        Belt and braces alongside LOCAL_ONLY_PATHS: if the gateway's filter
        were ever bypassed again, this still refuses the request.
        """
        return self.headers.get("X-FR-Public") is not None

    # -- routing ---------------------------------------------------------

    def do_GET(self):
        self._route()

    def do_POST(self):
        self._route()

    def do_HEAD(self):
        self._route()

    def _route(self):
        if self._public_blocked():
            self._send(404, {})
            return
        path = self.path.split("?", 1)[0].rstrip("/") or "/setup"
        st = load_state()

        if path in ("/setup", "/setup/index.html"):
            return self._serve_ui()
        if path == "/setup/api/hello":
            return self._send(200, {
                "product": "StratoScan",
                "claimed": bool(st.get("claimed")),
                "steps": st.get("steps", {}),
                "hasScreen": claim_code() is not None,
                # This radar has a certificate for the setup flow: the app
                # then refuses to go on over plain http, whatever the link
                # said (the link must name it; security review 2026-10-09).
                "tls": tls_fingerprint() is not None,
                # The public (Funnel) address, if one is live: the phone app
                # uses it away from home. Already public by definition, and
                # this route is refused on the Funnel itself. From the last
                # probe, never waiting for one (#86).
                "publicUrl": public_url(_probe_cached()),
                # Whether that address works from the internet, as the radar
                # last found it, so the app can say so at home (#82).
                "publicAddress": public_address_check(),
                # The radar's name, so a paired phone at home follows a rename.
                "name": radar_name(st),
                # Who this is, so the app setting it up finds the same radar
                # again on the home network (by <hostname>.local) and pairs
                # with it. Both are public facts on the LAN anyway.
                "unit": unit_id(),
                "hostname": socket.gethostname(),
            })
        if path == "/setup/api/visits":
            # The public page's visitor counts (1.12), for the owner's app at
            # home. Counts only, and this route is refused on the Funnel.
            return self._send(200, visits_summary())
        if path == "/setup/api/claim" and self.command == "POST":
            return self._claim(st)
        if path == "/setup/api/login" and self.command == "POST":
            return self._login(st)

        # everything below requires a session
        if not self._authed():
            return self._err(401, "unauthenticated", "Sign in to continue.")

        if path == "/setup/api/status":
            return self._status(st)
        if path == "/setup/api/airports":
            return self._airports()
        # GET only: this came before the POST route below and caught every
        # POST too, so saving the time zone from the setup page fetched the
        # list instead and changed nothing (found 2026-10-02).
        if path == "/setup/api/locale" and self.command == "GET":
            return self._locale()
        # GET only, for the same reason as locale: this used to catch the
        # POST below, so Check and Install on the setup page did nothing.
        if path == "/setup/api/ota" and self.command == "GET":
            return self._send(200, call_setupd("ota_status", {})["result"])
        if path == "/setup/api/feeding" and self.command == "GET":
            return self._proxy_verb("feeding_status")
        if path == "/setup/api/feeding" and self.command == "POST":
            b = self._body()
            return self._proxy_verb("set_feeding", {"flightaware": b.get("flightaware")})
        if path == "/setup/api/pair" and self.command == "GET":
            return self._pair_reply(pair_verb("status"))
        if path == "/setup/api/pair" and self.command == "POST":
            b = self._body() or {}
            return self._pair_reply(pair_verb(b.get("action"), b.get("phone")))
        if path == "/setup/api/health" and self.command == "GET":
            return self._proxy_verb("health_status")
        if path == "/setup/api/health" and self.command == "POST":
            b = self._body()
            return self._proxy_verb("set_health_report", {"enabled": b.get("enabled")})
        if path == "/setup/api/geocode":
            from urllib.parse import parse_qs, urlparse
            q = (parse_qs(urlparse(self.path).query).get("q") or [""])[0]
            # 30 s in all: setupd's question to Nominatim is limited only per
            # read (#86), and a failure is said, not a KeyError here.
            r = call_setupd("geocode", {"query": q}, timeout=30)
            if not r.get("ok"):
                return self._err(502, r.get("code", "failed"), friendly(r.get("code", ""), r.get("detail", "")))
            return self._send(200, r["result"])
        if path == "/setup/api/wifi/scan":
            return self._proxy_verb("wifi_scan")
        if path == "/setup/api/wifi/connect" and self.command == "POST":
            return self._wifi_connect()
        if path == "/setup/api/wifi/confirm" and self.command == "POST":
            return self._proxy_verb("wifi_confirm")
        if path == "/setup/api/wifi/rollback" and self.command == "POST":
            return self._proxy_verb("wifi_rollback")
        if path == "/setup/api/location" and self.command == "POST":
            return self._location(st)
        if path == "/setup/api/fleet" and self.command == "GET":
            return self._proxy_verb("fleet_status")
        if path == "/setup/api/fleet" and self.command == "POST":
            b = self._body() or {}
            if b.get("action") == "join":
                r = call_setupd("fleet_join", {"code": b.get("code")}, timeout=60)
            elif b.get("action") == "leave":
                r = call_setupd("fleet_leave", {}, timeout=60)
            else:
                return self._err(400, "bad_action", "Use join or leave.")
            if r.get("ok"):
                return self._send(200, {"result": r.get("result")})
            return self._err(400, r.get("code", "failed"), friendly(r.get("code", ""), r.get("detail", "")))
        if path == "/setup/api/setup/join" and self.command == "POST":
            return self._setup_join(st)
        if path == "/setup/api/setup/offer" and self.command == "POST":
            # Already online (Ethernet, or WiFi set some other way): offer the
            # phone's code now rather than after a join.
            h = (self._body() or {}).get("secretHash")
            if not (isinstance(h, str) and RE_SECRET_HASH.match(h)):
                return self._err(400, "bad_request", "That pairing code is not usable.")
            return self._proxy_verb("pair_offer_hash", {"hash": h})
        if path == "/setup/api/name" and self.command == "POST":
            r = set_name((self._body() or {}).get("name"))
            if r is None:
                return self._err(400, "bad_name", f"Use 1-{NAME_MAX} letters, numbers or spaces.")
            return self._send(200, {"result": r})
        if path == "/setup/api/airport" and self.command == "POST":
            return self._airport(st)
        if path == "/setup/api/locale" and self.command == "POST":
            return self._set_locale(st)
        if path == "/setup/api/ota" and self.command == "POST":
            b = self._body() or {}
            verb = {"check": "ota_check", "apply": "ota_apply"}.get(b.get("action"))
            if not verb:
                return self._err(400, "bad_action", "Use check or apply.")
            return self._proxy_verb(verb)
        if path == "/setup/api/tailscale/status":
            return self._proxy_verb("tailscale_status")
        if path == "/setup/api/tailscale/up" and self.command == "POST":
            return self._tailscale_up(st)
        if path == "/setup/api/tailscale/funnel" and self.command == "POST":
            b = self._body() or {}
            return self._proxy_verb("tailscale_funnel", {"enabled": bool(b.get("enabled"))})
        if path == "/setup/api/hotspot" and self.command == "POST":
            b = self._body() or {}
            return self._proxy_verb("hotspot_start" if b.get("on") else "hotspot_stop")
        if path == "/setup/api/password" and self.command == "POST":
            return self._change_password(st)
        if path == "/setup/api/reset" and self.command == "POST":
            return self._reset(st)
        if path == "/setup/api/reboot" and self.command == "POST":
            b = self._body() or {}
            if b.get("confirm") != "REBOOT":
                return self._err(400, "confirm_required", "Confirmation missing.")
            return self._proxy_verb("reboot")

        self._send(404, {})

    # -- handlers --------------------------------------------------------

    def _serve_ui(self):
        try:
            with open(UI_FILE, "rb") as f:
                self._send(200, body=f.read(), ctype="text/html; charset=utf-8")
        except FileNotFoundError:
            self._send(500, body=b"setup UI missing", ctype="text/plain")

    def _claim(self, st):
        if st.get("claimed"):
            return self._err(409, "already_claimed",
                             "This device has already been set up.")
        if throttled(self._who()):
            return self._err(429, "too_many_attempts", "Too many tries. Wait a moment.")
        b = self._body() or {}
        code, pw = b.get("claimCode") or "", b.get("password") or ""
        expected = claim_code()
        if expected is None:
            return self._err(503, "no_claim_code",
                             "The device has not finished starting up.")
        if not hmac.compare_digest(code.strip().upper(), expected.strip().upper()):
            note_failure(self._who())
            return self._err(403, "bad_claim_code",
                             "That code does not match the one on the screen.")
        if not (8 <= len(pw) <= 128):
            return self._err(400, "weak_password", "Use at least 8 characters.")
        note_success(self._who())
        st.update({"schema": 1, "claimed": True,
                   "password": hash_password(pw),
                   "steps": st.get("steps", {})})
        save_state(st)
        return self._send(200, {"token": new_session(), "expiresIn": SESSION_TTL})

    def _login(self, st):
        if not st.get("claimed"):
            return self._err(409, "not_claimed", "This device has not been set up yet.")
        if throttled(self._who()):
            return self._err(429, "too_many_attempts", "Too many tries. Wait a moment.")
        b = self._body() or {}
        if not verify_password(b.get("password") or "", st.get("password")):
            note_failure(self._who())
            return self._err(401, "bad_password", "That password was not accepted.")
        note_success(self._who())
        return self._send(200, {"token": new_session(), "expiresIn": SESSION_TTL})

    def _current_password_ok(self, st, given):
        """The current password, re-entered, under the sign-in's own throttle
        and failure count: a stolen session must not be a way to guess it
        at full speed (security review 2026-11-03, addendum)."""
        if throttled(self._who()):
            self._err(429, "too_many_attempts", "Too many tries. Wait a moment.")
            return False
        if not verify_password(given or "", st.get("password")):
            note_failure(self._who())
            self._err(401, "bad_password", "Current password was not accepted.")
            return False
        note_success(self._who())
        return True

    def _change_password(self, st):
        b = self._body() or {}
        if not self._current_password_ok(st, b.get("currentPassword")):
            return
        new = b.get("newPassword") or ""
        if not (8 <= len(new) <= 128):
            return self._err(400, "weak_password", "Use at least 8 characters.")
        st["password"] = hash_password(new)
        save_state(st)
        drop_sessions()
        return self._send(200, {"changed": True})

    def _pair_reply(self, r):
        if r.get("ok"):
            return self._send(200, {"result": r.get("result")})
        return self._err(400, r.get("code", "failed"), friendly(r.get("code", ""), r.get("detail", "")))

    def _proxy_verb(self, verb, params=None):
        r = call_setupd(verb, params)
        if r.get("ok"):
            return self._send(200, {"result": r.get("result")})
        return self._err(400, r.get("code", "failed"),
                         friendly(r.get("code", ""), r.get("detail", "")))

    def _wifi_connect(self):
        b = self._body()
        if b is None:
            return self._err(400, "bad_request", "Could not read that request.")
        return self._proxy_verb("wifi_connect", {
            "ssid": b.get("ssid"), "psk": b.get("psk"), "hidden": bool(b.get("hidden"))})

    def _setup_join(self, st):
        b = self._body() or {}
        ssid, psk, h = b.get("ssid"), b.get("psk") or "", b.get("secretHash")
        if not isinstance(ssid, str) or not ssid.strip() or not isinstance(psk, str):
            return self._err(400, "bad_request", "Pick a network first.")
        if h is not None and not (isinstance(h, str) and RE_SECRET_HASH.match(h)):
            return self._err(400, "bad_request", "That pairing code is not usable.")
        st["join"] = {"ssid": ssid, "state": "joining", "at": int(time.time())}
        save_state(st)
        threading.Thread(target=join_in_background, args=(ssid, psk, h), daemon=True).start()
        # 202: the answer has to leave before the setup network does.
        return self._send(202, {"result": {"state": "joining", "ssid": ssid}})

    def _location(self, st):
        code, obj = set_location(self._body() or {})
        if code != 200:
            return self._err(code, obj["error"]["code"], obj["error"]["message"])
        return self._send(200, obj)

    def _airport(self, st):
        b = self._body() or {}
        r = call_setupd("set_airport", {"code": b.get("code"),
                                        "atcMount": b.get("atcMount", "")})
        if not r.get("ok"):
            return self._err(400, r.get("code", "failed"),
                             friendly(r.get("code", ""), r.get("detail", "")))
        st.setdefault("steps", {})["airport"] = True
        st["airport"] = r["result"]
        save_state(st)
        return self._send(200, {"result": r["result"]})

    def _tailscale_up(self, st):
        b = self._body() or {}
        r = call_setupd("tailscale_up", {
            "authKey": b.get("authKey"), "hostname": b.get("hostname"),
            "enableFunnel": bool(b.get("enableFunnel"))}, timeout=150)
        if not r.get("ok"):
            return self._err(400, r.get("code", "failed"),
                             friendly(r.get("code", ""), r.get("detail", "")))
        st.setdefault("steps", {})["remote"] = True
        save_state(st)
        return self._send(200, {"result": r["result"]})

    def _reset(self, st):
        """Both tiers require the current password to be re-entered.

        A live session is not enough: the destructive action should need the
        secret again, not merely an unlocked browser tab left open.
        """
        b = self._body() or {}
        if not self._current_password_ok(st, b.get("currentPassword")):
            return
        scope = b.get("scope")
        if scope == "settings":
            if b.get("confirm") != "RESET":
                return self._err(400, "confirm_required", "Type RESET to confirm.")
            r = call_setupd("reset_settings", timeout=90)
        elif scope == "full":
            if b.get("confirm") != "ERASE":
                return self._err(400, "confirm_required", "Type ERASE to confirm.")
            r = call_setupd("reset_full", timeout=180)
            forget_probe()
        else:
            return self._err(400, "bad_scope", "Unknown reset type.")
        if not r.get("ok"):
            return self._err(400, r.get("code", "failed"),
                             friendly(r.get("code", ""), r.get("detail", "")))
        if scope == "full":
            # The state file is gone; drop every session so the device is
            # genuinely unclaimed rather than still driveable by this tab.
            drop_sessions()
            forget_good()
        else:
            st.pop("location", None)
            st.pop("airport", None)
            st.pop("name", None)
            st["steps"] = {k: v for k, v in (st.get("steps") or {}).items()
                           if k in ("password", "wifi", "remote")}
            save_state(st)
        return self._send(200, {"result": r["result"]})

    def _status(self, st):
        ts = call_setupd("tailscale_status")
        pend = call_setupd("pending")
        return self._send(200, {
            "claimed": bool(st.get("claimed")),
            "steps": st.get("steps", {}),
            "location": owner_location(st),
            "airport": actual_airport() or st.get("airport"),
            "name": radar_name(st),
            "nameIsOwn": "name" in st,
            "join": st.get("join"),
            "remote": ts.get("result") if ts.get("ok") else None,
            "pendingChange": pend.get("result") if pend.get("ok") else None,
        })

    def _locale(self):
        """Current timezone/WiFi country, plus the zones for a country.

        The country comes from the chosen home airport, so a recipient never
        scrolls 485 timezones: they see the handful their country actually
        uses, with the full list still available.
        """
        cc = ""
        if "?" in self.path:
            from urllib.parse import parse_qs, urlparse
            cc = (parse_qs(urlparse(self.path).query).get("country") or [""])[0]
        cur = call_setupd("get_locale", {})["result"]
        zones = call_setupd("list_timezones", {"country": cc})["result"]
        return self._send(200, {
            "current": cur,
            "forCountry": zones.get("forCountry", []),
            "all": zones.get("timezones", []),
            "country": cc.upper(),
        })

    def _set_locale(self, st):
        b = self._body()
        out = {}
        if b.get("timezone"):
            out.update(call_setupd("set_timezone",
                                   {"timezone": b["timezone"]})["result"])
        if b.get("country"):
            out.update(call_setupd("set_wifi_country",
                                   {"country": b["country"]})["result"])
        if not out:
            return self._err(400, "nothing_to_set", "No timezone or country given.")
        st.setdefault("steps", {})["locale"] = True
        st["locale"] = out
        save_state(st)
        return self._send(200, out)

    def _airports(self):
        try:
            with open(AIRPORTS_JSON) as f:
                data = json.load(f)
        except Exception:
            return self._err(500, "airports_missing", "Airport list unavailable.")
        q = ""
        if "?" in self.path:
            from urllib.parse import parse_qs, urlparse
            q = (parse_qs(urlparse(self.path).query).get("q") or [""])[0].strip().lower()
        rows = data["airports"]
        if q:
            rows = [a for a in rows
                    if q in a["code"].lower() or q in a["name"].lower()
                    or q in (a.get("city") or "").lower()]
        return self._send(200, {"airports": rows[:60], "total": len(rows)})


# ---- a location change, from any surface (#107, #108, 2026-12-04) ---------
# The setup page, the app (both /setup/api/location) and the panel
# (/onboard/location) all come through set_location() below, so they move
# the receiver, keep or drop the address, and judge the home airport alike.
#
# The home airport drives the landing highlight, the approach heatmap, the
# radar's suggested name and the time zone offered. A radar moved about
# 2,000 nm kept its old one (#107). Past AIRPORT_STALE_NM it no longer
# describes the place, but the radar only says so (airportStale) and never
# switches by itself: the owner decided the surfaces ask, naming the nearest
# with its distance and the next two, or keeping the old one. Closer than
# that it stays, with the nearest NEAREST_OFFERED a tap away, since an owner
# may well pick a bigger field a short drive off. With none set at all, the
# nearest becomes it, as first setup always did (2026-10-23).
AIRPORT_STALE_NM = 75
NEAREST_OFFERED = 3
EARTH_RADIUS_NM = 3440.065


def distance_nm(lat1, lon1, lat2, lon2):
    """Great-circle distance. The flat sum used before had no idea the
    longitude wraps, so a radar just west of 180 degrees found nothing near."""
    import math
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_NM * math.asin(min(1.0, math.sqrt(h)))


def airport_rows():
    try:
        with open(AIRPORTS_JSON) as f:
            return json.load(f)["airports"]
    except Exception:
        return []


def nearest_airports(lat, lon, n=NEAREST_OFFERED):
    out = sorted(((distance_nm(lat, lon, a["lat"], a["lon"]), a) for a in airport_rows()),
                 key=lambda t: t[0])
    return [dict(a, distanceNm=round(d, 1)) for d, a in out[:n]]


def home_airport_from(lat, lon, home):
    """The home airport `home` (config.json's, as actual_airport() gives it)
    as an answer row: the table's fields, and its distance from lat/lon.
    None when no airport is set."""
    if not isinstance(home, dict) or not home.get("code"):
        return None
    row = next((a for a in airport_rows() if a.get("code") == home["code"]), {})
    out = dict(row, **{k: home[k] for k in ("code", "lat", "lon") if k in home})
    out.setdefault("name", None)
    try:
        out["distanceNm"] = round(distance_nm(lat, lon, float(out["lat"]), float(out["lon"])), 1)
    except (KeyError, TypeError, ValueError):
        out["distanceNm"] = None
    return out


def set_location(body):
    """One location change: (HTTP status, answer).

    The answer: {"result": {lat, lon, address, source, ...}, "nearestAirports": [the
    NEAREST_OFFERED nearest, each with distanceNm], "homeAirport": the home
    airport now, with its distanceNm, or null, "airportStale": whether that
    is more than AIRPORT_STALE_NM away, "airport": the airport just picked
    because there was none, or null}. A failure: {"error": {code, message}}.

    `address` is the label of the address search result the place was
    picked from (#108); without one, any address kept before is dropped.
    setupd keeps it, never this tier's state file, which only records the
    coordinates and the step. `source` "phone" says the place is the phone's
    own fix instead (#109, 2026-12-04); setupd keeps it beside, and in place
    of, the address, refuses any other value (bad_source) and an address
    with it (address_and_source), so this tier passes both through as sent.
    """
    if not isinstance(body, dict):
        body = {}
    r = call_setupd("set_location", {"lat": body.get("lat"), "lon": body.get("lon"),
                                     "address": body.get("address"),
                                     "source": body.get("source")}, timeout=90)
    if not r.get("ok"):
        return 400, {"error": {"code": r.get("code", "failed"),
                               "message": friendly(r.get("code", ""), r.get("detail", ""))}}
    res = r["result"]
    lat, lon = res["lat"], res["lon"]
    nearest = nearest_airports(lat, lon, NEAREST_OFFERED)
    home, auto = actual_airport(), None
    if nearest and not home:
        a = call_setupd("set_airport", {"code": nearest[0]["code"]})
        if a.get("ok"):
            home = auto = a["result"]
    # The state file is read only now, after setupd has answered: the
    # receiver's restart can take most of a minute, and a copy read before it
    # would write back over a claim, a password or a name saved meanwhile
    # from the setup page or the app (#107, 2026-12-04).
    st = load_state()
    st.setdefault("steps", {})["location"] = True
    st["location"] = {"lat": lat, "lon": lon}
    if auto:
        st["steps"]["airport"] = True
        st["airport"] = auto
    save_state(st)
    row = home_airport_from(lat, lon, home)
    stale = bool(row and row["distanceNm"] is not None and row["distanceNm"] > AIRPORT_STALE_NM)
    return 200, {"result": res, "nearestAirports": nearest, "homeAirport": row,
                 "airportStale": stale, "airport": auto}


def owner_location(st):
    """The receiver's location for the owner's settings: {lat, lon, address,
    source} or None. The address only comes from setupd, and only here: the
    setup page's status (signed in) and the panel's own /onboard (#108). So
    does source, "phone" when the place was the phone's own fix, which the
    settings show where an address would be (#109, 2026-12-04)."""
    loc = actual_location() or st.get("location")
    if not isinstance(loc, dict) or "lat" not in loc or "lon" not in loc:
        return None
    a = call_setupd("location_address", {}, timeout=10)
    kept = (a.get("result") or {}) if a.get("ok") else {}
    address, source = kept.get("address"), kept.get("source")
    return {"lat": loc["lat"], "lon": loc["lon"],
            "address": address if isinstance(address, str) else None,
            "source": "phone" if source == "phone" else None}


FRIENDLY = {
    "wifi_auth_failed": "That WiFi password was not accepted.",
    "wifi_ssid_not_found": "That network was not found. Is it in range?",
    "wifi_no_ip": "Joined the network but it did not provide an address.",
    "wifi_no_gateway": "Joined the network but there is no route out of it.",
    "wifi_gateway_unreachable": "Joined the network but the router did not respond.",
    "lat_out_of_range": "That looks like it is outside the continental United States.",
    "lon_out_of_range": "That looks like it is outside the continental United States.",
    "unknown_airport": "That airport is not in the built-in list.",
    "geocode_unreachable": "Could not reach the address lookup service. Check the WiFi step, or enter coordinates instead.",
    "geocode_bad_reply": "The address lookup service returned something unusable.",
    "bad_query": "Type at least three characters of an address.",
    "ota_busy": "An update is already running.",
    "readsb_did_not_recover": "The receiver did not restart, so the previous location was restored.",
    "funnel_guard_failed": "Refusing to publish: the privacy filter is not working.",
    "bad_authkey": "That does not look like a Tailscale auth key.",
    "busy": "Another change is already in progress.",
    "setupd_unavailable": "The setup service is not running.",
    "ssid_leading_dash": "Network names starting with a dash are not supported.",
    "psk_leading_dash": "Passwords starting with a dash are not supported.",
    "bad_atc_mount": "That does not look like a LiveATC feed name.",
    "bad_lat": "That latitude is not a number.",
    "bad_lon": "That longitude is not a number.",
    "bad_address": "That address could not be kept. Pick it again, or enter coordinates.",
    "bad_source": "This radar does not know where that location came from. Update the app, then try again.",
    "address_and_source": "A location comes from an address or from this phone, not both. Try again.",
    "readsb_unsafe_token": "The receiver's configuration file looks unsafe to edit; not changed.",
    "already_claimed": "This device has already been set up.",
    "timeout": "That took too long and was stopped.",
}


def friendly(code, detail=""):
    return FRIENDLY.get(code) or (detail or "That did not work.")


# ------------------------------------------------- phone pairing (roadmap 2.3)
# setupd/pairing.py open a one-time code with the relay; this tier only
# dresses the link for display: the LAN address (so the app can also reach
# the radar at home), and a QR code for the screen to show.

def qr_svg(text):
    """The QR code as an SVG string, or None if python3-qrcode is missing."""
    try:
        import qrcode
        import qrcode.image.svg
    except ImportError:
        return None
    img = qrcode.make(text, image_factory=qrcode.image.svg.SvgPathFillImage,
                      box_size=10, border=2,
                      error_correction=qrcode.constants.ERROR_CORRECT_M)
    return img.to_string(encoding="unicode")


_qr_cache = {"text": None, "svg": None}


def qr_cached(text):
    """qr_svg for the first-run screen, which polls every few seconds."""
    if _qr_cache["text"] != text:
        _qr_cache.update(text=text, svg=qr_svg(text))
    return _qr_cache["svg"]


# net-watchdog's check of the public web address (#82): RAM, written by root,
# readable by this service.
PUBLIC_CHECK_STATE = "/run/stratoscan-net/public-address.json"


def public_address_check():
    """net-watchdog's latest check of the public web address (#82): whether it
    works (None until checked, or when it is off), and, while it is down, why,
    since when, and the radar's repairs. For the panel and the owner's app."""
    try:
        with open(PUBLIC_CHECK_STATE) as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {"ok": None}
    if not isinstance(d, dict):
        return {"ok": None}
    ok = d.get("ok") if d.get("ok") in (True, False) else None
    out = {"ok": ok, "checkedAt": d.get("checkedAt")}
    if ok is False:
        out.update(reason=d.get("reason"), since=d.get("failingSince"),
                   lastRepair=d.get("lastRepair"), repairsToday=len(d.get("repairs") or []))
    return out


def public_url(probe=None):
    """The unit's public HTTPS address when its Funnel is on, else None: from
    `probe` when given (the hello passes the last one), else a probe now."""
    ts = (probe or _onboard_probe())[2] or {}
    u = ts.get("publicUrl") if ts.get("funnel") else None
    return u if isinstance(u, str) and u.startswith("https://") else None


def home_address():
    """The home-network address, not Tailscale's (100.64.0.0/10) or any other
    overlay: the app uses it for the radar view on the owner's WiFi."""
    addrs = [a for a in lan_addresses() if a.startswith(("192.168.", "10.")) or
             (a.startswith("172.") and a.split(".")[1].isdigit() and 16 <= int(a.split(".")[1]) <= 31)]
    return addrs[0] if addrs else None


def dress_offer(offer):
    if not isinstance(offer, dict) or not offer.get("link"):
        return offer
    link = offer["link"]
    addr = home_address()
    if addr:
        link += f"&h={addr}"
    from urllib.parse import quote
    pub = public_url()
    if pub:
        link += f"&p={quote(pub, safe='')}"
    # The radar's name, so the phone shows "Raleigh" rather than "Radar 1".
    link += f"&n={quote(radar_name(), safe='')}"
    return {**offer, "link": link, "qr": qr_svg(link)}


# ---- setting up from the app (roadmap 2.18) ----------------------------------
# A new radar's first-run screen shows one QR code. The app scans it, joins the
# setup network itself, claims the radar with the code, sends the location,
# time zone, name and home WiFi, and pairs -- in one flow.
#
#   stratoscan://setup?c=<claim code>&w=<setup network>&k=<its password>&a=<its address>&f=<certificate>
#   stratoscan://setup?c=<claim code>&h=<LAN address>&f=<certificate>      (already on a network)
#
# Everything in it is already on the screen in words; the QR saves typing it.
# f is the SHA-256 of this radar's own certificate (tls-cert.sh), so the app
# talks to the radar over https and accepts only that certificate (security
# review 2026-10-04, item 9); a unit without one gets plain http, as before.
TLS_CERT = os.environ.get("STRATOSCAN_TLS_CERT", "/etc/stratoscan/tls/unit.crt")


_tls_complained = {"at": 0.0}


def tls_fingerprint():
    """SHA-256 (hex) of this radar's certificate, or None without one.

    None ONLY when there is no certificate. A certificate that exists but
    can't be read or parsed is said out loud (once a minute): the first cut
    of this (2026-10-08) kept the directory closed to this service, the link
    quietly named no certificate, and the app fell back to plain http with
    nobody the wiser (security review 2026-10-09)."""
    try:
        with open(TLS_CERT) as f:
            return hashlib.sha256(ssl.PEM_cert_to_DER_cert(f.read())).hexdigest()
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        now = time.time()
        if now - _tls_complained["at"] > 60:
            _tls_complained["at"] = now
            print(f"setup: the certificate {TLS_CERT} exists but can't be used ({type(e).__name__}: {e}); "
                  "the setup link will not name it and the app will use plain http", flush=True)
        return None


def setup_link(code, hotspot):
    from urllib.parse import quote
    if not code:
        return None
    q = [f"c={quote(code, safe='')}"]
    hs = hotspot or {}
    if hs.get("active") and hs.get("ssid"):
        q += [f"w={quote(hs['ssid'], safe='')}", f"k={quote(hs.get('psk') or '', safe='')}",
              f"a={quote(hs.get('address') or '10.42.0.1', safe='')}"]
    else:
        addr = home_address()
        if not addr:
            return None
        q.append(f"h={addr}")
    fp = tls_fingerprint()
    if fp:
        q.append(f"f={fp}")
    return "stratoscan://setup?" + "&".join(q)


_unit = {"id": None}


def unit_id():
    """This radar's public id, which a phone pairs with. Cached: it never
    changes short of a factory reset, which restarts this server anyway."""
    if _unit["id"] is None:
        r = call_setupd("unit_id", {}, timeout=30)
        if r.get("ok") and isinstance(r.get("result"), dict):
            _unit["id"] = r["result"].get("unit")
    return _unit["id"]


RE_SECRET_HASH = re.compile(r"^[0-9a-f]{64}$")
JOIN_DELAY_S = 3
JOIN_OFFER_TRIES = 12
JOIN_OFFER_GAP_S = 10


def join_in_background(ssid, psk, secret_hash, delay=JOIN_DELAY_S, sleep=time.sleep):
    """Join the home WiFi from the setup network, then offer the phone's code.

    From the setup network the phone can't confirm the switch the way the
    browser page does: the setup network goes when the radar leaves it, and
    the phone with it. So, as on the radar's own screen, the radar confirms
    once it is really online (wifi_connect has already proved an address, a
    route and a real response). If the join fails, setupd puts the setup
    network back, and the phone can rejoin it and read why from /status.
    """
    sleep(delay)                     # let the 202 reach the phone first
    r = call_setupd("wifi_connect", {"ssid": ssid, "psk": psk}, timeout=150)
    ok = bool(r.get("ok"))
    if ok:
        call_setupd("wifi_confirm")
    st = load_state()
    st["join"] = {"ssid": ssid, "state": "ok" if ok else "failed",
                  "code": None if ok else r.get("code", "failed"), "at": int(time.time())}
    if ok:
        st.setdefault("steps", {})["wifi"] = True
    save_state(st)
    if ok and secret_hash:
        # The relay can take a moment to reach on a network just joined.
        for _ in range(JOIN_OFFER_TRIES):
            if call_setupd("pair_offer_hash", {"hash": secret_hash}, timeout=30).get("ok"):
                break
            sleep(JOIN_OFFER_GAP_S)


VISITS_URL = "http://127.0.0.1:8091/visits"   # funnel-gateway.py's loopback listener (STATS_LISTEN)


def visits_summary():
    """The public page's visitor counts, from the gateway, or why not."""
    import urllib.request
    try:
        with urllib.request.urlopen(VISITS_URL, timeout=2) as r:
            return {"available": True, **json.loads(r.read())}
    except Exception:
        return {"available": False}


def pair_verb(action, phone=None):
    """One pairing action for either surface. Returns a setupd-style reply."""
    if action == "status":
        r = call_setupd("pair_status", {}, timeout=30)
        if r.get("ok") and isinstance(r.get("result"), dict):
            r["result"]["offer"] = dress_offer(r["result"].get("offer"))
        return r
    if action == "start":
        r = call_setupd("pair_start", {}, timeout=30)
        if r.get("ok"):
            r["result"] = dress_offer(r.get("result"))
        return r
    if action == "cancel":
        return call_setupd("pair_cancel", {}, timeout=30)
    if action == "remove":
        return call_setupd("pair_remove", {"phone": phone}, timeout=30)
    return {"ok": False, "code": "bad_action", "detail": "Use start, cancel or remove."}


# ------------------------------------------------- on-screen onboarding tier
#
# The radar's own display is the only channel a recipient has before the
# device is on their network: no SSH, no LAN address, nothing. It has to be
# able to show them the hotspot name, its password, and the claim code.
#
# That information cannot go on the LAN-reachable API. Behind lighttpd's
# proxy every request appears to come from 127.0.0.1, so a "localhost only"
# check on the main port would have been readable by the whole network.
# Instead this is a SEPARATE listener bound to loopback and deliberately NOT
# proxied by lighttpd, so only software running on the device itself -- i.e.
# the kiosk browser -- can read it.
ONBOARD_LISTEN = ("127.0.0.1", 8090)
# Who may use it (security review 2026-11-03, SR-11). Bound to loopback was
# never enough: every program on the radar can reach loopback, the public
# gateway and the other services among them. So:
#   - only the kiosk's user, by the kernel's word (peer_uid);
#   - only by the radar's own names (no other site's name pointed at
#     127.0.0.1), and a change only from the kiosk page's own origin;
#   - on a radar not yet set up, a change carries the code on its screen;
#   - on one that is, the changes that would hand it to someone else
#     (ONBOARD_OWNER_ONLY, and pairing a phone or removing one) need its
#     admin password, or a /setup session.
# Its throttle is the screen's own (PANEL_KEY): the kernel has already said
# the caller is the kiosk, so the LAN's failures never hold it up.
# Erasing stays open to the screen: it is the way back for a lost password,
# and it leaves a blank radar with a new code, not a quiet foothold.
ONBOARD_HOSTS = ("localhost", "127.0.0.1")
ONBOARD_ORIGINS = ("http://localhost", "http://127.0.0.1")
ONBOARD_CLAIM_HEADER = "X-StratoScan-Claim"
ONBOARD_READS = {"/onboard/wifi/scan", "/onboard/remote/status"}   # POSTs that change nothing
ONBOARD_OWNER_ONLY = {"/onboard/password", "/onboard/wifi/connect",
                      "/onboard/remote/start", "/onboard/remote/funnel"}
# Pairing a phone gives it the radar's events for good, and removing one cuts
# the owner's off; checking on a pairing or cancelling one changes neither.
ONBOARD_OWNER_ONLY_PAIR = {"start", "remove"}
PANEL_KEY = "panel"         # the throttle's key for passwords and codes typed on the screen


class OnboardHandler(http.server.BaseHTTPRequestHandler):
    # A client that connects and then sends nothing (or reads nothing) held a
    # thread for good; now the socket gives up after this many seconds
    # (security review 2026-10-04, item 7).
    timeout = 30
    protocol_version = "HTTP/1.1"

    def version_string(self):
        return "StratoScan"

    def log_message(self, *a):
        pass  # this endpoint carries the claim code; never log it

    def _caller_ok(self):
        """The kiosk's user, asking by one of the radar's own names (SR-11).
        Anything else gets a bare 403, sent here."""
        host = (self.headers.get("Host") or "").strip().lower()
        name, _, port = host.partition(":")
        uid = peer_uid(self.client_address, self.server.server_address[:2])
        if (name in ONBOARD_HOSTS and port in ("", str(ONBOARD_LISTEN[1]))
                and uid is not None and uid == kiosk_uid()):
            return True
        self.send_response(403)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        return False

    def _refuse(self, code, token, message):
        self._json(code, {"error": {"code": token, "message": message}})

    def _gate(self, path, body):
        """True when this change may go ahead; otherwise the refusal is sent.

        Not yet set up: the code on the screen (the kiosk page has it from
        GET /onboard and sends it as ONBOARD_CLAIM_HEADER). Set up: the
        ONBOARD_OWNER_ONLY changes need the admin password (adminPassword in
        the body) or a /setup session; the rest are the panel's own settings.
        """
        if path in ONBOARD_READS:
            return True
        st = load_state()
        if not st.get("claimed"):
            expected = claim_code()
            if expected is None:
                self._refuse(503, "no_claim_code", "The radar has not finished starting up.")
                return False
            given = (self.headers.get(ONBOARD_CLAIM_HEADER) or "").strip().upper()
            if not given:
                self._refuse(403, "claim_required", "This screen's setup code was not sent. Try again in a moment.")
                return False
            if throttled(PANEL_KEY, backstop=False):
                self._refuse(429, "too_many_attempts", "Too many tries. Wait a moment.")
                return False
            if hmac.compare_digest(given.encode(), expected.strip().upper().encode()):
                return True
            if given not in _codes_seen:
                note_failure(PANEL_KEY, backstop=False)
            self._refuse(403, "claim_required", "This screen's setup code has changed. Try again in a moment.")
            return False
        if not self._owner_only(path, body):
            return True
        auth = self.headers.get("Authorization") or ""
        if auth.startswith("Bearer ") and valid_session(auth[7:]):
            return True
        pw = body.get("adminPassword") if isinstance(body, dict) else None
        if not (isinstance(pw, str) and pw):
            self._refuse(401, "admin_required", "This change needs the radar's admin password.")
            return False
        if throttled(PANEL_KEY, backstop=False):
            self._refuse(429, "too_many_attempts", "Too many tries. Wait a moment.")
            return False
        if verify_password(pw, st.get("password")):
            note_success(PANEL_KEY, remember=False)
            return True
        note_failure(PANEL_KEY, backstop=False)
        self._refuse(401, "admin_required",
                     "That password was not accepted. If it is lost, Erase everything resets the radar.")
        return False

    @staticmethod
    def _owner_only(path, body):
        if path in ONBOARD_OWNER_ONLY:
            return True
        return path == "/onboard/pair" and body.get("action") in ONBOARD_OWNER_ONLY_PAIR

    def do_POST(self):
        """Device-local setup actions, for the radar's own touchscreen.

        Open only to the kiosk's own user (_caller_ok), and gated on the
        screen's setup code or the admin password (_gate). It still asks no
        credential to erase the radar: that is the only recovery path for
        someone who has forgotten the admin password, and a forgotten one
        must not mean a dead unit.
        """
        if not self._caller_ok():
            return
        path = self.path.split("?", 1)[0].rstrip("/")
        origin = self.headers.get("Origin")
        if origin not in ONBOARD_ORIGINS:
            return self._refuse(403, "bad_origin", "Only the radar's own screen can make changes here.")
        # JSON only. A browser sends a cross-origin POST with a plain content
        # type WITHOUT asking first (no preflight), so a page the kiosk's
        # browser was somehow steered to could fire a reset or set a password
        # here without the Origin check ever seeing it. Requiring this type
        # makes every browser ask first, and the answer to that names only
        # loopback origins (_allowed_origin).
        ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ctype != "application/json":
            return self._json(415, {"error": {"message": "JSON only."}})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}") if n else {}
        except Exception:
            return self._json(400, {"error": {"message": "Bad request."}})
        if not isinstance(body, dict):
            return self._json(400, {"error": {"message": "Bad request."}})
        if not self._gate(path, body):
            return

        if path == "/onboard/wifi/scan":
            return self._verb("wifi_scan")
        if path == "/onboard/wifi/connect":
            r = call_setupd("wifi_connect", {"ssid": body.get("ssid"),
                                             "psk": body.get("psk")}, timeout=150)
            if r.get("ok"):
                call_setupd("wifi_confirm")
            return self._relay(r)
        if path == "/onboard/location":
            # The same change, and the same answer, as the setup page's (#107).
            code, obj = set_location(body)
            return self._json(code, obj)
        if path == "/onboard/ota":
            verb = {"check": "ota_check",
                    "apply": "ota_apply"}.get(body.get("action"))
            if not verb:
                return self._json(400, {"error": {"message": "Use check or apply."}})
            return self._verb(verb, timeout=180)
        if path == "/onboard/pair":
            return self._relay(pair_verb(body.get("action"), body.get("phone")))
        if path == "/onboard/radios":
            # The receivers' switches: {"1090": bool, "978": bool}; either may be left out.
            params = {k: body[k] for k in ("1090", "978") if k in body}
            if not params:
                return self._json(400, {"error": {"message": "Say which radio: 1090 or 978."}})
            return self._verb("set_radios", params, timeout=90)
        if path == "/onboard/locale":
            # Same locale step as the phone page, for a recipient who only
            # ever uses the touchscreen. Both surfaces must be able to finish
            # setup on their own.
            out = {}
            if body.get("timezone"):
                out.update(call_setupd("set_timezone",
                                       {"timezone": body["timezone"]})["result"])
            if body.get("country"):
                out.update(call_setupd("set_wifi_country",
                                       {"country": body["country"]})["result"])
            if not out:
                return self._json(400, {"error": {"message": "No timezone or country given."}})
            return self._json(200, {"ok": True, "result": out})
        if path == "/onboard/name":
            r = set_name(body.get("name"))
            if r is None:
                return self._json(400, {"error": {"message": f"Use 1-{NAME_MAX} letters, numbers or spaces."}})
            return self._json(200, {"ok": True, "result": r})
        if path == "/onboard/airport":
            return self._verb("set_airport", {"code": body.get("code"),
                                              "atcMount": body.get("atcMount", "")})
        if path == "/onboard/password":
            # Setting the admin password from the device's own screen: with
            # the screen's code on a new radar, and with the current password
            # on one already set up (_gate). Without this, a unit set up
            # entirely on-screen would stay unclaimed forever and keep
            # showing its first-run instructions.
            pw = body.get("password") or ""
            if not (8 <= len(pw) <= 128):
                return self._json(400, {"error": {"message": "Use at least 8 characters."}})
            st = load_state()
            st.update({"schema": 1, "claimed": True, "password": hash_password(pw)})
            st.setdefault("steps", {})["password"] = True
            save_state(st)
            drop_sessions()
            return self._json(200, {"result": {"claimed": True}})
        if path == "/onboard/hotspot":
            return self._verb("hotspot_start" if body.get("on") else "hotspot_stop",
                              timeout=90)
        if path == "/onboard/remote/start":
            return self._verb("tailscale_login_start",
                              {"hostname": body.get("hostname")}, timeout=60)
        if path == "/onboard/remote/status":
            return self._verb("tailscale_login_status", timeout=30)
        if path == "/onboard/remote/funnel":
            return self._verb("tailscale_funnel",
                              {"enabled": bool(body.get("enabled"))}, timeout=90)
        if path == "/onboard/reboot":
            # Restarting is recoverable in a way reset_full is not, so this
            # needs no typed word -- but it still takes a confirm token, so a
            # stray tap on a touchscreen can never reach it through a bare
            # POST. setupd deliberately exposes no shutdown verb, only this:
            # an appliance that powers itself off needs a physical visit.
            if body.get("confirm") != "REBOOT":
                return self._json(400, {"error": {"message": "Confirmation missing."}})
            return self._verb("reboot", timeout=30)
        if path == "/onboard/reset":
            # Erasing everything from the screen is the give-it-away path AND
            # the forgotten-password path, so it deliberately needs no
            # credential -- only the typed word, checked here as well as in
            # the UI so a stray tap can never reach it.
            if body.get("confirm") != "ERASE":
                return self._json(400, {"error": {"message": "Confirmation missing."}})
            r = call_setupd("reset_full", timeout=180)
            forget_probe()
            if r.get("ok"):
                drop_sessions()
                forget_good()
            return self._relay(r)
        return self._json(404, {})

    def _verb(self, verb, params=None, timeout=120):
        return self._relay(call_setupd(verb, params, timeout))

    def _relay(self, r):
        if r.get("ok"):
            return self._json(200, {"result": r.get("result")})
        return self._json(400, {"error": {
            "code": r.get("code", "failed"),
            "message": friendly(r.get("code", ""), r.get("detail", ""))}})

    def _json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", self._allowed_origin())
        self.send_header("Access-Control-Allow-Headers", "Content-Type, " + ONBOARD_CLAIM_HEADER)
        self.end_headers()
        self.wfile.write(body)

    @staticmethod
    def _origin_ok(origin):
        """The kiosk page's own origin only: http://localhost or
        http://127.0.0.1 on port 80. Any loopback port used to do, which
        included the public gateway's and other local services' pages; it
        stops some other page in the kiosk browser from reading the claim
        code. It does NOT separate tar1090, which lighttpd serves under
        /tar1090/ on this same origin: what keeps a tar1090 page off this
        listener is its Content-Security-Policy, whose connect-src leaves
        :8090 out (88-stratoscan-tar1090.conf; tests/test_onboard_access.py
        pins it)."""
        return origin in ONBOARD_ORIGINS

    def _allowed_origin(self):
        o = self.headers.get("Origin")
        return o if self._origin_ok(o) else "http://localhost"

    def do_OPTIONS(self):
        if not self._caller_ok():
            return
        self._json(204, {})

    def do_GET(self):
        if not self._caller_ok():
            return
        p = self.path.split("?", 1)[0].rstrip("/")
        if p == "/onboard/ota":
            r = call_setupd("ota_status", {})
            return self._json(200, r.get("result", {"state": "unknown"}))
        if p == "/onboard/geocode":
            from urllib.parse import parse_qs, urlparse
            q = (parse_qs(urlparse(self.path).query).get("q") or [""])[0]
            r = call_setupd("geocode", {"query": q}, timeout=30)     # as the setup page's (#86)
            if not r.get("ok"):
                return self._json(502, {"error": {"message": FRIENDLY.get(
                    r.get("code"), "Address lookup failed.")}})
            return self._json(200, r["result"])
        if p == "/onboard/locale":
            from urllib.parse import parse_qs, urlparse
            cc = (parse_qs(urlparse(self.path).query).get("country") or [""])[0]
            cur = call_setupd("get_locale", {})
            z = call_setupd("list_timezones", {"country": cc})
            if not (cur.get("ok") and z.get("ok")):
                return self._json(502, {"error": {"message": "Could not read the time zone."}})
            return self._json(200, {
                "current": cur["result"],
                "forCountry": z["result"].get("forCountry", []),
                "all": z["result"].get("timezones", []),
            })
        if p == "/onboard/fleet":
            r = call_setupd("fleet_status", {}, timeout=10)
            return self._json(200, r.get("result") if r.get("ok") else {"available": False})
        if p == "/onboard/visits":
            return self._json(200, visits_summary())
        if p == "/onboard/pair":
            return self._relay(pair_verb("status"))
        if p == "/onboard/radios":
            r = call_setupd("radios_status", {}, timeout=20)
            return self._json(200, r.get("result") if r.get("ok") else {"available": False})
        if p == "/onboard/airports":
            try:
                with open(AIRPORTS_JSON) as f:
                    rows = json.load(f)["airports"]
            except Exception:
                return self._json(500, {"error": {"message": "Airport list missing."}})
            from urllib.parse import parse_qs, urlparse
            q = (parse_qs(urlparse(self.path).query).get("q") or [""])[0].strip().lower()
            if q:
                rows = [a for a in rows if q in a["code"].lower()
                        or q in a["name"].lower() or q in (a.get("city") or "").lower()]
            return self._json(200, {"airports": rows[:40]})
        if p not in ("/onboard", ""):
            self.send_error(404)
            return
        st = load_state()
        # Cache the setupd round-trips. Each one shells out to nmcli, so an
        # uncached /onboard costs a few hundred ms; without this, every extra
        # viewer of the page multiplies that cost on a device that has no
        # headroom to spare. Short enough that the setup screens still show
        # live values, long enough that polling is nearly free.
        hs, net, rem = _onboard_probe()
        setup_lnk = None if st.get("claimed") else setup_link(
            claim_code(), hs.get("result") if hs.get("ok") else None)
        body = json.dumps({
            "claimed": bool(st.get("claimed")),
            "claimCode": None if st.get("claimed") else claim_code(),
            "setupLink": setup_lnk,
            "setupQr": qr_cached(setup_lnk) if setup_lnk else None,
            "hotspot": hs.get("result") if hs.get("ok") else None,
            "addresses": lan_addresses(),
            "steps": st.get("steps", {}),
            "location": owner_location(st),
            "airport": actual_airport() or st.get("airport"),
            "name": radar_name(st),
            "nameIsOwn": "name" in st,
            "network": net,
            "remote": rem,
            "publicAddress": public_address_check(),
            "boot": boot_info(),
        }).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        # The kiosk page is served from http://localhost/, so reading this
        # port is cross-origin. Only that origin is permitted.
        self.send_header("Access-Control-Allow-Origin", self._allowed_origin())
        self.end_headers()
        self.wfile.write(body)


_PROBE_TTL_S = 20
_probe_cache = {"at": 0.0, "value": None}
_probe_lock = threading.Lock()


def _onboard_probe():
    """(hotspot_info, net_status, tailscale_status), cached for _PROBE_TTL_S.

    All three shell out to nmcli/tailscale. They describe things that change
    on the order of days, so re-running them for every request is pure cost.
    """
    with _probe_lock:
        now = time.monotonic()
        if _probe_cache["value"] is not None and now - _probe_cache["at"] < _PROBE_TTL_S:
            return _probe_cache["value"]
        unwrap = lambda r: r.get("result") if r.get("ok") else None
        value = (call_setupd("hotspot_info"),
                 unwrap(call_setupd("net_status")),
                 unwrap(call_setupd("tailscale_status")))
        _probe_cache.update(at=now, value=value)
        return value


def forget_probe():
    """Have the next look at the setup network, the WiFi and Tailscale ask
    setupd afresh. An erase gives the setup network a new password
    (2026-11-15), and the screen must not show the old one for the rest of
    the cache's 20 seconds. Only the age is dropped: the app's hello keeps
    the last answer until the new one lands."""
    _probe_cache["at"] = float("-inf")


def _probe_cached():
    """The last probe, without waiting for one (#86, 2026-10-26).

    The app's hello took a probe -- about seven nmcli calls, one of them a
    WiFi scan, and three of tailscale -- and gives up after 2-3 s, so while
    one ran it missed the radar or its public address. A stale or missing
    probe is refreshed behind the answer; until the first lands, nothing."""
    v = _probe_cache["value"]
    if (v is None or time.monotonic() - _probe_cache["at"] >= _PROBE_TTL_S) and not _probe_lock.locked():
        threading.Thread(target=_onboard_probe, daemon=True).start()
    return v or ({}, None, None)


def actual_location():
    """The coordinates readsb is really using, not what our state file recalls.

    The two can disagree: a unit configured before this service existed, or
    one whose state file was reset, still has a perfectly good location in
    /etc/default/readsb. Reporting "Not set" for a working configuration
    would invite the owner to re-enter something that was never wrong.
    """
    try:
        with open(READSB_DEFAULT) as f:
            body = f.read()
    except Exception:
        return None
    lat = re.search(r"--lat[= ]([-\d.]+)", body)
    lon = re.search(r"--lon[= ]([-\d.]+)", body)
    if not (lat and lon):
        return None
    try:
        return {"lat": float(lat.group(1)), "lon": float(lon.group(1))}
    except ValueError:
        return None


# ---- the radar's name (roadmap 2.17) ----------------------------------------
# The owner's label for this radar, shown on its screen and on paired phones
# ("Raleigh", "Mom's radar"). Until one is set, it is suggested from the home
# airport's city. It goes into the pairing link and the LAN-only hello, never
# anything public: it may well be a family or street name.
NAME_MAX = 32
_airport_cities = {}


def clean_name(v):
    """A usable name, or None. Whitespace collapsed; no control characters."""
    if not isinstance(v, str):
        return None
    v = " ".join(v.split())
    if not 1 <= len(v) <= NAME_MAX:
        return None
    if any(unicodedata.category(c).startswith("C") for c in v):
        return None
    return v


def suggested_name(st=None):
    """The home airport's city ("Raleigh" for RDU), or its code, or StratoScan."""
    ap = actual_airport() or (st or {}).get("airport") or {}
    code = ap.get("code") if isinstance(ap, dict) else None
    if not code:
        return "StratoScan"
    if not _airport_cities:
        try:
            with open(AIRPORTS_JSON) as f:
                _airport_cities.update({a["code"]: a.get("city") or "" for a in json.load(f)["airports"]})
        except Exception:
            pass
    city = (_airport_cities.get(code) or "").split("/")[0].strip()
    return clean_name(city) or code


def radar_name(st=None):
    st = st if st is not None else load_state()
    return clean_name(st.get("name")) or suggested_name(st)


def set_name(v):
    """Set the name; an empty one goes back to the suggestion."""
    st = load_state()
    if isinstance(v, str) and not v.strip():
        st.pop("name", None)
    else:
        name = clean_name(v)
        if name is None:
            return None
        st["name"] = name
    save_state(st)
    return {"name": radar_name(st), "own": "name" in st}


# The Pi's reset flags at boot (the bootloader's copy of PM_RSTS). HADPOR, bit
# 12, is set when the power came on, and it STAYS set through later reboots:
# a reboot adds its own bit beside it. RDU read 0x1000 after the owner
# replugged it (2026-10-23) and 0x1020 after the weekly patch restart
# (2026-10-26, HADWRF, bit 5). So a power-on is HADPOR with none of the reset
# bits below it; anything unexpected there counts as a restart, and the
# take-off sound stays quiet rather than playing after one.
RSTS_PATH = "/proc/device-tree/chosen/bootloader/rsts"
RSTS_HADPOR = 0x1000
RSTS_RESET_BITS = 0x0FFF


def boot_info():
    """This boot, for the panel: its id, whether the power came on (as opposed
    to a reboot or a watchdog reset), and how long ago. The panel plays its
    take-off sound once, only after a power-on (#81)."""
    info = {"id": None, "powerOn": False, "uptimeS": None}
    with contextlib.suppress(OSError, ValueError):
        with open("/proc/sys/kernel/random/boot_id") as f:
            info["id"] = f.read().strip()
    with contextlib.suppress(OSError, ValueError):
        with open("/proc/uptime") as f:
            info["uptimeS"] = int(float(f.read().split()[0]))
    with contextlib.suppress(OSError, ValueError):
        with open(RSTS_PATH, "rb") as f:
            rsts = int.from_bytes(f.read()[:4], "big")
            info["powerOn"] = bool(rsts & RSTS_HADPOR) and not rsts & RSTS_RESET_BITS
    return info


def actual_airport():
    """Whatever the web app is actually rendering, from its own config."""
    try:
        with open(CONFIG_JSON) as f:
            return (json.load(f) or {}).get("airport")
    except Exception:
        return None


def lan_addresses():
    """Addresses a phone could actually reach the setup page on."""
    out = []
    try:
        import subprocess
        p = subprocess.run(["/usr/bin/hostname", "-I"], capture_output=True, timeout=5)
        out = [a for a in p.stdout.decode().split()
               if ":" not in a and not a.startswith("127.")]
    except Exception:
        pass
    return out


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    """A client that leaves mid-answer is not an error (#78, 2026-10-23).

    socketserver printed a traceback of some 29 journal lines for each
    BrokenPipeError: a visitor closing the page, or the kiosk restarting,
    while an answer was still going out. Anything else is reported as before.
    """
    def handle_error(self, request, client_address):
        if isinstance(sys.exc_info()[1], (BrokenPipeError, ConnectionResetError)):
            return
        super().handle_error(request, client_address)


if __name__ == "__main__":
    threading.Thread(target=_onboard_probe, daemon=True).start()     # so the first hello has one
    threading.Thread(
        target=lambda: Server(ONBOARD_LISTEN, OnboardHandler).serve_forever(),
        daemon=True,
    ).start()
    Server(LISTEN, Handler).serve_forever()
