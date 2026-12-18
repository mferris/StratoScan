#!/usr/bin/env python3
"""The radar screen's notable groups and its hidden rule (#152, #155).

An aircraft in the FAA's LADD or PIA programs (its owner asked not to be
tracked) is drawn and counted and nothing more: no notable reason, no star,
no alert of any kind. The other notable reasons carry a group, and the
categories about private people and the government group raise no alert.

The page's own code is cut out of index.html and run under node against
tests/fixtures/notable-cases.json, the cases deploy/labels.py and the app
are held to as well. Each case runs twice: once as the page works it out
alone (flags and type from the aircraft database, a stand-in for fetch), and
once from the radar's feed record with no database at all.

Run: python3 tests/test_page_notable.py
"""
import json
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
html = (ROOT / "index.html").read_text()
CASES = json.loads((ROOT / "tests" / "fixtures" / "notable-cases.json").read_text())
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def cut(start, end_after=None, end_before=None):
    """The page's text from `start` to the end of the function `end_after`
    starts, or up to `end_before`."""
    a = html.index(start)
    if end_before is not None:
        return html[a:html.index(end_before, a)]
    return html[a:html.index("\n}\n", html.index(end_after, a)) + 3]


def function(name):
    return cut(name, end_after=name)


from_core = function("function fromCore(a) {")
rules = cut("const MILITARY_HEX_RANGES = [", end_after="function checkRareAircraft(pl) {")
emergency = cut("const EMERGENCY_SQUAWKS = {", end_after="function checkEmergencySquawk(pl) {")
airport = function("function checkAirportPhaseAlert(pl) {")
humanize = function("function humanizeType(s) {")
discover = function("async function discoverDatabaseFolder() {")
lookup = cut("const SHARD_RETRY_MS", end_after="async function lookupType(hex) {")
rewind_flags = cut("let rewindFlags = new Map();", end_before="async function loadRewind() {")
render_rewind = function("function renderRewind() {")

# ---- the text itself --------------------------------------------------
r = subprocess.run([sys.executable, str(ROOT / "scripts" / "notable-groups.py"), "--check", "--only", "page"],
                   capture_output=True, text=True)
check(r.returncode == 0, "the page's group table is the one in shared/notable-groups.json")
check("dbFlags: a.dbFlags," in from_core, "fromCore keeps the radar's flags")
normalize = function("function normalizeAircraft(a) {")
check("dbFlags: typeof a.dbFlags === 'number' ? a.dbFlags : null," in normalize,
      "normalizeAircraft keeps them, and says null when the radar sent none")
check("feedTypeCode:" in normalize and "a._core.type.code" in normalize, "and keeps the radar's type code")
apply_update = function("function applyUpdate(list) {")
check("existing.dbFlags = n.dbFlags;" in apply_update and "existing.feedTypeCode = n.feedTypeCode;" in apply_update,
      "applyUpdate copies both onto an aircraft it already has, on every poll")
check(html.count("dbFlags: typeof a.dbFlags === 'number' ? a.dbFlags : null,") == 3,
      "both network-aircraft builders keep the flags too")
check("priorTotal: counts.total, dbFlags: g.dbFlags })" in html, "the network aircraft's panel passes them to rarityOf")
check("alerts" not in json.dumps([c["feed"] for c in CASES["cases"]]), "no feed record says whether to alert")
load_rewind = function("async function loadRewind() {")
check(load_rewind.count("loadRewindFlags(") == 1, "the rewind list asks for its flags once per load")
nearby = function("function checkNearbyAlert(pl, range) {")
check(nearby.index("recordSightingOnce(pl.hex, 'nearby');") < nearby.index("if (hiddenOf(pl)) return;")
      < nearby.index("nearbyAlertDue(pl.hex)"),
      "a hidden aircraft's close pass is counted before the alert is skipped (tests/test_nearby_cooldown.py runs it)")

if not shutil.which("node"):
    print("skip behavior checks (no node)")
else:
    js = r"""
const FIX = JSON.parse(process.argv[1]);
let now = 1000000;
const performance = { now: () => now };
function setTimeout() {}                       // a failed shard's retry: not waited for here
const alertSettings = { rareAircraft: true, notableNames: true, emergency: true, airportPhase: true, nearby: true };
const LOCAL_TIMEOUT_MS = 1, LOCAL_SLOW_TIMEOUT_MS = 1;
const timeLimit = () => undefined;
let sightingCounts = new Map();
const hexTypeCache = new Map(), hexTypePending = new Set(), shardCache = new Map(), typeCodeTable = new Map();
let databaseFolder = null, databaseFolderSought = false;
const raised = [], wakes = [], toasts = [], sounds = [];
function wakeScreenForAlert(why) { wakes.push(why); }
function raiseAlert(a) { raised.push(a); }
function playRareSound() {}
function playEmergencySound() {}
function announcementFor() { return ''; }
function showToast(t) { toasts.push(t); }
let phase = null;
function airportPhaseOf() { return phase; }
function playAirportPhaseSound(p) { sounds.push(p); }
// the rewind list's surroundings
const REWIND_WINDOWS_MIN = [15, 30, 60], REWIND_MAX_ROWS = 25;
let rewindWindowMin = 15, rewindRows = null, rewindError = '', rewindSelected = null;
const routeCache = new Map();
const esc = s => String(s);
const routeLine = () => '';
const agoText = () => 'just now';
const compassOf = () => 'N';
const formatAltitude = () => '';
// the radar's answers: files by path, anything else is a 404
let files = {}, asked = [];
async function fetch(url) {
  asked.push(url);
  const path = url.split('?')[0];
  if (!(path in files)) return { ok: false, status: 404, json: async () => { throw new Error('404'); } };
  const body = files[path];
  return { ok: true, status: 200, json: async () => (typeof body === 'function' ? body(url) : body) };
}
""" + from_core + rules + emergency + airport + humanize + discover + lookup + rewind_flags + render_rewind + r"""
notableDb = FIX.notable;
const out = { cases: [], parser: [], entries: [] };
const big = new Map(); for (let i = 0; i < RARE_FIRST_MIN_CATALOGUE; i++) big.set('f' + i, {});
function fresh() {
  hexTypeCache.clear(); hexTypePending.clear(); shardCache.clear();
  raised.length = 0; wakes.length = 0; toasts.length = 0; sounds.length = 0; asked.length = 0;
  lastRareAlertAt = -Infinity; files = {}; databaseFolder = null; databaseFolderSought = false; phase = null;
}
// One shard per first letter, every aircraft a direct key: enough of the
// database's shape for lookupType to walk.
function database(rows) {
  databaseFolder = 'db';
  for (const [hex, row] of rows) {
    const icao = hex.toUpperCase(), path = `/tar1090/db/${icao[0]}.js`;
    (files[path] = files[path] || {})[icao.substring(1)] = row;
  }
}
const answer = (pl) => { const why = rarityOf(pl); return {
  hidden: !!hiddenOf(pl), kind: why ? why.kind : null, group: why ? why.group : null,
  private: why ? why.private : false, alerts: reasonAlerts(why),
  label: why ? why.label : null, operator: why ? (why.operator || null) : null }; };

(async () => {
  out.unknownGroup = reasonAlerts({ kind: 'notable', group: 'no_such_group', private: false });
  for (const s of FIX.flagStrings) out.parser.push(parseDbFlags(s.s) === s.flags);
  for (const e of FIX.shardEntries) out.entries.push(entryDbFlags(e.entry) === e.flags);

  for (const c of FIX.cases) {
    const res = { name: c.name };
    // 1. the page alone: flags and type from the database, by the real lookup
    fresh();
    sightingCounts = c.catalogueBigEnough ? big : new Map();
    database([[c.hex, 'flagString' in c ? [null, c.typeCode, c.flagString, null] : [null, c.typeCode]]]);
    const info = await lookupType(c.hex);
    const pl = { hex: c.hex, cs: 'TEST1', priorTotal: c.priorVisits, typeCode: info.typeCode,
                 dbFlags: typeof c.dbFlags === 'number' ? c.dbFlags : null };
    res.page = answer(pl);
    lastRareAlertAt = 123;
    checkRareAircraft(pl);
    res.pageRaised = raised.length;
    res.pageCooldownUsed = lastRareAlertAt !== 123;
    res.pageReason = pl.rareReason ? pl.rareReason.kind : null;
    // 2. from the radar's feed record, with no database folder at all
    fresh();
    const a = fromCore(c.feed);
    const fp = { hex: a.hex, cs: 'TEST1', priorTotal: c.feed.sightings.total - 1, typeCode: null,
                 dbFlags: typeof a.dbFlags === 'number' ? a.dbFlags : null,
                 feedTypeCode: a._core.type.code };
    res.feedFlags = a.dbFlags;
    res.feed = answer(fp);
    checkRareAircraft(fp);
    res.feedRaised = raised.length;
    out.cases.push(res);
  }

  // ---- checkRareAircraft, step by step
  sightingCounts = new Map();
  const mil = () => ({ hex: 'ae001b', cs: 'TEST1', priorTotal: 3, typeCode: null, dbFlags: null });

  fresh();                                   // no database folder, no flag from the radar
  let pl = mil(); pl.typeCode = 'H60';
  const none = await lookupType(pl.hex);
  checkRareAircraft(pl);
  out.noSource = { raised: raised.length, marked: !!pl.rareAlerted, known: flagsKnown(pl),
                   lookupSaysNothing: !('dbFlags' in none) && !hexTypeCache.has(pl.hex) };
  pl.dbFlags = 0;                            // the radar's feed answers: clear
  checkRareAircraft(pl);
  out.noSourceThenFeed = { raised: raised.length, wake: wakes[0], group: pl.rareReason && pl.rareReason.group,
                           cooldownUsed: lastRareAlertAt === now };

  fresh();                                   // flags known, type not yet
  pl = mil(); pl.hex = 'ae0012'; pl.dbFlags = 0;
  checkRareAircraft(pl);
  out.beforeType = { raised: raised.length, marked: !!pl.rareAlerted, typeKnown: typeKnown(pl) };
  database([['ae0012', ['00-0001', 'VC25', '10', 'BOEING VC-25A']]]);
  const vc = await lookupType('ae0012');
  pl.typeCode = vc.typeCode;
  lastRareAlertAt = 123;
  checkRareAircraft(pl);
  out.afterType = { raised: raised.length, group: pl.rareReason && pl.rareReason.group,
                    kind: pl.rareReason && pl.rareReason.kind, cooldownKept: lastRareAlertAt === 123,
                    flags: vc.dbFlags };

  fresh();                                   // the radar's type is enough to go on
  pl = mil(); pl.dbFlags = 0; pl.feedTypeCode = 'H60';
  checkRareAircraft(pl);
  out.feedType = raised.length;

  // Nothing more can arrive: the radar's feed answered about the type and
  // had none, or the page looked for the database folder and found none.
  fresh();
  pl = mil(); pl.dbFlags = 0; pl.feedTypeSeen = true;
  checkRareAircraft(pl);
  out.feedNoType = { raised: raised.length, reason: pl.rareReason && pl.rareReason.kind };
  fresh();
  pl = mil(); pl.dbFlags = 0;
  delete files['/tar1090/index.html'];        // the one question about the folder goes unanswered
  checkRareAircraft(pl);
  const beforeSought = raised.length;
  await discoverDatabaseFolder();
  checkRareAircraft(pl);
  out.noFolder = { before: beforeSought, raised: raised.length, sought: databaseFolderSought, folder: databaseFolder,
                   reason: pl.rareReason && pl.rareReason.kind };
  fresh();
  pl = mil(); pl.dbFlags = null; pl.feedTypeSeen = true; databaseFolderSought = true;
  checkRareAircraft(pl);
  out.noFolderNoFlags = raised.length;       // the type settled, the flags still unknown: held

  fresh();                                   // hidden only by the radar's flag; the database says clear
  database([['ae001b', ['00-0002', 'C17', '00', 'BOEING C-17A Globemaster 3']]]);
  pl = mil(); pl.dbFlags = 8; pl.typeCode = (await lookupType(pl.hex)).typeCode;
  lastRareAlertAt = 123;
  checkRareAircraft(pl);
  out.feedOnlyHidden = { raised: raised.length, reason: pl.rareReason || null, shard: shardDbFlags(pl.hex),
                         cooldownKept: lastRareAlertAt === 123, rarity: rarityOf(pl) };

  fresh();                                   // hidden only by the database; the radar sent no flag
  database([['ae001b', ['00-0002', 'C17', '0001', 'BOEING C-17A Globemaster 3']]]);
  pl = mil(); pl.typeCode = (await lookupType(pl.hex)).typeCode;
  checkRareAircraft(pl);
  out.shardOnlyHidden = { raised: raised.length, rarity: rarityOf(pl) };

  fresh();                                   // a private category: the panel's row survives, nothing is raised
  database([['a00016', ['N12345', 'GLF6', '00', 'GULFSTREAM G650']]]);
  notablePeople = { a00016: 'Example Person' };
  pl = { hex: 'a00016', cs: 'TEST1', priorTotal: 3, dbFlags: 0, typeCode: (await lookupType('a00016')).typeCode };
  lastRareAlertAt = 123;
  checkRareAircraft(pl);
  out.privateRow = { raised: raised.length, wakes: wakes.length, toasts: toasts.length,
                     reason: pl.rareReason, cooldownKept: lastRareAlertAt === 123 };
  notablePeople = null;

  fresh();                                   // two ordinary notable aircraft: the wait between alerts still holds
  const one = { hex: 'a00010', cs: 'TEST1', priorTotal: 3, dbFlags: 0, feedTypeCode: 'EXTR' };
  const two = { hex: 'a00020', cs: 'TEST2', priorTotal: 3, dbFlags: 0, feedTypeCode: 'EC35' };
  checkRareAircraft(one); checkRareAircraft(two); checkRareAircraft(one);
  out.cooldown = { raised: raised.length, label: raised[0] && raised[0].label, second: two.rareReason && two.rareReason.group };

  // ---- the database lookup reads the flags
  fresh();
  database([['a00001', ['N12345', 'GLF5', '0001', 'GULFSTREAM AEROSPACE G-V']],
            ['a00002', [null, null, '0010', null]],
            ['a00003', [null, null, '001']],
            ['a00004', ['N12346', 'C172', '00', 'CESSNA 172 Skyhawk']],
            ['a00005', ['A00', 'A01', 'A02', 'A03', 'A04', 'A05', 'A06', 'A07', 'A08']]]);
  files['/tar1090/db/B.js'] = { children: ['B0', 'B1'] };
  files['/tar1090/db/B0.js'] = { '0001': ['N12347', 'B738', '0001', 'BOEING 737-800'] };
  out.lookup = {};
  for (const hex of ['a00001', 'a00002', 'a00003', 'a00004', 'a00005', 'a00006', 'b00001', 'b10001', 'c00001']) {
    const i = await lookupType(hex);
    out.lookup[hex] = { flags: i.dbFlags, typeCode: i.typeCode, reg: i.reg, known: flagsKnown({ hex }) };
  }

  // ---- emergency and airport alerts
  fresh();
  database([['a00001', ['N12345', 'GLF5', '0001', 'GULFSTREAM AEROSPACE G-V']]]);
  await lookupType('a00001');
  const byFeed = { hex: 'a00050', squawk: '7700', dbFlags: 4 };
  const byShard = { hex: 'a00001', squawk: '7700', dbFlags: null };
  const clear = { hex: 'a00051', squawk: '7700', dbFlags: 0 };
  phase = 'landing';
  checkEmergencySquawk(byFeed); checkEmergencySquawk(byShard);
  checkAirportPhaseAlert(byFeed); checkAirportPhaseAlert(byShard);
  out.hiddenAlerts = { raised: raised.length, wakes: wakes.length, sounds: sounds.length,
                       marked: !!byFeed.emergencyAlerted || !!byShard.emergencyAlerted || !!byFeed.airportPhaseAlerted };
  checkEmergencySquawk(clear); checkAirportPhaseAlert(clear);
  out.clearAlerts = { raised: raised.length, urgent: raised[0] && raised[0].urgent, sounds: sounds.slice() };

  // ---- the rewind list
  const STAR = '&#10022;';
  const rows = ['a00010', 'a00003', 'a00020'].map(hex =>
    ({ hex, cs: null, ago: 0, points: [], best: { range: 1, bearing: 0, alt: 3000, gs: 100, track: 90 } }));
  const stars = () => { const o = {}; for (const r of rows) { rewindSelected = r.hex; o[r.hex] = renderRewind().includes(STAR); } return o; };
  rewindRows = rows;
  const rw = out.rewind = {};

  fresh(); rewindFlags = new Map();
  rw.beforeAnswer = stars();

  fresh();
  files['/api/flags'] = url => ({ flags: { a00003: 8 }, source: 'installed' });
  rewindFlags = await loadRewindFlags(rows);
  rw.answered = stars();
  rw.asked = asked.slice();

  fresh();
  files['/api/flags'] = { flags: { a00010: 0, a00003: 0, a00020: 4 }, source: 'both' };
  rewindFlags = await loadRewindFlags(rows);
  rw.everyHexAnswered = stars();

  fresh();                                   // the radar answers, but has nothing to look in
  files['/api/flags'] = { flags: {}, source: 'none' };
  rewindFlags = await loadRewindFlags(rows);
  rw.sourceNone = stars();

  fresh();                                   // an older radar: no such address, the database answers
  database([['a00010', ['N12345', 'EXTR', '00', 'EXTRA 300']], ['a00003', ['N12346', 'EXTR', '0001', 'EXTRA 300']]]);
  rewindFlags = await loadRewindFlags(rows);
  rw.fallback = stars();
  rw.fallbackAsked = asked.filter(u => u.startsWith('/api/flags')).length;
  rw.fallbackNotInDatabase = rewindFlags.get('a00020');

  fresh();                                   // an older radar and no database: nobody answers
  rewindFlags = await loadRewindFlags(rows);
  rw.nothing = stars();

  fresh();                                   // the radar says clear, the page's own database says hidden
  database([['a00010', ['N12345', 'EXTR', '0010', 'EXTRA 300']]]);
  await lookupType('a00010');
  files['/api/flags'] = { flags: {}, source: 'weekly' };
  rewindFlags = await loadRewindFlags(rows);
  rw.eitherHides = stars();

  fresh(); rewindFlags = await loadRewindFlags([]);
  rw.emptyAsksNothing = asked.length === 0;

  console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
"""
    r = subprocess.run(["node", "-e", js, json.dumps(CASES)], capture_output=True, text=True, timeout=120)
    try:
        o = json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        o = {}
        print(r.stderr[-3000:])
    check(bool(o), "the page's code runs under node")

    check(o.get("parser") and all(o["parser"]), "parseDbFlags reads every flag string in the fixture")
    check(o.get("unknownGroup") is False, "a group the page's table does not know does not alert (the radar agrees)")
    check(o.get("entries") and all(o["entries"]), "entryDbFlags reads every database entry in the fixture, aircraft or not")

    KEYS = ("hidden", "kind", "group", "private", "alerts")
    got = o.get("cases") or []
    check(len(got) == len(CASES["cases"]) and len(got) >= 40, "every case ran (%d)" % len(got))
    for c, g in zip(CASES["cases"], got):
        e, name = c["expect"], c["name"]
        page = {k: g["page"][k] for k in KEYS}
        if page != e:
            print("     ", name, page, "expected", e)
        check(page == e, "page alone: " + name)
        check(g["pageRaised"] == (1 if e["alerts"] else 0), "  alert raised: %s" % ("yes" if e["alerts"] else "no"))
        if not e["alerts"]:
            check(not g["pageCooldownUsed"], "  and the wait between alerts is left untouched")
        check(g["pageReason"] == e["kind"], "  the detail panel's reason is %s" % e["kind"])
        feed = {k: g["feed"][k] for k in KEYS}
        check(feed == e and g["feedFlags"] == c["feed"]["dbFlags"], "from the feed record: " + name)
        rare = c["feed"]["rare"]
        if rare:
            same = all(g["feed"][k] == rare[k] for k in ("kind", "label", "operator", "group", "private"))
            check(same, "  and the page's reason is the feed's own, word for word")
        else:
            check(g["feed"]["kind"] is None, "  and the page has no reason where the feed has none")
        # with no database, an aircraft whose type the radar does not know is held
        held = c["typeCode"] is None
        check(g["feedRaised"] == (1 if e["alerts"] and not held else 0),
              "  alert raised: %s" % ("held, its type is not known yet" if held else "yes" if e["alerts"] else "no"))
    names = {c["name"]: g for c, g in zip(CASES["cases"], got)}
    vc = names.get("VC25 in the US military block, not listed", {}).get("page", {})
    check(vc.get("kind") == "military" and vc.get("group") == "government" and vc.get("alerts") is False,
          "a VC-25 in the US military block is military, in the government group, and does not alert")

    ns = o.get("noSource", {})
    check(ns.get("raised") == 0 and ns.get("marked") is False and ns.get("known") is False
          and ns.get("lookupSaysNothing") is True,
          "no database folder and no flag from the radar: nothing is raised and nothing is decided")
    nf = o.get("noSourceThenFeed", {})
    check(nf.get("raised") == 1 and nf.get("wake") == "rare:military" and nf.get("group") == "military_heavy"
          and nf.get("cooldownUsed") is True, "once the radar says clear, the same aircraft alerts")
    bt, at = o.get("beforeType", {}), o.get("afterType", {})
    check(bt.get("raised") == 0 and bt.get("marked") is False and bt.get("typeKnown") is False,
          "a military-block aircraft does not alert before its type is known")
    check(at.get("raised") == 0 and at.get("kind") == "military" and at.get("group") == "government"
          and at.get("cooldownKept") is True and at.get("flags") == 1,
          "and when the type turns out to be VC25 it never does")
    check(o.get("feedType") == 1, "the radar's own type code is enough to decide on")
    fn, nf2 = o.get("feedNoType", {}), o.get("noFolder", {})
    check(fn.get("raised") == 1 and fn.get("reason") == "military",
          "a feed that answered about the type and has none is an answer: the aircraft alerts")
    check(nf2.get("before") == 0 and nf2.get("raised") == 1 and nf2.get("sought") is True and nf2.get("folder") is None
          and nf2.get("reason") == "military",
          "a page with no database folder waits for the search to finish, then stops waiting for a type")
    check(o.get("noFolderNoFlags") == 0, "but never without the flags")
    check("feedTypeSeen:" in normalize and "existing.feedTypeSeen = n.feedTypeSeen;" in apply_update,
          "whether the feed answered about the type is kept on every poll")
    fh = o.get("feedOnlyHidden", {})
    check(fh.get("raised") == 0 and fh.get("reason") is None and fh.get("rarity") is None and fh.get("shard") == 0
          and fh.get("cooldownKept") is True,
          "hidden by the radar's flag alone (the database says clear): no reason, no alert")
    sh = o.get("shardOnlyHidden", {})
    check(sh.get("raised") == 0 and sh.get("rarity") is None,
          "hidden by the database alone (an older radar sends no flag): no reason, no alert")
    pr = o.get("privateRow", {})
    reason = pr.get("reason") or {}
    check(pr.get("raised") == 0 and pr.get("wakes") == 0 and pr.get("toasts") == 0 and pr.get("cooldownKept") is True,
          "a private category raises nothing and leaves the wait between alerts alone")
    check(reason.get("private") is True and reason.get("group") is None
          and reason.get("label") == "Aircraft of a well-known person" and reason.get("operator") == "Example Person",
          "but the detail panel still has its row, with the name when the setting is on")
    cd = o.get("cooldown", {})
    check(cd.get("raised") == 1 and cd.get("label") == "AEROBATIC DISPLAY TEAM" and cd.get("second") == "emergency",
          "an ordinary notable aircraft alerts, once, and a second one inside ten minutes waits as before")

    lk = o.get("lookup", {})
    check(lk.get("a00001", {}).get("flags") == 8 and lk["a00001"].get("typeCode") == "GLF5",
          "lookupType reads 0001 as 8 (LADD)")
    check(lk.get("a00002", {}).get("flags") == 4 and lk["a00002"].get("typeCode") is None and lk["a00002"].get("reg") is None,
          "0010 as 4 (PIA), on a row with nothing else known")
    check(lk.get("a00003", {}).get("flags") == 4, "001 as 4, on a row cut short")
    check(lk.get("a00004", {}).get("flags") == 0 and lk["a00004"].get("known") is True, "00 as none")
    check(lk.get("a00005", {}).get("flags") == 0 and lk["a00005"].get("reg") is None and lk["a00005"].get("typeCode") is None,
          "a list that is not an aircraft row has no flags, and is not read as a registration or a type")
    check(lk.get("a00006", {}).get("flags") == 0 and lk["a00006"].get("known") is True,
          "an aircraft the database does not have is clear, and known to be")
    check(lk.get("b00001", {}).get("flags") == 8, "a row in a deeper shard is found and read")
    check(lk.get("b10001", {}).get("flags") is None and lk["b10001"].get("known") is False,
          "a shard the database names but does not have: not known, not clear")
    check(lk.get("c00001", {}).get("flags") is None and lk["c00001"].get("known") is False,
          "a missing top shard: not known, not clear")

    ha, ca = o.get("hiddenAlerts", {}), o.get("clearAlerts", {})
    check(ha.get("raised") == 0 and ha.get("wakes") == 0 and ha.get("sounds") == 0 and ha.get("marked") is False,
          "a hidden aircraft raises no emergency alert and no airport chime, by the radar's flag or the database's")
    check(ca.get("raised") == 1 and ca.get("urgent") is True and ca.get("sounds") == ["landing"],
          "any other aircraft still does")

    rw = o.get("rewind", {})
    listed, hidden, other = "a00010", "a00003", "a00020"
    check(rw.get("beforeAnswer") == {listed: False, hidden: False, other: False},
          "rewind: no star before the flags answer has arrived")
    check(rw.get("answered") == {listed: True, hidden: False, other: True},
          "rewind: a listed aircraft gets its star once the radar says clear; a hidden one never does")
    check(rw.get("asked") == ["/api/flags?hex=a00010,a00003,a00020"], "rewind: one question, naming the listed hexes")
    check(rw.get("everyHexAnswered") == {listed: True, hidden: True, other: False},
          "rewind: the radar's answer is what decides (its weekly list knows more than the database)")
    check(rw.get("sourceNone") == {listed: False, hidden: False, other: False},
          "rewind: a radar with no flag source clears nobody")
    check(rw.get("fallback") == {listed: True, hidden: False, other: True} and rw.get("fallbackAsked") == 1
          and rw.get("fallbackNotInDatabase") == 0,
          "rewind: with no /api/flags (an older radar) the page's own database answers")
    check(rw.get("nothing") == {listed: False, hidden: False, other: False},
          "rewind: no /api/flags and no database: no star")
    check(rw.get("eitherHides") == {listed: False, hidden: True, other: True},
          "rewind: the page's own database can still hide a row the radar called clear")
    check(rw.get("emptyAsksNothing") is True, "rewind: an empty list asks nothing")

print("page notable checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
