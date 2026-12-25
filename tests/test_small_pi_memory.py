#!/usr/bin/env python3
"""A Pi with 4 GB: speech gives its memory back, and the shared-memory guard
sees and bounds what the browser holds there (2026-12-25).

The guard runs here against stand-ins for systemctl, df, wlopm, grim and
/proc; Piper and onnxruntime are stand-ins too.

Run: python3 tests/test_small_pi_memory.py
"""
import importlib.util
import os
import pathlib
import subprocess
import sys
import tempfile
import types

D = pathlib.Path(__file__).resolve().parent.parent / "deploy"
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    fails += not ok


# ---- speech --------------------------------------------------------------------
class Options:
    enable_cpu_mem_arena = True
    intra_op_num_threads = 0
    inter_op_num_threads = 0


made = []


def session(path, sess_options=None, providers=None):
    made.append((path, sess_options, providers))
    return "session"


ort = types.ModuleType("onnxruntime")
ort.SessionOptions, ort.InferenceSession = Options, session
piper = types.ModuleType("piper")


class PiperVoice:
    fail = False

    @classmethod
    def load(cls, path):
        if cls.fail:
            raise RuntimeError("no model")
        cls.session = ort.InferenceSession(str(path), sess_options=ort.SessionOptions(), providers=["CPU"])
        return cls()

    def synthesize_wav(self, text, w):
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(22050)
        w.writeframes(b"\0\0")


piper.PiperVoice = PiperVoice
sys.modules.update(onnxruntime=ort, piper=piper)
spec = importlib.util.spec_from_file_location("tts_service", D / "tts-service.py")
tts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tts)
tts.load_voice()
check(len(made) == 1 and made[0][1].enable_cpu_mem_arena is False, "the voice loads without the arena that only grows")
check(made[0][1].intra_op_num_threads == 1 and made[0][1].inter_op_num_threads == 1, "and with one thread, for its one core")
check(made[0][2] == ["CPU"], "what Piper asks for otherwise is passed on")
check(ort.InferenceSession is session, "onnxruntime is as it was afterwards")
backs = []
tts.give_back = lambda: backs.append(1)
check(tts.synthesize("Hello")[:4] == b"RIFF" and len(backs) == 1, "a phrase is spoken, and its memory given back")
tts.synthesize("Hello")
check(len(backs) == 1, "one from the cache needs neither")
spec.loader.exec_module(tts)


class Libc:
    trims = []

    def malloc_trim(self, pad):
        self.trims.append(pad)


real = tts.ctypes.CDLL
tts.ctypes.CDLL = lambda name: Libc()
tts.give_back()
check(Libc.trims == [0], "it is given back with the C library's malloc_trim")
tts.ctypes.CDLL = lambda name: object()
try:
    tts.give_back()
    harmless = True
except Exception:
    harmless = False
tts.ctypes.CDLL = real
check(harmless, "which is harmless where the system has none")
PiperVoice.fail = True
tts.load_voice()
check(tts._voice_error and ort.InferenceSession is session, "a voice that won't load says so and leaves nothing changed")
unit = (D / "stratoscan-tts.service").read_text()
check("\nOOMScoreAdjust=800\n" in unit, "if memory runs out, speech goes before the screen")


# ---- the guard -----------------------------------------------------------------
def guard(total_gb, mapped_mb, path, panel="off"):
    """What the guard logs, and whether it restarted the browser."""
    with tempfile.TemporaryDirectory() as t:
        t = pathlib.Path(t)
        b = t / "bin"
        b.mkdir()
        for name, body in {
                "systemctl": 'case "$*" in *is-active*) echo active;; *) echo "$*" >> "$LOG";; esac',
                "wlopm": f'echo "HDMI-A-1 {panel}"', "grim": "exit 1", "sleep": "exit 0", "timeout": 'shift; exec "$@"',
                "df": 'printf "F S U A P M\\nx 4000 1 3999 1%% /dev/shm\\n"'}.items():
            (b / name).write_text("#!/bin/sh\n" + body + "\n")
            (b / name).chmod(0o755)
        (t / "run").mkdir()
        (t / "run" / "wayland-0").touch()
        (t / "meminfo").write_text(f"MemTotal:       {int(total_gb * 1024 * 1024 * 0.98)} kB\n")
        for pid, kind in ((11, "renderer"), (12, "gpu-process")):
            p = t / "proc" / str(pid)
            p.mkdir(parents=True)
            (p / "cmdline").write_bytes(f"/usr/lib/chromium/chromium --type={kind} \0".encode())
            (p / "maps").write_text(f"7f0000000000-{0x7f0000000000 + mapped_mb * 1048576:x} rw-s 00000000 00:01 5    {path}\n"
                                    "7e0000000000-7e0040000000 rw-p 00000000 00:01 5    /tmp/something-else\n")
        env = dict(os.environ, PATH=f"{b}:{os.environ['PATH']}", STATE_DIRECTORY=str(t / "state"), LOG=str(t / "log"),
                   XDG_RUNTIME_DIR=str(t / "run"), SHMGUARD_MEMINFO=str(t / "meminfo"), SHMGUARD_PROC=str(t / "proc"),
                   SHMGUARD_RESTART_SETTLE_S="0")
        r = subprocess.run(["sh", str(D / "shm-guard.sh")], env=env, capture_output=True, text=True, timeout=30)
        log = (t / "log").read_text() if (t / "log").exists() else ""
        return r.returncode, r.stdout + r.stderr, "restart stratoscan-kiosk.service" in log


TMP = "/tmp/.org.chromium.Chromium.a1B2c3 (deleted)"
MEMFD = "/memfd:shared-memory-a1B2c3 (deleted)"
code, said, again = guard(4, 60, TMP)
check(code == 0 and "60MB (shm=1 maps=60)" in said and not again, "4 GB: what the browser keeps in /tmp is counted, and a healthy amount left alone")
code, said, again = guard(4, 360, TMP)
check(code == 0 and again, "4 GB: with the panel off it restarts at 350 MB")
check(guard(4, 360, TMP, "on")[2] is False, "4 GB: with the panel on, not yet")
code, said, again = guard(4, 410, TMP, "on")
check("asking the page to reload" in said and not again, "4 GB: with the panel on it asks for a reload at 400 MB")
check(guard(4, 810, TMP, "on")[2], "4 GB: at 800 MB it restarts whatever the panel does")
check(guard(8, 360, MEMFD)[2] is False and guard(8, 590, MEMFD)[2] is False, "8 GB: the marks are as they were: 590 MB is left alone")
check(guard(8, 610, MEMFD)[2], "and 610 MB is not")
code, said, again = guard(8, 1390, MEMFD, "on")
check("asking the page to reload" in said and not again, "8 GB, panel on: a reload before a restart")
check(guard(8, 1410, MEMFD, "on")[2], "and a restart at 1400 MB")

print("small Pi memory checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
