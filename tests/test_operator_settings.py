#!/usr/bin/env python3
"""The relay and the release key are the operator's, never the source's.

- The source names neither: no tracked file has a relay's address, a release
  key or a key's fingerprint in it.
- deploy/operator.conf is parsed, never run, and anything not right is refused.
- The installer takes them from that file; without it a radar keeps what it
  has, whichever way its heartbeat.py holds its relay, and a new radar has
  none. Another key on a radar that trusts one still needs ROTATE_SIGNERS.
- An update built by scripts/release.sh keeps the relay on a radar whose
  updater and heartbeat.py are from before all this.
- A radar with no key refuses every release without a failed check.

The installer's own lines are run against temporary folders, with throwaway
keys. Nothing is installed.

Run: python3 tests/test_operator_settings.py
"""
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEPLOY = ROOT / "deploy"
sys.path.insert(0, str(ROOT / "tests"))
for name in [n for n in os.environ if n.startswith("STRATOSCAN_")] + ["ROTATE_SIGNERS"]:
    os.environ.pop(name, None)
INST = (DEPLOY / "install-setup-server.sh").read_text()
BUILD = (ROOT / "image" / "build.sh").read_text()
CUSTOM = (ROOT / "image" / "customize.sh").read_text()
FLOW = (ROOT / ".github" / "workflows" / "image-build.yml").read_text()
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


tmp = pathlib.Path(tempfile.mkdtemp())
ops = module(DEPLOY / "operator-settings.py", "operator_settings")
count = 0


def new_dir():
    global count
    count += 1
    d = tmp / f"d{count}"
    d.mkdir()
    return d


def make_key(name):
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", f"{name} releases", "-f", tmp / name], check=True)
    pub = (tmp / f"{name}.pub").read_text().strip()
    fp = subprocess.run(["ssh-keygen", "-l", "-f", tmp / f"{name}.pub"], capture_output=True, text=True, check=True).stdout.split()[1]
    return pub, fp


OURS, OURS_FP = make_key("ours")
THEIRS, THEIRS_FP = make_key("theirs")
URL, OTHER_URL = "https://relay.example.com", "https://other.example.net"

# ---- the source names no operator's value -------------------------------------
files = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                       capture_output=True, text=True, check=True).stdout.split("\0")
KEYS = re.compile(r"(?:ssh-ed25519|ssh-rsa|ecdsa-sha2-\S+|sk-\S+) AAAA[A-Za-z0-9+/]{40,}|SHA256:[A-Za-z0-9+/]{43}")
RELAYS = re.compile(r"https://relay\.([a-z0-9.-]+)", re.I)
found = []
for name in filter(None, files):
    try:
        text = (ROOT / name).read_text()
    except (OSError, UnicodeDecodeError):
        continue
    if KEYS.search(text):
        found.append(f"{name}: a key or a fingerprint")
    for host in RELAYS.findall(text):
        if not re.fullmatch(r"(example(\.(com|net|org|invalid))?|invalid|test)", host.lower().strip(".")):
            found.append(f"{name}: a relay's address")
check(not found, "no tracked file has a release key, a fingerprint or a relay's address in it " + "; ".join(sorted(set(found))))
check(re.findall(r"^RELAY_DEFAULT.*$", (DEPLOY / "heartbeat.py").read_text(), re.M) == ['RELAY_DEFAULT = ""'],
      "heartbeat.py's relay is blank in the source")
check(not (DEPLOY / "allowed_signers").exists(), "there is no trust root in the source")
check("deploy/operator.conf" in (ROOT / ".gitignore").read_text().splitlines() and "deploy/operator.conf" not in files,
      "the operator's file is ignored by git, and is not in it")

# ---- the file is parsed strictly --------------------------------------------------
marker = tmp / "ran"


def tool(*args, conf=None, env=None, cwd=None):
    e = dict(os.environ, **(env or {}))
    if conf is not None:
        f = new_dir() / "operator.conf"
        f.write_bytes(conf if isinstance(conf, bytes) else conf.encode())
        e["STRATOSCAN_OPERATOR_CONF"] = str(f)
    return subprocess.run([sys.executable, str(DEPLOY / "operator-settings.py"), *map(str, args)],
                          capture_output=True, text=True, env=e, cwd=cwd)


def conf_text(relay=URL, *keys):
    return f"# mine\n\nSTRATOSCAN_RELAY_URL={relay}\n" + "".join(f"STRATOSCAN_SIGNER={k}\n" for k in keys)


r = tool("relay", conf=conf_text(URL, OURS))
check(r.returncode == 0 and r.stdout == URL + "\n", "the relay is read")
r = tool("signers", conf=conf_text(URL, OURS, THEIRS, OURS))
check(r.stdout.split("\n")[:-1] == [f"{n} {' '.join(k.split()[:2])}" for k in (OURS, THEIRS)
                                    for n in ("stratoscan-release", "flightradar-release")],
      "the keys come out as an allowed_signers file, under both names an updater may ask for")
check(tool("fingerprints", conf=conf_text(URL, OURS)).stdout.strip() == OURS_FP, "the fingerprint is the one ssh-keygen prints")
example = (DEPLOY / "operator.example.conf").read_text()
r = tool("relay", conf=example)
check(r.returncode == 0 and r.stdout == "\n" and tool("signers", conf=example).stdout == "", "the example file is valid, and sets nothing")
filled = example.replace("\nSTRATOSCAN_RELAY_URL=\n", f"\nSTRATOSCAN_RELAY_URL={URL}\n").replace("\nSTRATOSCAN_SIGNER=\n", f"\nSTRATOSCAN_SIGNER={OURS}\n")
check(tool("relay", conf=filled).stdout.strip() == URL and tool("fingerprints", conf=filled).stdout.strip() == OURS_FP,
      "filled in, it sets both")
check(tool("relay", conf=conf_text("https://relay.example.com:8443")).returncode == 0, "a port is allowed")
check(tool("relay", conf=conf_text("HTTPS://Relay.Example.com:65535")).stdout.strip() == "https://relay.example.com:65535", "capitals come out small")
check(tool("relay", conf=conf_text("none")).stdout == "\n", '"none" is no relay')
check(tool("relay", conf=conf_text(URL).replace("\n", "\r\n")).stdout.strip() == URL, "so are Windows line ends")
for bad in ("http://relay.example.com", URL + "/", URL + "/v1", URL + "?a=b", URL + "#x", "https://u:p@relay.example.com",
            f'"{URL}"', "relay.example.com", "https://", "https://relay", "https://relay..example.com", "https://-a.example.com",
            URL + '"; import os #', "https://relay.example.com x", f"$(touch {marker})", f"`touch {marker}`",
            URL + ":0", URL + ":65536", URL + ":99999"):
    r = tool("relay", conf=conf_text(bad))
    check(r.returncode != 0 and r.stdout == "" and "line 3" in r.stderr, f"a relay of {bad[:34]!r} is refused")
kind, blob = OURS.split()[:2]
for bad, what in ((blob, "no type"), (f"{kind} {blob[:-8]}", "cut short"), (f"ssh-rsa {blob}", "another type's name"),
                  (f"{kind} AAAA", "not a key"), (f"stratoscan-release {OURS}", "a name before it"), (f"{kind}", "a type alone"),
                  (f'command="x" {OURS}', "options before it"), ("-----BEGIN OPENSSH PRIVATE KEY-----", "a private key's first line")):
    r = tool("signers", conf=conf_text(URL, bad))
    check(r.returncode != 0 and r.stdout == "", f"a key with {what} is refused")
for bad, what in ((f"touch {marker}\n", "a command"), (f"export STRATOSCAN_RELAY_URL={URL}\n", "export"),
                  (f" STRATOSCAN_RELAY_URL={URL}\n", "a space first"), (f"STRATOSCAN_RELAY={URL}\n", "a misspelled name"),
                  (f"STRATOSCAN_RELAY_URL={URL}\nSTRATOSCAN_RELAY_URL={OTHER_URL}\n", "two relays"),
                  ("STRATOSCAN_RELAY_URL=https://relay.éxample.com\n", "an accented letter")):
    check(tool("relay", conf=bad).returncode != 0, f"a file with {what} is refused")
check(not marker.exists(), "and nothing in any of them was run")
r = tool("relay", env={"STRATOSCAN_OPERATOR_CONF": str(tmp / "missing")})
check(r.returncode != 0, "a file that is named but isn't there is an error, not 'none'")

# ---- the installer, on a radar ------------------------------------------------------
settle = INST[INST.index("SETTLED=$(mktemp -d)"):INST.index('echo "== packages =="')]
place = INST[INST.index('install -m 0755 "$SETTLED/heartbeat.py"'):INST.index("# Which release this unit starts from")]
check("heartbeat.py" not in re.search(r"for f in setupd\.py.*?; do", INST, re.S).group(0),
      "heartbeat.py is not among the programs copied as they are in the source")
check(INST.index("sh deploy/migrate-names.sh") < INST.index(settle) < INST.index(place) and place.count("\nfi\n") == 1
      and not re.search(r"(?m)^[^#\n]*allowed_signers", INST.replace(settle, "").replace(place, "")),
      "the installer settles both before it installs anything, and puts them in place once")
checkout = new_dir()
(checkout / "deploy").mkdir()
for f in ("heartbeat.py", "operator-settings.py"):
    shutil.copy(DEPLOY / f, checkout / "deploy")


def install(opt, conf=None, rotate=None):
    """The installer's own lines, on a radar whose /opt/stratoscan is `opt`."""
    f = checkout / "deploy" / "operator.conf"
    if conf is None:
        f.unlink(missing_ok=True)
    else:
        f.write_text(conf)
    bindir = tmp / "bin"
    bindir.mkdir(exist_ok=True)
    if not (bindir / "python3").exists():
        (bindir / "python3").symlink_to(sys.executable)
    sh = ("set -e\numask 022\n" + settle + 'install -d -m 0755 /opt/stratoscan\n' + place).replace("/opt/stratoscan", str(opt)).replace("/var/lib/stratoscan-ota", str(opt) + "-ota")
    env = dict(os.environ, PATH=f"{bindir}{os.pathsep}{os.environ['PATH']}", TMPDIR=str(tmp))
    if rotate:
        env["ROTATE_SIGNERS"] = rotate
    return subprocess.run(["sh", "-c", sh], cwd=checkout, env=env, capture_output=True, text=True)


def relay_of(opt, env=None):
    """What the installed heartbeat.py uses, as a service loads it."""
    r = subprocess.run([sys.executable, "-c", "import importlib.util as u, sys\ns = u.spec_from_file_location('hb', sys.argv[1])\n"
                        "m = u.module_from_spec(s); s.loader.exec_module(m); print(m.RELAY_URL)", str(opt / "heartbeat.py")],
                       capture_output=True, text=True, env=dict(os.environ, **(env or {})))
    return r.stdout.strip() if r.returncode == 0 else r.stderr


def trusts(opt):
    return ops.signers_keys((opt / "allowed_signers").read_text())


def signers_file(*keys, names=("stratoscan-release", "flightradar-release")):
    return "# the trust root\n" + "".join(f"{n} {k}\n" for k in keys for n in names)


# A new radar.
opt = new_dir() / "opt"
r = install(opt)
check(r.returncode == 0 and relay_of(opt) == "" and not (opt / "allowed_signers").exists(),
      "a new radar without settings has no relay and no key " + r.stderr)
notes = [l for l in r.stdout.splitlines() if l.startswith("  no ")]
check(len(notes) == 2 and "no relay" in r.stdout and "takes no updates" in r.stdout
      and r.stdout.count("deploy/operator.example.conf") == 2, "and the installer says so, and how to set them, in two lines")
check('cat "$SETTLED/notes"' in INST and INST.index('cat "$SETTLED/notes"') > INST.index("privileged paths are refused"),
      "and again at the end of the run")
status = pathlib.Path(f"{opt}-ota") / "status.json"
status.parent.mkdir()
status.write_text(json.dumps({"state": "no_key"}, indent=1))
r = install(opt)
check(r.returncode == 0 and status.exists(), "without a key, the screens go on saying updates are off")
r = install(opt, conf_text(URL, OURS))
check(r.returncode == 0 and not status.exists(), "with one, they stop")
status.write_text(json.dumps({"state": "ok"}, indent=1))
r = install(opt, conf_text(URL, OURS))
check(r.returncode == 0 and status.exists(), "any other state is left alone")
check(r.returncode == 0 and relay_of(opt) == URL and trusts(opt) == [ops.pub_line(OURS)],
      "run again with settings, it gets both, with nothing to rotate")
check(oct((opt / "allowed_signers").stat().st_mode & 0o777) == "0o644" and oct((opt / "heartbeat.py").stat().st_mode & 0o777) == "0o755",
      "readable by every service")
before = (opt / "allowed_signers").read_bytes()
r = install(opt)
check(r.returncode == 0 and relay_of(opt) == URL and (opt / "allowed_signers").read_bytes() == before and "no re" not in r.stdout,
      "and again from a fresh checkout with none, it keeps both")
check(relay_of(opt, {"STRATOSCAN_RELAY_URL": OTHER_URL}) == OTHER_URL and relay_of(opt, {"STRATOSCAN_RELAY_URL": ""}) == "",
      "STRATOSCAN_RELAY_URL in a service's environment still wins, and set to nothing still means none")
install(opt, conf_text(OTHER_URL))
check(relay_of(opt) == OTHER_URL and trusts(opt) == [ops.pub_line(OURS)], "settings with a relay alone change it and keep the key")
check(not list(opt.glob("*.new")), "nothing half-written is left behind")

# Another key.
r = install(opt, conf_text(URL, THEIRS))
check(r.returncode != 0 and "ROTATE_SIGNERS" in r.stderr and THEIRS_FP in r.stderr
      and trusts(opt) == [ops.pub_line(OURS)] and relay_of(opt) == OTHER_URL,
      "another key on a radar that trusts one is refused, by its fingerprint, and nothing is changed")
check(install(opt, conf_text(URL, OURS, THEIRS)).returncode != 0, "so is one more key beside it")
check(install(opt, conf_text(URL, THEIRS), rotate=OURS_FP).returncode != 0, "and ROTATE_SIGNERS for some other key")
r = install(opt, conf_text(URL, OURS, THEIRS), rotate=THEIRS_FP)
check(r.returncode == 0 and len(trusts(opt)) == 2, "given the new key's fingerprint as ROTATE_SIGNERS, it takes both")
r = install(opt, conf_text(URL, THEIRS))
check(r.returncode == 0 and trusts(opt) == [ops.pub_line(THEIRS)] and OURS_FP in r.stdout,
      "and then the old one can go, which needs no rotation and is said")
opt = new_dir()
(opt / "allowed_signers").write_text("stratoscan-release not-a-key\n")
(opt / "heartbeat.py").write_text(f'RELAY_DEFAULT = "{URL}"\n')
r = install(opt)
check(r.returncode == 0 and (opt / "allowed_signers").read_text() == "stratoscan-release not-a-key\n", "a damaged trust root is left as it is")
check(install(opt, conf_text(URL, OURS)).returncode != 0 and install(opt, conf_text(URL, OURS), rotate=OURS_FP).returncode == 0,
      "and replaced only on purpose")
opt = new_dir()
(opt / "allowed_signers").write_text("# no key\n")
check(install(opt, conf_text(URL, OURS)).returncode == 0 and trusts(opt) == [ops.pub_line(OURS)], "one with no key in it takes the operator's")


# Radars installed before the RELAY_DEFAULT line, in each form heartbeat.py had.
def old_style(form, signers):
    d = new_dir()
    if form == "listed":
        text = (f'import os\nMAINTAINER_RELAY_URL = "{URL}"\nMAINTAINER_KEYS = frozenset({{"{OURS_FP}"}})\n')
    else:
        text = f'import os\nRELAY_URL = os.environ.get("{form}", "{URL}")\n'
    (d / "heartbeat.py").write_text(text)
    if signers is not None:
        (d / "allowed_signers").write_text(signers)
    return d


for form in ("listed", "STRATOSCAN_RELAY_URL", "FLIGHTRADAR_RELAY_URL"):
    d = old_style(form, signers_file(OURS))
    before = (d / "allowed_signers").read_bytes()
    r = install(d)
    check(r.returncode == 0 and relay_of(d) == URL and (d / "allowed_signers").read_bytes() == before,
          f"an older radar ({form}) keeps its relay and its key with no settings file {r.stderr}")
    install(d)
    check(relay_of(d) == URL, "and at the run after that")
for signers, want, what in ((None, URL, "no file"), ("", URL, "an empty file"), ("a broken line\n", URL, "a damaged file"),
                            (signers_file(OURS, THEIRS), URL, "the key among others"), (signers_file(OURS, names=("flightradar-release",)), URL, "the older name alone"),
                            (signers_file(THEIRS), "", "only another key")):
    d = old_style("listed", signers)
    r = install(d)
    check(r.returncode == 0 and relay_of(d) == want, f"the rule its heartbeat.py had still holds: {what}, {'the relay' if want else 'none'}")
for damage in ("", "RELAY = 1\n", 'RELAY_DEFAULT = "x"\nRELAY_DEFAULT = "y"\n'):
    d = new_dir()
    (d / "heartbeat.py").write_text(damage)
    r = install(d)
    check(r.returncode != 0 and "STRATOSCAN_RELAY_URL" in r.stderr and (d / "heartbeat.py").read_text() == damage,
          "a heartbeat.py that doesn't say which relay stops the installer before it is replaced")
    check(install(d, conf_text(URL)).returncode == 0 and relay_of(d) == URL, "and naming the relay gets past it")

for signers in (signers_file(OURS), "a broken line\n"):
    d = new_dir()
    (d / "allowed_signers").write_text(signers)
    r = install(d)
    check(r.returncode != 0 and "STRATOSCAN_RELAY_URL" in r.stderr and not (d / "heartbeat.py").exists(),
          "so does one that is missing from a radar with a trust root")
    r = install(d, conf_text("none"))
    check(r.returncode == 0 and relay_of(d) == "" and "no relay" in r.stdout and (d / "allowed_signers").read_text() == signers,
          'and "none" goes on without a relay')

# A radar taken over by another operator does not keep the first one's relay.
for style in ("new", "listed"):
    d = old_style("listed", signers_file(OURS))
    if style == "new":
        (d / "heartbeat.py").write_text(f'import os\nRELAY_DEFAULT = "{URL}"\nRELAY_URL = os.environ.get("STRATOSCAN_RELAY_URL", RELAY_DEFAULT)\n')
    was = (d / "heartbeat.py").read_bytes()
    r = install(d, conf_text("", THEIRS), rotate=THEIRS_FP)
    check(r.returncode != 0 and "another operator's" in r.stderr and trusts(d) == [ops.pub_line(OURS)] and (d / "heartbeat.py").read_bytes() == was,
          f"a radar ({style}) given only somebody else's key stops and asks which relay, with nothing changed")
    r = install(d, conf_text("", OURS))
    check(r.returncode == 0 and relay_of(d) == URL, "its own key alone keeps the relay")
    r = install(d, conf_text("none", THEIRS), rotate=THEIRS_FP)
    check(r.returncode == 0 and relay_of(d) == "" and trusts(d) == [ops.pub_line(THEIRS)], '"none" takes the relay away')

# ---- the image --------------------------------------------------------------------------
step = FLOW.split("- name: The operator's settings")[1].split("- name: Tools")[0]
check("${{ secrets.STRATOSCAN_RELAY_URL }}" in step and "${{ secrets.STRATOSCAN_SIGNERS }}" in step and "${{" not in step.split("run: |")[1],
      "the workflow takes both from repository secrets, which logs mask, through the environment only")
body = "\n".join(l[10:] for l in step.split("run: |\n")[1].splitlines())


def flow(relay, signers, publish="false"):
    d = new_dir()
    (d / "deploy").mkdir()
    shutil.copy(DEPLOY / "operator-settings.py", d / "deploy")
    r = subprocess.run(["bash", "-e", "-c", body], cwd=d, capture_output=True, text=True, env=dict(
        os.environ, PATH=f"{tmp / 'bin'}{os.pathsep}{os.environ['PATH']}", STRATOSCAN_RELAY_URL=relay, STRATOSCAN_SIGNERS=signers, INPUT_PUBLISH=publish))
    return r, d / "deploy" / "operator.conf"


r, f = flow(URL, f"{OURS}\n{THEIRS}\n", "true")
check(r.returncode == 0 and "::" not in r.stdout and tool("relay", env={"STRATOSCAN_OPERATOR_CONF": str(f)}).stdout.strip() == URL
      and len(tool("fingerprints", env={"STRATOSCAN_OPERATOR_CONF": str(f)}).stdout.split()) == 2, "with both set, the build gets both " + r.stderr)
r, f = flow("", "")
check(r.returncode == 0 and r.stdout.count("::warning::") == 2, "with neither it goes on, and warns of each")
for relay, keys in (("", ""), (URL, ""), ("", OURS)):
    r, f = flow(relay, keys, "true")
    check(r.returncode != 0 and "never published" in r.stdout, f"but is not published ({'no relay' if not relay else 'no key'})")
for relay, keys in ((f"$(touch {marker})", OURS), (f'{URL}"; touch {marker}; "', OURS), (URL, f"`touch {marker}`"),
                    (f"{URL}\nSTRATOSCAN_SIGNER={THEIRS}", OURS)):
    r, f = flow(relay, keys)
    check(r.returncode != 0 and not marker.exists() and not f.exists(), "a variable that is a command or a second line is refused, and never run")
check(FLOW.index("The operator's settings") < FLOW.index("sh image/build.sh"), "it is settled before the build")
given = BUILD.split('SIGNERS_LINES=$(')[1].split("# Which release this image starts from")[0]
mnt = new_dir()
(mnt / "opt/stratoscan-src/deploy").mkdir(parents=True)
f = new_dir() / "operator.conf"
f.write_text(conf_text(URL, OURS, THEIRS))
subprocess.run(["sh", "-eu", "-c", "SIGNERS_LINES=$(" + given], check=True, env=dict(
    os.environ, PATH=f"{tmp / 'bin'}{os.pathsep}{os.environ['PATH']}", SETTINGS=str(DEPLOY / "operator-settings.py"), RELAY_GIVEN=URL,
    MNT=str(mnt), STRATOSCAN_OPERATOR_CONF=str(f)))
copied = {"STRATOSCAN_OPERATOR_CONF": str(mnt / "opt/stratoscan-src/deploy/operator.conf")}
check(tool("relay", env=copied).stdout.strip() == URL and sorted(tool("fingerprints", env=copied).stdout.split()) == sorted((OURS_FP, THEIRS_FP)),
      "build.sh hands the installer in the image the same values")
check(BUILD.index("operator.conf\"\n# Which release") < BUILD.index("image/customize.sh\n") < BUILD.index('= "$SIGNERS_GIVEN" ]')
      < BUILD.index("IMAGE CHECKS FAILED") and CUSTOM.index("sh deploy/install-setup-server.sh") < CUSTOM.index("rm -f deploy/operator.conf")
      and "mustnot /opt/stratoscan-src/deploy/operator.conf" in BUILD, "then checks them in the finished image, which keeps no copy of the file")
relay_check = re.search(r"^\[ \"\$\(grep '\^RELAY_DEFAULT.*?fail=1; \}$", BUILD, re.M | re.S).group(0)
for made, given_url, want in ((URL, URL, "0"), ("", "", "0"), (URL, "", "1"), ("", URL, "1"), (OTHER_URL, URL, "1")):
    (mnt / "opt/stratoscan").mkdir(exist_ok=True)
    (mnt / "opt/stratoscan/heartbeat.py").write_text(ops.stamped((DEPLOY / "heartbeat.py").read_text(), made))
    out = subprocess.run(["sh", "-c", f'fail=0\n{relay_check}\nprintf "%s" "$fail"'], capture_output=True, text=True,
                         env=dict(os.environ, MNT=str(mnt), RELAY_GIVEN=given_url)).stdout
    check(out[-1:] == want, f"the image check {'passes' if want == '0' else 'fails'} for {made or 'no relay'} when given {given_url or 'none'}")


# ---- an update, through the updater already on radars --------------------------------------
def release_and_update():
    from test_release_signing import World
    old = {}
    # The last commit before the source stopped naming a relay.
    for name in ("ota.py", "heartbeat.py", "release.sh"):
        g = subprocess.run(["git", "-C", str(ROOT), "show", f"e8c07ed:{'scripts' if name == 'release.sh' else 'deploy'}/{name}"], capture_output=True, text=True)
        if g.returncode:
            print("SKIPPED: this checkout's history does not reach the older updater")
            return
        old[name] = g.stdout
    # Its operator's own values, out; this test's, in.
    old["heartbeat.py"] = re.sub(r'(?m)^MAINTAINER_RELAY_URL = .*$', f'MAINTAINER_RELAY_URL = "{URL}"', old["heartbeat.py"])
    old_release = old.pop("release.sh")
    w = World()
    try:
        pub = " ".join(w.pub.split()[:2])
        fp = ops.fingerprint(ops.pub_line(pub))
        old["heartbeat.py"] = re.sub(r'(?m)^MAINTAINER_KEYS = .*$', f'MAINTAINER_KEYS = frozenset({{"{fp}"}})', old["heartbeat.py"])
        # A release of this tree, by the real script.
        repo = pathlib.Path(w.repo)
        for f in DEPLOY.iterdir():
            if f.is_file() and f.name != "operator.conf":
                (repo / "deploy" / f.name).unlink(missing_ok=True)
                shutil.copy(f, repo / "deploy", follow_symlinks=False)
        for d in ("sounds", "vendor"):
            (repo / d).mkdir()
            (repo / d / "placeholder").touch()
        (repo / "index.html").write_text("<html>new</html>\n")
        (repo / ".gitignore").write_text("deploy/operator.conf\ndist/\n")
        (repo / "scripts/check-vendor.py").write_text("")
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", "-C", str(repo)]
        for a in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-q", "-m", "one"]):
            subprocess.run([*git, *a], check=True, capture_output=True)
        w.settings(f"STRATOSCAN_RELAY_URL={URL}\nSTRATOSCAN_SIGNER={pub}\n")
        r = w.release_sh("2026.01.03.1", "--dry-run", "--skip-os-pins", "--ring", "3")
        out = repo / "dist" / "2026.01.03.1"
        check(r.returncode == 0 and (out / "manifest.json").exists(), "a release of this tree builds: " + r.stderr[-300:])
        script = repo / "scripts" / "release.sh"
        kept = script.read_text()
        script.write_text(old_release)
        (repo / "deploy" / "allowed_signers").write_text(signers_file(pub))
        r = w.release_sh("2026.01.03.2", "--dry-run", "--skip-os-pins", "--ring", "3")
        script.write_text(kept)
        (repo / "deploy" / "allowed_signers").unlink()
        check(r.returncode == 0 and (repo / "dist/2026.01.03.2/manifest.json").exists(), "an old release.sh still packs this tree: " + r.stderr[-300:])

        for signers, what in ((signers_file(pub), "an older radar"),
                              (signers_file(pub, names=("flightradar-release",)), "one whose trust root has only the older name")):
            unit = new_dir()
            opt, web, state = unit / "opt", unit / "www", unit / "state"
            opt.mkdir(), web.mkdir()
            for name, text in old.items():
                (opt / name).write_text(text)
                (opt / name).chmod(0o755)
            (opt / "allowed_signers").write_text(signers)
            trusted = (opt / "allowed_signers").read_bytes()
            check(relay_of(opt) == URL, f"{what} has its relay to begin with")
            os.environ.update(STRATOSCAN_OPT_ROOT=str(opt), STRATOSCAN_WEB_ROOT=str(web), STRATOSCAN_OTA_STATE=str(state), STRATOSCAN_OTA_FLOOR="0",
                              STRATOSCAN_ALLOWED_SIGNERS=str(opt / "allowed_signers"), STRATOSCAN_RING_FILE=str(unit / "ring"),
                              STRATOSCAN_SYSTEM_UNIT_DIR=str(unit), STRATOSCAN_KIOSK_USER="nobody")
            ota = module(opt / "ota.py", f"old_ota{count}")
            # The network and the screen are stood in for; the rest is the old updater's own.
            ota.latest_release = lambda: ("2026.01.03.1", {f.name: str(f) for f in out.iterdir()})
            ota.fetch = lambda url, *a, **k: pathlib.Path(url).read_bytes()
            ota.wake_display = ota.restart_kiosk = lambda: None
            ota.restart_services = lambda units: None
            ota.kiosk_started_at = lambda: 1
            ota.paint_stamp = lambda: 1.0
            ota.wait_for_new_paint = lambda *a: True
            args, sys.argv = sys.argv, ["ota.py", "apply"]
            log = io.StringIO()
            try:
                with contextlib.redirect_stdout(log):
                    rc = ota.main()
            finally:
                sys.argv = args
            check(rc == 0 and json.loads((state / "status.json").read_text())["state"] == "ok"
                  and (web / "index.html").read_text() == "<html>new</html>\n", f"{what} installs it with the updater it has: {log.getvalue()[-300:]}")
            check("RELAY_DEFAULT" in (opt / "heartbeat.py").read_text() and relay_of(opt) == URL, "and still has its relay")
            check((opt / "allowed_signers").read_bytes() == trusted and not (opt / "operator-settings.py").exists(),
                  "its trust root is as it was, and nothing of the operator's arrives")
            r = install(opt)
            check(r.returncode == 0 and relay_of(opt) == URL and (opt / "allowed_signers").read_bytes() == trusted,
                  "and the installer after that, from a fresh checkout, keeps both")
            # The updater it now has takes the same release: signatures, rings and all.
            again = module(opt / "ota.py", f"new_ota{count}")
            again.latest_release, again.fetch = ota.latest_release, ota.fetch
            shutil.rmtree(state)
            state.mkdir()
            # A checkout whose release.sh is from before this packs the source with
            # its blank relay, and signs it. No updater may take that.
            stale = pathlib.Path(w.repo) / "dist" / "2026.01.03.2"
            for m, name in ((ota, "the updater it had"), (again, "the one it has now")):
                shutil.rmtree(state)
                state.mkdir()
                real = m.latest_release
                m.latest_release = lambda: ("2026.01.03.2", {f.name: str(f) for f in stale.iterdir()})
                said = ""
                try:
                    with contextlib.redirect_stdout(io.StringIO()):
                        m.stage()
                except Exception as e:
                    said = str(e)
                m.latest_release = real
                check("non-regular file: deploy/not-a-release" in said, f"{name} refuses a bundle with the blank relay from an old release.sh: {said}")
            shutil.rmtree(state)
            state.mkdir()
            with contextlib.redirect_stdout(io.StringIO()):
                check(again.stage() is not None and again.trusts_a_key(), "the updater that came with it accepts such releases too")
    finally:
        w.close()


release_and_update()

# ---- a radar with no key ----------------------------------------------------------------------
for text, what in ((None, "no trust root"), ("", "an empty one"), ("# words\n\n", "one with no key")):
    d = new_dir()
    if text is not None:
        (d / "allowed_signers").write_text(text)
    env = dict(os.environ, STRATOSCAN_ALLOWED_SIGNERS=str(d / "allowed_signers"), STRATOSCAN_OTA_STATE=str(d / "state"),
               STRATOSCAN_OTA_API="http://127.0.0.1:1", STRATOSCAN_KIOSK_USER="nobody")
    for cmd, want in (("check", 0), ("stage", 1), ("apply", 1)):
        r = subprocess.run([sys.executable, str(DEPLOY / "ota.py"), cmd], capture_output=True, text=True, env=env)
        st = json.loads((d / "state/status.json").read_text())
        check(r.returncode == want and st["state"] == "no_key" and "update available" not in r.stdout and "takes no updates" in r.stdout
              and not (d / "state/staging").exists(), f"a radar with {what}: {cmd} asks nobody, installs nothing, and is no failed check")
for page in ("index.html", "deploy/setup-ui.html"):
    check(re.search(r"case 'no_key':\s.*?pdates are off", (ROOT / page).read_text(), re.S | re.I) is not None, f"{page} says updates are off")

shutil.rmtree(tmp)
print("operator settings checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
