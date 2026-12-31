#!/usr/bin/env python3
"""Watch alerts from one end to the other (#156 to #159): the app's own Swift
seals a list and opens the alerts, the relay's own code (relay/src) carries
them, and the radar's own code (deploy/events.py, watchbox.py, watchrules.py,
reading deploy/core-feed.py) hears the aircraft and tells of them.

  the app     compiled for the Mac and spoken to over a pipe: RelayClient,
              RelayIdentity, WatchListReporter, WatchAlertBox, WatchAlertInbox
              and the tracker, with the relay calls of the app's own World.
              The keychain is in memory (never this Mac's), and the parts that
              need iOS (UIKit, the extension itself) are not here.
  the relay   run by Node on 127.0.0.1, SQLite for its database, and a
              recorder for Apple.
  the radar   its engine, ticked by hand, on lists of aircraft as readsb
              writes them.

All three go by one clock, a file with a number in it, so half an hour's
flight takes a second. Nothing real is asked, and every flight, aircraft and
radar is made up.

Each part has its own test with stand-ins (test_app_watch_alerts.py,
relay/test/watches.test.js, test_watch_alerts_radar.py), and radar and relay
one together (test_watch_alerts_relay.py). This is that all three mean the
same by what they say to each other.

Run: python3 tests/test_watch_alerts_end_to_end.py
     (needs swiftc, Node 22 or later, and cryptography)
"""
import contextlib
import gzip
import hashlib
import importlib.util
import io
import json
import os
import pathlib
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from urllib.parse import parse_qs, urlparse

ROOT = pathlib.Path(__file__).resolve().parent.parent
IOS = ROOT / "ios"
node, swiftc = shutil.which("node"), shutil.which("swiftc")
if platform.system() != "Darwin" or not swiftc:
    print("skip: no swiftc here (this runs on the Mac that builds the app)")
    sys.exit(0)
if not node or subprocess.run([node, "-e", "require('node:sqlite')"], capture_output=True).returncode:
    print("skip: no Node with SQLite")
    sys.exit(0)
try:
    import cryptography  # noqa: F401
except ImportError:
    print("skip: no cryptography package")
    sys.exit(0)

passed = fails = 0


def check(ok, what):
    global passed, fails
    passed, fails = passed + bool(ok), fails + (not ok)
    print(("ok   " if ok else "FAIL ") + what)


# ---- the clock ------------------------------------------------------------------------------
# 2026-01-10, 15:00 UTC: the middle of the made-up flights' day.
T0 = 1_768_057_200
_tmp = tempfile.TemporaryDirectory()
tmp = pathlib.Path(_tmp.name)
CLOCK = tmp / "clock"
real_time = time.time


def now():
    return float(CLOCK.read_text())


def set_clock(t):
    new = tmp / "clock.new"
    new.write_text(repr(float(t)))
    os.replace(new, CLOCK)


set_clock(T0)
time.time = now

# ---- the relay ------------------------------------------------------------------------------
SERVER = """
import http from 'node:http';
import { readFileSync } from 'node:fs';
Date.now = () => Math.round(Number(readFileSync(process.env.TEST_CLOCK, 'utf8')) * 1000);
const root = process.env.RELAY_ROOT;
const { default: worker } = await import(root + '/src/index.js');
const { makeD1 } = await import(root + '/test/d1-sqlite.js');
const kp = await crypto.subtle.generateKey({ name: 'ECDSA', namedCurve: 'P-256' }, true, ['sign', 'verify']);
const der = Buffer.from(await crypto.subtle.exportKey('pkcs8', kp.privateKey)).toString('base64');
const label = 'PRIVATE KEY', apple = { status: 200, sent: [] }, answers = [];
const env = { DB: makeD1(new URL(root + '/schema.sql')), APNS_KEY: `-----BEGIN ${label}-----\\n${der}\\n-----END ${label}-----\\n`,
  APNS_KEY_ID: 'KEYID12345', APNS_TEAM_ID: 'TEAM123456', APNS_TOPIC: 'com.example.stratoscan',
  APNS_FETCH: async (url, init) => {
    const { authorization, ...headers } = Object.fromEntries(new Headers(init.headers));
    apple.sent.push({ url: String(url), headers, status: apple.status, body: JSON.parse(init.body) });
    return new Response(null, { status: apple.status });
  } };
const raw = env.DB.raw;
http.createServer(async (req, res) => {
  const parts = []; for await (const c of req) parts.push(c);
  const body = Buffer.concat(parts);
  let r;
  if (req.url === '/test') {                 // the test's own door: SQL, the switch, Apple's answer
    const t = JSON.parse(body);
    for (const [sql, args] of t.sql || []) raw.prepare(sql).run(...args);
    if ('mode' in t) { if (t.mode) env.WATCH_ALERTS = t.mode; else delete env.WATCH_ALERTS; }
    if (t.apple) apple.status = t.apple;
    const out = { sent: apple.sent.slice(t.since || 0), answers: t.answers ? answers.splice(0) : [] };
    if (t.tables) {
      out.tables = {};
      for (const { name } of raw.prepare("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'").all()) {
        out.tables[name] = raw.prepare(`SELECT * FROM "${name}"`).all();
      }
    }
    r = Response.json(out);
  } else {
    r = await worker.fetch(new Request('https://relay.example' + req.url, { method: req.method, headers: req.headers,
      ...(req.method === 'GET' ? {} : { body }) }), env);
    answers.push(`${req.method} ${req.url} ${r.status}`);
  }
  res.writeHead(r.status, { 'Content-Type': 'application/json' }); res.end(Buffer.from(await r.arrayBuffer()));
}).listen(0, '127.0.0.1', function () { console.log(this.address().port); });
"""

# ---- the app --------------------------------------------------------------------------------
# What the tracker reads of the rest of the app is its own test's; the relay
# calls below are cut out of the app's own World, word for word.
FAKES = re.search(r"FAKES = r'''(.*?)'''", (ROOT / "tests/test_app_watch_tracker.py").read_text(), re.S).group(1)
_wiring = (IOS / "StratoScan/Location/WatchListReporter+App.swift").read_text()
_cut = re.search(r"\n( +vetted: \{.*?\n            \},)\n +watches: \{", _wiring, re.S)
check(_cut is not None and all(x in _cut.group(1) for x in ("boxKey:", "put:", "held:")), "the app's own relay calls are found in its World")
if not _cut:
    sys.exit(1)

STANDINS = r'''
import CryptoKit
import Foundation
import Security

/// The keychain, in memory: these stand in front of Security's own in this
/// program, so nothing here can touch the keychain of the Mac it runs on.
struct KeychainItem { let group: String; let service: String; let account: String; var data: Data }
nonisolated(unsafe) var keychain: [KeychainItem] = []
private func matching(_ q: [String: Any]) -> [Int] {
    keychain.indices.filter { i in
        let k = keychain[i]
        return k.service == q[kSecAttrService as String] as? String
            && (q[kSecAttrAccount as String] as? String).map { $0 == k.account } ?? true
            && (q[kSecAttrAccessGroup as String] as? String ?? "app") == k.group
    }
}
func SecItemCopyMatching(_ query: CFDictionary, _ out: UnsafeMutablePointer<CFTypeRef?>?) -> OSStatus {
    let q = query as! [String: Any], found = matching(q)
    guard let first = found.first else { return errSecItemNotFound }
    if (q[kSecMatchLimit as String] as? String) == (kSecMatchLimitAll as String) {
        out?.pointee = found.map { [kSecAttrAccount as String: keychain[$0].account, kSecValueData as String: keychain[$0].data] as [String: Any] } as CFArray
    } else {
        out?.pointee = keychain[first].data as CFData
    }
    return errSecSuccess
}
func SecItemAdd(_ item: CFDictionary, _ out: UnsafeMutablePointer<CFTypeRef?>?) -> OSStatus {
    let q = item as! [String: Any]
    guard matching(q).isEmpty else { return errSecDuplicateItem }
    keychain.append(.init(group: q[kSecAttrAccessGroup as String] as? String ?? "app", service: q[kSecAttrService as String] as! String,
                          account: q[kSecAttrAccount as String] as! String, data: q[kSecValueData as String] as! Data))
    return errSecSuccess
}
func SecItemUpdate(_ query: CFDictionary, _ to: CFDictionary) -> OSStatus {
    guard let i = matching(query as! [String: Any]).first else { return errSecItemNotFound }
    keychain[i].data = (to as! [String: Any])[kSecValueData as String] as! Data
    return errSecSuccess
}
func SecItemDelete(_ query: CFDictionary) -> OSStatus {
    let found = matching(query as! [String: Any])
    for i in found.reversed() { keychain.remove(at: i) }
    return found.isEmpty ? errSecItemNotFound : errSecSuccess
}

extension URLSession { static let bounded = URLSession(configuration: .ephemeral) }

/// What RelayClient names of the network's aircraft, which nothing here asks for.
extension NetworkFeed {
    static func found(_ data: Data) -> (item: Item, at: Date)? { nil }
    static func retryAfterSeconds(_ s: String?) -> Double? { nil }
}

/// The radars paired on this phone, and the two answers the list asks of
/// them, by the same checks as the app's (LocationBox).
@MainActor final class ApproachReporter {
    static let shared = ApproachReporter()
    var paired: Set<String> = []
    func vet(_ listed: [String]) -> [String]? { LocationBox.recipients(listed: listed, paired: paired) }
    func boxKey(for unit: String) async -> Curve25519.KeyAgreement.PublicKey? {
        guard paired.contains(unit), let r = try? await RelayClient().boxKey(unit: unit) else { return nil }
        return LocationBox.verifiedBoxKey(unit: unit, key: r.key, sig: r.sig)
    }
}
'''

MAIN = r'''import Combine
import CryptoKit
import Foundation

let work = URL(fileURLWithPath: CommandLine.arguments[2])
let clockFile = URL(fileURLWithPath: CommandLine.arguments[3])

/// The clock all three parts go by. It moves here only in `pass`.
@MainActor enum Clock {
    static var f = 0.0
    static var t: Int { Int(f) }
    static var asleep: [(until: Double, wake: CheckedContinuation<Void, Never>)] = []
    static func sleep(_ s: Double) async { await withCheckedContinuation { asleep.append((f + s, $0)) } }
    static func set(_ to: Double) {
        f = to
        nonisolatedNow = to
        let due = asleep.filter { $0.until <= to }
        asleep.removeAll { $0.until <= to }
        due.forEach { $0.wake.resume() }
    }
}
nonisolated(unsafe) var nonisolatedNow = 0.0

/// Until nothing moves: no request on its way, and everything that can run has.
nonisolated(unsafe) var onTheWay = 0
/// The radar is told where the phone is.
nonisolated(unsafe) var shares = false
/// The radar the map reads, once the test says so.
nonisolated(unsafe) var mainUnit: String?
@MainActor func settle() async {
    var quiet = 0
    while quiet < 3 {
        for _ in 0..<60 { await Task.yield() }
        if onTheWay > 0 { quiet = 0; try? await Task.sleep(for: .milliseconds(1)) } else { quiet += 1 }
    }
}
@MainActor func counted<T>(_ f: () async -> T) async -> T {
    onTheWay += 1
    defer { onTheWay -= 1 }
    return await f()
}
@MainActor func pass(_ s: Double) async {
    await settle()
    let end = Clock.f + s
    while Clock.f < end {
        let next = min(end, max(Clock.f, Clock.asleep.map(\.until).min() ?? end))
        try! Data("\(next)".utf8).write(to: clockFile, options: .atomic)
        Clock.set(next)
        await settle()
    }
}

let utc = TimeZone(identifier: "UTC")!, us = Locale(identifier: "en_US")
let store = WatchAlertKeychain(group: "TESTTEAM.watch-alerts")

@MainActor final class App {
    let relay = RelayClient()
    let list: WatchList
    let model = RadarViewModel()
    let tracker: WatchTracker
    let reporter: WatchListReporter
    var bag: Set<AnyCancellable> = []

    init() {
        list = WatchList(file: WatchFile(directory: work), now: Clock.t)
        tracker = WatchTracker(directory: work, defaults: UserDefaults(suiteName: "stratoscan-watch-alerts-test-none")!,
                               clock: { MainActor.assumeIsolated { Clock.t } })
        let relay = self.relay
        var world = WatchListReporter.World(
            now: { Clock.t },
            identity: { try RelayIdentity.key() },
            paired: { ApproachReporter.shared.paired },
            mayAlert: { true },
            sharesLocation: { _ in shares },
//WIRING
            watches: { WatchFile(directory: work).load() },
            store: store,
            sleep: { await Clock.sleep($0) },
            random: { _ in 4 },
            mainRadar: { mainUnit },
            pairKey: { PairKey.of($0) })
        let (vetted, boxKey, put, held) = (world.vetted, world.boxKey, world.put, world.held)
        world.vetted = { u in await counted { await vetted(u) } }
        world.boxKey = { u in await counted { await boxKey(u) } }
        world.put = { l in await counted { await put(l) } }
        world.held = { u, a, s in await counted { await held(u, a, s) } }
        reporter = WatchListReporter(directory: work, world: world)
        list.changed.sink { [weak self] by in MainActor.assumeIsolated { self?.reporter.listChanged(by) } }.store(in: &bag)
        tracker.attach(list: list, model: model)
        reporter.attach(tracker)
    }

    func spell(_ s: String?) -> Any { s.map { $0.replacingOccurrences(of: "\u{202f}", with: " ") } ?? NSNull() }

    var state: [String: Any] {
        var watches: [String: Any] = [:]
        for w in list.watches {
            watches[w.target.number ?? w.target.reg ?? "?"] = [
                "id": w.id.uuidString, "state": w.matched?.state?.rawValue ?? "", "hex": w.matched?.hex ?? "", "line": reporter.line(w) ?? "",
                "fired": (w.matched?.fired ?? []).map(\.moment.rawValue), "added": reporter.addedOn(w) ?? ""] as [String: Any]
        }
        return ["offered": reporter.offered, "on": reporter.saved.on, "running": reporter.saved.running, "owes": reporter.owes,
                "withdrawal": reporter.saved.withdrawal != nil, "test": "\(reporter.testState)", "notVetted": reporter.notVetted,
                "scan": reporter.mustScan(reporter.saved.unit ?? ""), "banner": spell(tracker.banner?.said ?? tracker.banner?.name), "away": tracker.away.map { spell($0.text) }, "watches": watches,
                "keys": keychain.filter { $0.group != "app" }.map { $0.service + " " + $0.account },
                "kept": FileManager.default.fileExists(atPath: work.appendingPathComponent("alerts.json").path)]
    }

    func answer(_ work: () async throws -> Any) async -> [String: Any] {
        do { return ["status": 200, "body": try await work()] } catch let no as RelayClient.Failure {
            return ["status": no.status, "reason": no.reason ?? NSNull()]
        } catch { return ["status": 0, "error": "\(error)"] }
    }

    func does(_ c: [String: Any]) async -> [String: Any] {
        func s(_ k: String) -> String { c[k] as! String }
        switch c["do"] as! String {
        case "id": return ["id": try! RelayIdentity.id()]
        case "pair":
            let r = await answer {
                try await relay.pair(unit: s("unit"), secret: s("secret"), name: "Test phone")
                try await relay.register(token: String(repeating: "ab", count: 32), environment: "sandbox", kinds: [], liveActivityToken: nil)
                return true
            }
            ApproachReporter.shared.paired.insert(s("unit"))
            PairKey.keep((c["key"] as? String).flatMap(PairKey.read), for: s("unit"))
            reporter.codeRead(s("unit"))
            return r
        case "unpair":              // PairingStore.unpair
            let r = await answer { try await relay.unpair(unit: s("unit")); return true }
            ApproachReporter.shared.paired.remove(s("unit"))
            PairKey.keep(nil, for: s("unit"))
            reporter.choicesChanged()
            return r
        case "refresh":             // PairingStore.refresh: what the relay no longer lists goes
            let live = Set(((try? await relay.units()) ?? []).map(\.unit))
            ApproachReporter.shared.paired.formIntersection(live)
            reporter.choicesChanged()
        case "main": mainUnit = s("unit"); reporter.choicesChanged()
        case "look": await reporter.look(unit: s("unit"))
        case "turn": reporter.turn(on: c["on"] as! Bool, unit: c["unit"] as? String)
        case "show": reporter.answer(show: true, for: s("unit"))
        case "test": reporter.testAgain()
        case "forward": await reporter.cameForward(); tracker.tick(now: Clock.t)
        case "leave":
            let leaving = Task { await reporter.leftScreen() }
            await pass(12)
            await leaving.value
        case "pass": await pass(c["s"] as! Double)
        case "flight":
            var m = Watch.Matched(origin: "QQB", destination: "RDU")
            m.originPos = c["from"] as? [Double]
            m.destinationPos = c["to"] as? [Double]
            _ = list.add(target: .init(kind: .flight, number: s("number"), date: "2026-01-10", callsign: s("callsign")), role: .meeting,
                         place: .init(kind: .me), moments: [.tookOff, .approach, .landed], note: "Aunt Example", dbFlags: nil, rarePrivate: nil,
                         category: nil, matched: m, groups: .shared, now: Clock.t)
        case "aircraft":
            _ = list.add(target: .init(kind: .aircraft, hex: s("hex"), reg: s("reg")), role: nil, place: .init(kind: c["me"] != nil ? .me : .radar, nm: 5),
                         moments: [.near], note: nil, dbFlags: nil, rarePrivate: nil, category: nil, matched: nil, groups: .shared, now: Clock.t)
        case "private":             // every "Show on" switch, off
            for var w in list.watches { w.showOnRadar = false; _ = list.update(w) }
        case "share":               // ApproachReporter.report
            shares = true
            return await answer {
                guard let box = await ApproachReporter.shared.boxKey(for: s("unit")) else { throw RelayClient.Failure(message: "no key") }
                let at = c["at"] as! [Double]
                try await relay.location(unit: s("unit"), blob: LocationBox.seal(lat: at[0], lon: at[1], ts: Clock.t, to: box, phone: RelayIdentity.id()))
                reporter.choicesChanged()       // PairingStore.setShareLocation
                return true
            }
        case "moments":             // the "Tell me when it" switches
            var w = list.watches.first { ($0.target.number ?? $0.target.reg) == s("number") }!
            w.moments = (c["moments"] as! [String]).map { Watch.Moment(rawValue: $0)! }
            return ["ok": tracker.edited(w)]
        case "take off":            // Remove everywhere
            return ["ok": reporter.takeOff(list.watches.first { ($0.target.number ?? $0.target.reg) == s("number") }!, from: list)]
        case "remove":
            for w in list.watches where (c["numbers"] as! [String]).contains(w.target.number ?? "") { list.remove(w.id) }
        case "edit":
            var w = list.watches.first { $0.target.number == s("number") }!
            w.target.number = s("to")
            w.target.callsign = s("callsign")
            return ["ok": tracker.edited(w)]
        case "peek":                // what an alert says, without this phone having opened it
            for k in WatchAlertKeys(store: store).forOpening(now: Clock.t) ?? [] {
                if let a = WatchAlertBox.open(s("blob"), key: s("key"), unit: k.unit, with: k.pair!) {
                    return ["alert": try! JSONSerialization.jsonObject(with: JSONEncoder().encode(a))]
                }
            }
        case "push":                // the notification extension, with what Apple was given
            let shown = WatchAlertPush.shown(c["info"] as! [String: Any], now: Clock.t, inbox: WatchAlertInbox(store: store), locale: us, timeZone: utc)
            return ["title": shown.title, "body": spell(shown.body), "silent": shown.silent, "info": shown.info]
        case "arrived": return ["asItIs": reporter.arrived(c["info"] as! [String: Any])]
        case "banner read": tracker.dismissBanner()
        case "away read": tracker.dismissAway()
        case "put": return await answer { try await relay.watches(unit: c["unit"] as? String, blob: c["blob"] as? String) ?? 0 }
        case "status": return await answer { let h = try await relay.watchStatus(unit: s("unit"), ack: []); return ["allowed": h.allowed, "have": h.have, "missed": h.missed.map(\.key)] }
        default: fatalError("no such thing to do")
        }
        return [:]
    }
}

setvbuf(stdout, nil, _IOLBF, 0)
Clock.set(Double(try! String(contentsOf: clockFile, encoding: .utf8))!)
let app = App()
while let line = readLine() {
    let c = try! JSONSerialization.jsonObject(with: Data(line.utf8)) as! [String: Any]
    let t = Double(try! String(contentsOf: clockFile, encoding: .utf8))!
    if t != Clock.f { Clock.set(t); await settle() }
    var out = await app.does(c)
    await settle()
    out.merge(app.state) { a, _ in a }
    print(String(decoding: try! JSONSerialization.data(withJSONObject: out), as: UTF8.self))
}
'''


def build():
    src = tmp / "swift"
    src.mkdir()
    (src / "fakes.swift").write_text(FAKES)
    (src / "standins.swift").write_text(STANDINS)
    (src / "main.swift").write_text(MAIN.replace("//WIRING", _cut.group(1)))
    identity = (IOS / "StratoScan/Pairing/RelayIdentity.swift").read_text()
    # The one change to the app's own code: a request is signed by the test's clock.
    assert identity.count("now: Date = Date()") == 1
    (src / "RelayIdentity.swift").write_text(identity.replace("now: Date = Date()", "now: Date = Date(timeIntervalSince1970: nonisolatedNow)"))
    models = [IOS / "StratoScan/Models" / n for n in ("Watch.swift", "WatchRules.swift", "WatchFile.swift", "WatchList.swift", "NotableGroups.swift",
                                                      "WatchMatch.swift", "FlightSearch.swift", "WatchTracker.swift", "WatchAlertList.swift")]
    shared = [IOS / "Shared" / n for n in ("Aircraft.swift", "Geo.swift", "LocationBox.swift", "WatchAlertBox.swift", "WatchAlertInbox.swift")]
    more = [IOS / "StratoScan/Models/Turbulence.swift", IOS / "StratoScan/Location/WatchListReporter.swift", IOS / "StratoScan/Pairing/RelayClient.swift"]
    r = subprocess.run([swiftc, "-swift-version", "5", "-D", "DEBUG", *map(str, models + shared + more + sorted(src.glob("*.swift"))), "-o", str(src / "app")],
                       capture_output=True, text=True)
    return r.returncode == 0, r.stderr


relay = app = second = None
LOG = io.StringIO()
try:
    ok, errors = build()
    check(ok, "the app's code compiles for the Mac" + ("" if ok else ": " + "\n".join(x for x in errors.splitlines() if "error:" in x)[-3000:]))
    if not ok:
        sys.exit(1)
    relay = subprocess.Popen([node, "--input-type=module", "-e", SERVER], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                             env=dict(os.environ, RELAY_ROOT=(ROOT / "relay").as_uri(), TEST_CLOCK=str(CLOCK)))
    # Nothing here may hang a test run: the two programs go after two minutes.
    watchdog = threading.Timer(120, lambda: [p.kill() for p in (relay, app, second) if p])
    watchdog.daemon = True
    watchdog.start()
    port = relay.stdout.readline().strip()
    assert port.isdigit(), "the relay did not start"
    URL = "http://127.0.0.1:" + port

    # ---- the radar --------------------------------------------------------------------------
    for d in ("relay-state", "events-state", "db-test", "phone", "phone2"):
        (tmp / d).mkdir()
    for name in ("icao_aircraft_types2", "A"):
        (tmp / "db-test" / (name + ".js")).write_bytes(gzip.compress(b"{}"))
    HOME = (35.90, -78.80)
    (tmp / "receiver.json").write_text(json.dumps({"lat": HOME[0], "lon": HOME[1]}))
    os.environ.update(
        STRATOSCAN_RELAY_STATE=str(tmp / "relay-state"), STRATOSCAN_RELAY_URL=URL, STRATOSCAN_EVENTS_RUN=str(tmp / "run"),
        STRATOSCAN_EVENTS_STATE=str(tmp / "events-state"), STRATOSCAN_PAIRING_RUN=str(tmp / "pairing"), STRATOSCAN_CORE_FEED="",
        STRATOSCAN_CORE_LOOKUPS="0", STRATOSCAN_NET_RELAY="0", STRATOSCAN_TAR1090_DB=str(tmp / "db-*"), STRATOSCAN_NOTABLE_JSON=str(tmp / "none"),
        STRATOSCAN_FLAGS_JSON=str(tmp / "none"), STRATOSCAN_RECEIVER_JSON=str(tmp / "receiver.json"), STRATOSCAN_AIRCRAFT_JSON=str(tmp / "aircraft.json"))
    sys.path.insert(0, str(ROOT / "deploy"))

    def load(name):
        spec = importlib.util.spec_from_file_location(name.replace("-", "_"), ROOT / "deploy" / (name + ".py"))
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        return m

    ev, pairing, core = load("events"), load("pairing"), load("core-feed")
    rules, box = ev._watch_modules()
    ev.stay_in_memory = lambda: True        # the service's right, not this test's

    class Nothing:                          # no 978 MHz and no sighting store here
        def heard(self, hex_):
            return False

        def get(self):
            return {}

    feed = core.Feed(uat=Nothing(), sightings=Nothing(), trails=False)
    detector = ev.Detector()
    detector.home = ev.read_home(str(tmp / "receiver.json"))
    engine = ev.WatchEngine(detector, ev.Sender(post=lambda b: (200, b"{}")), feed=feed.build)
    locations = ev.PhoneLocations()
    planes = {}                             # address -> what readsb would write of it now, or None
    COPY = pathlib.Path(ev.WATCH_COPY)

    def tick(seconds=5, n=1):
        """The radar's loop: readsb writes its list, and the engine looks."""
        for _ in range(n):
            t = now() + seconds
            set_clock(t)
            air = [dict(r, hex=h, seen=0, seen_pos=0) for h, r in ((h, f(t)) for h, f in planes.items()) if r]
            # somebody else is always heard: a receiver that hears nobody proves nothing
            air.append({"hex": "a000ff", "flight": "ZZZ999", "lat": 36.9, "lon": -78.8, "alt_baro": 35000, "gs": 440, "track": 90, "seen": 0, "seen_pos": 0})
            (tmp / "aircraft.json").write_text(json.dumps({"now": t, "aircraft": air}))
            engine.on = ev.enabled()
            with contextlib.redirect_stdout(LOG):
                if engine.on:
                    locations.tick(detector)
                engine.tick()

    def door(**kw):
        req = urllib.request.Request(URL + "/test", data=json.dumps(kw).encode(), method="POST")
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read())

    def a_phone(folder):
        return subprocess.Popen([str(tmp / "swift/app"), str(ROOT / "shared/notable-groups.json"), str(tmp / folder), str(CLOCK), "-AppleLocale", "en_US"],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                env=dict(os.environ, STRATOSCAN_RELAY=URL, TZ="UTC"))

    app = a_phone("phone")

    def phone(do, by=None, **kw):
        on = by or app
        on.stdin.write(json.dumps(dict(kw, do=do)) + "\n")
        on.stdin.flush()
        for line in on.stdout:
            if line.startswith("{"):
                return json.loads(line)
            LOG.write(line)                 # the app's own log, looked through at the end with the radar's
        raise RuntimeError("the app's program ended: " + on.stderr.read()[-1500:])

    seen_pushes = 0
    everything = []                         # all Apple was ever given

    def new_pushes():
        """What Apple took since the last time, and what each says."""
        global seen_pushes
        sent = door(since=seen_pushes)["sent"]
        seen_pushes += len(sent)
        everything.extend(sent)
        out = []
        for p in sent:
            if p["status"] == 200:
                info = p["body"]["stratoscan"]
                out.append((phone("peek", key=info["key"], blob=info["blob"]).get("alert"), info))
        return out

    def tables():
        return door(tables=True)["tables"]

    def answers():
        """What the relay answered, to the app and the radar, since the last time."""
        return door(answers=True)["answers"]

    DETAIL = re.compile(r"XX12|XXX12|a0000[0-9a-f]|N12345|N54321|N67890|QQB|RDU|took_off|landed|Aunt|-7[0-9]\.\d|3[0-9]\.\d{3}", re.I)

    def bare(thing):
        """Its text without what is sealed or an opaque key."""
        return re.sub(r"[A-Za-z0-9_-]{22,}", "", json.dumps(thing))

    def clock(t):
        return time.strftime("%I:%M %p", time.gmtime(t)).lstrip("0")

    # ---- made-up aircraft --------------------------------------------------------------------
    RDU, QQB = [35.8776, -78.7875], [35.0, -81.0]
    ROUTE_NM = rules.distance_nm(QQB, RDU)

    def flying(callsign, off, gs=300, until=None, **more):
        """QQB to RDU: two minutes on the ground, away at `off`, down, five minutes
        at the gate. `until`: never heard again that many miles from RDU."""
        down = off + int(ROUTE_NM / gs * 3600)

        def at(t):
            if not off - 120 <= t < (down - until * 3600 / gs if until else down + 300):
                return None
            r = {"flight": callsign, "lat": QQB[0], "lon": QQB[1], "alt_baro": "ground", "gs": 12, "track": 60, **more}
            if t >= down:
                return dict(r, lat=RDU[0], lon=RDU[1])
            if t >= off:
                gone = 1 + (ROUTE_NM - 1) * (t - off) / (down - off)
                left = ROUTE_NM - gone
                bearing = rules.bearing_deg(QQB, RDU)
                lat, lon = rules.destination(QQB, bearing, gone)
                r.update(lat=lat, lon=lon, gs=gs if left > 12 else 150, track=rules.bearing_deg([lat, lon], RDU), alt_baro=int(min(12000, 800 + gone * 400, 400 + left * 350)),
                         baro_rate=1500 if gone < 28 else -1100 if left < 34 else 0)
            return r
        at.off, at.down = off, down
        return at

    def passing(callsign, over, by=HOME, **more):
        """Straight over the antenna, or `by`, at `over`, heard for ten minutes on either side."""
        def at(t):
            if abs(t - over) > 600:
                return None
            lat, lon = rules.destination(list(by), 90 if t >= over else 270, abs(t - over) * 120 / 3600)
            return {"flight": callsign, "lat": lat, "lon": lon, "alt_baro": 3000, "gs": 120, "track": 90, "baro_rate": 0, **more}
        return at

    # ---- the relay's switch off: nothing anywhere ---------------------------------------------
    PHONE = phone("id")["id"]
    link = pairing.start()["link"]
    UNIT = ev.hb.unit_id(ev.hb.load_key(create=False))
    said = phone("pair", unit=UNIT, secret=parse_qs(urlparse(link).query)["s"][0])
    check(said["status"] == 200, "the phone pairs with the radar's own code")
    check(len(pairing.status()["phones"]) == 1 and ev.enabled(), "and the radar knows it")
    with contextlib.redirect_stdout(LOG):
        check(ev.main(["events.py", "watch-alerts", "on", PHONE]) == 0, "the radar takes the id the app shows")
    door(sql=[["INSERT INTO owner_phones (phone, added) VALUES (?, ?)", [PHONE, T0]],
              ["UPDATE pairings SET created = created - 200000", []]], answers=True)    # not a pairing of today, which may tell of less
    phone("flight", number="XX123", callsign="XXX123", **{"from": QQB, "to": RDU})
    s = phone("look", unit=UNIT)
    s = phone("forward")
    s = phone("leave")
    planes["a00001"] = passing("XXX123", now() + 60)
    tick(n=30)
    planes.clear()
    got = door(tables=True, answers=True)
    check(not s["offered"] and not s["on"] and not s["keys"] and not s["kept"], "the relay's switch off: the app offers nothing and keeps nothing")
    check([a for a in got["answers"] if "watch" in a] == ["POST /v1/phone/watches/status 404", "GET /v1/unit/watches 404"],
          "app and radar each asked once and were told 404")
    check(not got["sent"] and not got["tables"]["phone_watches"] and not got["tables"]["watch_sent"] and not COPY.exists() and not pathlib.Path(ev.WATCH_SEEN).exists(),
          "nothing at Apple, on the relay or on the radar")
    check(phone("put", unit=UNIT, blob="A" * 2898)["status"] == 404 and phone("put")["status"] == 200, "a list is refused with 404, and taking one back is not")

    # ---- on: list, collection, test -------------------------------------------------------------
    door(mode="owner", apple=503)
    phone("flight", number="XX124", callsign="XXX124", **{"from": QQB, "to": RDU})
    phone("flight", number="XX125", callsign="XXX125", **{"from": QQB, "to": RDU})      # hidden, as it turns out
    phone("aircraft", hex="a00004", reg="N12345")
    phone("aircraft", hex="a00005", reg="N54321")                                       # hidden too
    phone("flight", number="XX129", callsign="XXX129", **{"from": QQB, "to": RDU})      # lost low, near the end
    phone("aircraft", hex="a00009", reg="N67890", me=True)
    s = phone("look", unit=UNIT)
    check(s["offered"] and not s["on"], "switched on at the relay, it is offered, and still off")
    s = phone("turn", on=True, unit=UNIT)
    held = tables()
    check(s["running"] and not s["owes"] and len(held["phone_watches"]) == 1 and held["phone_watches"][0]["unit"] == UNIT, "turned on: the list is signed, sealed and left")
    phone("show", unit=UNIT)                # what was saved before may show there
    s = phone("pass", s=10)
    check(s["watches"]["XX123"]["line"] == "Waiting for your radar" and s["test"] == "waiting", "and the app says it waits for the radar")
    phone("leave")
    set_clock(engine.lists.next_poll)       # the hour the radar waits after a 404
    tick()
    mine = engine.lists.held.get(PHONE)
    check(mine is not None and len(mine["watches"]) == 7 and [w["moments"] for w in mine["watches"] if w["target"].get("hex") == "a00009"] == [[]] and tables()["phone_watches"][0]["collected"] is not None, "the radar collects it, believes it and holds all, the aircraft near a phone it isn't told the place of only to show")
    check(mine and len(mine["queue"]) == 1 and any(x.endswith("watch-alert 502") for x in answers()), "Apple out of reach: the relay says 502, and the test alert waits")
    door(apple=200)
    tick(n=2)
    got = new_pushes()
    check(len(got) == 1 and got[0][0]["moment"] == "test", "the test the app asked for is answered, once")
    shown = phone("push", info=got[0][1])
    check(shown["body"] == "Test alert from your radar, " + clock(now()) and not shown["silent"], "and shown: " + shown["body"])
    s = phone("forward")
    check(s["test"] == "worked" and s["watches"]["XX123"]["line"] == "Sent to your radar", "the app says the test worked and the flight was sent")
    old_test = got[0][1]["key"]
    s = phone("test")
    check(s["test"] == "waiting", "the test button asks again")
    s = phone("pass", s=8.0)
    tick(n=26)
    got = new_pushes()
    check([a["moment"] for a, _ in got] == ["test"] and got[0][1]["key"] != old_test, "and the radar answers that one too")
    s = phone("push", info=got[0][1])
    check(phone("arrived", info=s["info"])["asItIs"] and phone("forward")["test"] == "worked", "with the app open it is shown as it came")
    ME = [36.3, -79.3]
    check(phone("share", unit=UNIT, at=ME)["status"] == 200, "(the radar is told where the phone is)")
    phone("pass", s=8.0)
    phone("leave")
    set_clock(max(now(), locations.next_poll))
    tick(n=26)
    check(len(engine.lists.held[PHONE]["watches"]) == 7 and PHONE in detector.points, "and then that one goes too")

    # Every name in the list as it was sealed, before the radar leaves out what it doesn't know.
    raw = box.open_list(ev.box_private(ev.hb.load_key(create=False)), UNIT, PHONE, tables()["phone_watches"][0]["blob"])

    def names(x):
        return set().union(*[{k} | names(v) for k, v in x.items()]) if isinstance(x, dict) else set().union(*map(names, x)) if isinstance(x, list) else set()
    MAY = set("v at until alert pub auth test key watches id created expires target kind number date dateIs callsign hex reg place nm moments secret "
              "matched origin destination originPos destinationPos routeUnconfirmed confirmed rejected state firstMatchedAt lastSeenAt landedAt last "
              "lat lon altFt ground gs track vrate antenna airborneAt awaySince elsewhere over nearAt visit fired moment certain timeEstimated etaS schedule from to sched show gone own nears proof".split())
    check(raw is not None and len(raw["watches"]) == 7 and names(raw) <= MAY and "Aunt" not in json.dumps(raw) and "meeting" not in json.dumps(raw),
          "the note, and whether the person is meeting the flight, are not in the list the radar opens" + ("" if raw is None else ": %s" % sorted(names(raw) - MAY)))

    # ---- the flights ------------------------------------------------------------------------------
    off = int(now()) + 300
    planes.update(a00001=flying("XXX123", off), a00002=flying("XXX124", off + 240), a00003=flying("XXX125 ", off + 120, dbFlags=8),
                  a00004=passing("N12345", off + 900), a00005=passing("N54321", off + 1000, dbFlags=4),
                  a00009=passing("N67890", off + 1100, by=ME), a0000a=flying("XXX129", off + 60, until=4))
    told, lost = [], []
    hidden_seen = opened = False
    while now() < planes["a00002"].down + 400:
        tick(10)
        for a, info in new_pushes():
            if a is None:
                told.append((None, None, None))
            elif (a["name"], a["moment"]) == ("XX124", "approach"):
                lost.append((a, info))              # never reaches the phone
            else:
                told.append((a, phone("push", info=info), now()))
        if not opened and now() > off + 420:
            # The app is opened for a moment on the way: it takes in what was told, and its
            # next list tells the radar what the radar told it.
            opened = True
            rev = engine.lists.held[PHONE]["rev"]
            s = phone("forward")
            check(s["banner"] is None and not s["away"] and s["watches"]["XX124"]["state"] == "airborne", "opened on the way, the app knows it is in the air")
            check(not phone("leave")["owes"], "(and its list goes as it leaves)")
        hidden_seen = hidden_seen or COPY.exists() and "a00003" in COPY.read_text()
    first = planes["a00001"]
    check(engine.lists.held[PHONE]["rev"] > rev and engine.lists.refused == 0, "the list sent on the way was taken by the radar, and repeats nothing")
    order = [(a["name"], a["moment"]) for a, _, _ in told if a]
    check(sorted(order) == sorted([("XX123", m) for m in ("took_off", "approach", "landed")] + [("XX124", "took_off"), ("XX124", "landed"), ("N12345", "near"),
                                       ("N67890", "near"), ("XX129", "took_off"), ("XX129", "approach"), ("XX129", "landed")])
          and len(lost) == 1, "took off, on approach and landed, each told once for each flight, and the aircraft near the radar: %s" % order)
    by = {(a["name"], a["moment"]): (a, s) for a, s, _ in told if a}

    def words(name, moment):
        a, s = by.get((name, moment), ({}, {}))
        return a, s.get("body"), s.get("silent") is False
    a, body, sound = words("XX123", "took_off")
    check(sound and body == "XX123 to RDU took off at " + clock(first.off) and 0 <= a["at"] - first.off <= 10, "in the app's own words: %s" % body)
    a, body, sound = words("XX123", "approach")
    check(sound and re.fullmatch(r"XX123 to RDU is on approach, landing about \d+:\d\d [AP]M \(estimated\)", body or "")
          and clock(a["at"] + a["etaS"]) in body and abs(a["at"] + a["etaS"] - first.down) < 600, "%s" % body)
    a, body, sound = words("XX123", "landed")
    check(sound and body == "XX123 to RDU landed at " + clock(a["at"]) and a["certain"] is True and 0 <= a["at"] - first.down <= 10 and a["home"] is True, "%s" % body)
    a, body, sound = words("N12345", "near")
    check(sound and body == "N12345 is near your radar, " + clock(a["at"]) and a["nm"] <= 5, "%s" % body)
    a, body, sound = words("N67890", "near")
    check(sound and body == "N67890 is near you, " + clock(a["at"]) and "nm" not in a, "%s, and not how near" % body)
    a, body, sound = words("XX129", "landed")
    check(sound and body == "XX129 to RDU probably landed, about %s (estimated)" % clock(a["at"]) and a["certain"] is False, "%s" % body)
    check(not hidden_seen and "a00005" not in COPY.read_text(), "the hidden flight and the hidden aircraft are never told of, and their addresses are not kept")

    # what Apple and the relay had of all that
    pushes = [p for p in everything if p["status"] == 200]
    check(all(p["body"] == {"aps": {"alert": {"title": "StratoScan", "body": "A flight or aircraft has news"}, "sound": "default", "thread-id": "watch",
                                    "interruption-level": "active", "mutable-content": 1},
                            "stratoscan": {"kind": "watch", "key": p["body"]["stratoscan"]["key"], "blob": p["body"]["stratoscan"]["blob"]}}
              and len(p["body"]["stratoscan"]["blob"]) == 764 for p in pushes), "every push has the same words, a key and a sealed part of one length")
    check(len({json.dumps({k: v for k, v in p["headers"].items() if k != "apns-collapse-id"}, sort_keys=True).replace(str(p["headers"].get("apns-expiration")), "")
               for p in pushes}) == 1, "and the same headers, whatever the moment")
    check(not DETAIL.search(bare(everything)), "no flight, aircraft, place or moment is in anything Apple was given")
    check(not DETAIL.search(bare(tables())), "nor in any table of the relay")
    check(not DETAIL.search(LOG.getvalue()) and PHONE not in LOG.getvalue(), "nor in the radar's log")
    check(not DETAIL.search(pathlib.Path(ev.WATCH_SEEN).read_text().replace(PHONE, "")), "nor in what the radar keeps on its card")

    # ---- the one that was missed -------------------------------------------------------------------
    set_clock(now() + 600)
    s = phone("forward")
    a, info = lost[0]
    check(s["away"] == ["XX124 to RDU was on approach at " + clock(a["at"])], "the lost push is collected when the app opens, and listed: %s" % s["away"])
    check(s["banner"] is None, "with no banner")
    check(s["watches"]["XX124"]["fired"] == ["took_off", "landed", "approach"] and s["watches"]["XX124"]["state"] == "landed"
          and s["watches"]["XX123"]["fired"] == ["took_off", "approach", "landed"], "and the app's own list has caught up")
    check(all(r["blob"] is None for r in tables()["watch_sent"]), "the relay has deleted every alert the phone has")
    late = phone("push", info=info)
    s = phone("arrived", info=late["info"])
    check(late["silent"] and s["banner"] is None and len(s["away"]) == 1 and not s["asItIs"], "its push, coming after all, makes no sound, no banner and no second line")
    s = phone("forward")
    check(s["banner"] is None and len(s["away"]) == 1, "nor does opening the app again")
    phone("away read")
    s = phone("leave")
    tick(n=30)
    left = {w["target"].get("number") or w["target"].get("reg") for w in engine.lists.held[PHONE]["watches"]}
    check(not s["owes"] and "XX123" not in left and "XX124" not in left, "the flights that landed leave the radar's list")
    check(not new_pushes(), "and nothing is told twice")

    # ---- an edit -------------------------------------------------------------------------------------
    phone("forward")
    phone("flight", number="XX126", callsign="XXX126", **{"from": QQB, "to": RDU})
    phone("pass", s=8.0)
    tick(n=26)
    off = int(now()) + 60
    planes.clear()
    planes.update(a00006=flying("XXX126", off), a00007=flying("XXX127", off + 300))
    tick(n=2)
    w = next((w for w in engine.lists.held[PHONE]["watches"] if w["target"].get("number") == "XX126"), {})
    check((w.get("matched") or {}).get("hex") == "a00006", "a flight added later is on the radar, and found on the ground")
    s = phone("edit", number="XX126", to="XX127", callsign="XXX127")
    check(s["ok"], "the person corrects its number")
    phone("pass", s=8.0)
    answers()
    while now() < off + 15:
        tick()
    check(any(x.endswith("watch-alert 409") for x in answers()), "the flight it was takes off before the radar has the new list: the relay says 409")
    told = []
    while now() < planes["a00007"].down + 60:
        tick(10)
        told += [(a, phone("push", info=i)) for a, i in new_pushes()]
    check([(a["name"], a["moment"], a["hex"]) for a, _ in told] == [("XX127", m, "a00007") for m in ("took_off", "approach", "landed")],
          "nothing is told of the flight it was, and all three of the one it is: %s" % [(a["name"], a["moment"]) for a, _ in told])
    for _, shown in told:
        phone("arrived", info=shown["info"])
    s = phone("banner read")
    check(s["watches"]["XX127"]["fired"] == ["took_off", "approach", "landed"] and s["watches"]["XX127"]["hex"] == "a00007", "with the app open, its list goes along")
    while s["banner"] is not None:
        s = phone("banner read")

    # ---- as many as a list holds -------------------------------------------------------------------------
    many = ["XX12%02d" % n for n in range(20)]
    for n in many:
        phone("flight", number=n, callsign="X" + n, **{"from": QQB, "to": RDU})
    s = phone("pass", s=10.0)
    tick(n=26)
    got = engine.lists.held[PHONE]["watches"]
    check(not s["owes"] and len(got) == 20 and engine.lists.refused == 0, "twenty of them: the relay takes a list that long, and the radar reads it")
    check(s["watches"]["N12345"]["line"] == "Not covered: your radar takes 20 at most.", "and the app says which it had no room for")
    phone("remove", numbers=many)
    phone("pass", s=10.0)
    tick(n=26)
    check(not new_pushes(), "(gone again, and nothing told)")

    # ---- what each answer of the relay is to the two that ask -------------------------------------------
    blob, OTHER = "A" * 2898, ev.hb.b64url(bytes(range(32)))
    phone("pass", s=30.0)
    rev = tables()["phone_watches"][0]["rev"]

    def alert(key=None, **kw):
        status, reply = ev.watch_call("POST", "/v1/unit/watch-alert", {"phone": PHONE, "rev": rev, "key": key or box.b64(os.urandom(16)), "blob": "A" * 764, **kw})
        return status, (reply or {}).get("reason")
    said = {"another radar": phone("put", unit=OTHER, blob=blob), "malformed": phone("put", unit=UNIT, blob="A" * 2899)}
    check((said["another radar"]["status"], said["another radar"]["reason"]) == (403, "not_paired") and said["malformed"]["status"] == 400,
          "the app is told 403 not_paired, and 400, with the relay's reason")
    key = box.b64(os.urandom(16))
    n = seen_pushes
    codes = [alert(key), alert(key), alert(rev=rev - 1), alert(phone=OTHER), alert(blob="A" * 763)]
    check(codes == [(200, None), (200, "repeat"), (409, "list_changed"), (403, "not_paired"), (400, None)], "the radar is told each of its answers: %s" % codes)
    door(sql=[["UPDATE phones SET token = NULL", []]])
    check(alert() == (200, "no_token"), "200 no_token, where Apple can't be asked")
    door(sql=[["UPDATE phones SET token = ?", ["ab" * 32]], ["DELETE FROM owner_phones", []]])
    s = phone("put", unit=UNIT, blob=blob)
    check((s["status"], s["reason"]) == (403, "not_allowed") and alert() == (403, "no_list"), "a phone not allowed any more: 403 not_allowed to it, 403 no_list to the radar")
    s = phone("look", unit=UNIT)
    check(not s["offered"], "and the app no longer offers it")
    door(sql=[["INSERT INTO owner_phones (phone, added) VALUES (?, ?)", [PHONE, T0]]])
    check(phone("look", unit=UNIT)["offered"], "(allowed again)")
    codes = []
    for _ in range(21):
        set_clock(now() + 3)
        codes.append(alert())
    check(codes[-1] == (429, "limit") and set(codes) == {(200, None), (429, "limit")} and sum(x["at"] > now() - 3600 for x in tables()["watch_sent"]) == 20,
          "twenty alerts an hour, and then 429 limit")
    seen_pushes = n
    new_pushes()                            # those had nothing in them
    check(phone("forward")["banner"] is None and not phone("forward")["away"], "what can't be opened is never shown by the app")
    set_clock(now() + 3700)

    # ---- taken back -----------------------------------------------------------------------------------------
    phone("pass", s=30.0)
    phone("flight", number="XX128", callsign="XXX128", **{"from": QQB, "to": RDU})
    phone("pass", s=8.0)
    tick(n=30)
    check(any(w["target"].get("number") == "XX128" for w in engine.lists.held[PHONE]["watches"]), "(another flight, on the radar)")
    s = phone("turn", on=False)
    phone("pass", s=10.0)
    tick(n=30)
    held = engine.lists.held.get(PHONE, {"watches": []})["watches"]
    check(not s["on"] and len(tables()["phone_watches"]) == 1 and held and all(w["show"] and w["moments"] == [] for w in held)
          and {w["target"]["kind"] for w in held} == {"flight", "aircraft"},
          "turned off with flights and aircraft shown on the radar: it keeps those alone, and is asked to tell of nothing")
    phone("turn", on=True, unit=UNIT)
    phone("pass", s=10.0)
    tick(n=30)
    check([a["moment"] for a, _ in new_pushes()] == ["test"], "(on again, and tested)")
    phone("private")
    phone("pass", s=10.0)
    tick(n=30)
    check(alert(rev=tables()["phone_watches"][0]["rev"])[0] == 200 and any(r["blob"] for r in tables()["watch_sent"]), "(an alert the phone has not collected)")
    s = phone("turn", on=False)
    s = phone("pass", s=10.0)
    tick(n=30)
    check(not s["on"] and not s["owes"] and len(tables()["phone_watches"]) == 1 and engine.lists.held[PHONE]["watches"] == [] and engine.lists.held[PHONE]["gone"] == [],
          "turned off with nothing shown: the radar has an empty list, so that its own flights can come to this phone")
    phone("turn", on=True, unit=UNIT)
    phone("pass", s=10.0)
    door(sql=[["DELETE FROM owner_phones", []]])
    phone("look", unit=UNIT)
    s = phone("turn", on=False)
    door(sql=[["INSERT INTO owner_phones (phone, added) VALUES (?, ?)", [PHONE, T0]]])
    t = tables()
    new_pushes()
    check(not s["on"] and not s["withdrawal"] and not t["phone_watches"] and all(r["blob"] is None for r in t["watch_sent"]), "turned off on a phone no longer allowed: the relay has no list and no alert")
    planes.clear()
    off = int(now()) + 100
    planes["a00008"] = flying("XXX128", off)
    tick(n=26)
    check(not engine.lists.held and not COPY.exists() and json.loads(pathlib.Path(ev.WATCH_SEEN).read_text())[PHONE]["closed"], "within two minutes the radar has forgotten it, and closed its mark")
    tick(n=10)
    check(not new_pushes() and not DETAIL.search(bare(tables())), "and says nothing of the flight as it leaves")
    planes.clear()

    # a phone root has not named: its list is on the relay, and the radar won't have it
    with contextlib.redirect_stdout(LOG):
        ev.main(["events.py", "watch-alerts", "on", OTHER])
        ev.main(["events.py", "watch-alerts", "off", PHONE])
    phone("turn", on=True, unit=UNIT)
    phone("pass", s=10.0)
    tick(n=130)
    check(len(tables()["phone_watches"]) == 1 and not engine.lists.held and not COPY.exists() and not new_pushes(), "a phone the radar was not told to accept: its list is not opened, however well it is signed")
    phone("turn", on=False)
    with contextlib.redirect_stdout(LOG):
        ev.main(["events.py", "watch-alerts", "on", PHONE])
        ev.main(["events.py", "watch-alerts", "off", OTHER])
    phone("pass", s=10.0)

    # on again, and then the relay's switch goes off under everybody
    phone("turn", on=True, unit=UNIT)
    phone("pass", s=10.0)
    tick(n=130)
    check(PHONE in engine.lists.held and [a["moment"] for a, _ in new_pushes()] == ["test"], "on again: a newer list is taken, and tested")
    planes["a00008"] = flying("XXX128", int(now()) + 15)
    door(mode=None, answers=True)
    tick(n=8)
    got = door(answers=True)
    check(any(x.endswith("watch-alert 404") for x in got["answers"]) and not engine.lists.held and not COPY.exists() and not got["sent"][seen_pushes:],
          "the switch off at the relay: 404, nothing at Apple, and the radar forgets everything")
    s = phone("forward")
    check(not s["offered"] and s["watches"]["XX128"]["line"] == "", "the app stops offering it")
    s = phone("turn", on=False)
    check(not s["withdrawal"] and not tables()["phone_watches"], "and its list can still be taken back")
    planes.clear()

    # ---- unpaired, from either side ---------------------------------------------------------------------------
    def covered():
        door(mode="owner")
        phone("look", unit=UNIT)
        phone("turn", on=True, unit=UNIT)
        phone("pass", s=10.0)
        set_clock(max(now(), engine.lists.next_poll))
        tick(n=3)
        return PHONE in engine.lists.held and [a["moment"] for a, _ in new_pushes()] == ["test"] and len(tables()["phone_watches"]) == 1

    def gone():
        t = tables()
        return not t["phone_watches"] and not t["watch_sent"] and not any(PHONE in json.dumps(t[n]) for n in ("pairings", "phones"))
    check(covered(), "(on once more)")

    # ---- a flight added at the radar's screen, on two phones (#212) ----------------------------------------------
    second = a_phone("phone2")
    TWO = phone("id", by=second)["id"]
    q = {k: v[0] for k, v in parse_qs(urlparse(pairing.start()["link"]).query).items()}
    s = phone("pair", by=second, unit=q["u"], secret=q["s"], key=q["k"])       # as the app does; root names nobody
    pairing.status()
    door(sql=[["INSERT INTO owner_phones (phone, added) VALUES (?, ?)", [TWO, T0]], ["UPDATE phones SET token = ? WHERE id = ?", ["cd" * 32, TWO]],
              ["UPDATE pairings SET created = created - 200000", []]])
    phone("flight", number="XX131", callsign="XXX131", **{"from": QQB, "to": RDU})
    phone("pass", s=10.0)
    phone("main", by=second, unit=UNIT)
    check(phone("look", by=second, unit=UNIT)["offered"], "(a second phone, paired and allowed, with no flight of its own and alerts off)")
    set_clock(max(now(), engine.lists.next_poll))
    tick(n=30)
    new_pushes()
    check(set(engine.lists.held) == {PHONE, TWO} and engine.lists.held[TWO]["watches"] == [], "the radar has a list from each")
    check(TWO in ev.proved_phones() and TWO not in ev.named_phones() and PHONE in ev.named_phones(), "the second by the code it scanned, with nobody naming it")
    check(q["k"] not in json.dumps(tables()) and hashlib.sha256(q["k"].encode()).hexdigest() not in json.dumps(tables()), "whose key the relay has not, nor its hash")

    class Routes:
        def can(self):
            return "on"

        def look(self, callsign):
            return "known", [{"code": "QQB", "city": "", "pos": QQB}, {"code": "RDU", "city": "", "pos": RDU}]
    engine.shown.routes = Routes()
    planes.clear()
    off = int(now()) + 400
    planes["a0000b"] = flying("XXX130", off)
    day = time.strftime("%Y-%m-%d", time.gmtime(off))
    check(engine.shown.add_own({"number": "XXX130", "callsign": "XXX130", "date": day}, rules) == {"ok": True}, "a flight is added at the radar's screen")
    tick(n=12)

    def both(**kw):
        return phone("look", unit=UNIT), phone("look", by=second, unit=UNIT)
    a, b = both()
    check(all(x["watches"].get("XXX130", {}).get("added") == "Added on the radar" for x in (a, b)) and "XX131" in a["watches"] and "XX131" not in b["watches"],
          "it is on both phones, and the first phone's own flight is on that one alone")
    sealed = [r["shown"] for r in tables()["phone_watches"]]
    check(len(set(sealed)) == 2 and all(len(x) == 8274 for x in sealed) and not new_pushes() and not DETAIL.search(bare(tables())),
          "the relay has it twice, each sealed to its phone, can read neither, and Apple is told nothing")
    check(phone("moments", number="XXX130", moments=["took_off", "landed"])["ok"], "the first phone asks to be told of it")
    phone("pass", s=10.0)
    tick(n=26)
    held = {p: [w.get("own") for w in d["watches"] if w["target"].get("number") == "XXX130"] for p, d in engine.lists.held.items()}
    check(held[TWO] == [] and len(held[PHONE]) == 1 and held[PHONE][0], "its list says so, and follows the radar's flight")
    while now() < off + 60:
        tick(10)
    got = new_pushes()
    check([(x["name"], x["moment"]) for x, _ in got] == [("XXX130", "took_off")], "it takes off: that phone is told, once, and the other is not")
    check(phone("take off", by=second, number="XXX130")["ok"] and "XXX130" not in phone("pass", by=second, s=10.0)["watches"], "the second phone removes it everywhere")
    tick(n=36)              # the next look for lists, then both phones, one after the other
    check(not engine.shown.own and not any(w["target"].get("number") == "XXX130" for w in engine.lists.held[PHONE]["watches"]), "the radar has it no more, and tells no phone of it")
    a, b = both()
    check("XXX130" not in a["watches"] and "XXX130" not in b["watches"] and "XX131" in a["watches"], "nor has either phone; the first one's own flight is untouched")
    while now() < planes["a0000b"].down + 60:
        tick(10)
    a, b = both()
    check(not new_pushes() and "XXX130" not in a["watches"] and "XXX130" not in b["watches"], "it lands, and nobody is told")
    # and one removed at the radar
    engine.shown.add_own({"number": "XXX132", "callsign": "XXX132", "date": time.strftime("%Y-%m-%d", time.gmtime(now()))}, rules)
    tick(n=12)
    a, b = both()
    check("XXX132" in a["watches"] and "XXX132" in b["watches"], "another is added")
    engine.shown.end(set(engine.shown.own))
    tick(n=12)
    a, b = both()
    check("XXX132" not in a["watches"] and "XXX132" not in b["watches"] and not new_pushes(), "removed at the radar, it goes from both phones, silently")
    # ---- saved aircraft, the same way ----
    # the screen's own thread doesn't run here: its looks are made by hand, with the lists of who may not be shown on hand
    detector.notable = type("N", (), {"get": lambda s, h: None, "loaded": True})()

    def look(n):
        for _ in range(n):
            tick()
            engine.shown.saw(dict(feed.build(), flags="installed"))
            engine.shown.saved.tick()
    phone("aircraft", hex="a00031", reg="N12331")
    phone("aircraft", by=second, hex="a00032", reg="N12332")
    phone("pass", s=10.0)
    phone("pass", by=second, s=10.0)
    check(engine.shown.add_flight({"aircraft": {"hex": "a00033", "reg": "N12333", "nm": 10}}) == {"ok": True}, "an aircraft is saved at the radar's screen")
    look(26)
    a, b = both()
    check([[n for n in ("N12331", "N12332", "N12333") if n in x["watches"]] for x in (a, b)] == [["N12331", "N12333"], ["N12332", "N12333"]],
          "each phone has its own and the radar's, and never the other phone's")
    rows = {r["name"]: r["here"] for r in engine.shown.answer()["aircraft"]}
    check({n: rows.get(n) for n in ("N12331", "N12332", "N12333")} == {"N12331": False, "N12332": False, "N12333": True}, "the radar's screen lists all three, and which was saved there")
    sealed = [r["shown"] for r in tables()["phone_watches"]]
    check(len(set(sealed)) == 2 and all(len(x) == 8274 for x in sealed) and not re.search("N1233|a0003[123]", json.dumps(tables())) and not new_pushes(),
          "the relay holds the same sizes as before, and can read none of it")
    check(phone("moments", number="N12333", moments=["near"])["ok"], "the first phone asks to be told of it")
    phone("pass", s=10.0)
    look(26)
    check([len(engine.lists.held[p]["nears"]) for p in (PHONE, TWO)] == [1, 0], "its list says so, by the radar's own id")
    check(phone("take off", by=second, number="N12333")["ok"] and "N12333" not in phone("pass", by=second, s=10.0)["watches"], "the second phone removes it everywhere")
    look(26)
    a, b = both()
    check("N12333" not in {r["name"] for r in engine.shown.answer()["aircraft"]} and "N12333" not in a["watches"] and "N12333" not in b["watches"]
          and "N12331" in a["watches"] and "N12332" in b["watches"], "it is gone from the radar and both phones, and stays gone; their own are untouched")
    check(not new_pushes(), "and nobody was told of anything")

    s = phone("unpair", by=second, unit=UNIT)
    check([r["phone"] for r in tables()["phone_watches"]] == [PHONE], "(the second phone unpairs: its list and the radar's flights for it are gone)")
    pairing.status()
    set_clock(max(now(), engine.lists.next_poll))
    look(30)
    check([r["name"] for r in engine.shown.answer()["aircraft"] if r["name"].startswith("N1233")] == ["N12331"], "and its aircraft are gone from the radar's screen")
    check(TWO not in ev.watch_phones(), "and the radar has forgotten that it proved itself")
    # Paired again by an app that has no key from the code, then with one.
    q = {k: v[0] for k, v in parse_qs(urlparse(pairing.start()["link"]).query).items()}
    phone("pair", by=second, unit=UNIT, secret=q["s"])
    pairing.status()
    door(sql=[["UPDATE pairings SET created = created - 200000", []]])
    phone("look", by=second, unit=UNIT)
    phone("pass", by=second, s=10.0)
    tick(n=60)
    s = phone("look", by=second, unit=UNIT)
    check(s["scan"] and TWO not in engine.lists.held, "paired without the code's key: not accepted, and its app knows to scan")
    had = [(r["phone"], r["created"]) for r in tables()["pairings"]]
    q = {k: v[0] for k, v in parse_qs(urlparse(pairing.start()["link"]).query).items()}
    s = phone("pair", by=second, unit=UNIT, secret=q["s"], key=q["k"])
    phone("pass", by=second, s=10.0)
    check([(r["phone"], r["created"]) for r in tables()["pairings"]] == had, "scanned again: no second pairing, and the first stays")
    tick(n=60)
    s = phone("look", by=second, unit=UNIT)
    check(TWO in engine.lists.held and not s["scan"], "accepted, and the app says so no more")
    phone("unpair", by=second, unit=UNIT)
    pairing.status()
    planes.clear()
    phone("remove", numbers=["XX131"])
    phone("pass", s=10.0)
    tick(n=30)
    new_pushes()

    s = phone("unpair", unit=UNIT)
    check(s["status"] == 200 and gone(), "unpaired in the app: the relay has no list, no alert and no key of that phone")
    check(not s["on"] and not s["withdrawal"] and not any(k.startswith("stratoscan.watch-alert ") for k in s["keys"]), "the switch is off and its keys are deleted")
    tick(n=26)
    check(not engine.lists.held and not COPY.exists(), "and the radar has forgotten its list")
    s = phone("pair", unit=UNIT, secret=pairing.start()["link"].split("&s=")[1].split("&")[0])
    pairing.status()
    check(s["status"] == 200 and covered(), "(paired and on again)")
    check(alert(rev=tables()["phone_watches"][0]["rev"])[0] == 200, "(an alert kept there)")
    pairing.remove(PHONE)
    check(gone(), "unpaired at the radar: nothing on the relay")
    tick()
    check(not engine.lists.held and not COPY.exists() and not ev.enabled(), "nor on the radar")
    s = phone("refresh")
    check(not s["on"] and not s["owes"] and not any(k.startswith("stratoscan.watch-alert ") for k in s["keys"]), "and the app, seeing it, turns it off and deletes its keys")
    with contextlib.redirect_stdout(LOG):
        ev.main(["events.py", "watch-alerts", "off"])
    check("a step failed" not in LOG.getvalue() and "could not be sealed" not in LOG.getvalue() and not DETAIL.search(LOG.getvalue()), "no step of the radar's failed on the way")
finally:
    time.time = real_time
    for p in (app, second, relay):
        if p:
            p.kill()
            p.wait()
    _tmp.cleanup()
print("\n%d checks passed, %d failed" % (passed, fails))
sys.exit(1 if fails else 0)
