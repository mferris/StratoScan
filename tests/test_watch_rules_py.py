#!/usr/bin/env python3
"""The radar's copy of the watch rules (#154): deploy/watchrules.py.

docs/watch-rules.md is the spec, and tests/fixtures/watch-rules.json is one
set of cases for every engine that runs it. The app's Swift copy is held to
the same file by tests/test_app_watch_match.py; this is the Python copy's
test. It runs every list:

- `constants`: each number, by name;
- `expiry` and `refuse` (sections 8 and 2);
- `cases` (sections 3 to 6): every frame's `expect`, each frame starting
  from the watch the frame before left;
- `search` (section 10) and `budget` (section 11);
- `keys` and `apply` (section 6), `numbers` and `scheduled` (section 12);
- the trail and the projected path (sections 13 and 5), by direct calls;
- section 14 (the airline's schedule): what the cases leave open, by direct
  calls.

And what holds the file in place: it reads no clock and logs nothing, an
update may deliver it and the installer copies it, and nothing on a radar
imports it yet.

Nothing here asks a network or a radar.

Run: python3 tests/test_watch_rules_py.py
"""
import importlib.util
import json
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
D = ROOT / "deploy"
fails = 0
passed = 0


def check(ok, what):
    global fails, passed
    if ok:
        passed += 1
    else:
        fails += 1
        print("FAIL " + what)


spec = importlib.util.spec_from_file_location("watchrules", D / "watchrules.py")
wr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wr)

doc = json.loads((ROOT / "tests" / "fixtures" / "watch-rules.json").read_text())
table = json.loads((ROOT / "shared" / "notable-groups.json").read_text())
K = doc["constants"]
TOL_NM, TOL_S = K["TOL_NM"], K["TOL_S"]

# ---- constants, by name -------------------------------------------------------------
for name, value in K.items():
    check(getattr(wr, name, None) == value, "constant %s is %r, the fixture says %r" % (name, getattr(wr, name, None), value))
mine = {n for n in dir(wr) if re.fullmatch(r"[A-Z][A-Z0-9_]*", n) and isinstance(getattr(wr, n), (int, float))}
extra = mine - set(K) - {"DAY_S", "PATH_STEP_NM", "KEY_HOUR_S"}
check(not extra, "no number of the rules is missing from the fixture: %s" % sorted(extra))
check(wr.HIDDEN_MASK == table["hiddenMask"], "the hidden mask is the shared table's")


# ---- expiry and refusals ---------------------------------------------------------------
for c in doc["expiry"]:
    at = wr.expires_at(c["watch"])
    check(at == c["expect"]["expiresAt"], "expiry, %s: %r, expected %r" % (c["name"], at, c["expect"]["expiresAt"]))
    check(wr.expired(c["watch"], c["now"]) == c["expect"]["expired"], "expired, %s" % c["name"])

for c in doc["refuse"]:
    why = wr.refusal(c["target"], c["aircraft"], table)
    check(why == c["expect"], "refuse, %s: %r, expected %r" % (c["name"], why, c["expect"]))


# ---- the cases -----------------------------------------------------------------------------
def near_place(a, b):
    if a is None or b is None:
        return a is None and b is None
    return wr.distance_nm(a, b) <= TOL_NM


def same(got, want):
    """Equal as section 9 has it: a time within TOL_S, a place within TOL_NM."""
    if want is None:
        return got is None
    if isinstance(want, bool) or isinstance(got, bool):
        return got is want
    if isinstance(want, (int, float)):
        return isinstance(got, (int, float)) and abs(got - want) <= TOL_S
    if isinstance(want, list) and len(want) == 2 and all(isinstance(x, float) for x in want):
        return isinstance(got, list) and len(got) == 2 and near_place(got, want)
    if isinstance(want, list):
        return isinstance(got, list) and len(got) == len(want) and all(same(g, w) for g, w in zip(got, want))
    if isinstance(want, dict):
        return isinstance(got, dict) and set(got) == set(want) and all(same(got[k], want[k]) for k in want)
    return got == want


frames = 0
for c in doc["cases"]:
    watch = c["watch"]
    for n, frame in enumerate(c["frames"]):
        frames += 1
        before = json.dumps(watch, sort_keys=True)
        out = wr.step(watch, frame["aircraft"], c.get("places") or {}, table, frame["now"])
        check(json.dumps(watch, sort_keys=True) == before, "%s, frame %d: the watch passed in is left alone" % (c["name"], n))
        watch = out["watch"]
        matched = watch.get("matched") or {}
        got = {
            "found": out["found"],
            "doubt": out["doubt"],
            "among": out["among"],
            "hex": matched.get("hex"),
            "state": matched.get("state") or "waiting",
            "estimate": out["estimate"],
            "etaS": out["etaS"],
            "pathShown": out["pathShown"],
            "remove": out["remove"],
            "raised": out["raised"],
            "reached": [f["moment"] for f in matched.get("fired") or []],
        }
        for key, want in frame["expect"].items():
            where = "%s, frame %d (now %d), %s" % (c["name"], n, frame["now"], key)
            if key == "matched":
                for mk, mv in want.items():
                    check(same(matched.get(mk), mv), "%s.%s: %r, expected %r" % (where, mk, matched.get(mk), mv))
            else:
                check(key in got and same(got[key], want), "%s: %r, expected %r" % (where, got.get(key), want))
        # A key that holds nothing is left out of the record.
        check(all(v is not None and v != [] for v in matched.values()) and ("matched" not in watch or matched),
              "%s, frame %d: no empty key is kept in matched" % (c["name"], n))
check(len(doc["cases"]) >= 40 and frames >= 100, "the fixture holds its cases (%d, %d frames)" % (len(doc["cases"]), frames))

# An address in capital letters is the same address. The fixture keeps to
# lower-case placeholders, so this is made from two of its cases here.
for start, what in (("1. ", "a flight is matched"), ("32. ", "a tail is near")):
    c = next(c for c in doc["cases"] if c["name"].startswith(start))
    f = c["frames"][0]
    shouting = [dict(a, hex=a["hex"].upper()) for a in f["aircraft"]]
    out = wr.step(c["watch"], shouting, c.get("places") or {}, table, f["now"])
    check(shouting[0]["hex"] != f["aircraft"][0]["hex"] and out["found"] == f["expect"]["found"]
          and same(out["raised"], f["expect"]["raised"]) and (out["watch"].get("matched") or {}).get("hex") == f["expect"].get("hex"),
          "an address in capital letters is the same address: %s" % what)


# ---- where to look ---------------------------------------------------------------------------
def same_areas(got, want):
    return len(got) == len(want) and all(g[2] == w[2] and near_place(g[:2], w[:2]) for g, w in zip(got, want))


for c in doc["search"]:
    got = wr.search(c["watch"], c["now"])
    e = c["expect"]
    check(got["window"] == e["window"], "search, %s, window: %r, expected %r" % (c["name"], got["window"], e["window"]))
    for key in ("waiting", "firstLook"):
        check(same_areas(got[key], e[key]), "search, %s, %s: %r, expected %r" % (c["name"], key, got[key], e[key]))


# ---- section 14, by direct calls: what the fixture's cases leave open ------------------------------
def by_name(prefix):
    return next(c for c in doc["cases"] if c["name"].startswith(prefix))


def first_frame(c, watch=None, aircraft=None):
    f = c["frames"][0]
    return wr.step(watch or c["watch"], f["aircraft"] if aircraft is None else aircraft, {}, table, f["now"])


c50 = by_name("50.")
# The flight's own callsign at the gate, in place of 50's aircraft under another one.
shows = [dict(c50["frames"][0]["aircraft"][0], flight="XXX123")]
check(first_frame(c50)["found"] == "none" and first_frame(c50, aircraft=shows)["found"] == "match",
      "only the watch's callsign picks an aircraft: the schedule's planned address never does")
no_cs = json.loads(json.dumps(c50["watch"]))
no_cs["target"].pop("callsign")
check(first_frame(c50, no_cs)["found"] == "none" and first_frame(c50, no_cs, shows)["found"] == "none",
      "a watch with no callsign has no candidate, whatever the schedule names")
upper = json.loads(json.dumps(c50["watch"]))
upper["schedule"]["plannedHex"] = "A00001"
check(first_frame(c50, upper)["found"] == "none", "an upper-case planned address is not read either")
rej = json.loads(json.dumps(c50["watch"]))
rej["matched"]["rejected"] = ["a00001"]
check(first_frame(c50, rej, shows)["found"] == "none", "a rejected aircraft is no candidate (rule 3)")
silent = [dict(c50["frames"][0]["aircraft"][0])]
silent[0].pop("flight")
check(first_frame(c50, aircraft=silent)["found"] == "none", "the planned aircraft showing no callsign is not matched")
stale = [dict(shows[0], seen_pos=wr.MATCH_STALE_S + 1)]
check(first_frame(c50, aircraft=stale)["found"] == "none", "an aircraft with an old position is no candidate (rule 4)")
early = json.loads(json.dumps(c50["watch"]))
early["schedule"]["from"]["sched"] = c50["frames"][0]["now"] + wr.GROUND_EARLY_S + 1
early["schedule"]["to"]["sched"] = early["schedule"]["from"]["sched"] + 4500   # still lands after it leaves
check(first_frame(c50, early, shows)["found"] == "none", "at the gate before dep - GROUND_EARLY_S: no candidate")
early["schedule"]["from"]["sched"] -= 1
check(first_frame(c50, early, shows)["found"] == "match", "at dep - GROUND_EARLY_S exactly: a candidate")
no_arr = json.loads(json.dumps(c50["watch"]))
no_arr["schedule"]["to"].pop("sched")
check(wr.schedule_times(no_arr, [33.5, -84.5], [35.8776, -78.7875]) is None, "with no arrival time the schedule's times are not used")
check(wr.search_window(no_arr) == wr.search_window({k: v for k, v in no_arr.items() if k != "schedule"}),
      "and the search window is the date's")
undated = json.loads(json.dumps(c50["watch"]))
undated["target"]["date"] = "not a date"
check(first_frame(c50, undated, shows)["found"] == "match", "with the schedule's times the date is not needed")
check(wr.search_window(undated) == [1768050300 - wr.GROUND_EARLY_S - 3600, 1768054800 + wr.DEPART_LATE_S],
      "nor for the search window")
cancelled_no_time = json.loads(json.dumps(c50["watch"]))
cancelled_no_time["schedule"]["status"] = "cancelled"
cancelled_no_time["schedule"]["from"].pop("sched")
cancelled_no_time.pop("matched")
plain = {k: v for k, v in cancelled_no_time.items() if k != "schedule"}
check(wr.expires_at(cancelled_no_time) == wr.expires_at(plain), "a cancelled schedule with no departure time: expiry as before")
landed = json.loads(json.dumps(by_name("58.")["watch"]))
landed["matched"]["landedAt"] = 1768000000
check(wr.expires_at(landed) == 1768000000 + wr.FLIGHT_LANDED_KEEP_S, "a landing comes before a cancelled schedule")
c57 = by_name("57.")
check(first_frame(c57)["among"] == ["a00002", "a00001"], "several: in the order the aircraft came")
check(first_frame(c57, aircraft=c57["frames"][0]["aircraft"][::-1])["among"] == ["a00001", "a00002"], "the other order, too")


# ---- how often ------------------------------------------------------------------------------------
def run_budget(c):
    start, tick = c["start"], c["tickS"]
    budget = wr.Budget(c["radar"], start, day=start // 86400 + c.get("dayAhead", 0), used=c.get("used", 0))
    relaunch = c.get("relaunchEveryS")
    refusals = sorted(c.get("refusals") or [], key=lambda r: r["at"])
    again = sorted(c.get("lookAgain") or [], key=lambda a: a["at"])
    drops = sorted(c.get("forget") or [], key=lambda a: a["at"])
    view = set(c.get("covered") or [])
    ids = [w["id"] for w in c["watches"]]
    asks = first_look = 0
    sequence, allowed = [], []
    hours = [0] * c["hours"]
    for now in range(start, start + c["hours"] * 3600, tick):
        # started again: made from the three numbers kept, and nothing else
        if relaunch and now > start and (now - start) % relaunch == 0:
            budget = wr.Budget(c["radar"], now, day=budget.day, used=budget.used, last=budget.last)
        while refusals and refusals[0]["at"] <= now:
            r = refusals.pop(0)
            budget.refused(r["why"], r.get("retryAfterS"), now)
        while again and again[0]["at"] <= now:
            allowed.append(budget.look_again(c["watches"][again.pop(0)["watch"]], now))
        while drops and drops[0]["at"] <= now:
            budget.forget(ids[drops.pop(0)["watch"]])
        q = budget.next(c["watches"], now, covered=lambda lat, lon, why: why in view)
        if q is not None:
            asks += 1
            first_look += 1 if q["firstLook"] else 0
            hours[(now - start) // 3600] += 1
            sequence.append("%d:%s" % (ids.index(q["watch"]), q["area"][2]))
    return {"asks": asks, "firstLook": first_look, "perHourMax": max(hours), "dayCap": budget.rates()["day"],
            "sequence": sequence, "lookAgain": allowed}


for c in doc["budget"]:
    got, want = run_budget(c), c["expect"]
    got["sequence"] = got["sequence"][:len(want.get("sequence") or [])]    # the run's first questions, as far as given
    got = {k: got[k] for k in want}
    check(got == want, "budget, %s: %r, expected %r" % (c["name"], got, want))

b = wr.Budget(True, 1768066680)
waiting = doc["budget"][2]["watches"]
q1 = b.next(waiting, 1768066680)
check(q1 is not None and q1["area"][2] == "origin" and not q1["firstLook"], "budget: a waiting flight is asked about at its origin first")
q2 = b.next(waiting, 1768066690)
check(q2 is not None and q2["firstLook"] and q2["area"][2] == "destination", "budget: then its first look, the destination first")
check(b.next(waiting, 1768066700) is None, "budget: first-look questions are 30 s apart")
b2 = wr.Budget(True, 1768066680)
q = b2.next(waiting, 1768066680, covered=lambda lat, lon, why: True)
check(q is None and b2.used == 0 and b2.tokens == wr.BUDGET_RADAR_BUCKET, "budget: an area the view already covers costs nothing")
check(b2.next(waiting, 1768066690) is None, "budget: and it counts as asked")
# its first look was taken at 1768066680
check(not b.look_again(waiting[0], 1768066680 + wr.BUDGET_LOOK_AGAIN_S - 1) and b.look_again(waiting[0], 1768066680 + wr.BUDGET_LOOK_AGAIN_S)
      and b.look_again(waiting[0], 1768066680 + wr.BUDGET_LOOK_AGAIN_S + 1), "budget: look again, not within ten minutes of the first look it has")
b3 = wr.Budget(True, 1768066680, day=1768066680 // 86400, used=wr.BUDGET_RADAR_DAY)
check(b3.cap_reached(1768066680) and b3.next(waiting, 1768066680) is None, "budget: remade from a day and a count, it stays at the cap")
b4 = wr.Budget(True, 1768066680, day=1768066680 // 86400 - 1, used=wr.BUDGET_RADAR_DAY)
check(not b4.cap_reached(1768066680), "budget: a count from another day is not carried over")
b5 = wr.Budget(False, 1768066680)
b5.refused("quota", None, 1768066680)
check(b5.quiet_until == 1768066680 + wr.BUDGET_QUOTA_MAX_S, "budget: a used-up allowance with no time named waits the longest wait")


# ---- the once-only key -----------------------------------------------------------------------------
check(doc["keys"]["pinned"] is True, "the once-only key is pinned")
for c in doc["keys"]["cases"]:
    got = wr.moment_key(c["secret"], c["moment"], c["hex"], c["at"])
    check(got == c["expect"], "key, %s of %s at %d: %s, expected %s" % (c["moment"], c["hex"], c["at"], got, c["expect"]))
zero, T = doc["keys"]["cases"][0]["secret"], doc["keys"]["cases"][0]["at"]  # notsecret: 32 zero bytes
check(wr.moment_key(zero, "probably_landed", "a00001", T) == wr.moment_key(zero, "landed", "a00001", T), "key: probably landed uses landed")
check(wr.moment_key(zero, "landed", "A00001", T) == wr.moment_key(zero, "landed", "a00001", T + 9999),
      "key: capitals in the address, and a flight's time, change nothing")
check(T % 3600 == 0 and wr.moment_key(zero, "near", "a00001", T) == wr.moment_key(zero, "near", "a00001", T + 3599)
      != wr.moment_key(zero, "near", "a00001", T + 3600), "key: near counts by the hour")


# ---- an alert applied to the watch -------------------------------------------------------------------
for c in doc["apply"]:
    w, before, applied, e = json.loads(json.dumps(c["watch"])), None, [], c["expect"]
    ok = True
    for a in c["alerts"]:
        before = json.dumps(w, sort_keys=True)
        got = wr.apply_alert(w, a["alert"], a["key"])
        ok = ok and json.dumps(w, sort_keys=True) == before          # what it is given is left alone
        applied.append(got is not None)
        if got is not None:
            w = got
            again = wr.apply_alert(w, a["alert"], a["key"])
            ok = ok and again == w                                    # twice is once
    m = w.get("matched") or {}
    check(ok, "apply: %s [the watch given is changed, or twice is not once]" % c["name"])
    check(applied == c["applied"], "apply: %s [applied %s]" % (c["name"], applied))
    check(any(c["applied"]) or w == c["watch"], "apply: %s [an ignored alert changed the watch]" % c["name"])
    got = {"state": m.get("state") or "waiting", "hex": m.get("hex"), "fired": m.get("fired"),
           "reached": [f["moment"] for f in m.get("fired") or []]}
    for k in ("state", "hex", "fired", "reached"):
        check(k not in e or got[k] == e[k], "apply: %s [%s is %r, not %r]" % (c["name"], k, got[k], e.get(k)))
    for k, v in (e.get("matched") or {}).items():
        check(m.get(k) == v, "apply: %s [matched.%s is %r, not %r]" % (c["name"], k, m.get(k), v))
    for n, f in enumerate(e.get("then", [])):
        s = wr.step(w, f.get("aircraft", []), f.get("places") or {}, table, f["now"])
        w = s["watch"]
        m = w["matched"]
        got = {"state": m.get("state") or "waiting", "etaS": s["etaS"], "estimate": s["estimate"], "raised": s["raised"],
               "reached": [x["moment"] for x in m.get("fired") or []]}
        bad = [k for k in got if k in f and not same(got[k], f[k])]
        bad += ["matched." + k for k, v in (f.get("matched") or {}).items() if not same(m.get(k), v)]
        check(not bad, "apply: %s [then, frame %d, %s: %s, %s]" % (c["name"], n + 1, ", ".join(bad), got, m))


# ---- flight numbers ---------------------------------------------------------------------------------
for c in doc["numbers"]["cases"]:
    got = wr.read_number(c["typed"], doc["numbers"]["table"])
    check(got == c["expect"], "number %r: %r, expected %r" % (c["typed"], got, c["expect"]))
    check(wr.display_number(c["typed"]) == c["display"],
          "number %r is shown as %r, expected %r" % (c["typed"], wr.display_number(c["typed"]), c["display"]))
for c in doc["scheduled"]["cases"]:
    got = wr.is_scheduled_airline(c["callsign"], doc["scheduled"]["airlines"])
    check(got is c["expect"], "scheduled %r: %r, expected %r" % (c["callsign"], got, c["expect"]))
for odd, want in (("XXX\u0661\u0662\u0663", False), ("XXX1\uff12", False), ("XXX0\u00b2", False), ("XXX\u200b12", False),
                  ("XXX\x1f12", False), ("XXX\u00a012", False), (" xxx\t12\n", True)):
    check(wr.is_scheduled_airline(odd, doc["scheduled"]["airlines"]) is want,
          "scheduled %r: %s (only plain digits and plain spaces count)" % (odd, want))
check(wr.normal_callsign(" xxx0123 ") == "XXX123" and wr.normal_callsign("XXX000") == "XXX0"
      and wr.normal_callsign("XXX12AB") != wr.normal_callsign("XXX12A") and wr.normal_callsign("n12345") == "N12345",
      "callsigns in normal form")
# Only A to Z, 0 to 9 and the four plain spaces mean anything: the app's copy
# reads text the same way (tests/test_app_watch_match.py holds the two equal).
check(wr.normal_callsign("XXX0\u00b2") == "XXX0\u00b2" and wr.normal_callsign("XXX\u0660\u0661") == "XXX\u0660\u0661"
      and wr.normal_callsign("XXX\u200b012") == "XXX\u200b012" and wr.normal_callsign("XXX\x1f012") == "XXX\x1f012"
      and wr.normal_callsign("xxx\t0\r\n12 ") == "XXX12",
      "a digit or a space that is not a plain one is neither: the text is compared as it stands")
check(wr.day_start("2026-01-10") == 1768003200 and wr.day_start("1970-01-01") == 0 and wr.day_start("1969-12-31") is None
      and wr.day_start("\u0662\u0660\u0662\u0666-\u0660\u0661-\u0661\u0660") is None and wr.day_start("2026-02-30") is None,
      "a date is ten plain characters and a real day from 1970 on")
ODD = ("\\d", "\\s", "\\w", ".isdigit(", ".isalpha(", ".isspace(", ".split()", ".strip()", ".isnumeric(", ".isdecimal(")
used = [w for w in ODD if w in (D / "watchrules.py").read_text()]
check(not used, "watchrules.py reads no text by Python's wider idea of a digit or a space: %s" % used)


# ---- geometry, the trail and the path ------------------------------------------------------------
rdu, qqa = doc["airports"]["RDU"], doc["airports"]["QQA"]
length = wr.distance_nm(qqa, rdu)
check(near_place(wr.destination(qqa, wr.bearing_deg(qqa, rdu), length), rdu), "a place laid out along a bearing arrives")
mid = wr.toward(qqa, rdu, length / 2)
check(wr.segment_distance_nm(mid, qqa, rdu) <= TOL_NM, "a point on the route is on it")
side = wr.destination(mid, wr.bearing_deg(mid, rdu) + 90, 60)
check(abs(wr.segment_distance_nm(side, qqa, rdu) - 60) <= 0.5, "a point 60 nm beside the route is 60 nm from it")
past = wr.destination(rdu, wr.bearing_deg(qqa, rdu), 80)
check(abs(wr.segment_distance_nm(past, qqa, rdu) - 80) <= 0.5, "beyond an end, the distance is to that end")
for left, gs in ((320.0, 450.0), (35.0, 250.0), (8.0, 120.0), (300.0, 100.0)):
    t = wr.eta(wr.destination(rdu, 240, left), gs, rdu)
    check(abs(wr.covered(left, gs, t) - left) <= 0.2 and wr.covered(left, gs, t * 2) == left
          and wr.covered(left, gs, t // 2) < left, "the estimate arrives when the time runs out (%g nm at %g kt)" % (left, gs))
check(wr.eta(qqa, 30, rdu) is None and wr.eta(qqa, None, rdu) is None and wr.eta(qqa, 450, None) is None,
      "no time without a destination, without a speed, or when too slow")

p = wr.path(qqa, rdu)
check(p[0] == qqa and p[-1] == rdu and len(p) == int(length // 20) + 2
      and all(abs(wr.distance_nm(a, b) - 20) <= TOL_NM for a, b in zip(p[:-2], p[1:-1])),
      "the projected path is drawn through points every 20 nm, both ends included")

trail = []
for i in range(0, 600, 15):
    trail = wr.trail_add(trail, {"lat": 35.0 + i / 1e4, "lon": -80.0, "altFt": 3000.4 if i else None, "at": 1768066680 + i})
check([q[3] - 1768066680 for q in trail][:4] == [0, 45, 90, 135], "trail: a point is kept every 45 s, the first always")
trail = wr.trail_add(trail, {"lat": 35.2, "lon": -80.0, "altFt": 9000, "at": trail[-1][3] + 181})
check([len(r) for r in wr.trail_runs(trail)] == [len(trail) - 1, 1], "trail: a gap over three minutes starts a new run")
back = wr.trail_decode(wr.trail_encode(trail))
check(len(back) == len(trail) and back[0][2] is None and back[1][2] == 3000 and back[1][0] == round(trail[1][0], 4),
      "trail: the file keeps four decimals, whole feet and a missing altitude")
check(wr.trail_encode([]) == '{"v":1,"points":[]}' and wr.trail_decode("not json") == [], "trail: an empty file, and one that cannot be read")
long = []
for i in range(wr.TRAIL_MAX_POINTS + 1):
    long = wr.trail_add(long, {"lat": 35.0, "lon": -80.0, "altFt": 1000, "at": 1768066680 + i * 45})
check(len(long) == wr.TRAIL_MAX_POINTS + 1 - (wr.TRAIL_MAX_POINTS + 1) // 4 and long[0][3] == 1768066680
      and long[1][3] - long[0][3] == 90 and long[-1][3] - long[-2][3] == 45,
      "trail: past the most it holds, the older half is thinned to every other point")


# ---- the file itself -----------------------------------------------------------------------------------
src = (D / "watchrules.py").read_text()
code = "\n".join(line.split("#")[0] for line in src.split('"""')[2].splitlines())
imports = set(re.findall(r"^import (\w+)", src, re.M)) | set(re.findall(r"^from (\w+)", src, re.M))
check(imports == {"base64", "calendar", "copy", "hashlib", "hmac", "json", "math", "re"},
      "watchrules.py imports only what it works with: %s" % sorted(imports))
check(not re.search(r"\b(time|datetime|os|sys|logging|subprocess|socket|urllib)\b", " ".join(imports)), "it can reach no clock, file or network")
check(not re.search(r"\bprint\(|\blogging\b|\bopen\(|sys\.std|time\.time", code), "it prints, logs and opens nothing")

ota = (D / "ota.py").read_text()
allowed = ota[ota.index("DEPLOY_ALLOWED = {"):ota.index("# Deliberately NOT installable")]
check('"watchrules.py"' in allowed, "an update may deliver watchrules.py (DEPLOY_ALLOWED)")
check(re.search(r'"watchrules\.py":\s+\("system", "stratoscan-events\.service"\)', ota[ota.index("SERVICE_FOR = {"):]) is not None,
      "and restarts the events service, which runs it")
inst = (D / "install-setup-server.sh").read_text()
loop = inst[inst.index("for f in setupd.py"):]
loop = loop[:loop.index("; do")]
check("watchrules.py" in loop.split(), "the installer copies watchrules.py to a new unit")
check(inst.count("watchrules.py") == 1, "and names it once")

users = []
for f in sorted(D.iterdir()):
    if f.name == "watchrules.py" or f.suffix not in (".py", ".sh", ".service", ".timer", ".html"):
        continue
    text = f.read_text(errors="replace")
    if re.search(r"^\s*(import|from)\s+watchrules\b|[\"']watchrules[\"']|watchrules\.py", text, re.M) \
            and f.name not in ("ota.py", "install-setup-server.sh", "events.py"):
        users.append(f.name)
    if f.name in ("ota.py", "install-setup-server.sh") and re.search(r"^\s*(import|from)\s+watchrules\b", text, re.M):
        users.append(f.name)
check(not users, "nothing on a radar runs the watch rules but the events service: %s" % users)
ev = (D / "events.py").read_text()
check(re.findall(r"^( *)import watchrules\b", ev, re.M) == ["        "], "which loads them only once watch alerts are on, never at its start")

print("%d checks passed, %d failed" % (passed, fails))
raise SystemExit(1 if fails else 0)
