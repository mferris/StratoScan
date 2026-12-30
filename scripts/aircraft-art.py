#!/usr/bin/env python3
"""The aircraft pictures' data, copied from shared/ (#216).

When there is no photo of the aircraft itself, the radar's screen and the
app show a picture of its type (marked as the type, with its licence and
credit), and failing that a drawn outline of its kind. The same outlines, made
small, are its mark on the map. Both read the same three files, which are the
ones people edit:

    shared/aircraft-outlines.json   {kind: {label, path}}: one drawn outline
                                    per kind, an SVG path on a 64 x 64 box
    shared/type-photos.json         the type pictures, by ICAO type code,
                                    with their credit and licence
    shared/aircraft-marks.json      the marks on the map: `sizes`, how big each
                                    kind is drawn; `types`, the kind of the
                                    common ICAO type codes, for an aircraft
                                    whose type is all that is known (Doc 8643);
                                    `charter`, the companies in the airline
                                    table whose business jets are not airliners

This script writes them, unchanged, into one object, AIRCRAFT_ART =
{outlines, marks, typePhotos}, in two places:

    page     index.html, between the lines that start
                 // >>> aircraft-art
                 // <<< aircraft-art
             as const AIRCRAFT_ART = {...};
    app      ios/StratoScan/App/Assets.xcassets/AircraftArt.dataset/
             (aircraft-art.json and its Contents.json)

The copies travel inside files a radar's updater already installs and in the
app's own assets; shared/ itself is never installed on a radar. Until
shared/type-photos.json exists, typePhotos is empty, and the script says so.

A marker line may say more after those words (who writes the block, not to
edit it). The lines between a pair are replaced; the markers stay as they
are. This script never adds a marker: a file without exactly one pair, in
order, is refused, so the block cannot land in the wrong place.

Run after either shared file changes:

    python3 scripts/aircraft-art.py                  # writes both
    python3 scripts/aircraft-art.py --only app       # one of page, app
    python3 scripts/aircraft-art.py --check          # 1 if any copy differs or lacks its markers
    python3 scripts/aircraft-art.py --check --only app

tests/test_aircraft_outlines.py holds the outlines to their rules.
"""
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUTLINES = ROOT / "shared" / "aircraft-outlines.json"
PHOTOS = ROOT / "shared" / "type-photos.json"
MARKS = ROOT / "shared" / "aircraft-marks.json"
PAGE = ROOT / "index.html"
DATASET = ROOT / "ios" / "StratoScan" / "App" / "Assets.xcassets" / "AircraftArt.dataset"
APP_TABLE = DATASET / "aircraft-art.json"
APP_CONTENTS = DATASET / "Contents.json"

COPIES = ("page", "app")
NAME = "aircraft-art"
KINDS = ("single_piston", "twin_piston", "turboprop", "business_jet", "airliner_narrow",
         "airliner_wide", "military_jet", "helicopter", "glider", "balloon", "drone", "unknown")
# Only absolute moves, lines, quadratic and cubic curves, and closes; plain numbers.
PATH_OK = re.compile(r"^M[MLQCZ0-9 .\-]*$")


class Refused(Exception):
    """A copy that cannot be made or compared; the message says why."""


def _read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise Refused("%s: %s" % (path.relative_to(ROOT), e))


def load():
    """{outlines, marks, typePhotos}, checked for what would make a copy wrong whatever reads it."""
    outlines = _read(OUTLINES)
    if not isinstance(outlines, dict) or tuple(outlines) != KINDS:
        raise Refused("%s: the kinds must be %s, in that order" % (OUTLINES.relative_to(ROOT), ", ".join(KINDS)))
    for k, o in outlines.items():
        if not (isinstance(o, dict) and isinstance(o.get("label"), str) and o["label"]
                and isinstance(o.get("path"), str) and PATH_OK.match(o["path"])):
            raise Refused("%s: %s needs a label and a path of M L Q C Z only" % (OUTLINES.relative_to(ROOT), k))
    marks = _read(MARKS)
    sizes, types, charter = (marks.get(k) if isinstance(marks, dict) else None for k in ("sizes", "types", "charter"))
    if not (isinstance(sizes, dict) and tuple(sizes) == KINDS[:-1]
            and all(type(v) is int and 16 <= v <= 30 for v in sizes.values())):
        raise Refused("%s: sizes needs every kind but unknown, 16 to 30" % MARKS.relative_to(ROOT))
    if not (isinstance(types, dict) and set(types) <= set(KINDS[:-1]) and all(isinstance(v, str) for v in types.values())):
        raise Refused("%s: types is {kind: type codes with spaces between}" % MARKS.relative_to(ROOT))
    codes = [c for v in types.values() for c in v.split()]
    if len(set(codes)) != len(codes) or not all(re.fullmatch(r"[A-Z0-9]{2,4}", c) for c in codes):
        raise Refused("%s: types needs ICAO type codes, each once" % MARKS.relative_to(ROOT))
    if not (isinstance(charter, list) and all(isinstance(c, str) and re.fullmatch(r"[A-Z]{3}", c) for c in charter)):
        raise Refused("%s: charter is a list of ICAO airline codes" % MARKS.relative_to(ROOT))
    note = None
    if PHOTOS.exists():
        photos = _read(PHOTOS)
        if not isinstance(photos, dict):
            raise Refused("%s: must be one JSON object" % PHOTOS.relative_to(ROOT))
    else:
        photos = {}
        note = "%s is not there yet: typePhotos is empty" % PHOTOS.relative_to(ROOT)
    return {"outlines": outlines, "marks": marks, "typePhotos": photos}, note


def _line(value):
    """One value on one line, as JavaScript. JSON in ASCII with \\u escapes is the
    same in JavaScript; '</' is written '<\\/' so a credit can never end the
    page's script."""
    return json.dumps(value, separators=(", ", ": ")).replace("</", "<\\/")


def _entries(value, depth, pad):
    """A dict's entries one per line, opened up `depth` levels deep, so one
    kind or one type is one line and a change shows as one line in a diff."""
    out = []
    for k, v in value.items():
        if depth > 1 and isinstance(v, dict) and v:
            out.append("%s%s: {" % (pad, json.dumps(k)))
            out += _entries(v, depth - 1, pad + "    ")
            out.append("%s}," % pad)
        else:
            out.append("%s%s: %s," % (pad, json.dumps(k), _line(v)))
    return out


def block(doc, indent=""):
    """The lines that go between a marker pair."""
    out = ["const AIRCRAFT_ART = {"] + _entries(doc, 3, "    ") + ["};"]
    return [indent + line for line in out]


def marked(path, doc):
    """`path`'s text with the block between its marker pair made current."""
    start, end = "// >>> %s" % NAME, "// <<< %s" % NAME
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        raise Refused("%s: %s" % (path.relative_to(ROOT), e))
    lines = text.split("\n")
    starts = [i for i, l in enumerate(lines) if l.strip().startswith(start)]
    ends = [i for i, l in enumerate(lines) if l.strip().startswith(end)]
    if len(starts) != 1 or len(ends) != 1 or ends[0] < starts[0]:
        raise Refused(
            "%s has no place for the pictures' data: it needs one line starting '%s' and, below it, one "
            "starting '%s' (found %d and %d). Add the pair where the data belongs; this script will not "
            "pick a place." % (path.relative_to(ROOT), start, end, len(starts), len(ends)))
    first = lines[starts[0]]
    indent = first[:len(first) - len(first.lstrip())]
    return "\n".join(lines[:starts[0] + 1] + block(doc, indent) + lines[ends[0]:])


def app_table(doc):
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"


def app_contents():
    return json.dumps({
        "data": [{"filename": APP_TABLE.name, "idiom": "universal", "universal-type-identifier": "public.json"}],
        "info": {"author": "xcode", "version": 1},
    }, indent=2) + "\n"


def wanted(copy, doc):
    """{path: the text it should hold} for one copy."""
    if copy == "page":
        return {PAGE: marked(PAGE, doc)}
    return {APP_TABLE: app_table(doc), APP_CONTENTS: app_contents()}


def current(path):
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    check = "--check" in args
    only = None
    if "--only" in args:
        i = args.index("--only")
        only = args[i + 1] if i + 1 < len(args) else None
        if only not in COPIES:
            print("--only takes one of: %s" % ", ".join(COPIES))
            return 2
        del args[i:i + 2]
    extra = [a for a in args if a != "--check"]
    if extra:
        print("unknown: %s. Usage: aircraft-art.py [--check] [--only page|app]" % " ".join(extra))
        return 2
    try:
        doc, note = load()
    except Refused as e:
        print(e)
        return 1
    if note:
        print("note: %s" % note)
    bad = 0
    for copy in ([only] if only else COPIES):
        try:
            want = wanted(copy, doc)
        except Refused as e:
            print("%s: %s" % (copy, e))
            bad += 1
            continue
        old = [p for p, t in want.items() if current(p) != t]
        names = ", ".join(str(p.relative_to(ROOT)) for p in (old if check else want))
        if check:
            if old:
                bad += 1
                extra = " --only " + copy if only else ""
                print("%s: out of date: %s. Run python3 scripts/aircraft-art.py%s" % (copy, names, extra))
            else:
                print("%s: matches shared/aircraft-outlines.json, shared/aircraft-marks.json and shared/type-photos.json" % copy)
            continue
        for p in old:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(want[p], encoding="utf-8")
        print("%s: %s (%s)" % (copy, names, "written" if old else "already current"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
