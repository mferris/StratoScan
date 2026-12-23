#!/bin/sh
# Provisions a StratoScan unit: everything it needs, on top of a stock
# Raspberry Pi OS with desktop (Trixie, arm64). Idempotent; safe to re-run --
# re-running it is how an existing unit picks up system-level changes that a
# signed update deliberately cannot make (unit files, system config).
#
# On a running unit, from the repo root, as the kiosk (desktop) user:
#   sudo sh deploy/install-setup-server.sh
# Inside the factory-image build (nothing is started; first boot re-runs it):
#   STRATOSCAN_CHROOT=1 KIOSK_USER=stratoscan sh deploy/install-setup-server.sh
#
# This used to install only the setup server and grew piece by piece; the
# first unit was partly assembled by hand, so a fresh unit built from it was
# missing the data stores, the public gateway's unit, six lighttpd configs,
# the page itself, readsb and tar1090. It now installs all of it.
set -e
# Files made without an explicit mode come out the same whoever runs this:
# by hand under sudo, or from first boot.
umask 022
cd "$(dirname "$0")/.."

CHROOT="${STRATOSCAN_CHROOT:-0}"
KIOSK_USER="${KIOSK_USER:-${SUDO_USER:-}}"
live() { [ "$CHROOT" != "1" ]; }
# Enable a system unit; on a running unit also (re)start it now.
# At first boot (FIRSTBOOT=1, image/firstboot.sh) a unit ordered after
# multi-user.target only has its start queued (#115, 2026-12-05). First boot
# runs inside the boot, and multi-user.target waits for it to finish, so
# waiting for such a unit (stratoscan-os-confirm) meant waiting for first
# boot itself, until its 30-minute limit killed it. First boot never
# finished, so it ran the whole installer again at every boot, putting the
# image's own programs back over every update. Every other unit is still
# waited for: the checks at the end ask the gateway and lighttpd straight away.
after_boot() {
  [ "${FIRSTBOOT:-0}" = "1" ] && systemctl show -p After --value "$1" 2>/dev/null \
    | tr ' ' '\n' | grep -qx -e multi-user.target -e graphical.target
}
enable_unit() {
  if ! live; then systemctl enable "$1" >/dev/null 2>&1 || true; return; fi
  systemctl enable "$1" >/dev/null
  if after_boot "$1"; then systemctl start --no-block "$1"; else systemctl start "$1" >/dev/null; fi
}
restart_unit() { if live; then systemctl restart "$1"; fi; }
# lighttpd's config test loads the setup certificate (85-stratoscan-tls.conf),
# which a unit makes for itself on first boot and an image must never carry.
# Building an image (chroot), there is none yet: test against a throwaway one,
# then remove it, so the test still proves the config while nothing ships.
# (The factory image build failed here on 2026-10-10.)
lighttpd_test() {
  T=/etc/stratoscan/tls/unit.pem
  if live || [ -s "$T" ]; then lighttpd -tt -f /etc/lighttpd/lighttpd.conf; return; fi
  install -d -m 0755 /etc/stratoscan/tls
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 1 \
    -subj "/CN=config-test" -keyout "$T.k" -out "$T.c" >/dev/null 2>&1
  cat "$T.k" "$T.c" > "$T"; rm -f "$T.k" "$T.c"
  rc=0; lighttpd -tt -f /etc/lighttpd/lighttpd.conf || rc=$?
  rm -f "$T"
  return $rc
}
lighttpd_conf() {
  install -m 0644 "deploy/$1" /etc/lighttpd/conf-available/
  ln -sf "/etc/lighttpd/conf-available/$1" "/etc/lighttpd/conf-enabled/$1"
}

# Units installed before the rename to StratoScan carry 'flightradar' names
# for their programs, services, data and config. Move them first, so what
# follows installs over the moved data rather than beside a stale copy.
# Nothing happens on a fresh install or a unit already moved.
KIOSK_USER="$KIOSK_USER" sh deploy/migrate-names.sh

# Pinned third-party installs. Changing a version is a deliberate edit here.
READSB_INSTALLER_COMMIT=f933123935631da855a7f8a16c0cb7ad4eedca48   # wiedehopf/adsb-scripts (MIT)
READSB_TAG=v3.16.17                                                 # wiedehopf/readsb (GPL-3.0-or-later)
READSB_COMMIT=094720939c01943de82b14df6f42f67fff1cd514              # what that tag is, as dump978's below (security review 2026-11-03, SR-35)
DUMP978_TAG=v11.1                                                   # flightaware/dump978 (GPL-2.0-or-later), the 978 MHz decoder
DUMP978_COMMIT=f40aa9a0d2d0a0067c0c628b44ba316f7049b8ce             # what that tag is: a tag can be moved, a commit can't (audit 2026-10-12)
TAR1090_COMMIT=383a9cb085860277c6c1972a4aca5be7e56bcc66             # wiedehopf/tar1090 (GPL-2.0-or-later)
TAR1090_DB_COMMIT=6e14dcfd6b300475c239b1fe668ec71a79c949a3          # wiedehopf/tar1090-db, the aircraft database tar1090 serves: its master on 2026-11-15, not whatever master is on the day (SR-35)
PIPER_VERSION=1.8.0                                                 # piper-tts (GPL-3.0-or-later)
VOICE=en_US-ljspeech-medium                                         # public-domain dataset
# The release signing key this installer will put on a unit, by fingerprint
# (as `ssh-keygen -lf` prints it). See "the trust root" below.
SIGNERS_FINGERPRINT=SHA256:vB/YWmvqG4/GBjpqYUqIf7/VRora4r7TBoMc33oVHb8
export DEBIAN_FRONTEND=noninteractive

# The trust root, checked before anything is installed (security review
# 2026-11-03, SR-32). deploy/allowed_signers names the key whose releases
# every unit installs as root, and an update can never take a key back out of
# it. So a copy naming any other key is not installed just because it is the
# file in this tree: every key in it must be the one pinned above. Changing
# the signing key is then two deliberate acts, not one edit: the new key's
# fingerprint given by hand as ROTATE_SIGNERS=SHA256:... for a file that
# carries both keys while units move over, and the pin above changed.
python3 - "$SIGNERS_FINGERPRINT" "${ROTATE_SIGNERS:-}" <<'PY'
import base64, hashlib, sys
allowed = {fp for fp in sys.argv[1:3] if fp}
found, other = 0, []
for line in open("deploy/allowed_signers"):
    parts = line.split()
    if not parts or parts[0].startswith("#"):
        continue
    try:
        at = next(i for i, t in enumerate(parts) if t.startswith(("ssh-", "ecdsa-", "sk-")))
        blob = base64.b64decode(parts[at + 1], validate=True)
    except (StopIteration, IndexError, ValueError):
        sys.exit("deploy/allowed_signers has a line that is not a key; refusing to install it as the trust root")
    fp = "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")
    found += 1
    if fp not in allowed:
        other.append(fp)
if other:
    sys.exit("deploy/allowed_signers names a key this installer does not pin (" + ", ".join(sorted(set(other)))
             + "); refusing to install it as the trust root. To change the signing key on purpose, give the new"
             " key's fingerprint as ROTATE_SIGNERS=")
if not found:
    sys.exit("deploy/allowed_signers names no key; a unit with it could never take an update")
PY

echo "== packages =="
apt-get install -y -q lighttpd lighttpd-mod-openssl git curl ca-certificates python3-venv python3-cryptography \
  python3-qrcode uhubctl unattended-upgrades dpkg-repack javascript-common rtl-sdr nftables >/dev/null
echo "  ok"

# The browser the kiosk runs (#103, 2026-12-04). Raspberry Pi OS images from
# 2026-12-04 ship no browser: the desktop only recommends one, picked at first
# boot, so a unit installed on one finished cleanly and then looped on a
# missing /usr/bin/chromium. When Chromium is not installed it is put on at
# exactly the build os-packages.json pins (every chromium and chromium-* key),
# the build ring 0 tested; if the archive no longer offers that build the
# install stops, as a radar without a browser shows nothing. A Chromium that
# is already here is left at whatever version it has: os-update.py alone moves
# it, through the rings. The daily security updates hold it back (see
# 52stratoscan-unattended-upgrades), which does not stand in the way of this
# install. "Installed" is dpkg's second status letter, not the whole "ii": a
# Chromium an owner has held with apt-mark reads "hi", and taking that for
# missing would try to replace a working browser and stop the install when
# the held build is not the pin. rpi-chromium-mods, the Pi's own settings for
# its Chromium, is not pinned; it is added whenever it is missing.
echo "== browser: Chromium =="
pkg_installed() { dpkg-query -W -f '${db:Status-Abbrev}' "$1" 2>/dev/null | grep -q '^.i'; }
if ! pkg_installed chromium; then
  CHROMIUM_PINS=$(python3 -c '
import fnmatch, json, sys
pins = json.load(open("deploy/os-packages.json")).get("packages", {})
print(" ".join(n + "=" + v for n, v in sorted(pins.items()) if n == "chromium" or fnmatch.fnmatch(n, "chromium-*")))
')
  case " $CHROMIUM_PINS " in
    *" chromium="*) ;;
    *) echo "REFUSING TO FINISH: Chromium is not installed and deploy/os-packages.json pins no build of it"; exit 1 ;;
  esac
  # The lists on a card can be older than the pinned build: try again once
  # after refreshing them.
  # shellcheck disable=SC2086
  if ! apt-get install -y -q $CHROMIUM_PINS rpi-chromium-mods >/dev/null 2>&1; then
    apt-get update -q >/dev/null 2>&1 || true
    # shellcheck disable=SC2086
    apt-get install -y -q $CHROMIUM_PINS rpi-chromium-mods >/dev/null \
      || { echo "REFUSING TO FINISH: Chromium is not installed and apt cannot install the pinned build ($CHROMIUM_PINS)"; exit 1; }
  fi
  echo "  installed: $CHROMIUM_PINS"
else
  echo "  already installed: chromium $(dpkg-query -W -f '${Version}' chromium 2>/dev/null)"
  if ! pkg_installed rpi-chromium-mods; then
    if apt-get install -y -q rpi-chromium-mods >/dev/null; then
      echo "  rpi-chromium-mods: installed"
    else
      echo "  WARNING: rpi-chromium-mods could not be installed; the browser runs without the Pi's own settings"
    fi
  fi
fi

echo "== receiver: readsb $READSB_TAG =="
if ! command -v readsb >/dev/null 2>&1; then
  # A tag can be moved, a commit can't (SR-35). wiedehopf's installer clones
  # the tag and builds it at once, as root, so the tag is asked for first and
  # nothing is fetched or built unless it is still the commit pinned above;
  # and what was built is checked again afterwards, from its own clone. (The
  # second line of the answer, when there is one, is what an annotated tag
  # points at.)
  READSB_REPO=https://github.com/wiedehopf/readsb.git
  READSB_NOW=$(timeout 120 git ls-remote "$READSB_REPO" "refs/tags/$READSB_TAG" "refs/tags/$READSB_TAG^{}" | awk 'END { print $1 }')
  [ "$READSB_NOW" = "$READSB_COMMIT" ] \
    || { echo "  readsb $READSB_TAG is not the commit we pinned ($READSB_COMMIT; it is '${READSB_NOW:-unknown}'); refusing to build it"; exit 1; }
  curl -fsSL --connect-timeout 15 --max-time 300 \
    "https://raw.githubusercontent.com/wiedehopf/adsb-scripts/$READSB_INSTALLER_COMMIT/readsb-install.sh" \
    -o /tmp/readsb-install.sh
  bash /tmp/readsb-install.sh "tag=$READSB_TAG" no-tar1090 >/tmp/readsb-install.log 2>&1 \
    || { tail -30 /tmp/readsb-install.log; exit 1; }
  rm -f /tmp/readsb-install.sh
  # Taken away again if it is not the pinned commit, so that a second run does
  # not find a readsb and call it installed.
  if [ "$(git -C /usr/local/share/adsb-wiki/readsb-install/git rev-parse HEAD 2>/dev/null)" != "$READSB_COMMIT" ]; then
    rm -f /usr/bin/readsb /usr/bin/viewadsb
    echo "  the readsb that was built is not the commit we pinned ($READSB_COMMIT); removed"; exit 1
  fi
  echo "  installed"
else
  echo "  already installed: $(readsb --version 2>&1 | head -1)"
fi

# The 978 MHz (UAT) decoder, for the FlyCatcher's second radio (roadmap 5.3,
# 2026-10-10). Built from source: Debian carries no package. Every unit gets
# the decoder; its service exits quietly on a unit without a 978 radio, so
# this costs a unit outside the US nothing but a minute of build time.
echo "== 978 MHz receiver: dump978 $DUMP978_TAG =="
if ! command -v dump978-fa >/dev/null 2>&1; then
  apt-get install -y -q build-essential libboost-system-dev libboost-program-options-dev \
    libboost-regex-dev libboost-filesystem-dev libsoapysdr-dev >/dev/null
  rm -rf /tmp/dump978
  timeout 900 git clone -q --depth 1 --branch "$DUMP978_TAG" https://github.com/flightaware/dump978 /tmp/dump978
  [ "$(git -C /tmp/dump978 rev-parse HEAD)" = "$DUMP978_COMMIT" ] \
    || { echo "  dump978 $DUMP978_TAG is not the commit we pinned ($DUMP978_COMMIT); refusing to build it"; exit 1; }
  make -C /tmp/dump978 -j"$(nproc)" dump978-fa >/tmp/dump978-build.log 2>&1 \
    || { tail -30 /tmp/dump978-build.log; exit 1; }
  install -m 0755 /tmp/dump978/dump978-fa /usr/local/bin/dump978-fa
  rm -rf /tmp/dump978
  echo "  installed"
else
  echo "  already installed"
fi
# Options: raw feeds bound to this machine only (nothing on the LAN or the
# internet can connect to them), MLAT results accepted back on 30104, JSON
# positions coarsened. The location is NOT set here -- setup sets it -- and
# the readsb installer's placeholder (a point in west London) is removed, so
# a fresh unit never claims to be somewhere it isn't.
python3 - <<'PY'
import re, shlex
path = "/etc/default/readsb"
want = {
    "NET_OPTIONS": "--net --net-bind-address 127.0.0.1 --net-ri-port 30001 --net-ro-port 30002 "
                   "--net-sbs-port 30003 --net-bi-port 30004,30104 --net-bo-port 30005",
    "JSON_OPTIONS": "--json-location-accuracy 2 --range-outline-hours 24",
}
text = open(path).read()
out = []
for line in text.splitlines():
    m = re.match(r'^(\s*)([A-Z_]+)=(["\'])(.*)\3\s*$', line)
    if m and m.group(2) in want:
        line = f'{m.group(1)}{m.group(2)}="{want.pop(m.group(2))}"'
    elif m and m.group(2) == "DECODER_OPTIONS":
        toks = shlex.split(m.group(4))
        try:
            i, j = toks.index("--lat"), toks.index("--lon")
            if abs(float(toks[i + 1]) - 51.5283) < 1e-4 and abs(float(toks[j + 1]) + 0.38178) < 1e-4:
                toks = [t for k, t in enumerate(toks) if k not in (i, i + 1, j, j + 1)]
        except (ValueError, IndexError):
            pass
        line = f'{m.group(1)}DECODER_OPTIONS="{" ".join(toks)}"'
    out.append(line)
for k, v in want.items():
    out.append(f'{k}="{v}"')
new = "\n".join(out) + "\n"
if new != text:
    open(path, "w").write(new)
    print("  readsb options updated")
else:
    print("  readsb options already correct")
PY
install -m 0644 deploy/blacklist-rtlsdr.conf /etc/modprobe.d/blacklist-rtlsdr.conf

echo "== map history: tar1090 ${TAR1090_COMMIT%${TAR1090_COMMIT#???????}} =="
if [ "$(cat /usr/local/share/tar1090/git/.stratoscan-commit 2>/dev/null)" != "$TAR1090_COMMIT" ]; then
  rm -rf /tmp/tar1090-src
  timeout 900 git clone -q https://github.com/wiedehopf/tar1090.git /tmp/tar1090-src
  git -C /tmp/tar1090-src checkout -q "$TAR1090_COMMIT"
  # The aircraft database (SR-35). tar1090's installer takes tar1090-db's
  # master as it is that day; here it is fetched first, at the pinned commit,
  # into the folder that installer uses, and the one line of the installer
  # that would replace it with master is taken out of this checkout (a known
  # text: the checkout is pinned too). Both are then proved: the line is gone
  # before the installer runs, and the database is still the pinned commit
  # after it.
  TAR1090_DB=/usr/local/share/tar1090/git-db
  rm -rf "$TAR1090_DB"
  install -d -m 0755 /usr/local/share/tar1090
  git init -q "$TAR1090_DB"
  timeout 900 git -C "$TAR1090_DB" fetch -q --depth 1 https://github.com/wiedehopf/tar1090-db.git "$TAR1090_DB_COMMIT"
  git -C "$TAR1090_DB" checkout -q FETCH_HEAD
  [ "$(git -C "$TAR1090_DB" rev-parse HEAD)" = "$TAR1090_DB_COMMIT" ] \
    || { echo "  tar1090-db is not the commit we pinned ($TAR1090_DB_COMMIT); refusing to install it"; exit 1; }
  sed -i 's,^\([[:space:]]*\)getGIT "\$db_repo" "master" "\$gpath/git-db" || true$,\1true   # StratoScan: the database is pinned,' /tmp/tar1090-src/install.sh
  if grep -q 'getGIT "\$db_repo"' /tmp/tar1090-src/install.sh; then
    echo "  tar1090's installer would still fetch its database from master; refusing to run it"; exit 1
  fi
  git_source=/tmp/tar1090-src bash /tmp/tar1090-src/install.sh /run/readsb >/tmp/tar1090-install.log 2>&1 \
    || { tail -30 /tmp/tar1090-install.log; exit 1; }
  [ "$(git -C "$TAR1090_DB" rev-parse HEAD 2>/dev/null)" = "$TAR1090_DB_COMMIT" ] \
    || { echo "  tar1090's installer replaced the pinned database; refusing to go on"; exit 1; }
  echo "$TAR1090_COMMIT" > /usr/local/share/tar1090/git/.stratoscan-commit
  echo "$TAR1090_DB_COMMIT" > /usr/local/share/tar1090/git/.stratoscan-db-commit
  rm -rf /tmp/tar1090-src
  echo "  installed"
else
  echo "  already at the pinned commit"
fi
# tar1090's installer also serves itself on its own port (8504), on every
# interface, with readsb's exact receiver position. Everything reaches
# tar1090 through port 80 (and the public page through the gateway), so this
# second door is closed (2026-10-04).
if [ -e /etc/lighttpd/conf-enabled/95-tar1090-otherport.conf ]; then
  rm -f /etc/lighttpd/conf-enabled/95-tar1090-otherport.conf
  echo "  closed tar1090's extra listener on port 8504"
  if live; then systemctl restart lighttpd; fi
fi

echo "== service accounts =="
if ! getent group scsetup >/dev/null; then groupadd --system scsetup; fi
if ! getent passwd scsetup >/dev/null; then
  useradd --system --gid scsetup --no-create-home --shell /usr/sbin/nologin scsetup
fi
# The events service runs as its own user and reads the unit key through
# the stratoscan-relay group (security review 2026-10-04, item 1).
for g in stratoscan-relay stratoscan-events; do
  if ! getent group "$g" >/dev/null; then groupadd --system "$g"; fi
done
if ! getent passwd stratoscan-events >/dev/null; then
  useradd --system --gid stratoscan-events --groups stratoscan-relay --no-create-home \
    --shell /usr/sbin/nologin stratoscan-events
else
  usermod -aG stratoscan-relay stratoscan-events
fi
install -d /var/lib/stratoscan-relay
chown root:stratoscan-relay /var/lib/stratoscan-relay; chmod 0750 /var/lib/stratoscan-relay
if [ -f /var/lib/stratoscan-relay/unit.key ]; then
  chown root:stratoscan-relay /var/lib/stratoscan-relay/unit.key; chmod 0640 /var/lib/stratoscan-relay/unit.key
fi
# A runtime directory the service left while it still ran as root would be
# unwritable for its user; it is remade on the next start (the cooldown
# memory in it is lost once, so an alert sent just before may repeat).
if live && [ -d /run/stratoscan-events ] && [ "$(stat -c %U /run/stratoscan-events)" = root ]; then
  systemctl stop stratoscan-events.service 2>/dev/null || true
  rm -rf /run/stratoscan-events
fi

echo "== programs =="
install -d -m 0755 /opt/stratoscan
for f in setupd.py setup-server.py funnel-gateway.py offline-map.py heartbeat.py notable-db.py aircraft-flags.py \
         events.py pairing.py feeding.py ota.py ota-auto.sh net-watchdog.py tls-cert.sh sighting-store.py approach-store.py \
         network-compare.py photo-proxy.py tts-service.py shm-guard.sh screen-resume.sh wake-listener.py \
         core-feed.py labels.py watchrules.py watchbox.py radio-select.py boot-cover.py controls.py clock-floor.py \
         os-update.py; do
  install -m 0755 "deploy/$f" "/opt/stratoscan/$f"
done
install -m 0644 deploy/setup-ui.html deploy/airports.json deploy/airlines.json deploy/os-packages.json /opt/stratoscan/
# The trust root. Must already be on the device before it ships: fetching the
# key over the same channel as the update would make the signature pointless.
# NOT installable by an update, deliberately -- see deploy/allowed_signers.
install -m 0644 deploy/allowed_signers /opt/stratoscan/allowed_signers
# Which release this unit starts from (security review 2026-11-03, SR-28).
# The updater takes only a release with a higher serial than the one it
# recorded (/var/lib/stratoscan-ota/installed.json), and a new card, a flashed
# image or a rebuilt unit has no record, so all that stood between it and
# every older signed release was the floor built into ota.py. A release's
# serial is its commit's count (scripts/release.sh), so this tree's count is
# the serial of the code just installed: the image build writes it into
# .build-serial (the image carries no git history), and a checkout with its
# whole history is counted here. It is written only where the unit has no
# record: one an update wrote is never lowered, raised or replaced. A tree
# that cannot say (a shallow clone, no git) writes nothing, and the built-in
# floor applies as before.
BUILD_SERIAL=""
if [ -s .build-serial ]; then
  BUILD_SERIAL=$(cat .build-serial)
elif [ "$(git rev-parse --is-shallow-repository 2>/dev/null)" = "false" ]; then
  BUILD_SERIAL=$(git rev-list --count HEAD 2>/dev/null || true)
fi
python3 - "$BUILD_SERIAL" <<'PY' || echo "  release floor: could not be recorded; the updater's built-in floor applies"
import json, os, sys
path = os.path.join(os.environ.get("STRATOSCAN_OTA_STATE", "/var/lib/stratoscan-ota"), "installed.json")
try:
    serial = int(sys.argv[1])
except ValueError:
    serial = 0
try:
    with open(path) as f:
        have = int(json.load(f).get("serial", 0))
except (OSError, ValueError, TypeError, AttributeError):
    have = 0
if have > 0:
    print(f"  release floor: this unit's own record is kept (serial {have})")
elif serial > 0:
    os.makedirs(os.path.dirname(path), mode=0o755, exist_ok=True)
    with open(path + ".tmp", "w") as f:
        json.dump({"serial": serial, "source": "install"}, f)
    os.chmod(path + ".tmp", 0o644)
    os.replace(path + ".tmp", path)
    print(f"  release floor: serial {serial}, the code this installer came with")
else:
    print("  release floor: this tree does not say which release it is; the updater's built-in floor applies")
PY

echo "== the radar page =="
# Signed updates keep these current afterwards; this is the first copy.
install -m 0644 index.html /var/www/html/index.html
install -d -m 0755 /var/www/html/vendor
install -m 0644 vendor/* /var/www/html/vendor/
for d in sounds/*/; do
  install -d -m 0755 "/var/www/html/$d"
  for f in "$d"*; do
    case "$f" in *.md) ;; *) install -m 0644 "$f" "/var/www/html/$f" ;; esac
  done
done

echo "== system services and web routing =="
for u in stratoscan-setupd.service stratoscan-setup.service stratoscan-funnel-gateway.service \
         stratoscan-sighting-store.service stratoscan-approach-store.service \
         stratoscan-network.service stratoscan-photo-proxy.service stratoscan-tts.service \
         stratoscan-events.service stratoscan-core.service \
         stratoscan-ota-check.service stratoscan-ota-check.timer \
         stratoscan-ota-auto.service stratoscan-ota-auto.timer \
         stratoscan-netwatchdog.service stratoscan-tls-cert.service \
         stratoscan-radio.service stratoscan-uat.service stratoscan-controls.service \
         stratoscan-os-update.service stratoscan-os-update.timer stratoscan-os-confirm.service \
         stratoscan-os-restart.service stratoscan-os-restart.timer stratoscan-https.service \
         stratoscan-clock-floor.service stratoscan-clock-floor.timer stratoscan-clock-floor-stop.service; do
  install -m 0644 "deploy/$u" /etc/systemd/system/
done
# The clock floor (#143, 2026-12-13): a radar with no network and an RTC
# never set starts its clock from timesyncd's saved time, which nothing kept
# current, so a new radar said "Monday 5 October" in December. The timer
# moves it forward hourly, at boot and at shutdown, never back (see
# deploy/clock-floor.py). Here rather than in an update: ota.py installs no
# units, so a unit from before this gets it the next time this runs.
# The control arc (Retro with Dials, roadmap 5.1): its service runs only once
# /etc/stratoscan/controls.json exists. CONTROLS=1 says the arc is fitted;
# the factory image passes it unless built with CONTROLS=0 (image/build.sh).
apt-get install -y -q python3-gpiozero python3-lgpio python3-evdev >/dev/null
if [ "${CONTROLS:-0}" = "1" ] && [ ! -f /etc/stratoscan/controls.json ]; then
  install -d -m 0755 /etc/stratoscan
  printf '{"enabled": true}\n' > /etc/stratoscan/controls.json
  echo "  control arc: on (dial, SCREEN button, STATUS lamp)"
fi
# readsb picks its radio by name, not position, and takes the 978 feed when
# there is one (deploy/radio-select.py): a drop-in on wiedehopf's unit.
install -d -m 0755 /etc/systemd/system/readsb.service.d
install -m 0644 deploy/readsb-stratoscan-radio.conf /etc/systemd/system/readsb.service.d/stratoscan-radio.conf
# This radar's own certificate for the app's setup flow (security review
# 2026-10-04, item 9): made on first boot before lighttpd starts, or now.
install -d -m 0755 /etc/systemd/system/lighttpd.service.d
install -m 0644 deploy/lighttpd-stratoscan-tls.conf /etc/systemd/system/lighttpd.service.d/stratoscan-tls.conf
if live; then sh deploy/tls-cert.sh; fi
# lighttpd starts without waiting for the network (#93, 2026-10-28). Debian
# orders it After=network-online.target, so after a boot with no WiFi the
# radar's own page waited out NetworkManager-wait-online's whole minute and
# the kiosk showed "This site can't be reached". Nothing lighttpd serves needs
# a network, and it listens on every address (port 80, and 4443 above), never
# on one that comes with a network. A drop-in can only add dependencies, so
# lighttpd gets a unit of its own: Debian's, with network-online.target taken
# out. Made afresh from Debian's at every run, so a new package's unit is
# picked up by the next run; remove it (and daemon-reload) to go back.
DEBIAN_LIGHTTPD=/usr/lib/systemd/system/lighttpd.service
OWN_LIGHTTPD=/etc/systemd/system/lighttpd.service
sed -E 's/[[:space:]]*network-online\.target//g; /^(After|Wants|Requires)=[[:space:]]*$/d' "$DEBIAN_LIGHTTPD" > "$OWN_LIGHTTPD.new"
grep -q '^ExecStart=' "$OWN_LIGHTTPD.new"   # never an empty unit: systemd takes one for masked
chmod 0644 "$OWN_LIGHTTPD.new"
mv "$OWN_LIGHTTPD.new" "$OWN_LIGHTTPD"
# lighttpd's https is on 4443; this sends the app's 443 there, except on the
# tailnet, where Tailscale's public address keeps 443 (#75). Checked before
# anything relies on it: a rule nft would refuse fails the install.
install -d -m 0755 /etc/stratoscan
install -m 0644 deploy/stratoscan-https.nft /etc/stratoscan/https.nft
if live; then nft -c -f /etc/stratoscan/https.nft; fi
# No new connections to the radar from the internet over IPv6; IPv4 is not
# filtered (security review 2026-11-03, SR-10; IPv6-only since 2026-11-15).
# See the file. Only put in place here; it is switched on at the end, by
# itself, and never fails the install.
install -m 0644 deploy/stratoscan-filter.nft /etc/stratoscan/filter.nft
install -m 0644 deploy/stratoscan-filter.service /etc/systemd/system/
# A unit built before 2026-10-09 has the directory closed (0750), which kept
# the setup server from reading the certificate: open it, the key stays 0640.
if [ -d /etc/stratoscan/tls ]; then chmod 0755 /etc/stratoscan/tls; fi
# The watchdog is a long-running service since 2026-10-08; a unit installed
# before that still has the timer, which must go so the two don't both run.
if [ -e /etc/systemd/system/stratoscan-netwatchdog.timer ]; then
  if live; then systemctl disable --now stratoscan-netwatchdog.timer 2>/dev/null || true; fi
  rm -f /etc/systemd/system/stratoscan-netwatchdog.timer
fi
# The last line (2026-10-26): only the radar's own names are answered;
# tar1090 is held to what a radar needs of it; and the stores take writes
# only from private addresses on every unit, not only managed ones.
# And (SR-01, 2026-11-03): a file is served only under its own name, and
# what arrives marked as public is refused the house's own backends and data
# here too, not only in the gateway. An update cannot install these (it
# writes nothing under /etc); re-running this installer does.
for c in 82-stratoscan-pathinfo.conf 83-stratoscan-public.conf 85-stratoscan-tls.conf 86-stratoscan-nocache.conf 87-stratoscan-uploads.conf 89-stratoscan-photo-proxy.conf 91-stratoscan-approach-store.conf \
         93-stratoscan-sighting-store.conf 94-stratoscan-core.conf 95-stratoscan-network.conf 96-stratoscan-wake.conf \
         97-stratoscan-tts.conf 98-stratoscan-setup.conf 99-stratoscan-captive.conf \
         84-stratoscan-hosts.conf 88-stratoscan-tar1090.conf 92-stratoscan-managed-writes.conf; do
  lighttpd_conf "$c"
done
# Captive portal DNS for the setup hotspot (so phones stop using cellular).
install -d -m 0755 /etc/NetworkManager/dnsmasq-shared.d
install -m 0644 deploy/stratoscan-captive-dns.conf /etc/NetworkManager/dnsmasq-shared.d/stratoscan-captive.conf
lighttpd_test

echo "== remote access: Tailscale (used only if the owner signs in from setup) =="
if ! command -v tailscale >/dev/null 2>&1; then
  . /etc/os-release
  curl -fsSL --connect-timeout 15 --max-time 300 "https://pkgs.tailscale.com/stable/debian/$VERSION_CODENAME.noarmor.gpg" \
    -o /usr/share/keyrings/tailscale-archive-keyring.gpg
  curl -fsSL --connect-timeout 15 --max-time 300 "https://pkgs.tailscale.com/stable/debian/$VERSION_CODENAME.tailscale-keyring.list" \
    -o /etc/apt/sources.list.d/tailscale.list
  apt-get update -q >/dev/null
  apt-get install -y -q tailscale >/dev/null
  echo "  installed"
else
  echo "  already installed"
fi
# WiFi profiles as NetworkManager keyfiles, not netplan YAML (#80). A unit
# whose WiFi came from Raspberry Pi Imager (cloud-init) has netplan-backed
# profiles, and NetworkManager rewrites their YAML soon after each boot: a
# power cut a minute later left RDU's 0 bytes and the radar with no WiFi
# (2026-10-23). NetworkManager's own keyfile writer syncs to the card, and the
# radar's setup already makes keyfiles. Empty YAML left by such a loss goes too.
if command -v nmcli >/dev/null 2>&1; then
  nmcli -t -f UUID,FILENAME connection show 2>/dev/null | while IFS=: read -r uuid file; do
    case "$file" in
      /run/NetworkManager/system-connections/netplan-*)
        if nmcli connection migrate --plugin keyfile "$uuid" >/dev/null 2>&1; then
          echo "  moved a netplan-backed network profile to a keyfile"
          # Left behind, its YAML would have netplan bring the old copy back
          # at the next boot; once the keyfile holds the profile, it goes.
          if nmcli -t -f UUID,FILENAME connection show 2>/dev/null \
              | grep -q "^$uuid:/etc/NetworkManager/system-connections/"; then
            rm -f "/etc/netplan/90-NM-$uuid.yaml"
          fi
        fi ;;
    esac
  done
fi
find /etc/netplan -maxdepth 1 -name '90-NM-*.yaml' -size 0 -delete 2>/dev/null || true
# Never out of reconnect attempts (#83). By default NetworkManager tries a
# network four times after a drop and then blocks it for a while, so a router
# that is down longer leaves the radar off it for longer than it needs to be.
# setupd sets this when it confirms a network; this catches the ones saved
# before. Only the saved profile changes, so the live connection isn't dropped.
if command -v nmcli >/dev/null 2>&1; then
  nmcli -t -f UUID,TYPE,NAME connection show 2>/dev/null | while IFS=: read -r uuid kind name; do
    [ "$kind" = "802-11-wireless" ] || continue
    case "$name" in fr-hotspot|fr-candidate) continue ;; esac
    [ "$(nmcli -g connection.autoconnect-retries connection show "$uuid" 2>/dev/null)" = "0" ] && continue
    if nmcli connection modify "$uuid" connection.autoconnect-retries 0 >/dev/null 2>&1; then
      echo "  a saved WiFi network now never runs out of reconnect attempts"
    fi
  done
fi
# The phone app finds the radar on the home network by Bonjour after the
# router gives it a new address (#76); avahi is kept on every unit.
install -d -m 0755 /etc/avahi/services
install -m 0644 deploy/avahi-stratoscan.service /etc/avahi/services/stratoscan.service
# Its routine "magicsock:" chatter stays out of the journal (see the file).
install -d -m 0755 /etc/systemd/system/tailscaled.service.d
install -m 0644 deploy/tailscaled-quiet.conf /etc/systemd/system/tailscaled.service.d/stratoscan-quiet.conf
systemctl daemon-reload

# Everything below is image-level: ota.py deliberately cannot install system
# config or unit files, so a unit only ever gets these from this script. That
# makes this the last chance before a unit leaves the house.
echo "== long-life hardening (security updates, panic reboot, logs) =="
# The apt timer is enabled on a stock image but does nothing without
# unattended-upgrades -- the first unit went unpatched for months behind an
# "enabled" timer.
install -m 0644 deploy/20auto-upgrades                   /etc/apt/apt.conf.d/20auto-upgrades
install -m 0644 deploy/52stratoscan-unattended-upgrades /etc/apt/apt.conf.d/52stratoscan-unattended-upgrades
install -m 0644 deploy/90-stratoscan-sysctl.conf        /etc/sysctl.d/90-stratoscan-sysctl.conf
# SSH by key only (see the file for why). Validated before sshd is touched:
# a config sshd rejects must never take remote access down with it.
install -d -m 0755 /etc/ssh/sshd_config.d
install -m 0644 deploy/10-stratoscan-ssh.conf /etc/ssh/sshd_config.d/10-stratoscan.conf
if live && command -v sshd >/dev/null 2>&1; then
  # A unit flashed from the factory image may have no host keys at all
  # (security review 2026-11-03, SR-43): the image ships none, rightly, and
  # the OS's own first-boot step that makes them may not run on it. Without
  # them sshd cannot start, and `sshd -t` below fails, which would take the
  # key-only rule back out. Only missing keys are made; existing ones stay.
  if ! ls /etc/ssh/ssh_host_*_key >/dev/null 2>&1; then
    if ssh-keygen -A >/dev/null 2>&1; then
      echo "  ssh: this unit had no host keys; made its own"
      if systemctl is-enabled --quiet ssh 2>/dev/null; then systemctl start ssh 2>/dev/null || true; fi
    fi
  fi
  if sshd -t 2>/dev/null; then
    systemctl reload ssh 2>/dev/null || systemctl reload sshd 2>/dev/null || true
    echo "  ssh: key-only"
  else
    rm -f /etc/ssh/sshd_config.d/10-stratoscan.conf
    echo "  ssh: config rejected by sshd -t; left unchanged"
  fi
fi
install -d -m 0755 /etc/systemd/journald.conf.d
install -m 0644 deploy/journald-stratoscan.conf /etc/systemd/journald.conf.d/stratoscan.conf
# Package changes and the clock need an administrator (security review
# 2026-11-03, SR-12 and SR-39): Raspberry Pi OS lets the sudo group install
# and remove packages through PackageKit with no password, and any user stop
# time sync; and NetworkManager lets the same group add and change network
# profiles, which the on-screen setup does only through setupd, with its way
# back to the old network (SR-11; no admin password on the screen since #112).
# See the file. polkit picks a new rules file up by itself; on a
# running unit the rule is then proved against a process of the kiosk user.
if [ -d /etc/polkit-1 ]; then
  [ -d /etc/polkit-1/rules.d ] || install -d -m 0755 /etc/polkit-1/rules.d
  install -m 0644 deploy/polkit-stratoscan.rules /etc/polkit-1/rules.d/05-stratoscan.rules
  if live && command -v pkcheck >/dev/null 2>&1 && command -v setpriv >/dev/null 2>&1 \
     && [ -n "$KIOSK_USER" ] && [ "$KIOSK_USER" != "root" ] && id "$KIOSK_USER" >/dev/null 2>&1; then
    setpriv --reuid "$KIOSK_USER" --regid "$KIOSK_USER" --init-groups sleep 30 &
    PK_SUBJECT=$!
    pk_refused=0
    for i in 1 2 3 4 5 6 7 8 9 10; do
      sleep 1
      # Exit 0 is "allowed"; 1, 2 or 3 is refused, "needs a password" or a
      # dismissed prompt. Anything else (127: polkitd down, a bad subject)
      # proves nothing, and is a failure, not a pass.
      pk_rc=0
      pkcheck --action-id org.freedesktop.packagekit.package-remove --process "$PK_SUBJECT" \
        --detail cmdline gui-pkinst >/dev/null 2>&1 || pk_rc=$?
      case "$pk_rc" in
        1|2|3) pk_refused=1; break ;;
      esac
    done
    kill "$PK_SUBJECT" 2>/dev/null || true
    wait "$PK_SUBJECT" 2>/dev/null || true
    if [ "$pk_refused" = "1" ]; then
      echo "  packages: changes need an administrator (polkit)"
    elif [ "$pk_rc" != "0" ]; then
      echo "  FAIL: polkit could not be asked (pkcheck exit $pk_rc); the package rule is unproved"; exit 1
    else
      echo "  FAIL: polkit still lets $KIOSK_USER remove packages without a password"; exit 1
    fi
  else
    echo "  packages: polkit rule installed"
  fi
fi
# The first boot's log, from units flashed before 2026-11-04, was readable by
# every user and held the claim code (SR-55). It is root's alone now.
if [ -f /var/log/stratoscan-firstboot.log ]; then chmod 0600 /var/log/stratoscan-firstboot.log; fi
# Applying sysctl in the image build would change the BUILD machine's kernel;
# the image picks the file up at boot.
if live; then sysctl -q -p /etc/sysctl.d/90-stratoscan-sysctl.conf; fi
# The root filesystem's mount options, for the SD card's sake: lazytime keeps
# timestamp-only inode updates in memory, and commit=60 lets ext4 write its
# own journal every 60 s instead of every 5. That journal was ~300 MB/day of
# RDU's card writes (2026-10-14). Dirty data already waits up to 2 minutes
# (the sysctl above), so a power cut loses no more than before; what a
# program fsyncs is on the card at once, as ever. Only an ext4 root line
# without commit= is changed, and a result findmnt cannot parse is undone.
ROOT_LINE='^[^#[:space:]]+[[:space:]]+/[[:space:]]+ext4[[:space:]]'
if grep -Eq "$ROOT_LINE" /etc/fstab && ! grep -E "$ROOT_LINE" /etc/fstab | grep -q 'commit='; then
  [ -e /etc/fstab.stratoscan-orig ] || cp -p /etc/fstab /etc/fstab.stratoscan-orig
  cp -p /etc/fstab /etc/fstab.stratoscan-new
  sed -E -i "\\|$ROOT_LINE|s|^([^[:space:]]+[[:space:]]+/[[:space:]]+ext4[[:space:]]+)([^[:space:]]+)|\\1\\2,lazytime,commit=60|" /etc/fstab.stratoscan-new
  # findmnt ends with "0 parse errors, ..." when it has warnings (a chroot
  # cannot see the partitions) and "Success, ..." when it has none (RDU).
  if findmnt --verify --tab-file /etc/fstab.stratoscan-new 2>&1 | grep -Eq '^(Success|0 parse errors)' \
     && grep -E "$ROOT_LINE" /etc/fstab.stratoscan-new | grep -q ',lazytime,commit=60[[:space:]]'; then
    mv /etc/fstab.stratoscan-new /etc/fstab
    if live; then mount -o remount,lazytime,commit=60 / || true; fi
    echo "  root filesystem: lazytime,commit=60"
  else
    rm -f /etc/fstab.stratoscan-new
    echo "  root filesystem: the new fstab did not check out; left unchanged"
  fi
fi
# Checked cheaply, not with `unattended-upgrade --dry-run`: on a Pi that
# simulates every pending upgrade one at a time and ran past 40 minutes on the
# first unit. `apt-config dump` fails on a syntax error in any apt.conf.d
# file, and the grep proves ours is read.
if dpkg -s unattended-upgrades >/dev/null 2>&1 \
   && apt-config dump 2>/dev/null | grep -q 'Unattended-Upgrade::Package-Blacklist:: "chromium"' \
   && apt-config dump 2>/dev/null | grep -q 'APT::Periodic::Unattended-Upgrade "1"'; then
  echo "  security updates: configured (chromium, kernel and firmware held)"
else
  echo "  FAIL: unattended-upgrades is not installed or its config did not load"; exit 1
fi

# A MANAGED unit (docs/gifting-a-unit.md): one the maintainer keeps reachable
# over the tailnet. Security review 2026-10-04, item 8 (item 6, the stores'
# private-address rule, is on every unit since 2026-10-26). Never on RDU
# or on a radar its owner administers: MANAGED=1 is set only when building
# a managed radar, and nothing here runs without it.
echo "== managed unit (MANAGED=${MANAGED:-0}) =="
if [ "${MANAGED:-0}" = "1" ]; then
  # SSH only over Tailscale (nftables). Debian's nftables.conf starts with
  # `flush ruleset`, so the include must come at its end.
  apt-get install -y -q nftables >/dev/null
  install -d -m 0755 /etc/nftables.d
  install -m 0644 deploy/stratoscan-managed.nft /etc/nftables.d/stratoscan-managed.nft
  if ! grep -q 'include "/etc/nftables.d/\*.nft"' /etc/nftables.conf 2>/dev/null; then
    printf '\n# StratoScan managed unit\ninclude "/etc/nftables.d/*.nft"\n' >> /etc/nftables.conf
  fi
  if live; then
    nft -c -f /etc/nftables.conf           # a ruleset that would not load fails the install
    systemctl enable nftables >/dev/null 2>&1 || true
    systemctl restart nftables
    echo "  ssh: only over Tailscale (nftables)"
  fi
  # The maintainer's login: a narrow sudo rule in place of NOPASSWD: ALL,
  # and the fleet's own SSH key (one key pair per fleet, MAINTAINER_PUBKEY).
  M=${MAINTAINER_USER:-$KIOSK_USER}
  if [ -n "$M" ] && [ "$M" != "root" ]; then
    T=/etc/sudoers.d/020-stratoscan-maintainer
    sed "s/__USER__/$M/g" deploy/stratoscan-maintainer.sudoers > "$T.tmp"
    chmod 0440 "$T.tmp"
    if visudo -cf "$T.tmp" >/dev/null 2>&1; then
      mv "$T.tmp" "$T"
      rm -f /etc/sudoers.d/010_pi-nopasswd
      deluser "$M" sudo >/dev/null 2>&1 || true
      echo "  sudo: $M may run only the maintenance commands"
    else
      rm -f "$T.tmp"; echo "  FAIL: the sudoers rule was rejected by visudo"; exit 1
    fi
    if [ -n "${MAINTAINER_PUBKEY:-}" ]; then
      MH=$(getent passwd "$M" | cut -d: -f6)
      install -d -m 0700 -o "$M" -g "$M" "$MH/.ssh"
      touch "$MH/.ssh/authorized_keys"
      grep -qxF "$MAINTAINER_PUBKEY" "$MH/.ssh/authorized_keys" || echo "$MAINTAINER_PUBKEY" >> "$MH/.ssh/authorized_keys"
      chown "$M:$M" "$MH/.ssh/authorized_keys"; chmod 0600 "$MH/.ssh/authorized_keys"
      echo "  ssh: this fleet's key installed for $M"
    fi
  else
    echo "  WARNING: no maintainer user (set MAINTAINER_USER); sudo left as it was"
  fi
fi

# Which rollout ring this unit is in (scripts/release.sh, ota.py): 0 the
# maintainer's own radar, 1 family, 2 early adopters, 3 everyone. RING= sets
# it; a unit without the file is in ring 3; a managed unit starts in ring 1.
# Re-running the installer never moves a unit that already has a ring.
echo "== rollout ring =="
[ -d /etc/stratoscan ] || install -d -m 0755 /etc/stratoscan
if [ -n "${RING:-}" ]; then
  case "$RING" in 0|1|2|3) ;; *) echo "  FAIL: RING must be 0, 1, 2 or 3 (got '$RING')"; exit 1 ;; esac
  printf '%s\n' "$RING" > /etc/stratoscan/ring
elif [ ! -f /etc/stratoscan/ring ]; then
  case "${MANAGED:-0}" in 1) echo 1 ;; *) echo 3 ;; esac > /etc/stratoscan/ring
fi
chmod 0644 /etc/stratoscan/ring
echo "  ring $(cat /etc/stratoscan/ring)"

# A radar to give away (#48, 2026-12-05): GIVE=1 writes /etc/stratoscan/give,
# and setupd, once the radar is set up and online, asks the relay for a
# one-time key to the maintainer's tailnet and turns its public address on.
# The file holds no secret and only asks; the relay decides. GIVE=0 removes
# it; without GIVE, as on first boot's re-run, a file already there stays.
echo "== given radar =="
case "${GIVE:-}" in
  1) echo 1 > /etc/stratoscan/give; chmod 0644 /etc/stratoscan/give; chown root:root /etc/stratoscan/give ;;
  0) rm -f /etc/stratoscan/give ;;
  "") ;;
  *) echo "  FAIL: GIVE must be 0 or 1 (got '$GIVE')"; exit 1 ;;
esac
if [ -f /etc/stratoscan/give ]; then echo "  yes: asks the relay for a public address at setup"; else echo "  no"; fi

# Real-time clock battery. Without one the clock is lost at every power cut
# and stays wrong until NTP answers. The Pi 5 can trickle-charge a
# RECHARGEABLE cell (ML-2020), but charging must never be enabled for an
# ordinary CR2032, which is not rechargeable and can leak or burst. So it is
# never guessed: set RTC_RECHARGEABLE=1 only when an ML-2020 is fitted.
if live; then
  RTC_V=$(cat /sys/class/rtc/rtc0/battery_voltage 2>/dev/null || echo 0)
  echo "  RTC battery: $((RTC_V / 1000)) mV ($([ "$RTC_V" -gt 1000000 ] && echo fitted || echo none fitted))"
fi
if [ "${RTC_RECHARGEABLE:-0}" = "1" ]; then
  CFG=/boot/firmware/config.txt
  if ! grep -q '^dtparam=rtc_bbat_vchg=' "$CFG"; then
    # under its own [all], whatever section config.txt ends in, as the fan
    # steps and the USB current below
    printf '\n[all]\n# StratoScan: trickle-charge the rechargeable ML-2020 RTC cell\ndtparam=rtc_bbat_vchg=3000000\n' >> "$CFG"
    echo "  RTC charging enabled (takes effect after a reboot)"
  fi
fi

# Fan steps. The Pi 5 defaults step the fan up at 50/60/67.5/75C and back
# down 5C below each. In the retro case the kiosk sits at 65-68C, right on
# the 67.5 step, so the fan kept audibly shifting between ~6000 and ~7700rpm
# (measured on RDU, 2026-09-30). Moving the third step to 70C keeps normal
# running on one steady speed; the top step moves only to 77C, so full speed
# still arrives 3C before the Pi's 80C soft limit -- this case has reached
# 84.5C on busy days, so it goes no further than that.
CFG=/boot/firmware/config.txt
# has_fan_step NAME: config.txt sets it already, on a line of its own or among
# several parameters on one line, so an owner's own steps are left alone. The
# steps go under their own [all], whatever section the file ends in.
has_fan_step() { grep -Eq "^[[:space:]]*dtparam=([^#]*,)?$1=" "$CFG"; }
if [ -f "$CFG" ] && ! has_fan_step fan_temp2; then
  printf '\n[all]\n# StratoScan: steadier fan steps in the case (default 67.5C / 75C)\ndtparam=fan_temp2=70000\ndtparam=fan_temp3=77000\n' >> "$CFG"
  echo "  fan steps set to 70C / 77C in config.txt"
fi
# The trip points are writable at runtime, so apply now rather than waiting
# for a reboot. trip_point_3/4 are fan_temp2/3 (0 is the critical trip).
if live; then
  TZ0=/sys/class/thermal/thermal_zone0
  if [ "$(cat $TZ0/trip_point_3_temp 2>/dev/null)" = "67500" ]; then
    echo 70000 > $TZ0/trip_point_3_temp 2>/dev/null || true
    echo 77000 > $TZ0/trip_point_4_temp 2>/dev/null || true
  fi
  echo "  fan steps now: $(cat $TZ0/trip_point_3_temp 2>/dev/null) / $(cat $TZ0/trip_point_4_temp 2>/dev/null)"
fi

# USB current. Powered by the case's 12 V trigger and 5 V regulator (#53),
# the Pi can't ask its supply what it offers, and its firmware then limits
# the USB ports to 600 mA in all: too little for the display, which draws
# through the Pi's USB, and the receiver's two radios. With the official 5 A
# supply plugged straight in, the firmware sets this itself, so it changes
# nothing there. PSU_MAX_CURRENT in the EEPROM would also hide the warning at
# boot, but writing the EEPROM moves the bootloader, which this project never
# does. It goes under its own [all], whatever section config.txt ends in.
if [ -f "$CFG" ] && ! grep -q '^usb_max_current_enable=' "$CFG"; then
  printf '\n[all]\n# StratoScan: full USB current when powered by the case regulator (#53)\nusb_max_current_enable=1\n' >> "$CFG"
  echo "  USB current limit lifted in config.txt (from the next boot)"
fi

# The speakers' starting volume (2026-10-17). WirePlumber starts a new
# output at 40%, which made the alerts and announcements much too quiet; this
# starts it at 70% instead. It only sets where a new output starts: a volume
# already set on this unit (by wpctl or a slider) is kept.
install -d -m 0755 /etc/wireplumber/wireplumber.conf.d
install -m 0644 deploy/50-stratoscan-volume.conf /etc/wireplumber/wireplumber.conf.d/50-stratoscan-volume.conf
echo "  speakers start at 70% (a volume already set here is kept)"

echo "== spoken alerts (Piper text-to-speech, offline) =="
# Piper (GPL-3.0-or-later) runs as its own program in its own virtualenv,
# installed from PyPI rather than shipped in this repository. The voice is
# LJSpeech, trained on a public-domain dataset -- many Piper voices are not
# licensed for redistribution or commercial use, so it is pinned.
TTS=/opt/stratoscan/tts
install -d -m 0755 "$TTS" "$TTS/voices"
[ -x "$TTS/venv/bin/python" ] || python3 -m venv "$TTS/venv"
# Every package pinned by version AND hash (deploy/tts-requirements.txt):
# this runs as root, so a tampered upload of any dependency must fail the
# install rather than run.
timeout 900 "$TTS/venv/bin/pip" install -q --require-hashes -r deploy/tts-requirements.txt
grep -q "^piper-tts==$PIPER_VERSION " deploy/tts-requirements.txt \
  || { echo "  PIPER_VERSION and tts-requirements.txt disagree"; exit 1; }
[ -f "$TTS/voices/$VOICE.onnx" ] || \
  timeout 900 "$TTS/venv/bin/python" -m piper.download_voices "$VOICE" --data-dir "$TTS/voices"
# The voice files, against the checksums recorded when this voice was chosen.
VOICE_SUMS="$(pwd)/deploy/tts-voice.sha256"
if ! (cd "$TTS/voices" && sha256sum -c --quiet "$VOICE_SUMS"); then
  rm -f "$TTS/voices/$VOICE.onnx" "$TTS/voices/$VOICE.onnx.json"
  echo "  voice files do not match deploy/tts-voice.sha256; removed"
  exit 1
fi
chmod -R a+rX "$TTS"

echo "== start-up picture =="
# From power-on to the radar: the StratoScan picture, never the Raspberry Pi
# splash or the desktop (2026-10-11). See deploy/quiet-boot.sh.
sh deploy/quiet-boot.sh

echo "== unused OS services =="
# Printing, Bluetooth, the VNC helper, USB automount, the battery monitor,
# NFS and cloud-init: a radar uses none of them (2026-10-13). See
# deploy/trim-os.sh for what stays and why.
if live; then sh deploy/trim-os.sh; else STRATOSCAN_LIVE=0 sh deploy/trim-os.sh; fi

echo "== the kiosk (desktop user: ${KIOSK_USER:-none}) =="
# These run under the desktop user's systemd, because they need its Wayland
# session. Enabled by linking into the user's .wants directories, which works
# both live and in the image build (no user session is needed to create them).
if [ -n "$KIOSK_USER" ] && [ "$KIOSK_USER" != "root" ]; then
  KHOME=$(getent passwd "$KIOSK_USER" | cut -d: -f6)
  UDIR="$KHOME/.config/systemd/user"
  install -d -o "$KIOSK_USER" -g "$KIOSK_USER" "$KHOME/.config" "$UDIR" \
    "$UDIR/default.target.wants" "$UDIR/timers.target.wants"
  for u in stratoscan-kiosk.service stratoscan-kiosk-restart.service \
           stratoscan-kiosk-restart.timer stratoscan-shmguard.service \
           stratoscan-shmguard.timer stratoscan-screensaver.service \
           stratoscan-wake.service; do
    install -m 0644 -o "$KIOSK_USER" -g "$KIOSK_USER" "deploy/$u" "$UDIR/$u"
  done
  for u in stratoscan-kiosk.service stratoscan-screensaver.service stratoscan-wake.service; do
    ln -sfn "../$u" "$UDIR/default.target.wants/$u"
  done
  for u in stratoscan-kiosk-restart.timer stratoscan-shmguard.timer; do
    ln -sfn "../$u" "$UDIR/timers.target.wants/$u"
  done
  chown -h "$KIOSK_USER:$KIOSK_USER" "$UDIR"/*.wants/* 2>/dev/null || true
  if live; then
    KUID=$(id -u "$KIOSK_USER")
    runuser -u "$KIOSK_USER" -- env XDG_RUNTIME_DIR="/run/user/$KUID" \
      systemctl --user daemon-reload 2>/dev/null \
      && echo "  user units installed; they take effect on the next kiosk restart" \
      || echo "  user units installed; they take effect at the next login"
    # Start any that aren't running -- after the rename there are none, since
    # migrate-names.sh stopped the old kiosk. 'start' leaves running ones
    # alone, so an ordinary re-run doesn't blank the display.
    runuser -u "$KIOSK_USER" -- env XDG_RUNTIME_DIR="/run/user/$KUID" \
      systemctl --user start stratoscan-kiosk.service stratoscan-screensaver.service \
        stratoscan-wake.service stratoscan-kiosk-restart.timer stratoscan-shmguard.timer 2>/dev/null \
      && echo "  kiosk services running" || echo "  kiosk services start at the next login"
  else
    echo "  user units installed and enabled"
  fi
  # Real touch events for the panel (2026-10-08). Raspberry Pi OS's autotouch
  # tool maps a touch screen with mouseEmulation="yes", which makes labwc turn
  # every touch into mouse events: one pointer, so the page can never see a
  # second finger and a pinch does nothing. autotouch leaves the line alone
  # once any <touch ... mouseEmulation> line exists, so it is written here:
  # flipped on a unit that has autotouch's line, added (for every touch
  # device) on one that has none. The page keeps the browser from zooming
  # itself with touch-action, so real touch is safe for the kiosk.
  RC="$KHOME/.config/labwc/rc.xml"
  if grep -qs 'touch[^>]*mouseEmulation="yes"' "$RC"; then
    sed 's/\(<touch[^>]*mouseEmulation=\)"yes"/\1"no"/' "$RC" > "$RC.tmp" && mv "$RC.tmp" "$RC"
    echo "  touch: real touch events (was mouse emulation)"
  elif ! grep -qs 'touch[^>]*mouseEmulation' "$RC"; then
    install -d -o "$KIOSK_USER" -g "$KIOSK_USER" "$KHOME/.config/labwc"
    if [ -f "$RC" ] && grep -q '</openbox_config>' "$RC"; then
      awk '/<\/openbox_config>/ { print "\t<touch mouseEmulation=\"no\"/>" } { print }' "$RC" > "$RC.tmp" && mv "$RC.tmp" "$RC"
    else
      printf '<?xml version="1.0"?>\n<openbox_config xmlns="http://openbox.org/3.4/rc">\n\t<touch mouseEmulation="no"/>\n</openbox_config>\n' > "$RC"
    fi
    chown "$KIOSK_USER:$KIOSK_USER" "$RC"
    echo "  touch: real touch events"
  fi
  if live; then pkill -HUP -x labwc 2>/dev/null || true; fi   # labwc re-reads its config on SIGHUP
else
  echo "  WARNING: no kiosk user (run via sudo from the desktop user's account, or set KIOSK_USER)"
fi

echo "== data (fetched now if online; otherwise net-watchdog retries) =="
# Each with a limit (#86, 2026-10-26): a download that stalled held the
# install, or an image build, with no end; net-watchdog fetches them later.
timeout 300 python3 /opt/stratoscan/notable-db.py ensure && echo "  notable-aircraft list: ready" \
  || echo "  notable-aircraft list: will be fetched when online"
# The list of aircraft whose operators asked not to be tracked (FAA LADD and
# PIA, #151): outside the web root, read by the core feed and the alerts.
timeout 300 python3 /opt/stratoscan/aircraft-flags.py ensure && echo "  hidden-aircraft list: ready" \
  || echo "  hidden-aircraft list: will be fetched when online"
timeout 900 python3 /opt/stratoscan/offline-map.py ensure \
  && { [ -f /var/www/html/offline-map/meta.json ] && echo "  offline map: ready" \
         || echo "  offline map: built once a location is set"; } \
  || echo "  offline map: will be built when online"

# The kiosk's browser, checked here so that an image build is refused too
# (#103, 2026-12-04): its unit runs /usr/bin/chromium, and without it the
# panel stays on the plain desktop with nothing saying why.
echo "== verifying the browser =="
if [ -x /usr/bin/chromium ]; then
  echo "  /usr/bin/chromium is there"
else
  echo "REFUSING TO FINISH: /usr/bin/chromium is missing; the kiosk has no browser to run"; exit 1
fi

echo "== enabling =="
if live; then systemctl daemon-reload; fi
for u in stratoscan-setupd.service stratoscan-setup.service stratoscan-funnel-gateway.service \
         stratoscan-sighting-store.service stratoscan-approach-store.service \
         stratoscan-network.service stratoscan-photo-proxy.service stratoscan-tts.service \
         stratoscan-events.service stratoscan-core.service \
         stratoscan-ota-check.timer stratoscan-ota-auto.timer stratoscan-netwatchdog.service \
         stratoscan-tls-cert.service stratoscan-radio.service stratoscan-uat.service \
         stratoscan-controls.service lighttpd.service readsb.service \
         stratoscan-os-update.timer stratoscan-os-restart.timer stratoscan-os-confirm.service \
         stratoscan-https.service stratoscan-clock-floor.timer stratoscan-clock-floor-stop.service; do
  enable_unit "$u"
done
# The connection filter (SR-10), apart from the rest: it is the one unit here
# that could keep an owner out of their own radar, so it goes on only when
# nft takes the file and deploy/filter-peers.py can say that every SSH
# session open now comes from an address it lets in (any IPv4 address, or a
# link-local or unique-local IPv6 one). If a session would be refused, or
# that check cannot list the sessions, understand one, or read the rules, it
# exits non-zero and the filter is not switched on (2026-11-15). Anything
# short of on leaves the radar reachable as it was, with the install carrying
# on. HOST_FILTER=0 leaves it alone altogether.
if [ "${HOST_FILTER:-1}" = "0" ]; then
  echo "  connection filter: left as it is (HOST_FILTER=0)"
elif ! live; then
  systemctl enable stratoscan-filter.service >/dev/null 2>&1 || true
elif ! nft -c -f /etc/stratoscan/filter.nft >/dev/null 2>&1; then
  echo "  WARNING: nft would not take the connection filter; left as it was, the radar is reachable as before"
elif ! python3 deploy/filter-peers.py --file /etc/stratoscan/filter.nft; then
  echo "  WARNING: connection filter left as it was: an SSH session open now would be refused, or that could not be checked (see the lines above)"
elif systemctl enable stratoscan-filter.service >/dev/null 2>&1 && systemctl restart stratoscan-filter.service; then
  echo "  connection filter: on (no new IPv6 connections from outside the house and the tailnet; IPv4 is not filtered)"
else
  echo "  WARNING: the connection filter did not load; the radar is reachable as before"
fi
if ! live; then
  echo "  enabled; nothing started (image build). First boot finishes the job."
  exit 0
fi
systemctl reload lighttpd
# A re-run installs new code over running services; enabling alone does not
# restart them, so without this a re-run left the previous code running.
for u in stratoscan-setupd.service stratoscan-setup.service stratoscan-funnel-gateway.service \
         stratoscan-sighting-store.service stratoscan-approach-store.service \
         stratoscan-network.service stratoscan-photo-proxy.service stratoscan-tts.service \
         stratoscan-events.service stratoscan-core.service; do
  restart_unit "$u"
done
systemctl restart systemd-journald

echo "== verifying privileged paths are refused on the public tunnel =="
fail=0
# 404 for a path the gateway refuses by name, 400 for one it refuses as
# ambiguous (a dot or empty segment, or still encoded after one decode).
for p in /setup /./setup /x/../setup /%73etup /wake /%77ake /tts /api/watch-list; do
  code=$(curl -s -m 10 -o /dev/null -w '%{http_code}' --path-as-is -X POST \
         -H 'Content-Length: 0' "http://127.0.0.1:8085$p")
  case "$code" in 400|404) ;; *) echo "  FAIL: $p returned $code via the public gateway"; fail=1 ;; esac
done
# And reads (SR-01): a file named with something after it, or a path still
# encoded after one decode, reaches nothing private.
for p in /tar1090/data/receiver.json/x /tar1090/data/stats.json/x /data/notable-people.json/x \
         /tar1090/data/receiver.json/%252e%252e /setup/%252e%252e/x /photo/%252e%252e/x \
         /api/watch-list /api/watch%2dlist; do
  code=$(curl -s -m 10 -o /dev/null -w '%{http_code}' --path-as-is "http://127.0.0.1:8085$p")
  case "$code" in 400|404) ;; *) echo "  FAIL: GET $p returned $code via the public gateway"; fail=1 ;; esac
done
[ "$fail" = "0" ] && echo "  all privileged paths refused publicly"
[ "$fail" = "0" ] || { echo "REFUSING TO FINISH: the public filter is not working"; exit 1; }

echo "== verifying the radar answers only to its own names =="
# 84-stratoscan-hosts.conf and 88-stratoscan-tar1090.conf, checked as lighttpd
# runs them (2026-10-26): what it says to its own name, to any other, and to
# a tar1090 link naming a server for it.
answers() {   # name, path, the status lighttpd must give (a|b: either)
  code=$(curl -s -m 10 -o /dev/null -w '%{http_code}' -H "Host: $1" "http://127.0.0.1$2")
  case "|$3|" in *"|$code|"*) ;; *) echo "  FAIL: $2 for $1 returned $code, not $3"; fail=1 ;; esac
}
answers 127.0.0.1 / 200
answers example.com / 302
answers 127.0.0.1 '/tar1090/?aiscatcher_server=x' 403
# 82-stratoscan-pathinfo.conf: a file only under its own name. lighttpd
# 1.4.79 gives 403 for a file in the web root with a path after it (no module
# takes it: seen on RDU 2026-12-03) and 404 under an alias; either refuses it.
answers 127.0.0.1 /index.html/x '403|404'
answers 127.0.0.1 /tar1090/data/receiver.json/x '403|404'
# 83-stratoscan-public.conf: what the gateway marks as public is refused the
# house's backends here too, and still gets the files the public page reads.
public() {    # path, the status lighttpd must give a request marked public
  code=$(curl -s -m 10 -o /dev/null -w '%{http_code}' --path-as-is -H 'X-FR-Public: 1' "http://127.0.0.1$1")
  [ "$code" = "$2" ] || { echo "  FAIL: $1 marked public returned $code, not $2"; fail=1; }
}
public /setup 403
public /data/notable-people.json 403
public /tar1090/data/stats.json 403
public /api/watch-list 403
# status.json may not be written yet (readsb not started): only not refused.
code=$(curl -s -m 10 -o /dev/null -w '%{http_code}' -H 'X-FR-Public: 1' "http://127.0.0.1/tar1090/data/status.json")
[ "$code" != "403" ] || { echo "  FAIL: status.json marked public is refused; the public page needs it"; fail=1; }
# And the stores, through lighttpd: the radar's own page reaches them (an
# empty sighting, refused as one, so nothing is written) and another site's
# is turned away, which needs lighttpd to pass on the name it was asked for.
writes() {    # Origin, the status the sighting store must give
  code=$(curl -s -m 10 -o /dev/null -w '%{http_code}' -X POST -H 'Host: 10.42.0.1' -H "Origin: $1" \
         -H 'Content-Type: application/json' --data '{}' "http://127.0.0.1/sightings")
  [ "$code" = "$2" ] || { echo "  FAIL: a write from $1 returned $code, not $2"; fail=1; }
}
writes http://10.42.0.1 400
writes https://example.com 403
[ "$fail" = "0" ] && echo "  only its own names answered, only its own page writes, and nothing private marked public"
[ "$fail" = "0" ] || { echo "REFUSING TO FINISH: the radar's names or writes are not being checked"; exit 1; }

echo
echo "Setup page:  http://$(hostname -I | awk '{print $1}')/setup"
# The claim code only to a person at a terminal, never into a log: first boot
# sends this script's output to one (SR-55). It is on the radar's own screen.
if [ -t 1 ]; then
  echo "Claim code:  shown below (also in /run/stratoscan/claim-code)"
  cat /run/stratoscan/claim-code 2>/dev/null || echo "  (not generated yet)"
else
  echo "Claim code:  on the radar's screen (and in /run/stratoscan/claim-code)"
fi
