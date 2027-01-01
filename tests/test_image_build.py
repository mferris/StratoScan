#!/usr/bin/env python3
"""The factory image's build switches and its config.txt checks (2026-12-03).

An image unit has no shell, so what it needs has to be right when it is
built: the release floor (a full-history checkout), its rollout ring, RTC
charging only when asked, and config.txt's USB current and fan steps under
[all]. The build itself needs root and an arm64 runner, so this checks the
scripts and runs build.sh's own config.txt reader on sample files.
"""
import pathlib
import re
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
BUILD = (ROOT / "image" / "build.sh").read_text()
CUSTOM = (ROOT / "image" / "customize.sh").read_text()
FLOW = (ROOT / ".github" / "workflows" / "image-build.yml").read_text()
INSTALL = (ROOT / "deploy" / "install-setup-server.sh").read_text()
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


# ---- the workflow ------------------------------------------------------------
check(re.search(r"actions/checkout@\S+.*\n\s+with:\n(\s+#.*\n)*\s+fetch-depth: 0\n", FLOW) is not None,
      "the workflow checks out the whole history, so the image records its release floor")
check(re.search(r"ring:\n(.*\n){1,3}\s+type: choice\n\s+options: \[\"3\", \"2\", \"1\"\]\n\s+default: \"3\"", FLOW) is not None,
      "the workflow offers rings 3, 2 and 1, 3 by default, never 0")
check(re.search(r"rtc_rechargeable:\n(.*\n){1,2}\s+type: boolean\n\s+default: false", FLOW) is not None,
      "RTC charging is a switch, off by default")
def run_blocks(text):
    """The lines of every `run: |` block, by indentation."""
    out, ind = [], None
    for line in text.splitlines():
        if ind is not None:
            if line.strip() and len(line) - len(line.lstrip()) <= ind:
                ind = None
            else:
                out.append(line)
                continue
        if line.strip() == "run: |":
            ind = len(line) - len(line.lstrip())
    return out


runs = run_blocks(FLOW)
check(runs and not any("github.event.inputs" in l for l in runs)
      and "INPUT_RING: ${{ github.event.inputs.ring }}" in FLOW and "INPUT_RTC: ${{ github.event.inputs.rtc_rechargeable }}" in FLOW,
      "every input reaches the shell as an environment variable, never pasted into a script")
check('case "$RING" in 1|2|3)' in FLOW, "the workflow refuses any other ring")

# ---- build.sh and customize.sh -----------------------------------------------
check('RING=${RING:-3}' in BUILD and 'case "$RING" in 1|2|3)' in BUILD, "build.sh: ring 3 unless asked, never 0")
check('RTC_RECHARGEABLE=${RTC_RECHARGEABLE:-0}' in BUILD, "build.sh: RTC charging off unless asked")
check('RING="$RING" RTC_RECHARGEABLE="$RTC_RECHARGEABLE" GIVE="$GIVE" /bin/sh /opt/stratoscan-src/image/customize.sh' in BUILD,
      "build.sh passes the ring, RTC charging and GIVE into the chroot")
check(re.search(r'RING="\$\{RING:-3\}" \\\n\s+RTC_RECHARGEABLE="\$\{RTC_RECHARGEABLE:-0\}" GIVE="\$\{GIVE:-0\}" sh deploy/install-setup-server.sh', CUSTOM) is not None,
      "customize.sh passes them to the installer")
check('= "$RING" ] || { echo "  ring file missing or not $RING"' in BUILD, "the image's ring file is checked against the build's")
check("rollout ring: $RING" in BUILD and "RTC cell charging:" in BUILD, "MANIFEST.txt says which ring and whether the cell is charged")
check(re.search(r"printf '\\n\[all\]\\n# StratoScan: trickle-charge", INSTALL) is not None,
      "the installer puts RTC charging under its own [all], as the fan steps and USB current")

# ---- nothing the events service keeps may ship ---------------------------------
part = re.search(r"^events_files=.*\n.*fail=1; \}$", BUILD, re.M)
check(part is not None and "/var/lib/stratoscan-events/" not in BUILD, "build.sh looks at every file of the events service, by no list of names")


def ships(*names, folder=True):
    with tempfile.TemporaryDirectory() as mnt:
        d = pathlib.Path(mnt) / "var/lib/stratoscan-events"
        if folder:
            (d / "sub").mkdir(parents=True)
        for n in names:
            (d / n).write_text("x")
        r = subprocess.run(["sh", "-c", "set -eu\nMNT=\"$1\"\nfail=0\n" + part.group(0) + "\necho $fail", "sh", mnt], capture_output=True, text=True)
        return r.stdout.split()[-1:] == ["0"]


check(ships() and ships(folder=False), "an empty folder, or none, is fine")
check(not any(ships(n) for n in ("seen.json", "anything-new.json", "sub/x.tmp", ".hidden")), "any file stops the build")

# ---- build.sh's config.txt reader, on sample files -----------------------------
m = re.search(r"^section_of\(\) \{.*\}$", BUILD, re.M)
check(m is not None, "build.sh has its section_of reader")


def section(cfg_text, pattern):
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
        f.write(cfg_text)
    script = f'CFGTXT="{f.name}"\n{m.group(0)}\nsection_of "$1"\n'
    return subprocess.run(["sh", "-c", script, "sh", pattern], capture_output=True, text=True).stdout.strip()


FAN = "^[[:space:]]*dtparam=([^#]*,)?fan_temp2=70000"
if m:
    check(section("usb_max_current_enable=1\n", "^usb_max_current_enable=1") == "[all]", "a setting with no section is under [all]")
    check(section("[cm5]\ndtoverlay=x\n[all]\nusb_max_current_enable=1\n", "^usb_max_current_enable=1") == "[all]",
          "a setting after [all] is under [all]")
    check(section("[all]\n[cm5]\nusb_max_current_enable=1\n", "^usb_max_current_enable=1") == "[cm5]",
          "a setting after a [cm5] filter is found under [cm5], so the build fails")
    check(section("[all]\ndtoverlay=x\n", "^usb_max_current_enable=1") == "", "a missing setting is found nowhere")
    check(section("[all]\ndtparam=fan_temp1=60000,fan_temp2=70000\n", FAN) == "[all]",
          "a fan step among several on one line counts, as the installer's own check")
    check(section("[all]\n#dtparam=fan_temp2=70000\n", FAN) == "", "a commented-out fan step does not")
    # what the installer writes, appended to a config.txt that ends in a filter
    tail = ("\n[all]\n# StratoScan: steadier fan steps in the case (default 67.5C / 75C)\n"
            "dtparam=fan_temp2=70000\ndtparam=fan_temp3=77000\n"
            "\n[all]\n# StratoScan: full USB current when powered by the case regulator (#53)\nusb_max_current_enable=1\n"
            "\n[all]\n# StratoScan: trickle-charge the rechargeable ML-2020 RTC cell\ndtparam=rtc_bbat_vchg=3000000\n")
    base = "[cm4]\notg_mode=1\n[cm5]\ndtoverlay=dwc2,dr_mode=host\n"
    for pat in ("^usb_max_current_enable=1", FAN, "^dtparam=rtc_bbat_vchg=3000000"):
        check(section(base + tail, pat) == "[all]", f"after a [cm5] filter, the installer's lines land under [all] ({pat[:24]})")

print(f"\n{fails} failed" if fails else "\nall passed")
sys.exit(1 if fails else 0)
