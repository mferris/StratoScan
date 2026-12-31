#!/bin/sh
# Builds the StratoScan factory image. Run as root on arm64 Linux (GitHub's
# ubuntu-24.04-arm runners), from the repo root:  sudo sh image/build.sh
#
# Output in $OUT (default ./image-out):
#   stratoscan-<version>.img.xz (+ .sha256)   the image to flash
#   MANIFEST.txt                               pinned versions + every package
#   SOURCES.md                                 GPL source offer
#   src/*.tar.gz                               Corresponding Source for readsb,
#                                              tar1090, dump978 and Piper as built
. "$(dirname "$0")/lib.sh"
REPO=$(cd "$HERE/.." && pwd)
VERSION=${VERSION:-$(date -u +%Y.%m.%d)}
# The day this build began (UTC), for the clock-floor check below (#143):
# taken before anything is stamped, so a build that runs past midnight
# still passes.
BUILD_DAY=$(date -u +%Y%m%d)
OUT=${OUT:-$REPO/image-out}
# The control arc (Retro or Kitten with Dials, roadmap 5.1): the image turns
# it on unless told otherwise, by writing
# /etc/stratoscan/controls.json. CONTROLS=0 builds an image for a case
# without the arc, whose pins are then left alone.
CONTROLS=${CONTROLS:-1}
case "$CONTROLS" in 0|1) ;; *) echo "CONTROLS must be 0 or 1, not $CONTROLS"; exit 1 ;; esac
# The rollout ring every unit from this image starts in (scripts/release.sh):
# 1 a few trusted radars, 2 early adopters, 3 everyone (the default). Never 0,
# your own test radar. An image unit has no shell, so its ring is fixed here.
RING=${RING:-3}
case "$RING" in 1|2|3) ;; *) echo "RING must be 1, 2 or 3, not $RING"; exit 1 ;; esac
# Trickle-charge the RTC cell (dtparam=rtc_bbat_vchg). Only for units fitted
# with a rechargeable ML-2020: charging an ordinary CR2032 can make it leak
# or burst. Off by default, and never guessed.
RTC_RECHARGEABLE=${RTC_RECHARGEABLE:-0}
case "$RTC_RECHARGEABLE" in 0|1) ;; *) echo "RTC_RECHARGEABLE must be 0 or 1, not $RTC_RECHARGEABLE"; exit 1 ;; esac
# For managed radars (#48, 2026-12-05; docs/managed-radars.md): GIVE=1 writes
# /etc/stratoscan/give, and a unit with it asks the relay for a public
# address during first setup. The file holds no secret and only asks: the
# relay hands a key out only to a radar the maintainer approved, so an image
# anyone builds with GIVE=1 gets nothing from it.
GIVE=${GIVE:-0}
case "$GIVE" in 0|1) ;; *) echo "GIVE must be 0 or 1, not $GIVE"; exit 1 ;; esac
# The relay and the release key (deploy/operator.example.conf): from
# deploy/operator.conf, or the file STRATOSCAN_OPERATOR_CONF names. An image
# can be built without them, to try; its radars then have no relay and take no
# updates until the installer is run on them with the settings.
SETTINGS=$REPO/deploy/operator-settings.py
RELAY_GIVEN=$(python3 "$SETTINGS" relay)
SIGNERS_GIVEN=$(python3 "$SETTINGS" fingerprints)
[ -n "$RELAY_GIVEN" ] || echo "WARNING: no relay is set (deploy/operator.conf): this image's radars will have no phone alerts, routes or network aircraft"
[ -n "$SIGNERS_GIVEN" ] || echo "WARNING: no release key is set (deploy/operator.conf): this image's radars will never take an update"
trap unmount_image EXIT

fetch_base
rm -f "$WORK/base.img.xz"           # disk space on the runner is tight
grow_image 3G
mount_image rw
df -h "$MNT"

echo "== copy the project in (tracked files only)"
rm -rf "$MNT/opt/stratoscan-src"
mkdir -p "$MNT/opt/stratoscan-src"
git -C "$REPO" archive HEAD | tar -x -C "$MNT/opt/stratoscan-src"
COMMIT=$(git -C "$REPO" rev-parse --short HEAD)
# Checked and written again by the program that read it, for the installer in
# the chroot. The copy does not stay in the image (checked below).
SIGNERS_LINES=$(python3 "$SETTINGS" signers | sed -n 's/^stratoscan-release //p')
STRATOSCAN_RELAY_URL="$RELAY_GIVEN" STRATOSCAN_SIGNERS="$SIGNERS_LINES" \
  python3 "$SETTINGS" write "$MNT/opt/stratoscan-src/deploy/operator.conf"
# Which release this image starts from (security review 2026-11-03, SR-28):
# the commit's count is a release's serial (scripts/release.sh), and the
# installer records it as the floor under the updates the unit will take.
# The copy above carries no history, so the count goes in beside it. Only
# from a whole history: a shallow checkout's count is not a serial, and then
# nothing is written and the updater's built-in floor applies.
BUILD_SERIAL=""
if [ "$(git -C "$REPO" rev-parse --is-shallow-repository)" = "false" ]; then
  BUILD_SERIAL=$(git -C "$REPO" rev-list --count HEAD)
  echo "$BUILD_SERIAL" > "$MNT/opt/stratoscan-src/.build-serial"
else
  echo "  NOTE: a shallow checkout: this image records no release floor (build from a full clone to set one)"
fi
# The installer's other pins, for the manifest and the checks below.
READSB_TAG=$(sed -n 's/^READSB_TAG=\([^ ]*\).*/\1/p' "$REPO/deploy/install-setup-server.sh")
READSB_COMMIT=$(sed -n 's/^READSB_COMMIT=\([^ ]*\).*/\1/p' "$REPO/deploy/install-setup-server.sh")
TAR1090_DB_COMMIT=$(sed -n 's/^TAR1090_DB_COMMIT=\([^ ]*\).*/\1/p' "$REPO/deploy/install-setup-server.sh")
# The 978 MHz decoder's version, as the installer pins it (GPL: its source
# goes with the image, below).
DUMP978_TAG=$(sed -n 's/^DUMP978_TAG=\([^ ]*\).*/\1/p' "$REPO/deploy/install-setup-server.sh")
DUMP978_COMMIT=$(sed -n 's/^DUMP978_COMMIT=\([^ ]*\).*/\1/p' "$REPO/deploy/install-setup-server.sh")

chroot_prepare
# Keep the image's own resolv.conf (a NetworkManager symlink) to put back.
RESOLV_BACKUP="$WORK/resolv.conf.orig"
cp -a "$MNT/etc/resolv.conf" "$RESOLV_BACKUP" 2>/dev/null || true
cp --remove-destination /etc/resolv.conf "$MNT/etc/resolv.conf"

chroot "$MNT" /usr/bin/env -u STRATOSCAN_OPERATOR_CONF CONTROLS="$CONTROLS" RING="$RING" RTC_RECHARGEABLE="$RTC_RECHARGEABLE" GIVE="$GIVE" /bin/sh /opt/stratoscan-src/image/customize.sh

echo "== checks: the image must be a working unit with no per-unit secrets"
fail=0
# -L too: enablement links point at absolute paths, which resolve against the
# BUILD machine's filesystem from out here, not the image's.
must()    { [ -e "$MNT$1" ] || [ -L "$MNT$1" ] || { echo "  MISSING $1"; fail=1; }; }
mustnot() { [ ! -e "$MNT$1" ] || { echo "  MUST NOT SHIP $1"; fail=1; }; }
for f in /usr/bin/readsb /usr/local/share/tar1090/git/.stratoscan-commit /var/www/html/index.html \
         /opt/stratoscan/ota.py /opt/stratoscan/heartbeat.py /opt/stratoscan/tts/venv/bin/python \
         /usr/local/bin/dump978-fa /usr/bin/rtl_sdr /opt/stratoscan/radio-select.py \
         /etc/systemd/system/readsb.service.d/stratoscan-radio.conf \
         /etc/systemd/system/multi-user.target.wants/stratoscan-uat.service \
         /etc/systemd/system/multi-user.target.wants/stratoscan-radio.service \
         /etc/systemd/system/multi-user.target.wants/stratoscan-firstboot.service \
         /etc/systemd/system/multi-user.target.wants/stratoscan-events.service \
         /home/stratoscan/.config/systemd/user/default.target.wants/stratoscan-kiosk.service \
         /usr/bin/tailscale \
         /opt/stratoscan/os-update.py /opt/stratoscan/os-packages.json /usr/bin/dpkg-repack \
         /etc/systemd/system/timers.target.wants/stratoscan-os-update.timer \
         /etc/systemd/system/timers.target.wants/stratoscan-os-restart.timer \
         /etc/systemd/system/multi-user.target.wants/stratoscan-os-confirm.service \
         /var/www/html/vendor/maplibre-gl.mjs /var/www/html/vendor/maplibre-gl-worker.mjs \
         /opt/stratoscan/boot-cover.py /opt/stratoscan/controls.py \
         /etc/systemd/system/stratoscan-controls.service \
         /etc/cloud/cloud-init.disabled /etc/polkit-1/rules.d/05-stratoscan.rules \
         /etc/stratoscan/filter.nft /etc/systemd/system/stratoscan-filter.service \
         /etc/systemd/system/multi-user.target.wants/stratoscan-filter.service \
         /usr/local/share/tar1090/git/.stratoscan-db-commit \
         /opt/stratoscan/clock-floor.py /etc/systemd/system/stratoscan-clock-floor.service \
         /etc/systemd/system/timers.target.wants/stratoscan-clock-floor.timer \
         /etc/systemd/system/multi-user.target.wants/stratoscan-clock-floor-stop.service; do must "$f"; done
for f in /var/lib/stratoscan-relay/unit.key /var/lib/stratoscan-setup/setup.json \
         /var/lib/stratoscan-setup/hotspot-psk /var/lib/tailscale/tailscaled.state \
         /var/lib/stratoscan-setupd/hotspot-psk /var/lib/stratoscan-setupd/readsb.default.orig \
         /var/lib/stratoscan-relay/events.json /var/lib/stratoscan-relay/heartbeat.json \
         /var/lib/stratoscan-relay/watch-alerts.json /var/lib/stratoscan-relay/pair-keys.json \
         /var/lib/stratoscan-setupd/health-default-pending \
         /etc/xdg/autostart/piwiz.desktop /etc/sudoers.d/010_wiz-nopasswd \
         /etc/stratoscan/tls/unit.pem \
         /var/lib/stratoscan-ota/os-update.json \
         /etc/ssh/ssh_host_ed25519_key /etc/ssh/ssh_host_ecdsa_key /etc/ssh/ssh_host_rsa_key; do mustnot "$f"; done
# All the events service keeps is somebody's: no file of it, whatever its name.
events_files=$(find "$MNT/var/lib/stratoscan-events" ! -type d 2>/dev/null | sed "s|^$MNT||")
[ -z "$events_files" ] || { echo "  MUST NOT SHIP" $events_files; fail=1; }
# Added since the first image (2026-09-28), each checked as it ships:
# quiet boot (no Raspberry Pi splash, text or desktop; #72), the unused OS
# services off, speech held to one core (#53), and the control arc on only
# in an image built for it (CONTROLS), with nothing in its settings but that.
if [ "$CONTROLS" = "1" ]; then
  [ "$(cat "$MNT/etc/stratoscan/controls.json" 2>/dev/null)" = '{"enabled": true}' ] \
    || { echo "  control arc: controls.json is not {\"enabled\": true}"; fail=1; }
else
  mustnot /etc/stratoscan/controls.json
fi
# A give image has the flag, holding just "1"; any other has none (#48).
# Its health reports start on at first setup (#135), from that flag alone:
# no key and no heartbeat.json ship (both checked above); the radar makes
# them when it is set up.
if [ "$GIVE" = "1" ]; then
  [ "$(cat "$MNT/etc/stratoscan/give" 2>/dev/null)" = "1" ] || { echo "  give: /etc/stratoscan/give is not 1"; fail=1; }
else
  mustnot /etc/stratoscan/give
fi
grep -q "console=tty3" "$MNT/boot/firmware/cmdline.txt" || { echo "  quiet boot: cmdline.txt not quiet"; fail=1; }
# The base's "resize" makes a new card grow its root filesystem to the whole
# SD card on first boot; quiet boot rewrites the same line and must keep it.
grep -qw "resize" "$MNT/boot/firmware/cmdline.txt" || { echo "  cmdline.txt lost 'resize': a new card would never grow"; fail=1; }
grep -q "boot-cover.py" "$MNT/etc/xdg/labwc/autostart" || { echo "  quiet boot: the start-up cover is not in the session"; fail=1; }
grep -q "^dtoverlay=disable-bt" "$MNT/boot/firmware/config.txt" || { echo "  Bluetooth radio not off"; fail=1; }
for u in bluetooth.service cups.service udisks2.service wayvnc-control.service packagekit.service; do
  [ "$(readlink "$MNT/etc/systemd/system/$u")" = "/dev/null" ] || { echo "  $u is not masked"; fail=1; }
done
grep -q "^AllowedCPUs=" "$MNT/etc/systemd/system/stratoscan-tts.service" || { echo "  speech is not held to one core"; fail=1; }
# lighttpd's own unit, Debian's without the wait for the network (#93).
{ grep -q "^ExecStart=" "$MNT/etc/systemd/system/lighttpd.service" && ! grep -q "network-online" "$MNT/etc/systemd/system/lighttpd.service"; } \
  || { echo "  lighttpd waits for the network"; fail=1; }
# The setup certificate is made per unit on first boot (tls-cert.sh), never in
# the image: one baked in would be every unit's, and its key public.
# The ring this image was built for (RING, 3 unless asked).
[ "$(cat "$MNT/etc/stratoscan/ring" 2>/dev/null)" = "$RING" ] || { echo "  ring file missing or not $RING"; fail=1; }
# config.txt, which no release ever touches again, so what an image unit
# needs there has to be in it from the start:
CFGTXT=$MNT/boot/firmware/config.txt
# the last [section] line before a setting, or "[all]" when there is none;
# a setting under a [pi4] or [cm5] filter would not apply on a Pi 5.
section_of() { awk -v k="$1" '/^[[:space:]]*\[/{s=$0} $0 ~ k {print (s==""?"[all]":s); exit}' "$CFGTXT" | tr -d '[:space:]'; }
# - full USB current (#53): without it the display and both radios brown
#   out behind the case's regulator;
[ "$(section_of '^usb_max_current_enable=1')" = "[all]" ] \
  || { echo "  config.txt: usb_max_current_enable=1 missing or not under [all]"; fail=1; }
# - the fan's steps (70 C / 77 C);
for k in fan_temp2=70000 fan_temp3=77000; do
  [ "$(section_of "^[[:space:]]*dtparam=([^#]*,)?$k")" = "[all]" ] \
    || { echo "  config.txt: dtparam=$k missing or not under [all]"; fail=1; }
done
# - RTC charging exactly when the build asked for it.
if [ "$RTC_RECHARGEABLE" = "1" ]; then
  [ "$(section_of '^dtparam=rtc_bbat_vchg=3000000')" = "[all]" ] \
    || { echo "  config.txt: RTC charging asked for but not under [all]"; fail=1; }
else
  ! grep -q '^dtparam=rtc_bbat_vchg=' "$CFGTXT" || { echo "  config.txt charges the RTC cell, unasked"; fail=1; }
fi
grep -rq "^autologin-user=stratoscan" "$MNT/etc/lightdm/" || { echo "  autologin is not the kiosk user"; fail=1; }
# The connection filter (SR-10; IPv6 only, IPv4 is not filtered): there,
# enabled (above), and the file the unit loads is the one in this tree.
cmp -s "$REPO/deploy/stratoscan-filter.nft" "$MNT/etc/stratoscan/filter.nft" || { echo "  the connection filter is not this tree's"; fail=1; }
grep -q "^ExecStart=/usr/sbin/nft -f /etc/stratoscan/filter.nft" "$MNT/etc/systemd/system/stratoscan-filter.service" \
  || { echo "  the connection filter's unit does not load it"; fail=1; }
# And nft itself takes it, and the 443 redirect's file with it (2026-11-15).
# No test in the tree runs nft, and a file it refuses would only be found on
# a unit: the filter would stay off there, and the https one fails that
# unit's install. This is the image's own nft, the version a unit runs,
# asked only to check (-c), inside a network namespace of its own (unshare
# -n; the build runs as root), so the build machine's rules are neither read
# nor changed.
for f in filter https; do
  unshare -n chroot "$MNT" /usr/sbin/nft -c -f "/etc/stratoscan/$f.nft" \
    || { echo "  nft does not accept /etc/stratoscan/$f.nft"; fail=1; }
done
# The relay and the trust root (SR-32) are the ones this build was given, no
# more and no fewer, read back from the image. The installer in the chroot had
# no ROTATE_SIGNERS, and the image keeps no copy of the settings file.
if [ -n "$SIGNERS_GIVEN" ]; then
  [ "$(python3 "$SETTINGS" fingerprints "$MNT/opt/stratoscan/allowed_signers")" = "$SIGNERS_GIVEN" ] \
    || { echo "  the image's trust root is not the release key it was given"; fail=1; }
else
  mustnot /opt/stratoscan/allowed_signers
fi
[ "$(grep '^RELAY_DEFAULT = ' "$MNT/opt/stratoscan/heartbeat.py")" = "RELAY_DEFAULT = \"$RELAY_GIVEN\"" ] \
  || { echo "  the image's relay is not the one it was given"; fail=1; }
mustnot /opt/stratoscan-src/deploy/operator.conf
# The upstream pins (SR-35): what was built is the commit the installer names.
[ -n "$READSB_COMMIT" ] && [ "$(git -C "$MNT/usr/local/share/adsb-wiki/readsb-install/git" rev-parse HEAD 2>/dev/null)" = "$READSB_COMMIT" ] \
  || { echo "  readsb is not the pinned commit"; fail=1; }
[ -n "$TAR1090_DB_COMMIT" ] && [ "$(git -C "$MNT/usr/local/share/tar1090/git-db" rev-parse HEAD 2>/dev/null)" = "$TAR1090_DB_COMMIT" ] \
  || { echo "  the aircraft database is not the pinned commit"; fail=1; }
# The release floor (SR-28): when this build could count its commits, the
# image's record says so.
if [ -n "$BUILD_SERIAL" ]; then
  grep -q "\"serial\": $BUILD_SERIAL[,}]" "$MNT/var/lib/stratoscan-ota/installed.json" 2>/dev/null \
    || { echo "  the release floor (serial $BUILD_SERIAL) is not recorded"; fail=1; }
fi
# The clock floor (#143, 2026-12-13): a new radar with no network starts its
# clock no earlier than these files' mtimes, which came from the base image
# (a December radar said "Monday 5 October"). customize.sh stamps them with
# the build time; neither may be older than the day this build began, and
# timesyncd's is its own user's wherever the image has that user.
for f in /usr/lib/clock-epoch /var/lib/systemd/timesync/clock; do
  day=$(date -u -r "$MNT$f" +%Y%m%d 2>/dev/null || echo 0)
  [ "$day" -ge "$BUILD_DAY" ] || { echo "  clock floor: $f is from $day, older than this build ($BUILD_DAY)"; fail=1; }
done
if chroot "$MNT" id systemd-timesync >/dev/null 2>&1; then
  [ "$(chroot "$MNT" stat -c %U /var/lib/systemd/timesync/clock 2>/dev/null)" = systemd-timesync ] \
    || { echo "  clock floor: timesyncd's saved time is not systemd-timesync's"; fail=1; }
fi
[ "$fail" = 0 ] || { echo "IMAGE CHECKS FAILED"; exit 1; }
echo "  all checks passed"

echo "== manifest and Corresponding Source"
mkdir -p "$OUT/src"
READSB_GIT=$MNT/usr/local/share/adsb-wiki/readsb-install/git
TAR_GIT=$MNT/usr/local/share/tar1090/git
{
  echo "StratoScan factory image $VERSION (project commit $COMMIT, release floor ${BUILD_SERIAL:-not recorded})"
  echo "Base: $(basename "$BASE_URL")  sha256 $BASE_SHA256"
  echo "readsb: $(git -C "$READSB_GIT" describe --tags --always 2>/dev/null || echo '?') ($(git -C "$READSB_GIT" rev-parse HEAD 2>/dev/null || echo '?'); pinned $READSB_TAG $READSB_COMMIT)"
  echo "tar1090: $(cat "$TAR_GIT/.stratoscan-commit")"
  echo "tar1090-db: $(cat "$TAR_GIT/.stratoscan-db-commit")"
  echo "release signing key: ${SIGNERS_GIVEN:-none, so its radars take no updates}"
  [ -n "$RELAY_GIVEN" ] && echo "relay: set" || echo "relay: none"
  [ "$CONTROLS" = "1" ] && echo "control arc: on (Retro or Kitten with Dials)" || echo "control arc: off (no arc)"
  echo "rollout ring: $RING"
  [ "$RTC_RECHARGEABLE" = "1" ] && echo "RTC cell charging: on (ML-2020 only)" || echo "RTC cell charging: off"
  [ "$GIVE" = "1" ] && echo "managed radars: yes (asks the relay for a public address at setup; #48; health reports on from setup; #135)" || echo "managed radars: no"
  echo "dump978: $DUMP978_TAG ($DUMP978_COMMIT)"
  echo "piper-tts: $(chroot "$MNT" /opt/stratoscan/tts/venv/bin/pip show piper-tts | awk '/^Version/{print $2}')"
  echo
  echo "Installed packages:"
  chroot "$MNT" dpkg-query -W -f '${Package} ${Version}\n'
} > "$OUT/MANIFEST.txt"
( cd "$READSB_GIT" && git archive --prefix=readsb/ -o "$OUT/src/readsb-source.tar.gz" HEAD ) \
  || tar -C "$(dirname "$READSB_GIT")" -czf "$OUT/src/readsb-source.tar.gz" git
tar -C "$TAR_GIT/.." --exclude=.git -czf "$OUT/src/tar1090-source.tar.gz" git
PIPER_V=$(chroot "$MNT" /opt/stratoscan/tts/venv/bin/pip show piper-tts | awk '/^Version/{print $2}')
PIPER_SDIST=$(curl -fsSL "https://pypi.org/pypi/piper-tts/$PIPER_V/json" \
  | python3 -c "import json,sys; print(next(u['url'] for u in json.load(sys.stdin)['urls'] if u['packagetype']=='sdist'))")
curl -fsSL -o "$OUT/src/$(basename "$PIPER_SDIST")" "$PIPER_SDIST"
# By commit, so the source offered is exactly what was built (a tag can move).
curl -fsSL -o "$OUT/src/dump978-source.tar.gz" "https://github.com/flightaware/dump978/archive/$DUMP978_COMMIT.tar.gz"
cp "$HERE/SOURCES.md" "$OUT/SOURCES.md"

echo "== restore and seal"
rm -f "$MNT/etc/resolv.conf"
[ -e "$RESOLV_BACKUP" ] || [ -L "$RESOLV_BACKUP" ] && cp -a "$RESOLV_BACKUP" "$MNT/etc/resolv.conf"
# The first boot of every unit must generate its own machine id.
: > "$MNT/etc/machine-id"
unmount_image
trap - EXIT

echo "== compress"
command -v zerofree >/dev/null && { LOOP=$(losetup --find --show --partscan "$IMG"); zerofree "${LOOP}p2" || true; losetup -d "$LOOP"; }
NAME="stratoscan-$VERSION.img"
mv "$IMG" "$OUT/$NAME"
xz -T0 -6 "$OUT/$NAME"
( cd "$OUT" && sha256sum "$NAME.xz" > "$NAME.xz.sha256" )
ls -la "$OUT" "$OUT/src"
