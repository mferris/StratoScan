#!/usr/bin/env python3
"""net-watchdog brings the core feed back (#115, 2026-12-05).

On the first radar given away, stratoscan-core stayed down for a whole boot
while readsb was fine, so the screen said NO SIGNAL with no planes, and only a
power cycle fixed it. check_core asks the feed itself and restarts it after
every second missed check. A real HTTP server stands in for the feed.

Run: python3 tests/test_core_watchdog.py
"""
import http.server
import importlib.util
import os
import subprocess
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("netwd_core", os.path.join(HERE, "..", "deploy", "net-watchdog.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


status = [200]


class Feed(http.server.BaseHTTPRequestHandler):
    def do_HEAD(self):
        self.send_response(status[0])
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *a):
        pass


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Feed)
threading.Thread(target=srv.serve_forever, daemon=True).start()
port = srv.server_address[1]

with tempfile.TemporaryDirectory() as tmp:
    m.CORE_URL = f"http://127.0.0.1:{port}/api/aircraft"
    m.CORE_FAILS = os.path.join(tmp, "net", "core-fails")
    m.CORE_UNIT_FILE = os.path.join(tmp, "stratoscan-core.service")
    open(m.CORE_UNIT_FILE, "w").close()
    calls = []

    def fake_run(argv, timeout=45):
        calls.append(argv[1:])
        return subprocess.CompletedProcess(argv, 0, b"ActiveState=inactive\nSubState=dead\n", b"")
    m.run = fake_run
    uptime = [10_000.0]
    m._uptime = lambda: uptime[0]
    restarts = lambda: sum(1 for c in calls if c[:1] == ["restart"])

    check(m.core_answers(m.CORE_URL) is None, "a feed answering 200 is healthy")
    m.check_core()
    check(not calls, "so nothing is done")

    status[0] = 500
    check(m.core_answers(m.CORE_URL) == "HTTP 500", "a 500 is a problem")
    m.check_core()
    check(restarts() == 0, "one missed check is not enough to restart")
    m.check_core()
    check(restarts() == 1 and ["restart", "stratoscan-core.service"] in calls,
          "the second missed check in a row restarts stratoscan-core")
    m.check_core()
    check(restarts() == 1, "the next check gives the restart time to come up")
    m.check_core()
    check(restarts() == 2, "and if it is still down, it is restarted again")

    status[0] = 200
    m.check_core()
    check(m._read_int(m.CORE_FAILS) == 0, "an answer clears the count")

    srv.shutdown()
    srv.server_close()
    check(m.core_answers(m.CORE_URL) is not None, "nothing listening is a problem")
    calls.clear()
    uptime[0] = 60.0
    m.check_core(); m.check_core()
    check(not calls, "nothing is done in the first minutes after boot")
    uptime[0] = 10_000.0
    os.remove(m.CORE_UNIT_FILE)
    m.check_core(); m.check_core()
    check(not calls, "nothing is done where the core feed is not installed")
    check(not any(c[:1] == ["reboot"] for c in calls), "never a reboot")

# A first boot that never finished (radars flashed before 2026-12-05) is
# settled once it has run and is not running.
with tempfile.TemporaryDirectory() as tmp:
    m.FIRSTBOOT_DONE = os.path.join(tmp, "lib", "stratoscan-firstboot.done")
    m.FIRSTBOOT_LOG = os.path.join(tmp, "stratoscan-firstboot.log")
    state = ["activating"]
    calls = []

    def fake_run(argv, timeout=45):
        calls.append(argv[1:])
        return subprocess.CompletedProcess(argv, 0, (state[0] + "\n").encode(), b"")
    m.run = fake_run
    m.settle_first_boot()
    check(not os.path.exists(m.FIRSTBOOT_DONE) and not calls, "a unit not made from an image is left alone")
    with open(m.FIRSTBOOT_LOG, "w") as f:
        f.write("== StratoScan first boot: 2026-12-05T13:02:11-05:00\n== programs ==\n")
    m.settle_first_boot()
    check(not os.path.exists(m.FIRSTBOOT_DONE), "a first boot still running is left to run")
    state[0] = "failed"
    m.settle_first_boot()
    check(os.path.exists(m.FIRSTBOOT_DONE), "one that was cut off is marked done")
    check(["disable", "stratoscan-firstboot.service"] in calls, "and disabled")
    calls.clear()
    m.settle_first_boot()
    check(not calls, "after that it is never looked at again")

check("settle_first_boot" in m.check_health.__code__.co_names, "check_health runs settle_first_boot")
check(m.check_core in m.check_health.__code__.co_consts or "check_core" in m.check_health.__code__.co_names,
      "check_health runs check_core")
print("\n" + ("all passed" if not fails else f"{fails} FAILED"))
sys.exit(1 if fails else 0)
