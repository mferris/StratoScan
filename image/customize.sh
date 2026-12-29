#!/bin/sh
# Runs INSIDE the image (chroot). Turns stock Raspberry Pi OS into a
# StratoScan unit that boots straight into the kiosk and the setup hotspot.
# Facts about the base come from image/inspect.sh, not assumptions:
#   - uid 1000 is a placeholder user "pi" (login shell nologin);
#   - lightdm auto-logs-in "rpi-first-boot-wizard", which runs piwiz
#     (/etc/xdg/autostart/piwiz.desktop) with passwordless sudo
#     (/etc/sudoers.d/010_wiz-nopasswd);
#   - SSH is not enabled (and stays that way).
set -eu
KIOSK_USER=stratoscan

echo "== kiosk user: pi -> $KIOSK_USER (password locked; it only ever auto-logs-in)"
if id pi >/dev/null 2>&1; then
  usermod -l "$KIOSK_USER" -d "/home/$KIOSK_USER" -m -s /bin/bash pi
  groupmod -n "$KIOSK_USER" pi
fi
passwd -l "$KIOSK_USER" >/dev/null

echo "== replace the first-boot wizard with the kiosk session"
rm -f /etc/xdg/autostart/piwiz.desktop /etc/sudoers.d/010_wiz-nopasswd
if id rpi-first-boot-wizard >/dev/null 2>&1; then userdel -r rpi-first-boot-wizard 2>/dev/null || userdel rpi-first-boot-wizard; fi
for f in /etc/lightdm/lightdm.conf /etc/lightdm/lightdm.conf.d/*.conf; do
  [ -f "$f" ] && sed -i -E "s/^autologin-user=.*/autologin-user=$KIOSK_USER/" "$f"
done
grep -rq "^autologin-user=$KIOSK_USER" /etc/lightdm/ || { echo "autologin not set"; exit 1; }
systemctl disable userconfig.service >/dev/null 2>&1 || true

echo "== hostname"
echo stratoscan > /etc/hostname
sed -i -E 's/^127\.0\.1\.1\s.*/127.0.1.1\tstratoscan/' /etc/hosts

echo "== StratoScan itself (installer, chroot mode)"
apt-get update -q >/dev/null
cd /opt/stratoscan-src
# From build.sh: CONTROLS (1, the default, turns the control arc on), RING
# (the rollout ring, 3 unless asked), RTC_RECHARGEABLE (1 charges an
# ML-2020 cell; 0, the default, never does) and GIVE (1: a managed
# radar, which asks the relay for a public address; #48).
STRATOSCAN_CHROOT=1 KIOSK_USER="$KIOSK_USER" CONTROLS="${CONTROLS:-1}" RING="${RING:-3}" \
  RTC_RECHARGEABLE="${RTC_RECHARGEABLE:-0}" GIVE="${GIVE:-0}" sh deploy/install-setup-server.sh
# The operator's settings are on the unit now, where a later run of the
# installer (first boot's too) finds and keeps them. A copy left here would
# put this build's back over any that an update brings.
rm -f deploy/operator.conf

echo "== first boot finishes the job live"
install -m 0644 image/stratoscan-firstboot.service /etc/systemd/system/
systemctl enable stratoscan-firstboot.service >/dev/null

echo "== tidy"
apt-get clean
rm -rf /var/lib/apt/lists/* /tmp/* /root/.cache

echo "== the clock floor: this build's time, not the base image's"
# #143, 2026-12-13: a new radar with no network and an RTC never set showed
# "Monday 5 October" in December. systemd and timesyncd start the clock no
# earlier than the mtime of /usr/lib/clock-epoch and of timesyncd's saved
# time, and both still carried the base image's date (image/base.env). Both
# are stamped last, so nothing in the build moves them after; build.sh
# checks they are no older than the build's day. timesyncd's file is its
# own user's, as timesyncd makes it, so it can keep it current itself.
# Raspberry Pi OS's fake-hwclock, where the base has it, keeps a saved time
# too, read forward-only at boot: brought to now as well.
touch /usr/lib/clock-epoch
install -d -m 0755 /var/lib/systemd/timesync
touch /var/lib/systemd/timesync/clock
if id systemd-timesync >/dev/null 2>&1; then
  chown systemd-timesync:systemd-timesync /var/lib/systemd/timesync /var/lib/systemd/timesync/clock
fi
if [ -f /etc/fake-hwclock.data ]; then date -u '+%Y-%m-%d %H:%M:%S' > /etc/fake-hwclock.data; fi
