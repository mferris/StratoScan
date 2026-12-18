#!/usr/bin/env python3
"""The public page never names a private aircraft's registered owner, and
never carries a count worked out from the receiver's exact position.

The core feed (/api/aircraft) carries each private aircraft's registered
owner, from public registries: on the radar's own screens that is registry
metadata beside the registration. A stranger on the public page is a
different matter: a person's name beside a live position (legal audit
2026-10-09 item 10; privacy audit 2026-10-12). The public gateway serves the
feed with owners removed; the LAN never passes the gateway, so the owner's
screens keep them.

The feed's ring counts and each aircraft's close passes (sightings.nearby)
are emptied on the public path too (2026-10-26): both are measured from
where the radar is, and nothing public needs them.

Each aircraft's dbFlags (0, 4 PIA, 8 LADD or 12) stays on the public answer
(#151): it is what lets a visitor's page keep quiet about an aircraft hidden
only by the radar's own list, and it says nothing the aircraft database the
address already serves does not. /api/flags answers there too.

Run: python3 tests/test_public_core_feed.py
"""
import importlib.util
import json
import os
import pathlib
import sys
import tempfile

root = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("fg", root / "deploy" / "funnel-gateway.py")
fg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fg)
public_core_feed = getattr(fg, "public_core_feed", fg.strip_owners)
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


feed = {"now": 1.0, "counts": {"heard": 2, "notHeard": 1, "on978": 0}, "aircraft": [
    {"hex": "a00001", "flight": "N123AB", "lat": 35.9, "lon": -78.8, "owner": {"name": "A Private Person", "country": "US"},
     "sightings": {"total": 7, "nearby": 3}},
    {"hex": "a00002", "flight": "DAL123", "lat": 35.8, "lon": -78.7, "owner": None, "sightings": {"total": 1, "nearby": 0}},
    {"hex": "a00003", "flight": "N456CD", "lat": 35.7, "lon": -78.6, "source": "network"},
    "not an aircraft",
]}
out = fg.strip_owners(json.loads(json.dumps(feed)))
check(all(not (isinstance(a, dict) and a.get("owner")) for a in out["aircraft"]), "no aircraft keeps an owner")
check("owner" in out["aircraft"][0] and out["aircraft"][0]["owner"] is None, "the key stays, emptied, so the page's shape is unchanged")
check(out["aircraft"][0]["flight"] == "N123AB" and out["aircraft"][0]["lat"] == 35.9 and out["counts"]["heard"] == 2,
      "strip_owners leaves everything else as the feed sent it")
check("A Private Person" not in json.dumps(out), "the name is gone from the body")
check(fg.strip_owners({"aircraft": "odd"}) == {"aircraft": "odd"} and fg.strip_owners([1]) == [1], "an odd answer passes through untouched")
check(fg.CORE_FEED_PUBLIC_STRIPPED == ("owner",), "only the owner is stripped: the operator and route are about the flight, not a person")

pub = public_core_feed(json.loads(json.dumps(feed)))
check(pub["counts"] is None, "the public feed carries no ring counts (they are worked out round the receiver)")
check(pub["aircraft"][0]["sightings"] == {"total": 7, "nearby": None} and pub["aircraft"][1]["sightings"]["nearby"] is None,
      "nor any aircraft's close passes; its visits stay")
check(pub["aircraft"][0]["owner"] is None and "A Private Person" not in json.dumps(pub), "and no owners")
check([a["hex"] for a in pub["aircraft"] if isinstance(a, dict)] == ["a00001", "a00002"],
      "and none of the network's aircraft (2026-12-11; tests/test_network_not_public.py)")
check(pub["aircraft"][0]["lat"] == 35.9 and pub["aircraft"][2] == "not an aircraft" and pub["now"] == 1.0,
      "everything else is as the feed sent it")
check(public_core_feed({"aircraft": "odd"}) == {"aircraft": "odd"} and public_core_feed([1]) == [1]
      and public_core_feed({"aircraft": [{"sightings": "odd"}]}) == {"aircraft": [{"sightings": "odd"}]},
      "an odd answer passes through untouched")

check(getattr(fg, "PUBLIC_REWRITES", {}).get(fg.CORE_FEED_PATH) is public_core_feed,
      "the public gateway serves /api/aircraft through public_core_feed")
check(fg.CORE_FEED_PATH == "/api/aircraft" and fg.Handler._normalise("/API/aircraft/?x=1") == fg.CORE_FEED_PATH
      and fg.Handler._normalise("/api/%61ircraft") == fg.CORE_FEED_PATH, "in every spelling lighttpd would route there")
check(fg.Handler._normalise("/x/../api/%61ircraft") is None and fg.Handler._normalise("/api//aircraft") is None,
      "and a spelling with a dot or empty segment is refused outright (SR-01)")
# ---- hidden aircraft on the public answer (#151) -----------------------------------
# A real feed record for an aircraft hidden only by the radar's own list of
# hidden addresses (no database folder at all), through the public rewrite.
tmp = tempfile.mkdtemp()
os.environ["STRATOSCAN_TAR1090_DB"] = os.path.join(tmp, "no-db-*")
os.environ["STRATOSCAN_NOTABLE_JSON"] = os.path.join(tmp, "no-notable.json")
os.environ["STRATOSCAN_FLAGS_JSON"] = str(root / "tests" / "fixtures" / "hidden-sample.json")
os.environ["STRATOSCAN_CORE_LOOKUPS"] = "0"
sys.path.insert(0, str(root / "deploy"))
spec = importlib.util.spec_from_file_location("core_feed", root / "deploy" / "core-feed.py")
cf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cf)


class NoUat:
    def heard(self, hex_): return False


class Owners:
    routes = {}
    owners = {"a0f001": {"name": "A Private Person", "country": "US"}, "a00001": {"name": "A Private Person", "country": "US"}}
    def want_route(self, *a): pass
    def want_owner(self, *a): pass


core = cf.Feed(lookups=Owners(), uat=NoUat(), sightings=type("S", (), {"get": lambda self: {}})(), trails=False)
check(core.flag_source() == "weekly", "a radar with only its own list of hidden addresses")
records = [core.label({"hex": "a0f001", "flight": "N123AB", "lat": 35.9, "lon": -78.8}, "antenna", {}),       # LADD, on the list only
           core.label({"hex": "a0f010", "flight": "N124AB", "lat": 35.9, "lon": -78.8}, "antenna", {}),       # LADD and PIA
           core.label({"hex": "a00001", "flight": "N125AB", "lat": 35.9, "lon": -78.8, "dbFlags": 0xff}, "antenna", {}),
           core.label({"hex": "ae0001", "flight": "RCH001", "lat": 35.9, "lon": -78.8}, "antenna", {}),
           core.label({"hex": "a00002", "flight": "N126AB", "lat": 35.9, "lon": -78.8, "dbFlags": 4}, "network")]
check(records[0]["owner"] == {"name": "A Private Person", "country": "US"} and records[0]["dbFlags"] == 8,
      "before the public rewrite, the record has an owner to strip, and its flag")
pub = public_core_feed(json.loads(json.dumps({"now": 1.0, "flags": "weekly", "counts": None, "aircraft": records})))
got = {a["hex"]: a for a in pub["aircraft"]}
check(got["a0f001"]["dbFlags"] == 8 and got["a0f010"]["dbFlags"] == 12,
      "dbFlags survives on the public answer for an aircraft hidden only by the radar's list")
check(got["a00001"]["dbFlags"] == 12 and got["ae0001"]["dbFlags"] == 0,
      "masked to PIA and LADD (12) before it ever leaves the feed, and 0 for an aircraft that is not hidden")
check(all(a["owner"] is None for a in pub["aircraft"]) and "A Private Person" not in json.dumps(pub),
      "and the owner is still emptied, hidden or not")
check(got["a0f001"]["rare"] is None and got["a0f001"]["notable"] is None and got["ae0001"]["rare"]["kind"] == "military",
      "a hidden aircraft has no notable reason on the public answer either")
check("a00002" not in got, "the network's aircraft still never reach the public answer")
check(pub["flags"] == "weekly", "the answer still says where the flags come from")
check(fg.CORE_FEED_PUBLIC_STRIPPED == ("owner",), "nothing was added to what the public answer strips")
flags_path = fg.Handler._normalise("/api/flags?hex=a0f001")
check(flags_path == "/api/flags" and not fg.Handler._is_local_only("/api/flags") and flags_path not in fg.PUBLIC_REWRITES
      and fg._matches(flags_path, fg.READ_ONLY_PUBLIC_PATHS),
      "/api/flags answers on the public address as the feed gives it: read-only, not local-only, not rewritten")

page = (root / "index.html").read_text()
check("if (c.owner && pl)" in page, "the page shows an owner only when the feed carries one")
check("feed.counts" not in page and ".counts.heard" not in page, "the page does not read the feed's counts")
app = (root / "ios" / "Shared" / "Aircraft.swift").read_text()
check("FeedCounts?" in app and "try? c.decodeIfPresent(FeedSightings.self" in app,
      "the app decodes both as optional, so a null leaves the rest of its feed intact")

print("public core feed checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
