#!/usr/bin/env python3
"""setupd's guard turns Funnel on against the REAL public gateway (#48,
2026-12-05).

Seen on the first radar given away: it joined the tailnet within 12 s, then
said "connected, but the public page didn't come on (funnel_guard_failed)".
The guard in setupd.tailscale_funnel probes the gateway with five paths and
wanted 404 for each; since d82c340 (#98, 2026-11-04) the gateway answers 400
for a dot segment (/./wake, /x/../setup), which is also a refusal. Every test
faked one side or the other, so the two never met: this runs the gateway
itself on 127.0.0.1:8085 and the guard's own probes against it, with only
Tailscale faked.

Run: python3 tests/test_funnel_guard_matches_gateway.py
"""
import importlib.util
import pathlib
import socket
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def port_open():
    try:
        with socket.create_connection(("127.0.0.1", 8085), timeout=0.5):
            return True
    except OSError:
        return False


if port_open():
    print("skip: something already listens on 127.0.0.1:8085")
    sys.exit(0)

spec = importlib.util.spec_from_file_location("setupd_guard", ROOT / "deploy" / "setupd.py")
d = importlib.util.module_from_spec(spec)
spec.loader.exec_module(d)

tailscale_calls = []
real_run = d.run


def fake_run(argv, timeout=30, check=False, input_bytes=None):
    if argv and argv[0] == d.TAILSCALE:
        tailscale_calls.append(argv[1:])
        return subprocess.CompletedProcess(argv, 0, b"", b"")
    if argv and argv[0] == "/usr/bin/curl":
        argv = ["curl"] + argv[1:]      # wherever curl lives on this machine
    return real_run(argv, timeout=timeout, check=check, input_bytes=input_bytes)


d.run = fake_run
d.tailscale_status = lambda: {"funnel": True, "publicUrl": "https://stratoscan-e3d54b.<tailnet>.ts.net/"}

gw = subprocess.Popen([sys.executable, str(ROOT / "deploy" / "funnel-gateway.py")],
                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    for _ in range(40):
        if port_open():
            break
        time.sleep(0.25)
    check(port_open(), "the real gateway is listening on 127.0.0.1:8085")

    try:
        result = d.tailscale_funnel(True)
        err = None
    except d.Err as e:
        result, err = None, e
    check(err is None, "the guard accepts the real gateway's refusals"
          + ("" if err is None else f" (got {err.code}: {err})"))
    check(["funnel", "--bg", "http://127.0.0.1:8085"] in tailscale_calls,
          "so Funnel is turned on, pointed at the gateway")
    check(result is not None and result.get("enabled") is True, "and reported on")

    # Still a hard gate: an answer that isn't a refusal keeps Funnel off.
    tailscale_calls.clear()
    d.run = lambda argv, **kw: (subprocess.CompletedProcess(argv, 0, b"200", b"")
                                if argv[0] == "/usr/bin/curl" else fake_run(argv, **kw))
    try:
        d.tailscale_funnel(True)
        gated = False
    except d.Err as e:
        gated = e.code == "funnel_guard_failed"
    check(gated and not any(c[:1] == ["funnel"] for c in tailscale_calls),
          "a gateway that serves /setup (200) still keeps Funnel off")
finally:
    gw.terminate()
    gw.wait(timeout=10)

print("\n" + ("all passed" if not fails else f"{fails} FAILED"))
sys.exit(1 if fails else 0)
