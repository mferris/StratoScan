#!/usr/bin/env python3
"""
Local-only (127.0.0.1) endpoint that powers the kiosk display back on.

The screensaver (deploy/stratoscan-screensaver.service) uses swayidle +
wlopm to genuinely power the panel off when idle -- the only real "off"
available, since this Pi exposes no backlight control. Touch wakes it,
because touch is ordinary compositor input. An *alert*, though, happens
inside the browser, which has no way to reach the compositor. This is that
way: index.html POSTs /wake when an alert fires and "Alerts wake the
screen" is on (see wakeScreenForAlert), and lighttpd proxies it here
(95-stratoscan-wake.conf).

Runs as a --user service, unlike the other stores here: it needs the
session's WAYLAND_DISPLAY to talk to the compositor at all, which a
DynamicUser system service cannot have.

POST /wake       -> powers the output on; 204 on success.
POST /wake/alive -> the radar reporting that it just painted a frame. See
                    the watchdog below for why anything cares.

After waking we also restart the screensaver unit. swayidle fires its
`timeout` action once per idle period, so without this the display would
stay on indefinitely after an alert -- there is no further input to trigger
`resume` and re-arm it. Restarting resets the countdown, so the screen
blanks again IDLE_MINUTES after the alert, which is the behavior you'd
expect.
"""
import glob
import http.server
import json
import os
import re
import subprocess
import threading
import time
import urllib.parse

LISTEN = ("127.0.0.1", 8084)
SCREENSAVER_UNIT = "stratoscan-screensaver.service"
KIOSK_UNIT = "stratoscan-kiosk.service"
# One real wake per this many seconds. The endpoint is reachable from the
# public internet via Funnel (though funnel-gateway.py refuses it there),
# and a burst of alerts shouldn't mean a burst of unit restarts.
MIN_INTERVAL_S = 10
_last_wake = 0.0

# ---- Frozen-display watchdog ------------------------------------------
# Chromium's GPU context can die under the kiosk and not come back: the
# renderer keeps running -- timers still fire, fetches still succeed, the
# page is alive by every internal measure -- but nothing is ever painted
# again. The panel keeps showing whatever frame was up when it happened.
# Seen on this device: the GPU command buffer failed to allocate, logged the
# same error 345,000 times over 50 minutes, and the radar sat frozen with
# stale traffic on screen while the receiver underneath was perfectly
# healthy. Only someone walking up to it noticed.
#
# So the browser reports that it is still *painting*, which is the thing that
# actually failed, and cannot be inferred from outside: index.html posts here
# from inside its render loop, after a frame is genuinely drawn.
#
# The display being powered off is NOT a fault. The screensaver blanks the
# panel, and a hidden page legitimately stops receiving animation frames --
# so the heartbeat stops too, and treating that as a freeze would reboot the
# radar every night. wlopm reports the real power state, and the watchdog
# only acts while the panel is on.
FROZEN_AFTER_S = 150      # ~7 missed heartbeats; long enough to rule out a slow frame
WATCHDOG_PERIOD_S = 30
GRACE_AFTER_RESTART_S = 120   # Chromium and the map take a while to first paint
MIN_RESTART_INTERVAL_S = 15 * 60   # a page broken in a way a restart cannot fix must not spin
_last_beat = 0.0          # monotonic; 0 until the first frame is reported
_last_restart = 0.0
_started_at = time.monotonic()

# A browser restart cannot fix a fault below the browser (a hung compositor, a
# wedged GPU driver) -- this used to restart the kiosk every 15 minutes
# forever. The count of restarts that brought no frame back is left where the
# root watchdog (net-watchdog.py, which can reboot) reads it; a painted frame
# clears it. In the runtime dir, so a reboot starts the count over.
STUCK_FILE = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"),
                          "stratoscan-kiosk-stuck")
_unrecovered_restarts = 0


def _record_stuck(n):
    try:
        if n:
            with open(STUCK_FILE, "w") as f:
                f.write(str(n))
        elif os.path.exists(STUCK_FILE):
            os.unlink(STUCK_FILE)
    except OSError:
        pass


def _display_is_on():
    """True only if we can positively confirm the panel is powered on.

    Anything unclear -- wlopm missing, no Wayland socket, unparseable output
    -- counts as "not on", so an uncertain watchdog stays its hand rather
    than restarting the kiosk on a bad reading.
    """
    _ensure_wayland()
    try:
        out = subprocess.run(["wlopm"], capture_output=True, text=True,
                             timeout=5).stdout
    except Exception:
        return False
    return any(line.strip().endswith(" on") for line in out.splitlines())


def _watchdog():
    global _last_restart, _unrecovered_restarts
    while True:
        time.sleep(WATCHDOG_PERIOD_S)
        try:
            now = time.monotonic()
            # Nothing has been heard since this service itself started: that
            # is a cold boot, not a freeze. The grace window covers Chromium
            # starting up; after it, silence is a real fault and is treated
            # as one -- a kiosk that never painted at all is just as broken
            # as one that stopped.
            reference = _last_beat or _started_at
            if now - reference < FROZEN_AFTER_S:
                continue
            if not _last_beat and now - _started_at < GRACE_AFTER_RESTART_S:
                continue
            if now - _last_restart < MIN_RESTART_INTERVAL_S:
                continue
            if not _display_is_on():
                continue   # blanked by the screensaver; no frames expected
            _last_restart = now
            # A restart that did not bring a frame back is one we already
            # did, still unrecovered -- only reachable if there was a restart
            # before and no beat since.
            _unrecovered_restarts += 1
            _record_stuck(_unrecovered_restarts)
            silent_for = int(now - reference)
            print(f"watchdog: display on but no frame painted for {silent_for}s"
                  f" -- restarting {KIOSK_UNIT}"
                  f" (attempt {_unrecovered_restarts} without recovery)", flush=True)
            subprocess.run(["systemctl", "--user", "restart", KIOSK_UNIT],
                           timeout=60, check=False)
        except Exception as e:
            # A watchdog that dies is worse than one that misses a cycle.
            print(f"watchdog: cycle failed ({type(e).__name__})", flush=True)


def _ensure_wayland():
    """Point wlopm at the compositor even when the session had not published
    WAYLAND_DISPLAY when this service started. After a fresh boot the listener
    can start first, and then every wlopm call failed ("WAYLAND_DISPLAY is not
    set"): alerts could not light the panel, and the SCREEN button could not
    turn it on (seen on RDU 2026-10-11, after a day of restarts)."""
    if os.environ.get("WAYLAND_DISPLAY"):
        return
    rd = os.environ.get("XDG_RUNTIME_DIR") or "/run/user/%d" % os.getuid()
    socks = sorted(p for p in glob.glob(os.path.join(rd, "wayland-[0-9]*")) if not p.endswith(".lock"))
    if socks:
        os.environ["WAYLAND_DISPLAY"] = os.path.basename(socks[0])


def _panel_state():
    """'on', 'off', or '?': what wlopm says the output is doing."""
    _ensure_wayland()
    try:
        out = subprocess.run(["wlopm"], capture_output=True, text=True, timeout=5).stdout
        return out.split()[1] if len(out.split()) >= 2 else "?"
    except Exception:
        return "?"


# Wakes the page asks for on an alert. The screensaver keeps a panel lit by
# one of these for ALERT_HOLD_S (stratoscan-screensaver.service) unless
# someone touches it; any other wake (an update about to check its paint)
# gets the full idle time.
ALERT_WAKES = ("nearby", "rare", "emergency")
ALERT_FLAG = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "stratoscan-alert-wake")
# Written when the page reports its splash painted; boot-cover.py watches it.
PAGE_PAINTED_FLAG = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "stratoscan-page-painted")


# The alert hold (2026-10-11). An alert lights a dark panel for ALERT_HOLD_S
# and this listener puts it out again itself, unless someone touches the
# screen first (the page reports touches on /wake/touch). The screensaver's
# own flag-based 120 s timeout was meant to do this, and did in every test,
# but on real alerts overnight the panel always stayed lit the full 20
# minutes; so the hold no longer depends on it. Its 20-minute idle and its
# touch-to-wake are unchanged.
ALERT_HOLD_S = 120
HOLD_CHECK_S = 5
_hold_until = 0.0          # monotonic; 0 = no alert hold in force


def _hold_tick(now=None):
    """Put the panel out if an alert hold has run its course. True if it did."""
    global _hold_until
    _ensure_wayland()
    now = time.monotonic() if now is None else now
    if not _hold_until or now < _hold_until:
        return False
    _hold_until = 0.0
    # The hold is over, whoever put the panel out: the screensaver's backstop
    # for it must not fire again on the dark panel (it did, logging every
    # alert's off twice, 2026-10-17).
    try:
        os.unlink(ALERT_FLAG)
    except OSError:
        pass
    if _panel_state() != "on":
        return False
    subprocess.run(["wlopm", "--off", "*"], timeout=5, check=False)
    subprocess.run(["logger", "-t", "stratoscan-screen", "off-after-alert"], timeout=5, check=False)
    return True


def _hold_loop():
    n = 0
    while True:
        time.sleep(HOLD_CHECK_S)
        n += 1
        try:
            _hold_tick()
        except Exception:
            pass               # a failed check must never take the listener down
        if n % (IDLE_CHECK_S // HOLD_CHECK_S) == 0:
            try:
                _idle_tick()
            except Exception:
                pass


# The idle rule (2026-10-17). The screensaver's 20-minute timer counts from
# the desktop's last "activity", and the desktop calls a sound activity: on
# RDU every alert chime made it active a second before its audio stream
# opened, so on a morning of alerts the countdown kept starting again and a
# lit panel stayed lit. Like the alert hold, the rule now lives here: the
# panel goes out IDLE_MINUTES after the later of its last real input
# (LAST_INPUT, noted below and by the page's touch reports) and the moment it
# was last lit, by a touch, a wake or anything else. The screensaver keeps
# touch-to-wake, and its own timer as a backstop.
#
# Both times are on the monotonic clock. A radar can boot with its clock far
# behind (a long power cut with no RTC cell) and then jump forward when NTP
# answers, which on the wall clock made a panel lit a minute ago look idle
# for hours. Every real input passes through this process (the input watcher
# and the page's touch reports both call _note_input), so it is timed here
# too; LAST_INPUT stays for screen-resume.sh.
IDLE_CHECK_S = 30
_lit_at = time.monotonic()     # lit when the listener starts: a boot, or a restart
_seen_on = True
_input_at = None               # monotonic time of the last real input, if any


def _idle_s():
    """IDLE_MINUTES, in seconds, from the screensaver unit, where it is set."""
    try:
        out = subprocess.run(["systemctl", "--user", "show", "-p", "Environment", SCREENSAVER_UNIT],
                             capture_output=True, text=True, timeout=10).stdout
        m = re.search(r"\bIDLE_MINUTES=(\d+)\b", out or "")
        if m and int(m.group(1)) > 0:
            return 60 * int(m.group(1))
    except Exception:
        pass
    return 20 * 60


def _note_lit(now=None):
    """The panel was lit just now: its idle time starts again."""
    global _lit_at, _seen_on
    _lit_at = time.monotonic() if now is None else now
    _seen_on = True


def _idle_tick(now=None, idle_s=None):
    """Put the panel out once it has gone IDLE_MINUTES untouched. True if it did."""
    global _seen_on
    if _mode == "on":
        return False
    _ensure_wayland()
    now = time.monotonic() if now is None else now
    if _panel_state() != "on":
        _seen_on = False
        return False
    if not _seen_on:               # lit since the last look, by something that didn't say
        _note_lit(now)
        return False
    last = _lit_at if _input_at is None else max(_input_at, _lit_at)
    if now - last < (idle_s or _idle_s()):
        return False
    subprocess.run(["wlopm", "--off", "*"], timeout=5, check=False)
    subprocess.run(["logger", "-t", "stratoscan-screen", "off-idle"], timeout=5, check=False)
    _seen_on = False
    return True


# The screen's mode (2026-10-11), set by the radar page from the owner's
# settings and re-sent every few minutes, so a restart of either side
# settles within one. The page works out quiet hours; this only acts:
#   sleep   the screensaver runs: dark after 20 minutes untouched, alerts
#           light it for ALERT_HOLD_S (the default, as before)
#   on      always on: the screensaver is stopped and the panel kept lit
#   alerts  quiet hours, alerts light it: dark from the moment quiet hours
#           begin, then as `sleep`
#   dark    quiet hours, dark and silent: dark from the start of quiet
#           hours; the page sends no alert wakes; a touch still wakes it and
#           the 20-minute idle puts it out again
SCREEN_MODES = ("sleep", "on", "alerts", "dark")
_mode = "sleep"


def set_mode(mode):
    """Apply a screen mode. Returns what changed, for the journal."""
    global _mode, _hold_until
    if mode not in SCREEN_MODES:
        raise ValueError(mode)
    before, _mode = _mode, mode
    if mode == "on":
        _hold_until = 0.0
        subprocess.run(["systemctl", "--user", "stop", SCREENSAVER_UNIT], timeout=10, check=False)
        if _panel_state() != "on":
            subprocess.run(["logger", "-t", "stratoscan-screen", "on-always"], timeout=5, check=False)
        subprocess.run(["wlopm", "--on", "*"], timeout=5, check=False)
        return f"{before} -> on" if before != mode else ""
    # every other mode runs the screensaver
    if before == "on":
        _note_lit()            # a fresh idle time, as starting the screensaver gives
    if _unit_state(SCREENSAVER_UNIT) != "active":
        subprocess.run(["systemctl", "--user", "start", SCREENSAVER_UNIT], timeout=10, check=False)
    if mode in ("alerts", "dark") and before != mode:
        _hold_until = 0.0
        if _panel_state() == "on":
            subprocess.run(["wlopm", "--off", "*"], timeout=5, check=False)
            subprocess.run(["logger", "-t", "stratoscan-screen", "off-quiet"], timeout=5, check=False)
    return f"{before} -> {mode}" if before != mode else ""


def _unit_state(unit):
    try:
        return subprocess.run(["systemctl", "--user", "is-active", unit], capture_output=True,
                              text=True, timeout=10).stdout.strip()
    except Exception:
        return "unknown"


def _wake(alert=False):
    if alert:
        with open(ALERT_FLAG, "w"):
            pass
    else:
        try:
            os.unlink(ALERT_FLAG)
        except OSError:
            pass
    if _panel_state() != "on":
        subprocess.run(["logger", "-t", "stratoscan-screen", "on-alert" if alert else "on-wake"],
                       timeout=5, check=False)
    subprocess.run(["wlopm", "--on", "*"], timeout=5, check=False)
    _note_lit()
    global _hold_until
    if _mode == "on":
        _hold_until = 0.0        # always on: nothing to hold, and no screensaver to restart
        return
    _hold_until = time.monotonic() + ALERT_HOLD_S if alert else 0.0
    subprocess.run(
        ["systemctl", "--user", "restart", SCREENSAVER_UNIT], timeout=10, check=False
    )


def screen_button():
    """The control arc's SCREEN button (deploy/controls.py): the panel off if it
    is on, on if it is off. Returns the panel's new state."""
    global _hold_until
    _hold_until = 0.0
    try:
        os.unlink(ALERT_FLAG)
    except OSError:
        pass
    if _panel_state() == "on":
        subprocess.run(["wlopm", "--off", "*"], timeout=5, check=False)
        subprocess.run(["logger", "-t", "stratoscan-screen", "off-button"], timeout=5, check=False)
        return "off"
    subprocess.run(["logger", "-t", "stratoscan-screen", "on-button"], timeout=5, check=False)
    subprocess.run(["wlopm", "--on", "*"], timeout=5, check=False)
    _note_lit()
    if _mode != "on":
        # a fresh idle time from now, as a touch would give
        subprocess.run(["systemctl", "--user", "restart", SCREENSAVER_UNIT], timeout=10, check=False)
    return "on"


# ---- The storm layer's fallbacks (#145, 2026-12-17) -------------------------
# A radar stayed on the Iowa Mesonet's stand-in while NOAA's weather service
# was answering, and nothing outside the browser console could say why it
# had fallen back or whether NOAA had been asked again. The page now sends
# its storm layer's state with each paint heartbeat (index.html,
# stormReport): which source draws, how many fallbacks and returns since it
# loaded, and the last fallback's reason, time, NOAA's last refusal and the
# NOAA tiles asked for before it. Kept here in the runtime directory (memory,
# never the card) for heartbeat.py's health report, and each new fallback or
# return is one journal line -- at most a couple an hour, against the ~60 KB a
# chatty line costs a day.
#
# The fallback's age comes from the page's own clock ('ago'), kept here as
# the system's monotonic time of the fallback, which heartbeat.py (another
# process, same clock) reads back: the wall-clock 'at' is wrong by the whole
# step if the clock is stepped after a fallback, the very case to diagnose.
STORM_FILE = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "stratoscan-storm.json")
STORM_SOURCES = ("noaa", "iem", "off")
STORM_WHYS = ("silent", "refused")
_storm = {}


def _storm_int(v, hi):
    # ASCII digits only: str.isdigit() also takes digits like "²", which int() refuses.
    return int(v) if re.fullmatch(r"[0-9]{1,12}", v) and int(v) <= hi else None


def _note_storm(query, path=None):
    """Keep what the page said about its storm layer; log what changed.

    Anything that does not parse is left out rather than trusted: the
    listener is local-only, but a heartbeat is no reason to write junk."""
    global _storm
    q = urllib.parse.parse_qs(query or "")
    one = lambda k: q.get(k, [""])[0]
    source = one("storm")
    if source not in STORM_SOURCES:
        return
    falls, backs = _storm_int(one("falls"), 10 ** 6), _storm_int(one("backs"), 10 ** 6)
    if falls is None or backs is None:
        return
    state = {"source": source, "fallbacks": falls, "returns": backs}
    if falls:
        at = _storm_int(one("at"), 10 ** 11)
        err = one("err")
        state["last_why"] = one("why") if one("why") in STORM_WHYS else "?"
        state["last_fallback_at"] = at
        # [0-9], not \d: \d also takes digits like "²" (see _storm_int).
        state["last_error"] = err if re.fullmatch(r"(http[0-9]{3}|fetch|other)?", err) else "?"
        state["last_asked"] = _storm_int(one("asked"), 10 ** 6)
    # 'ago' moves on every beat; the rest is what changes the record.
    before = _storm
    if state == {k: v for k, v in before.items() if k != "last_fallback_mono"}:
        return
    if falls:
        # The same fallback as before keeps its time; a new one, or the first
        # beat after the listener starts, takes it from the page's 'ago'.
        same_fall = (before.get("fallbacks") == falls
                     and before.get("last_fallback_at") == state["last_fallback_at"])
        ago = _storm_int(one("ago"), 10 ** 9)
        state["last_fallback_mono"] = (before.get("last_fallback_mono") if same_fall else
                                       round(time.monotonic() - ago) if ago is not None else None)
    _storm = state
    # Nothing is logged on the first beat after the listener starts: the page
    # may be reporting a fallback already logged by the listener before it.
    # A fallback is new when its count or its time changes, so a reloaded page
    # whose first beat seen already has as many fallbacks as the old one's is
    # still logged; a reload's counts back at nought are neither a fallback
    # nor a return.
    if before and falls and (falls != before.get("fallbacks")
                             or state["last_fallback_at"] != before.get("last_fallback_at")):
        why = state["last_why"] if state["last_why"] != "?" else "failed (?)"
        err = f" ({state['last_error']})" if state["last_error"] else ""
        asked = f", {state['last_asked']} NOAA tiles asked" if state["last_asked"] is not None else ""
        print(f"storm: NOAA {why}{err}{asked}, the Iowa Mesonet stands in"
              f" (fallback {falls} since the page loaded)", flush=True)
    same_page = before and falls >= before.get("fallbacks", 0) and backs >= before.get("returns", 0)
    if same_page and backs > before.get("returns", 0):
        print(f"storm: NOAA is back (return {backs} since the page loaded)", flush=True)
    try:
        tmp = (path or STORM_FILE) + ".tmp"
        with open(tmp, "w") as f:
            json.dump(state, f)
        os.replace(tmp, path or STORM_FILE)
    except OSError:
        pass   # a missing record costs a diagnosis, never the heartbeat


# The shm guard asks for a page reload by creating this file. A reload frees
# roughly half the shared memory Chromium accumulates per document (measured:
# 151MB -> 72MB) without restarting the browser, so it is the cheap first move
# before a restart -- no black screen, no risk of coming back windowed.
#
# It is a FILE rather than an HTTP call so nothing new listens on the network:
# only a local process running as this user can request a reload, and the flag
# is delivered on the heartbeat the page already sends every 20 seconds.
# The updater watches this file to decide whether a new build actually
# renders. It is touched on every heartbeat, so its mtime is "the display
# painted a frame at least this recently" -- the same signal the frozen-display
# watchdog uses, reused so an update that blanks the screen is caught by the
# thing already watching the screen.
# In the USER's runtime directory, not /run/stratoscan. That one is setupd's
# RuntimeDirectory= (root:scsetup, 0750) and systemd recreates it with those
# owners every time setupd restarts -- so a stamp written there stopped being
# writable the moment the root helper was restarted, and this service, which
# runs as the desktop user, silently could not write it again.
#
# The cost of that was not a missing file. ota.py reads this to decide whether
# a new build renders, so a stamp that cannot be written makes every update
# look like it failed to paint, and roll back a build that was fine.
PAINT_STAMP = os.environ.get(
    "STRATOSCAN_PAINT_STAMP",
    os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"),
                 "stratoscan-painted"))


def _mark_painted():
    try:
        os.makedirs(os.path.dirname(PAINT_STAMP), exist_ok=True)
        with open(PAINT_STAMP, "w") as f:
            f.write(str(time.time()))
    except OSError:
        pass   # a missing stamp costs a rollback, never a crash


RELOAD_REQUEST = os.path.join(
    os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "stratoscan-reload-request")


def _take_reload_request():
    """True at most once per request file: the flag is consumed, not polled.

    Removed before answering rather than after, so a page that reloads and
    never comes back cannot leave a request that reloads its replacement too.
    """
    try:
        os.unlink(RELOAD_REQUEST)
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return False


class Handler(http.server.BaseHTTPRequestHandler):
    # A client that connects and then sends nothing (or reads nothing) held a
    # thread for good; now the socket gives up after this many seconds
    # (security review 2026-10-04, item 7).
    timeout = 30
    def version_string(self):
        return "StratoScan"

    def do_POST(self):
        global _last_wake, _last_beat, _unrecovered_restarts
        # funnel-gateway.py marks everything from the public tunnel. Only the
        # radar itself may wake its screen (96-stratoscan-wake.conf trusts
        # 127.0.0.1, which is also the gateway), so a marked request is
        # refused here too (security review 2026-11-03, SR-01).
        if self.headers.get("X-FR-Public") is not None:
            self.send_error(404)
            return
        _ensure_wayland()
        path = self.path.split("?", 1)[0].rstrip("/")
        if path == "/wake/alive":
            if not _last_beat:
                # Logged once per start: proof in the journal that the kiosk
                # really is reporting frames, which is the difference between
                # a watchdog that catches a freeze and one that restarts a
                # perfectly healthy radar every fifteen minutes forever.
                print("watchdog: first painted frame reported "
                      f"{time.monotonic() - _started_at:.0f}s after start",
                      flush=True)
            _last_beat = time.monotonic()
            _mark_painted()
            if "?" in self.path:
                # The storm layer's state (#145). Guarded: a fault here must
                # never keep the shm guard's reload from this beat's answer.
                try:
                    _note_storm(self.path.split("?", 1)[1])
                except Exception:
                    pass
            if _unrecovered_restarts:
                _unrecovered_restarts = 0
                _record_stuck(0)
            if _take_reload_request():
                print("reload: instructing the page to reload", flush=True)
                body = b'{"reload":1}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(204)
            self.end_headers()
            return
        if path == "/wake/mode":
            q = urllib.parse.parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")
            mode = q.get("m", [""])[0]
            if mode not in SCREEN_MODES:
                self.send_error(400)
                return
            try:
                changed = set_mode(mode)
                if changed:
                    print(f"screen mode: {changed}", flush=True)
            except Exception:
                pass
            self.send_response(204)
            self.end_headers()
            return
        if path == "/wake/painted":
            # The page's splash is on screen: the boot cover (boot-cover.py),
            # which shows the same picture above everything, can go.
            try:
                with open(PAGE_PAINTED_FLAG, "w") as f:
                    f.write(str(time.time()))
            except OSError:
                pass
            self.send_response(204)
            self.end_headers()
            return
        if path == "/wake/touch":
            # Someone touched the screen: an alert hold gives way to the
            # ordinary idle time.
            global _hold_until
            _hold_until = 0.0
            _note_input()               # real input, for the idle rule and the screensaver
            try:
                os.unlink(ALERT_FLAG)   # the screensaver's own alert rule gives way too
            except OSError:
                pass
            # In "always on" no screensaver runs to wake the panel on a touch,
            # so a panel switched off by the SCREEN button is woken here.
            if _mode == "on" and _panel_state() == "off":
                subprocess.run(["logger", "-t", "stratoscan-screen", "on-touch"], timeout=5, check=False)
                subprocess.run(["wlopm", "--on", "*"], timeout=5, check=False)
            self.send_response(204)
            self.end_headers()
            return
        if path in ("/wake/button", "/wake/state"):
            # The control arc: its button, and what the status lamp dims by.
            panel = screen_button() if path == "/wake/button" else _panel_state()
            body = json.dumps({"panel": panel, "mode": _mode}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path != "/wake":
            self.send_error(404)
            return
        now = time.monotonic()
        # Why it was asked, for the journal: the page names the alert. Only
        # a short word of known characters is kept; anything else is "?".
        why = urllib.parse.parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "").get("why", ["?"])[0]
        why = why if re.fullmatch(r"[a-z:_-]{1,24}", why) else "?"
        if now - _last_wake >= MIN_INTERVAL_S:
            _last_wake = now
            try:
                state = _panel_state()
                alert = why.startswith(ALERT_WAKES)
                if alert and state == "on":
                    # Already lit: an alert does not buy the panel more time
                    # (the owner's ask, 2026-10-10), or a busy sky keeps it on.
                    # Not logged: it is most alerts, and nothing happens.
                    pass
                else:
                    print(f"wake: {why} (panel was {state}"
                          f"{'; lit for the alert hold' if alert else ''})", flush=True)
                    _wake(alert)
            except Exception:
                pass  # a failed wake must never take the listener down
        self.send_response(204)
        self.end_headers()

    def log_message(self, *args):
        pass  # systemd journal already timestamps; this would just be noise


# ---- real input, for the screensaver (2026-10-16) --------------------------
# The desktop reports "activity" for a touch, and also whenever an application
# keeps the screen awake -- Chromium does for as long as the page plays a
# sound -- and swayidle cannot tell the two apart, so every alert chime woke
# the dark panel for 20 minutes, all night. screen-resume.sh can tell: this
# notes each real input (a touch, a key, a button, the dials' virtual
# keyboard) in LAST_INPUT, and the screensaver lights the panel only for one.
LAST_INPUT = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "stratoscan-last-input")
INPUT_RESCAN_S = 30          # new devices (a reconnected touchscreen, the dials) are found this often
EV_KEY, EV_REL, EV_ABS = 1, 2, 3


def _is_input(ev_type):
    """A person did something: a key or button, a pointer move, a touch.
    Not a switch event (the HDMI jacks' plugged/unplugged), a sync or misc."""
    return ev_type in (EV_KEY, EV_REL, EV_ABS)


_input_file_lock = threading.Lock()   # a touch noted mustn't be dated back by _note_watching


def _note_input(path=None, now=None):
    global _input_at
    _input_at = time.monotonic() if now is None else now
    path = path or LAST_INPUT
    with _input_file_lock:
        try:
            with open(path, "a"):
                pass
            os.utime(path, None)
        except OSError:
            pass


def _note_watching(path=None):
    """Tell screen-resume.sh that input is being watched, before anyone has
    touched anything: LAST_INPUT, dated 1970, unless it is there already.

    A boot empties XDG_RUNTIME_DIR, and with no LAST_INPUT the script wakes
    the panel for any activity. So after RDU's weekly restart (2026-10-26),
    with nobody home to touch it, the quiet chimes that don't light the
    panel by design (a take-off or landing at the airport, an aircraft
    first seen here) lit it for 20 minutes each. Only a listener
    that can read a device able to report input says so; one that can read
    nothing leaves the file missing, and activity still wakes the panel."""
    path = path or LAST_INPUT
    with _input_file_lock:
        if os.path.exists(path):
            return
        try:
            with open(path, "a"):
                pass
            os.utime(path, (0, 0))
        except OSError:
            pass


def _reports_input(d):
    """The device can report real input (a touchscreen, keys, the dials),
    not only switches like an HDMI jack."""
    try:
        return any(_is_input(t) for t in d.capabilities())
    except OSError:
        return False


def _input_watch(evdev=None, rounds=None):
    """Note real input from every input device, found again every
    INPUT_RESCAN_S. Without python3-evdev or readable devices nothing is ever
    noted, and the screensaver wakes on any activity, as before."""
    import select
    if evdev is None:
        try:
            import evdev
        except ImportError:
            return
    devices = {}                 # fd -> device
    last_scan = last_note = 0.0
    while rounds is None or rounds > 0:
        if rounds is not None:
            rounds -= 1
        now = time.time()
        if now - last_scan >= INPUT_RESCAN_S:
            last_scan = now
            known = {d.path for d in devices.values()}
            for path in evdev.list_devices():
                if path in known:
                    continue
                try:
                    d = evdev.InputDevice(path)
                except OSError:
                    continue
                devices[d.fd] = d
                if _reports_input(d):
                    _note_watching()
        if not devices:
            time.sleep(INPUT_RESCAN_S if rounds is None else 0)
            continue
        try:
            ready, _, _ = select.select(list(devices), [], [], 5)
        except (OSError, ValueError):
            ready = []
        for fd in ready:
            d = devices.get(fd)
            try:
                for e in d.read():
                    if _is_input(e.type):
                        if time.time() - last_note >= 1:
                            _note_input()
                            last_note = time.time()
                        break
            except OSError:              # unplugged: found again when it comes back
                devices.pop(fd, None)
                try:
                    d.close()
                except OSError:
                    pass


if __name__ == "__main__":
    # A fresh process has restarted nothing yet, so any count on disk is a
    # previous instance's. Left in place it could never be cleared -- a
    # painted frame only clears the file when the in-memory count is non-zero
    # -- and net-watchdog would eventually reboot a healthy unit over it.
    _record_stuck(0)
    threading.Thread(target=_watchdog, daemon=True).start()
    threading.Thread(target=_hold_loop, daemon=True).start()
    threading.Thread(target=_input_watch, daemon=True).start()
    http.server.ThreadingHTTPServer(LISTEN, Handler).serve_forever()
