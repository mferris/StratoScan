#!/usr/bin/env python3
"""The phone's side of the watch alerts' two seals (#158):
ios/Shared/WatchAlertBox.swift.

Where swiftc is installed the real file is compiled for the Mac with
LocationBox.swift and held to tests/fixtures/watch-seal.json, byte for byte:
it makes the list's blob again (with the fixture's signature, since CryptoKit
signs differently each time, and checks its own signature verifies), opens
the alert, and refuses a changed byte, another key, radar, phone or `auth`,
one message taken for the other, an unknown format, and anything no radar
would say. Then the alert's age, and its words fresh, 20 minutes on, 5 hours
on and across midnight.

With the cryptography package (the radar has it) the two real sides also talk
to each other: deploy/watchbox.py opens lists this file sealed, and this file
opens alerts that one sealed.

Nothing here asks a network.

Run: python3 tests/test_app_watch_box.py
"""
import importlib.util
import json
import pathlib
import platform
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
IOS = ROOT / "ios"
BOX = IOS / "Shared/WatchAlertBox.swift"
FIXTURE = ROOT / "tests/fixtures/watch-seal.json"
fx = json.loads(FIXTURE.read_text())
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "deploy" / (name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


wb, rules = load("watchbox"), load("watchrules")
raw = BOX.read_text()
src = "\n".join(re.sub(r"(?<![:\"])//.*$", "", line) for line in raw.splitlines())

# ---- the file ----------------------------------------------------------------------------------
check(re.findall(r"^\s*import (\w+)", src, re.M) == ["CryptoKit", "Foundation"], "it needs CryptoKit and Foundation, and no type of the app's")
check(not re.search(r"\bDate\(\)|\bDate\.now\b|\bprint\(|\bNSLog\b|\bos_log\b|\bLogger\b|URLSession|UserDefaults|FileManager|SecItem|(?<!\w)Watch\.", src),
      "it reads no clock, logs nothing, keeps nothing, asks nothing, and never sees the app's own watch")
lists = src[src.index("struct List: Encodable"):src.index("static func seal(_ list: List")]
times = lists[lists.index("struct Schedule"):lists.index("struct Target")]
check(re.findall(r"^\s*(?:var|let|struct) (\w+)(?:: (\w+))?", times, re.M) == [("Schedule", "Encodable"), ("from", "End"), ("to", "End"), ("until", "Int"), ("End", "Encodable"), ("sched", "Int")],
      "of the airline's schedule it holds two times and when they must go")
check(not re.search(r"\b(note|schedule(?!: Schedule\?)\w*|lookup|fromSearch|showOnRadar|lat|lon|name|role|unit)\b", lists.replace(lists[lists.index("struct Heard"):lists.index("struct Fired")], "")),
      "what a list can hold has no note, nothing more of the schedule, no saved place and no name")
check(re.findall(r"static let (\w+) = (?:Data\()?\"(stratoscan[^\"]*)\"", src)
      == [("listInfo", wb.LIST_INFO.decode()), ("alertInfo", wb.ALERT_INFO.decode()), ("listSigContext", wb.LIST_SIG_CONTEXT.replace("\n", "\\n")),
          ("proofContext", wb.PROOF_CONTEXT.replace("\n", "\\n")), ("shownInfo", wb.SHOWN_INFO.decode())],
      "its five texts are the radar's")
check(tuple(int(re.search(r"static let %s = ([\d_]+)" % n, src).group(1)) for n in ("shownSize", "shownChars", "shownMost")) == (wb.SHOWN_SIZE, wb.SHOWN_CHARS, wb.SHOWN_MOST),
      "and so are the sizes of what was added at its screen")
proj = (IOS / "StratoScan.xcodeproj/project.pbxproj").read_text()
for target in ("StratoScanApp.swift", "NotificationService.swift", "StratoScanWidget.swift"):
    part = next((p for p in re.findall(r"isa = PBXSourcesBuildPhase;.*?\);", proj, re.S) if "/* %s in Sources */" % target in p), "")
    check("/* WatchAlertBox.swift in Sources */" in part and "/* LocationBox.swift in Sources */" in part, "it is built where %s is, as project.yml's Shared is" % target)
users = [p.name for p in sorted(IOS.rglob("*.swift")) if p != BOX and "WatchAlertBox" in p.read_text()]
check(users == ["WatchAlertInbox.swift", "WatchListReporter.swift", "WatchAlertList.swift", "RelayClient.swift"],
      "only the list's sender and the alerts' record use it: %s" % users)

MAIN = r'''import CryptoKit
import Foundation

typealias Box = WatchAlertBox
let fx = try! JSONSerialization.jsonObject(with: Data(contentsOf: URL(fileURLWithPath: CommandLine.arguments[1]))) as! [String: Any]
let extra = try! JSONSerialization.jsonObject(with: Data(contentsOf: URL(fileURLWithPath: CommandLine.arguments[2]))) as! [String: Any]
func part(_ k: String) -> [String: Any] { fx[k] as! [String: Any] }
func text(_ k: String, _ f: String) -> String { part(k)[f] as! String }
func bytes(_ k: String, _ f: String) -> Data { Data(base64url: text(k, f))! }
func say(_ ok: Bool, _ what: String) { print((ok ? "ok   " : "FAIL ") + what) }
func hash(_ s: String) -> String { SHA256.hash(data: Data(s.utf8)).map { String(format: "%02x", $0) }.joined() }

let unit = text("radar", "unit"), phone = text("phone", "id"), key = text("alert", "key")
let boxPriv = try! Curve25519.KeyAgreement.PrivateKey(rawRepresentation: bytes("radar", "box_private"))
let boxKey = try! Curve25519.KeyAgreement.PublicKey(rawRepresentation: bytes("radar", "box_key"))
let me = try! Curve25519.Signing.PrivateKey(rawRepresentation: bytes("phone", "seed"))
let keys = Box.Keys(priv: bytes("phone", "alert_private"), auth: bytes("phone", "auth"))!
let alertPub = keys.priv.publicKey

/// A list opened as the radar does.
func radarOpens(_ blob: String) -> (sig: Data, plain: Data)? {
    let raw = [UInt8](Data(base64url: blob)!)
    let eph = Data(raw[1..<33])
    let shared = try! boxPriv.sharedSecretFromKeyAgreement(with: .init(rawRepresentation: eph))
    let k = shared.hkdfDerivedSymmetricKey(using: SHA256.self, salt: Data(), sharedInfo: Box.listInfo + eph + boxKey.rawRepresentation, outputByteCount: 32)
    guard raw[0] == 1, let inner = try? ChaChaPoly.open(.init(combined: Data(raw[33...])), using: k, authenticating: Data((phone + "\n" + unit).utf8)) else { return nil }
    let b = [UInt8](inner)
    return (Data(b[..<64]), Data(b[64...]))
}

// ---- the list ----
let sig = bytes("list", "sig")
let P = Box.paddedList(Data(text("list", "plain").utf8))!
say(P.count == part("list")["padded"] as! Int, "the fixture's list is padded to its 2,048 bytes")
let again = try! Box.seal(sig + P, to: boxKey, salt: Data(), info: Box.listInfo, about: phone + "\n" + unit,
                          ephemeral: .init(rawRepresentation: bytes("list", "ephemeral_private")), nonce: .init(data: bytes("list", "nonce")))
say(again == text("list", "blob") && hash(again) == text("list", "sha256"), "with the fixture's signature, the list is sealed to the fixture's bytes")
say(me.publicKey.isValidSignature(sig, for: Box.signedText(unit: unit, phone: phone, plain: P)), "the fixture's signature is over what this file signs")
say(radarOpens(text("list", "blob")).map { $0.sig == sig && $0.plain == P } == true, "and the fixture's list opens with the radar's key")

let id = UUID(uuidString: "00000000-0000-4000-8000-000000000001")!
func flight(_ id: UUID = id) -> Box.List.Entry {
    .init(id: id, created: 1_767_884_400, expires: 1_768_327_200,
          target: .init(kind: "flight", number: "XX123", date: "2026-01-10", dateIs: "departure", callsign: "XXX123"),
          moments: ["took_off", "approach", "landed"], secret: Data(count: 32),
          matched: .init(hex: "a00001", origin: "QQA", destination: "RDU", originPos: [33.5, -84.5], destinationPos: [35.8776, -78.7875],
                         state: "airborne", lastSeenAt: 1_768_074_000,
                         last: .init(lat: 35.8, lon: -78.9, altFt: 3000, ground: false, gs: 140, track: 60, vrate: -700, callsign: "XXX123", at: 1_768_074_000, antenna: true),
                         airborneAt: 1_768_070_000, fired: [.init(moment: "took_off", at: 1_768_070_000, timeEstimated: true)]))
}
let tail = Box.List.Entry(id: UUID(uuidString: "00000000-0000-4000-8000-000000000002")!, created: 1_767_884_400,
                          target: .init(kind: "aircraft", hex: "a00001", reg: "N12345"), place: .init(kind: "me", nm: 5), moments: ["near"], secret: Data(count: 32))
let list = Box.List(at: 1_768_000_000, alert: keys.to, test: .init(key: "AAAAAAAAAAAAAAAAAAAAAA", at: 1_768_000_000), watches: [flight(), tail])
let one = try! Box.seal(list, unit: unit, to: boxKey, signedBy: me), two = try! Box.seal(list, unit: unit, to: boxKey, signedBy: me)
let mine = radarOpens(one)!
say(me.publicKey.isValidSignature(mine.sig, for: Box.signedText(unit: unit, phone: phone, plain: mine.plain)), "a list sealed here carries this phone's own signature, and it verifies")
say(!me.publicKey.isValidSignature(mine.sig, for: Box.signedText(unit: phone, phone: phone, plain: mine.plain)), "for that radar and no other")
say(one != two && one.prefix(44) != two.prefix(44) && one.utf8.count == 2898 && two.utf8.count == 2898, "sealed twice, nothing of it is used twice")
let read = try! JSONSerialization.jsonObject(with: mine.plain) as! [String: Any]
let sent = read["watches"] as! [[String: Any]]
say(Set(read.keys) == ["v", "at", "until", "alert", "test", "watches"] && read["v"] as? Int == 1 && read["until"] as? Int == 1_768_604_800, "it says when it ends: seven days on")
say(Set(sent[0].keys) == ["id", "created", "expires", "target", "moments", "secret", "matched"] && sent[0]["secret"] as? String == Data(count: 32).base64EncodedString(),
    "a flight has its keys, and those that hold nothing are left out")
say((sent[1]["place"] as? [String: Any]).map { $0["kind"] as? String == "me" && $0["nm"] == nil } == true
    && Box.List.Place(kind: "radar", nm: 5).nm == 5, "how near is said of the radar, never of the person")
func failure(_ l: Box.List) -> Box.Failure? { do { _ = try Box.seal(l, unit: unit, to: boxKey, signedBy: me); return nil } catch { return error as? Box.Failure } }
say(failure(.init(at: 1, alert: keys.to, watches: (0..<21).map { _ in flight(UUID()) })) == .tooMany, "more than 20 watches are refused")
var long = flight()
long.matched?.rejected = Array(repeating: "a00004", count: 2000)
say(failure(.init(at: 1, alert: keys.to, watches: [long])) == .tooLong, "so is a list too long to seal")
let lengths = (1...8).map { n in Box.paddedList(Data(count: n * 2048)).flatMap { try? Box.seal(sig + $0, to: boxKey, salt: Data(), info: Box.listInfo, about: "x") }?.utf8.count ?? 0 }
say(lengths == extra["lengths"] as! [Int] && Box.paddedList(Data(count: 16_385)) == nil && Box.paddedList(Data())?.count == 2048
    && Box.paddedList(Data(count: 2049))?.count == 4096, "a list's blob has one of the eight lengths: \(lengths)")
let full = try! Box.seal(.init(at: 1, alert: keys.to, watches: (0..<20).map { _ in flight(UUID()) }), unit: unit, to: boxKey, signedBy: me)
say((extra["lengths"] as! [Int]).contains(full.utf8.count), "twenty flights under way fit")
let empty = try! Box.seal(.init(at: 1_768_000_000, alert: keys.to, watches: []), unit: unit, to: boxKey, signedBy: me)
say(empty.utf8.count == one.utf8.count, "an empty list looks like a small one")
print("LISTS " + String(data: try! JSONSerialization.data(withJSONObject: [one, full, empty]), encoding: .utf8)!)

// ---- the proof ----
say(Box.proof(key: Data(0..<16), unit: String(repeating: "U", count: 43), phone: String(repeating: "P", count: 43)) == "s8QRnvM9WgNr97D-7-spMned3sypeYkEo2Q5UM7prbQ",
    "the proof that this phone read the pairing code is the radar's, byte for byte (tests/test_watch_box.py)")

// ---- the alert ----
let blob = text("alert", "blob"), plain = text("alert", "plain")
func opens(_ b: String, key k: String = key, unit u: String = unit, with who: Box.Keys = keys) -> Box.Alert? { Box.open(b, key: k, unit: u, with: who) }
let a = opens(blob)
say(a?.id == id && a?.kind == .flight && a?.moment == .landed && a?.at == 1_768_075_200 && a?.sent == 1_768_075_204 && a?.name == "XX123" && a?.hex == "a00001"
    && a?.origin == "QQA" && a?.destination == "RDU" && a?.certain == true && a?.timeEstimated == nil && a?.nm == nil, "the fixture's alert opens, and says what it says")
func sealed(_ json: String, size: Int = 512, info: Data = Box.alertInfo, salt: Data = keys.auth, about: String = unit + "\n" + key,
            eph: Curve25519.KeyAgreement.PrivateKey = .init(), nonce: ChaChaPoly.Nonce = .init()) -> String {
    let d = Data(json.utf8)
    return try! Box.seal(d + Data(repeating: 32, count: max(0, size - d.count)), to: alertPub, salt: salt, info: info, about: about, ephemeral: eph, nonce: nonce)
}
let remade = sealed(plain, eph: try! .init(rawRepresentation: bytes("alert", "ephemeral_private")), nonce: try! .init(data: bytes("alert", "nonce")))
say(remade == blob && hash(remade) == text("alert", "sha256"), "and the same seal makes the fixture's bytes")
say(opens(sealed(plain)) == a, "so does one sealed afresh")
let rawBlob = [UInt8](Data(base64url: blob)!)
say([0, 1, 32, 33, 44, 45, 300, rawBlob.count - 1].allSatisfy { i in var b = rawBlob; b[i] ^= 1; return opens(Data(b).base64urlString) == nil }, "a changed byte is refused, wherever it is")
say(opens(blob, key: "B9WzPOEvNNeyJT-C3F10zQ") == nil && opens(blob, key: "") == nil, "another once-only key is refused")
say(opens(blob, unit: phone) == nil, "another radar is refused")
say(opens(blob, with: .init(priv: Curve25519.KeyAgreement.PrivateKey().rawRepresentation, auth: keys.auth)!) == nil, "another phone's key is refused")
say(opens(blob, with: .init(priv: keys.priv.rawRepresentation, auth: Data(count: 32))!) == nil, "another auth is refused")
say(opens(sealed(plain, salt: Data())) == nil, "one from somebody who knows the public key and not the auth is refused")
say(opens(text("list", "blob")) == nil && opens(sealed(plain, info: Box.listInfo)) == nil && opens(extra["location"] as! String) == nil, "a list or a location is not an alert")
var v2 = rawBlob; v2[0] = 2
say(opens(Data(v2).base64urlString) == nil, "an unknown first byte is refused")
say(opens(sealed(plain, size: 511)) == nil && opens(sealed(plain, size: 513)) == nil && opens(sealed(plain, size: 400)) == nil, "one of any other size is refused")
say([Data(count: 32), Data([1] + [UInt8](repeating: 0, count: 31))].allSatisfy { low in opens((Data([1]) + low + Data(rawBlob[33...])).base64urlString) == nil }
    && (try? Box.seal(P, to: .init(rawRepresentation: Data(count: 32)), salt: Data(), info: Box.listInfo, about: "x")) == nil, "a key with no secret in it is refused, both ways")
let junk = ["", "x", blob + "=", String(blob.dropLast()), blob.replacingOccurrences(of: "-", with: "+").replacingOccurrences(of: "_", with: "/"), String(blob.dropLast()) + "\n",
            String(repeating: "A", count: 764), String(repeating: "\u{e9}", count: 382), String(repeating: "%", count: 764)]
say(blob.contains { "-_".contains($0) } && junk.allSatisfy { opens($0) == nil }, "junk is refused, and another spelling of the same bytes")
say(Box.Keys(priv: Data(count: 31), auth: Data(count: 32)) == nil && Box.Keys(priv: keys.priv.rawRepresentation, auth: Data(count: 31)) == nil, "keys of the wrong size are no keys")

// opened, but nothing a radar would say
func changed(_ from: String, _ to: String) -> String { precondition(plain.contains(from), from); return plain.replacingOccurrences(of: from, with: to) }
let wrong = ["[]", "null", "", changed("\"v\":1", "\"v\":2"), changed("landed", "delayed"), changed("landed", "near"), changed("flight", "aircraft"), changed("flight", "type"),
             changed("a00001", "A00001"), changed("a00001", "a0001"), changed("a00001", "a0000\u{e9}"), changed("\"hex\":\"a00001\",", ""), changed("\"name\":\"XX123\",", ""),
             changed("XX123", "XX123 CALL NOW"), changed("XX123", "XX\\n123"), changed("XX123", "\u{202e}XX123"), changed("XX123", ""), changed("RDU", "a long made-up airport"),
             changed("1768075200", "0"), changed("1768075204", "-5"), changed("1768075204", "9223372036854775807"), changed("1768075200", "1768075200.5"),
             changed("\"certain\":true", "\"certain\":1"), changed("\"certain\":true", "\"etaS\":-9223372036854775808"), changed("\"certain\":true", "\"nm\":3,\"place\":\"me\""),
             changed("\"certain\":true", "\"nm\":-1"), changed("00000000-0000-4000-8000-000000000001", "7"), String(plain.dropLast())]
for w in wrong { say(opens(sealed(w)) == nil, "refused, though the radar sealed it: \(w.isEmpty ? "nothing" : String(w.suffix(60)))") }
say(opens(sealed(changed("\"certain\":true", "\"certain\":true,\"later\":[1]"))) == a, "a field this build does not know is passed over")
let test = opens(sealed("{\"v\":1,\"moment\":\"test\",\"at\":1768075200,\"sent\":1768075204}"))
say(test?.moment == .test && test?.id == nil, "a test alert opens, and names nothing")

// ---- its age ----
let S = 1_768_075_204
say(Box.isCurrent(a!, now: S) && Box.isCurrent(a!, now: S + 21_600) && !Box.isCurrent(a!, now: S + 21_601), "six hours after it was sealed it is still shown; then it is not")
say(Box.isCurrent(a!, now: S - 300) && !Box.isCurrent(a!, now: S - 301), "nor is one from more than five minutes ahead")
say(Box.isCurrent(a!, now: S + 86_400, within: Box.missedAgeS) && !Box.isCurrent(a!, now: S + 86_401, within: Box.missedAgeS), "one collected on opening the app has a day")

// ---- its words ----
let us = Locale(identifier: "en_US"), zone = TimeZone(identifier: "America/New_York")!
let AT = 1_768_075_800          // 3:10 PM there on January 10
func alert(_ json: String, _ at: Int = AT) -> Box.Alert { opens(sealed("{\"v\":1,\"id\":\"\(id)\",\"at\":\(at),\"sent\":\(at),\"hex\":\"a00001\",\(json)}"))! }
func words(_ json: String, _ later: Int, at: Int = AT, _ locale: Locale = us) -> String {
    Box.words(alert(json, at), now: at + later, locale: locale, timeZone: zone).replacingOccurrences(of: "\u{202f}", with: " ")
}
func fl(_ m: String, _ more: String = "") -> String { "\"kind\":\"flight\",\"name\":\"XX123\",\"moment\":\"\(m)\"\(more)" }
let near = "\"kind\":\"aircraft\",\"name\":\"N12345\",\"moment\":\"near\",\"place\":"
let rows: [(String, String, String, String)] = [       // fresh; later the same day; the next day
    (fl("took_off"), "XX123 took off at 3:10 PM", "XX123 took off at 3:10 PM", "XX123 took off on Jan 10 at 3:10 PM"),
    (fl("took_off", ",\"timeEstimated\":true"), "XX123 has taken off, about 3:10 PM (estimated)", "XX123 has taken off, about 3:10 PM (estimated)", "XX123 has taken off, about Jan 10, 3:10 PM (estimated)"),
    (fl("heard"), "XX123 picked up by your radar at 3:10 PM", "XX123 was picked up by your radar at 3:10 PM", "XX123 was picked up by your radar on Jan 10 at 3:10 PM"),
    (near + "\"radar\"", "N12345 is near your radar, 3:10 PM", "N12345 was near your radar at 3:10 PM", "N12345 was near your radar on Jan 10 at 3:10 PM"),
    (near + "\"me\"", "N12345 is near you, 3:10 PM", "N12345 was near you at 3:10 PM", "N12345 was near you on Jan 10 at 3:10 PM"),
    (fl("approach", ",\"etaS\":1200"), "XX123 is on approach, landing about 3:30 PM (estimated)", "XX123 was on approach at 3:10 PM", "XX123 was on approach on Jan 10 at 3:10 PM"),
    (fl("approach"), "XX123 is on approach", "XX123 was on approach at 3:10 PM", "XX123 was on approach on Jan 10 at 3:10 PM"),
    (fl("landed", ",\"certain\":true"), "XX123 landed at 3:10 PM", "XX123 landed at 3:10 PM", "XX123 landed on Jan 10 at 3:10 PM"),
    (fl("landed", ",\"certain\":true,\"timeEstimated\":true"), "XX123 has landed, about 3:10 PM (estimated)", "XX123 has landed, about 3:10 PM (estimated)", "XX123 has landed, about Jan 10, 3:10 PM (estimated)"),
    (fl("landed", ",\"certain\":false"), "XX123 probably landed, about 3:10 PM (estimated)", "XX123 probably landed, about 3:10 PM (estimated)", "XX123 probably landed, about Jan 10, 3:10 PM (estimated)"),
]
for r in rows {
    let got = [0, 300, 301, 1200, 18_000, 36_000].map { words(r.0, $0) }
    say(got == [r.1, r.1, r.2, r.2, r.2, r.3], "said fresh, 20 minutes on, 5 hours on and the next day: \(r.1)" + (got == [r.1, r.1, r.2, r.2, r.2, r.3] ? "" : " \(got)"))
}
// ---- where a flight is going ----
let table = Data("# made up\nQQA\tKQQA\tMade Up Airport\tOld Town (Far, Side)\tNC\tUS\t1\t2\tL\t\t\nQQB\tKQQB\tOther\tLong Name\tNC\tUS\t1\t2\tL\tKnown City\tAlso\nQQC\tKQQC\tNo City\t\tNC\tUS\t1\t2\tL\t\t".utf8)
func to(_ m: String, _ code: String, _ a: Data?) -> String {
    Box.words(alert(fl(m, ",\"certain\":true,\"destination\":\"\(code)\"")), now: AT, locale: us, timeZone: zone, airports: a).replacingOccurrences(of: "\u{202f}", with: " ")
}
say(to("took_off", "QQB", table) == "XX123 to Known City took off at 3:10 PM" && to("landed", "KQQA", table) == "XX123 to Old Town landed at 3:10 PM",
    "a flight's alert says the city it is going to, by either code")
say(to("approach", "RDU", table) == "XX123 to RDU is on approach" && to("heard", "QQC", table) == "XX123 to QQC picked up by your radar at 3:10 PM"
    && to("took_off", "RDU", nil) == "XX123 to RDU took off at 3:10 PM", "or the code, for one the list doesn't have or with no list")
say(words(near + "\"me\",\"destination\":\"RDU\"", 0) == "N12345 is near you, 3:10 PM", "an aircraft's never does")
say(words(fl("landed"), 0).hasPrefix("XX123 probably landed"), "a landing that does not say it is certain is only probable")
say(words(fl("approach", ",\"etaS\":100"), 101) == "XX123 was on approach at 3:10 PM", "an approach opened after it should be down is told as past")
let late = AT + 31_680          // 11:58 PM
say(words(fl("heard"), 240, at: late) == "XX123 picked up by your radar on Jan 10 at 11:58 PM"
    && words(near + "\"radar\"", 240, at: late) == "N12345 is near your radar, Jan 10, 11:58 PM"
    && words(fl("approach", ",\"etaS\":1200"), 60, at: late) == "XX123 is on approach, landing about 12:18 AM (estimated)", "just across midnight")
say(words(fl("landed", ",\"certain\":true"), 0, Locale(identifier: "en_GB")) == "XX123 landed at 15:10", "in the phone's own clock")
say(Box.words(test!, now: 1_768_075_204, locale: us, timeZone: zone).hasPrefix("Test alert from your radar, 3:00"), "and the test says what it is")
say(Box.fixedTitle == "StratoScan" && Box.fixedBody == "A flight or aircraft has news", "the fixed words name nothing")

// ---- what both sides hold an alert to ----
for c in part("alerts")["cases"] as! [[String: Any]] {
    let raw = (c["alert"] as! [String: Any]).merging(["v": 1]) { $1 }
    let json = String(data: try! JSONSerialization.data(withJSONObject: raw), encoding: .utf8)!
    say((opens(sealed(json)) != nil) == (c["opens"] as! Bool), "\(c["opens"] as! Bool ? "taken" : "refused") as it is: \(c["name"]!)")
}

// ---- the flights added at the radar's screen (#212) ----
let added = Data(text("shown", "plain").utf8), row = "{\"id\":\"00000000-0000-4000-8000-000000000002\",\"number\":\"XX456\",\"callsign\":\"XXX456\",\"date\":\"2026-01-10\",\"from\":{\"code\":\"RDU\",\"pos\":[35.8776,-78.7875]},\"to\":{\"code\":\"QQA\",\"pos\":[33.5,-84.5]}}"
func pad(_ d: Data, _ size: Int = Box.shownSize) -> Data { d + Data(repeating: 0x20, count: max(0, size - d.count)) }
func shownBlob(_ d: Data, info: Data = Box.shownInfo, about: String = unit + "\n" + phone, fixed: Bool = false) -> String {
    fixed ? try! Box.seal(d, to: alertPub, salt: keys.auth, info: info, about: about, ephemeral: .init(rawRepresentation: bytes("shown", "ephemeral_private")), nonce: .init(data: bytes("shown", "nonce")))
          : try! Box.seal(d, to: alertPub, salt: keys.auth, info: info, about: about)
}
func readShown(_ b: String, unit u: String = unit, phone p: String = phone) -> Box.Shown? { Box.openShown(b, unit: u, phone: p, with: keys) }
let news = readShown(text("shown", "blob"))
say(shownBlob(pad(added), fixed: true) == text("shown", "blob") && hash(text("shown", "blob")) == text("shown", "sha256"), "the radar's flights are sealed to the fixture's bytes")
say(news?.at == 1_768_068_000_123 && news?.flights.map(\.number) == ["XX456", "YYY7"] && news?.flights[1].to == .init(code: "KRDU", pos: [35.8776, -78.7875])
    && news?.flights[0].date == "2026-01-10", "and the fixture's opens")
say(readShown(text("shown", "blob"), unit: phone) == nil && readShown(text("shown", "blob"), phone: unit) == nil && readShown(text("alert", "blob")) == nil && opens(text("shown", "blob")) == nil
    && readShown(shownBlob(pad(added), info: Box.alertInfo)) == nil, "not another radar's, not another phone's, and never one message for another")
say(readShown(shownBlob(pad(added, 6_143))) == nil && readShown(shownBlob(pad(added, 6_145))) == nil && readShown(String(text("shown", "blob").dropLast()) + "!") == nil, "of one length only")
func holds(_ rows: String, v: Int = 1, at: String = "1768068000123", more: String = "") -> Bool { readShown(shownBlob(pad(Data("{\"v\":\(v),\"at\":\(at),\"flights\":[\(rows)]\(more)}".utf8)))) != nil }
say(holds("") && holds(row) && holds(row, more: ",\"later\":1") && holds(row.replacingOccurrences(of: "{\"id\"", with: "{\"new\":[],\"id\"")), "none is an answer too, and a field from a later radar is passed over")
say(!holds(row, v: 2) && !holds(row, at: "0") && !holds(row + "," + row), "not another version, no time, or one flight twice")
for (a, b) in [("XX456\"", "\""), ("XX456\"", "XX45612345678\""), ("XXX456", "XXX\u{e9}456"), ("\"RDU\"", "\"R\\nU\""), ("2026-01-10", "2026-02-30"), ("2026-01-10", "2026-1-10"), ("35.8776", "90.1"),
               ("-84.5", "-180.1"), ("[33.5,-84.5]", "[33.5]"), ("\"date\":\"2026-01-10\",", "")] {
    say(row.contains(a) && !holds(row.replacingOccurrences(of: a, with: b)), "all of it refused for \(b.isEmpty ? "a field left out" : b.debugDescription)")
}
func many(_ n: Int) -> String { (0..<n).map { row.replacingOccurrences(of: "000000000002", with: String(format: "%012d", $0 + 100)) }.joined(separator: ",") }
say(holds(many(20)) && !holds(many(21)), "twenty at most")
func planes(_ rows: String) -> Bool { holds(row, more: ",\"aircraft\":[\(rows)]") }
let craft = "{\"id\":\"00000000-0000-4000-8000-000000000009\",\"hex\":\"a00001\",\"reg\":\"N12345\",\"nm\":10}", type = "{\"id\":\"00000000-0000-4000-8000-000000000008\",\"type\":\"A388\",\"nm\":20}"
say(news?.aircraft == nil && planes("") && planes(craft + "," + type) && planes(craft.replacingOccurrences(of: "\"hex\":\"a00001\",", with: "")), "aircraft and types beside them; and a radar that sends none says nothing of them")
for (a, b) in [("a00001", "A00001"), ("a00001", "a0001"), ("N12345", ""), ("N12345", "N\\n12"), ("\"nm\":10", "\"nm\":0"), ("\"nm\":10", "\"nm\":51"), ("\"nm\":10", "\"type\":\"A388\",\"nm\":10"),
               ("\"hex\":\"a00001\",\"reg\":\"N12345\",", "")] {
    say(craft.contains(a) && !planes(craft.replacingOccurrences(of: a, with: b)), "an aircraft: all of it refused for \(b.isEmpty ? "a field left out" : b.debugDescription)")
}
func fleet(_ n: Int) -> String { (0..<n).map { craft.replacingOccurrences(of: "000000000009", with: String(format: "%012d", $0 + 200)) }.joined(separator: ",") }
say(planes(fleet(20)) && !planes(fleet(21)) && !planes(craft + "," + craft), "twenty of them at most, each once")
let fullest = readShown(extra["fullest"] as? String ?? "")
say(extra["fullest"] is NSNull || (fullest?.flights.count == 20 && fullest?.aircraft?.count == 20), "twenty flights and twenty aircraft from deploy/watchbox.py fit, and open here")
let nears = Box.List(at: 1, alert: keys.to, watches: [], gone: [], nears: [.init(id: id, own: id, secret: Data([1]))])
say(String(data: try! JSONEncoder().encode(nears), encoding: .utf8)!.contains("\"nears\":[{") && String(data: try! JSONEncoder().encode(Box.List(at: 1, alert: keys.to, watches: [], gone: [])), encoding: .utf8)!.contains("\"nears\":[]") && !String(data: try! JSONEncoder().encode(Box.List(at: 1, alert: keys.to, watches: [])), encoding: .utf8)!.contains("nears"),
    "what is wanted of the radar's own goes beside the watches, and with none it still says that the app knows of them")
say(readShown(extra["shown"] as? String ?? "") != nil || extra["shown"] is NSNull, "the fullest deploy/watchbox.py can seal opens here")
let follows = Box.List(at: 1, alert: keys.to, watches: [], gone: []), coder = JSONEncoder()
var tied = flight(); tied.own = id
say(String(data: try! coder.encode(follows), encoding: .utf8)!.contains("\"gone\":[]") && !String(data: try! coder.encode(Box.List(at: 1, alert: keys.to, watches: [flight()])), encoding: .utf8)!.contains("own")
    && String(data: try! coder.encode(tied), encoding: .utf8)!.contains("\"own\":\"\(id.uuidString)\""), "a list says which were taken off, even when none was, and what a watch follows")

// ---- alerts the radar's own code sealed ----
for p in extra["alerts"] as! [[String: Any]] {
    let got = opens(p["blob"] as! String, key: p["key"] as! String)
    say(got != nil && got?.moment.rawValue == p["moment"] as? String && opens(p["blob"] as! String) == nil, "an alert deploy/watchbox.py sealed opens here: \(p["name"]!)")
}
'''

swiftc = shutil.which("swiftc") or (subprocess.run(["xcrun", "--find", "swiftc"], capture_output=True, text=True).stdout.strip() if shutil.which("xcrun") else "")
try:
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
except ImportError:
    X25519PrivateKey = None
if not swiftc or platform.system() != "Darwin":
    print("skip the compiled checks: no swiftc here (they run on the Mac that builds the app)")
else:
    unit, phone, alerts, full, fullest = fx["radar"]["unit"], fx["phone"], [], None, None
    if X25519PrivateKey:
        full = wb.seal_shown(unit, {"pub": phone["alert_pub"], "auth": phone["auth"]}, phone["id"], 99_999_999_999_000, [
            {"id": "00000000-0000-4000-8000-%012d" % i, "number": '"' * 12, "callsign": "\\" * 12, "date": "2026-01-10",
             "from": {"code": '"' * 12, "pos": [-89.1234, -179.1234]}, "to": {"code": '"' * 12, "pos": [-89.1234, -179.1234]}} for i in range(20)])
        fullest = wb.seal_shown(unit, {"pub": phone["alert_pub"], "auth": phone["auth"]}, phone["id"], 99_999_999_999_000, [
            {"id": "00000000-0000-4000-8000-%012d" % i, "number": "XX1234567890", "callsign": "XXX12345", "date": "2026-01-10",
             "from": {"code": "KRDU", "pos": [-35.8776, -178.7875]}, "to": {"code": "QQAA", "pos": [-35.8776, -178.7875]}} for i in range(20)],
            [{"id": "00000000-0000-4000-8000-%012d" % (i + 50), "hex": "a%05d" % i, "reg": "N12345-%03d" % i, "nm": 50} for i in range(20)])
        base = {"id": "00000000-0000-4000-8000-000000000001", "at": 1768075200, "sent": 1768075204, "name": "XX123", "hex": "a00001"}
        more = {"took_off": {"timeEstimated": True}, "approach": {"etaS": 900, "origin": "", "home": True}, "landed": {"certain": False, "over": True, "reg": "N12345", "callsign": "XXX123"}}
        for i, m in enumerate(wb.MOMENTS):
            a = {"moment": "test", "at": 1768075200, "sent": 1768075204} if m == "test" else dict(base, moment=m, kind="flight", **more.get(m, {}))
            if m == "near":
                a.update(kind="aircraft", place="radar", nm=3.25)
            key = wb.b64(bytes([i + 1] * 16))
            alerts.append({"name": m, "moment": m, "key": key, "blob": wb.seal_alert(unit, {"pub": phone["alert_pub"], "auth": phone["auth"]}, key, a)})
        for i, c in enumerate(c for c in fx["alerts"]["cases"] if c["left_out"] is not None):
            key = wb.b64(bytes([99, i] * 8))
            alerts.append({"name": c["name"], "moment": c["alert"]["moment"], "key": key,
                           "blob": wb.seal_alert(unit, {"pub": phone["alert_pub"], "auth": phone["auth"]}, key, c["alert"])})
    work = pathlib.Path(tempfile.mkdtemp())
    (work / "main.swift").write_text(MAIN)
    (work / "extra.json").write_text(json.dumps({"lengths": list(wb.LIST_CHARS), "alerts": alerts, "shown": full, "fullest": fullest,
                                                 "location": json.loads((ROOT / "tests/fixtures/phone-location.json").read_text())["blob"]}))
    built = subprocess.run([swiftc, "-D", "DEBUG", str(IOS / "Shared/LocationBox.swift"), str(BOX), str(work / "main.swift"), "-o", str(work / "run")], capture_output=True, text=True)
    check(built.returncode == 0, "it compiles for the Mac with LocationBox.swift alone" + ("" if built.returncode == 0 else ": " + built.stderr[-3000:]))
    if built.returncode == 0:
        ran = subprocess.run([str(work / "run"), str(FIXTURE), str(work / "extra.json")], capture_output=True, text=True)
        check(ran.returncode == 0, "and runs to the end" + ("" if ran.returncode == 0 else ": " + ran.stderr[-1500:]))
        blobs = []
        for line in ran.stdout.splitlines():
            if line.startswith("LISTS "):
                blobs = json.loads(line[6:])
            else:
                check(line.startswith("ok   "), line[5:])
        if not X25519PrivateKey:
            print("skip the two sides against each other: no cryptography package in this Python")
        else:
            box = X25519PrivateKey.from_private_bytes(wb.unb64(fx["radar"]["box_private"], 32))
            got = [wb.open_list(box, unit, phone["id"], b) for b in blobs]
            check(len(got) == 3 and all(got) and [len(g["watches"]) for g in got] == [2, 20, 0], "deploy/watchbox.py opens the lists sealed here")
            check(all(g["alert"] == {"pub": phone["alert_pub"], "auth": phone["auth"]} for g in got if g), "and finds in them who to answer")
            # and the rules run on what comes out: the flight, heard on the ground at its destination
            w = got[0]["watches"][0]
            table = json.loads((ROOT / "shared/notable-groups.json").read_text())
            s = rules.step(w, [{"hex": "a00001", "source": "antenna", "flight": "XXX123", "lat": 35.8776, "lon": -78.7875, "alt": "ground", "gs": 20, "seenPos": 0, "dbFlags": 0}],
                           {"radar": [35.8776, -78.7875], "me": None}, table, 1768074200)
            check([(f["moment"], f["certain"]) for f in s["raised"]] == [("landed", True)], "the radar's rules run on a watch as it was sealed: %s" % s["raised"])
    shutil.rmtree(work, ignore_errors=True)

print("app watch box checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
