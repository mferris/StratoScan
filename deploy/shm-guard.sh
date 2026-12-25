#!/bin/sh
# Keeps the kiosk healthy without anyone watching it. Three jobs, in order of
# how badly they fail if left alone:
#
#   1. Repair a WINDOWED browser. Chromium restarted while the panel is
#      blanked comes up with a tab bar, an address bar and the desktop behind
#      it, even with --kiosk on its command line -- it cannot take an output
#      that is off and never retries. This is checked every run and repaired,
#      because it is the failure a recipient would just live with.
#   2. Bound Chromium's shared-memory leak (~200 MB/h of rendering on this
#      hardware) before /dev/shm fills and the display freezes on a stale
#      frame. Reload first, restart only if that is not enough.
#   3. Do the nightly reset, when called with SHMGUARD_FORCE=1.
#
# Runs as a user unit, like the kiosk it manages.
set -eu

STATE="${STATE_DIRECTORY:-$HOME/.local/state/stratoscan-shmguard}"
RELOAD_STAMP="$STATE/last-reload"
RESTART_STAMP="$STATE/last-restart"

# A reload frees memory only while there is not much of it: measured, it
# recovered 52% at 151MB and 36% at 124MB, but 0% at 1010MB and 0% at 1404MB.
# So reload EARLY, where it still works, rather than as a last resort. These
# were 900/1500 and reloads were consistently useless by the time they fired.
# A RELOAD CANNOT BE DELIVERED WHILE THE PANEL IS BLANKED. The instruction
# rides the paint heartbeat, and reportPainted() is driven by
# requestAnimationFrame -- with no compositing there are no frames, so the
# page never posts /wake/alive and never collects the flag. Measured: five
# panel-off attempts freed 0MB each and the listener logged no delivery at
# all, while the one panel-on attempt freed 597MB of 700MB.
#
# So with the panel off there is no point asking: restart instead, which is
# invisible anyway precisely because the panel is off.
#
# On a Pi with 4 GB the place for shared memory holds 2 GB, not 4, and there is
# about 1.6 GB spare in all, so each mark is lower. Healthy is far below them:
# 63 MB at most on an 8 GB radar in the two weeks to 2026-12-25.
MEMINFO="${SHMGUARD_MEMINFO:-/proc/meminfo}"
total_mb=$(awk '/^MemTotal:/ {print int($2 / 1024)}' "$MEMINFO" 2>/dev/null || echo 0)
if [ "${total_mb:-0}" -gt 0 ] && [ "$total_mb" -lt 6000 ]; then
    on_mb=400; idle_mb=350; most_mb=800
else
    on_mb=700; idle_mb=600; most_mb=1400           # failures start ~2100MB
fi
RELOAD_ON_MB="${SHMGUARD_RELOAD_ON_MB:-$on_mb}"          # panel on: cheap, and it works
RESTART_IDLE_MB="${SHMGUARD_RESTART_IDLE_MB:-$idle_mb}"  # panel off: just restart, nobody sees it
RESTART_MB="${SHMGUARD_RESTART_MB:-$most_mb}"            # last resort
RELOAD_MIN_S="${SHMGUARD_RELOAD_MIN_S:-600}"
RESTART_MIN_S="${SHMGUARD_RESTART_MIN_S:-1800}"
RESTART_SETTLE_S="${SHMGUARD_RESTART_SETTLE_S:-25}"
# Mean brightness of the top-left corner. Measured on this panel: 0.0
# fullscreen, 231.7 windowed. Anything near the middle means something
# unexpected is on screen, so treat it as broken and repair it.
FULLSCREEN_MAX="${SHMGUARD_FULLSCREEN_MAX:-60}"
FORCE="${SHMGUARD_FORCE:-0}"
RELOAD_REQUEST="${XDG_RUNTIME_DIR:-/tmp}/stratoscan-reload-request"

mkdir -p "$STATE"

# Never act on a kiosk that is not running: restarting a stopped or failed
# unit turns an unrelated problem into a restart loop.
if [ "$(systemctl --user is-active stratoscan-kiosk.service)" != "active" ]; then
    echo "<5>shm-guard: kiosk not active, nothing to do"; exit 0
fi

WD=$(basename "$(ls "$XDG_RUNTIME_DIR"/wayland-*[0-9] 2>/dev/null | head -1)" 2>/dev/null || true)
panel="unknown"
if [ -n "${WD:-}" ]; then
    panel=$(WAYLAND_DISPLAY="$WD" timeout 10 wlopm 2>/dev/null | awk '/HDMI/ {print $2}' || echo unknown)
    [ -n "$panel" ] || panel="unknown"
fi

measure() {
    df_mb=$(df -m /dev/shm 2>/dev/null | awk 'NR==2 {print $3}' || echo 0)
    # Both /dev/shm usage AND the renderers' mappings, acting on whichever is
    # larger. They diverge: /etc/chromium.d/dev-shm adds --disable-dev-shm-usage
    # when /dev/shm has under 3.8GB free at launch, so after one bad day
    # Chromium moves its backing to /tmp and the df number stops tracking.
    # On a Pi with 4 GB, /dev/shm never has that much, so it is always /tmp
    # there: its files (".org.chromium.Chromium.XXXXXX") count too.
    map_mb=$(python3 - <<'PY' 2>/dev/null || echo 0
import os
PROC = os.environ.get("SHMGUARD_PROC", "/proc")
tot = 0
for pid in os.listdir(PROC):
    if not pid.isdigit():
        continue
    try:
        cmd = open(f"{PROC}/{pid}/cmdline", "rb").read().decode("utf-8", "replace")
    except OSError:
        continue
    # Chromium rewrites argv into one space-separated string with a single
    # trailing NUL, so splitting on NULs alone finds no --type= at all.
    if "chromium" not in cmd or "--type=renderer" not in cmd.replace(chr(0), " "):
        continue
    try:
        for line in open(f"{PROC}/{pid}/maps"):
            f = line.split(None, 5)
            if len(f) < 6 or not any(k in f[5] for k in ("/dev/shm", "memfd:", "org.chromium.")):
                continue
            a, b = f[0].split("-")
            tot += int(b, 16) - int(a, 16)
    except OSError:
        continue
print(tot // 1048576)
PY
)
    [ -n "$df_mb" ] || df_mb=0
    [ -n "$map_mb" ] || map_mb=0
    mb="$df_mb"; [ "$map_mb" -gt "$mb" ] && mb="$map_mb"
    # Explicit success: under `set -e` the AND-OR list above is the last
    # command in this function, so whenever map_mb is not the larger one the
    # function returns non-zero and takes the whole script down with it,
    # silently, before a single threshold is evaluated.
    return 0
}

# Mean brightness of the top-left corner of the actual screen. -1 if it
# cannot be read, which is treated as "do not judge".
screen_topleft() {
    [ -n "${WD:-}" ] || { echo "-1"; return 0; }
    WAYLAND_DISPLAY="$WD" timeout 15 grim -t ppm - 2>/dev/null | python3 -c '
import sys
d = sys.stdin.buffer.read()
if not d.startswith(b"P6"):
    print("-1"); raise SystemExit
parts = []; i = 2
while len(parts) < 3:
    while i < len(d) and d[i:i+1].isspace(): i += 1
    if d[i:i+1] == b"#":
        while d[i:i+1] not in (b"\n", b""): i += 1
        continue
    j = i
    while j < len(d) and not d[j:j+1].isspace(): j += 1
    parts.append(int(d[i:j])); i = j
i += 1
w, h, _ = parts; px = d[i:]
tot = n = 0
for y in range(36):
    base = y * w * 3
    for x in range(0, 140, 3):
        o = base + x * 3
        if o + 2 < len(px):
            tot += px[o] + px[o+1] + px[o+2]; n += 3
print(int(tot / n) if n else -1)
' 2>/dev/null || echo "-1"
}

rate_ok() {   # stamp  min_seconds
    [ -f "$1" ] || return 0
    last=$(cat "$1" 2>/dev/null || echo 0)
    case "$last" in ''|*[!0-9]*) last=0 ;; esac
    [ $(( $(date +%s) - last )) -ge "$2" ]
}

restart_kiosk() {   # reason
    echo "<5>shm-guard: restarting kiosk -- $1"
    date +%s > "$RESTART_STAMP"
    # CHROMIUM MUST NOT BE RESTARTED WHILE THE PANEL IS BLANKED -- it comes up
    # windowed. Reproduced both ways on the device. This matters most for the
    # 04:00 restart, which by design runs with the panel blanked.
    was_off=0
    if [ "$panel" = "off" ] && [ -n "${WD:-}" ]; then
        was_off=1
        echo "<5>shm-guard: panel is off -- waking it first, or Chromium restarts windowed"
        WAYLAND_DISPLAY="$WD" timeout 10 wlopm --on HDMI-A-1 >/dev/null 2>&1 || true
        sleep 2
    fi
    # || true: since #93 the kiosk's start waits up to 120 s for the radar's
    # page, so with lighttpd down this can time out, and under set -e the
    # panel would be left lit (2026-10-28)
    timeout 120 systemctl --user restart stratoscan-kiosk.service || true
    if [ "$was_off" = "1" ]; then
        sleep "$RESTART_SETTLE_S"
        WAYLAND_DISPLAY="$WD" timeout 10 wlopm --off HDMI-A-1 >/dev/null 2>&1 || true
        echo "<5>shm-guard: panel blanked again after ${RESTART_SETTLE_S}s"
    fi
}

# ---- 1. is the browser actually fullscreen? --------------------------------
# Only meaningful with the panel on; a blanked panel reads black, which is
# indistinguishable from a healthy kiosk and would never false-alarm anyway.
if [ "$panel" = "on" ]; then
    tl=$(screen_topleft)
    case "$tl" in ''|*[!0-9-]*) tl=-1 ;; esac
    if [ "$tl" -ge 0 ] && [ "$tl" -ge "$FULLSCREEN_MAX" ]; then
        if rate_ok "$RESTART_STAMP" "$RESTART_MIN_S"; then
            restart_kiosk "browser is NOT fullscreen (corner brightness ${tl}, fullscreen reads ~0)"
            exit 0
        fi
        echo "<5>shm-guard: browser not fullscreen (${tl}) but a restart is rate-limited -- holding"
        exit 0
    fi
fi

measure

# ---- 2/3. the leak ---------------------------------------------------------
if [ "$FORCE" = "1" ]; then
    restart_kiosk "scheduled nightly reset (shm=${df_mb}MB maps=${map_mb}MB panel=${panel})"
    exit 0
fi

if [ "$mb" -ge "$RESTART_MB" ]; then
    if rate_ok "$RESTART_STAMP" "$RESTART_MIN_S"; then
        restart_kiosk "${mb}MB >= ${RESTART_MB}MB (panel=${panel})"
    else
        echo "<5>shm-guard: ${mb}MB over the restart mark but rate-limited -- holding"
    fi
    exit 0
fi

# Panel off and over the idle mark: restart outright. A reload would not be
# delivered, and a restart costs nothing anyone can see.
if [ "$panel" = "off" ] && [ "$mb" -ge "$RESTART_IDLE_MB" ]; then
    if rate_ok "$RESTART_STAMP" "$RESTART_MIN_S"; then
        restart_kiosk "idle mark ${mb}MB >= ${RESTART_IDLE_MB}MB, panel off so nobody sees it"
    else
        echo "<5>shm-guard: ${mb}MB over the idle mark but a restart is rate-limited -- holding"
    fi
    exit 0
fi

want_reload=0
if [ "$panel" = "on" ] && [ "$mb" -ge "$RELOAD_ON_MB" ]; then
    want_reload=1; why="${mb}MB >= ${RELOAD_ON_MB}MB"
fi

if [ "$want_reload" = "0" ]; then
    # Once an hour, not every five minutes: the hourly figure still shows a
    # leak's trend, and each journal line costs the SD card ~60 KB of writes
    # (measured on RDU, 2026-10-14).
    hour=$(date +%Y%m%d%H)
    if [ "$(cat "$STATE/last-log" 2>/dev/null)" != "$hour" ]; then
        echo "<5>shm-guard: ${mb}MB (shm=${df_mb} maps=${map_mb}) panel=${panel} -- below thresholds"
        echo "$hour" > "$STATE/last-log" 2>/dev/null || true
    fi
    exit 0
fi

if ! rate_ok "$RELOAD_STAMP" "$RELOAD_MIN_S"; then
    echo "<5>shm-guard: ${why} but a reload is rate-limited -- holding"
    exit 0
fi

echo "<5>shm-guard: ${why} -- asking the page to reload (panel=${panel})"
date +%s > "$RELOAD_STAMP"
: > "$RELOAD_REQUEST" 2>/dev/null || true
sleep 45
before="$mb"
measure
freed=$(( before - mb ))
echo "<5>shm-guard: reload ${before}MB -> ${mb}MB (freed ${freed}MB)"
# Do not leave an unconsumed request behind to reload the fresh page too.
rm -f "$RELOAD_REQUEST" 2>/dev/null || true

if [ "$mb" -ge "$RESTART_MB" ] && rate_ok "$RESTART_STAMP" "$RESTART_MIN_S"; then
    restart_kiosk "reload left it at ${mb}MB, over the ${RESTART_MB}MB mark"
fi
