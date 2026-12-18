#!/usr/bin/env python3
"""The notable groups, copied from shared/notable-groups.json (#155).

"Notable" was one switch over fifty plane-alert-db categories, thirty type
codes and the military address blocks. shared/notable-groups.json sorts them
into ten groups people can tell apart (display teams, giants, emergency
services...), and names the categories about private people, which are never
a group and never alert. It is the one copy people edit. Three places read
it, each from a copy this script writes, with the file's own keys and values
unchanged:

    labels   deploy/labels.py, between the lines that start
                 # >>> notable-groups
                 # <<< notable-groups
             as NOTABLE_GROUPS = {...}
    page     index.html, between the lines that start
                 // >>> notable-groups
                 // <<< notable-groups
             as const NOTABLE_GROUPS = {...};
    app      ios/StratoScan/App/Assets.xcassets/NotableGroups.dataset/
             (notable-groups.json, the same bytes, and its Contents.json)

The copies travel inside files a radar's updater already installs; shared/
itself is never installed on a radar.

A marker line may say more after those words (who writes the block, not to
edit it). The lines between a pair are replaced; the markers stay as they
are. This script never adds a marker: a file without exactly one pair, in
order, is refused, so the block cannot land in the wrong place.

Run after shared/notable-groups.json changes:

    python3 scripts/notable-groups.py                  # writes all three
    python3 scripts/notable-groups.py --only app       # one of labels, page, app
    python3 scripts/notable-groups.py --check          # 1 if any differs or lacks its markers
    python3 scripts/notable-groups.py --check --only app

tests/test_notable_groups_data.py holds the table to deploy/labels.py's
categories and types, and the app's copy to the table.
"""
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
SOURCE = ROOT / "shared" / "notable-groups.json"
LABELS = ROOT / "deploy" / "labels.py"
PAGE = ROOT / "index.html"
DATASET = ROOT / "ios" / "StratoScan" / "App" / "Assets.xcassets" / "NotableGroups.dataset"
APP_TABLE = DATASET / "notable-groups.json"
APP_CONTENTS = DATASET / "Contents.json"

COPIES = ("labels", "page", "app")
NAME = "notable-groups"
KEYS = ("v", "hiddenMask", "groups", "categories", "ungrouped", "private",
        "types", "typeOverrides", "military", "first")


class Refused(Exception):
    """A copy that cannot be made or compared; the message says why."""


def load(source=SOURCE):
    """The table, checked for what would make a copy wrong whatever reads it."""
    try:
        text = source.read_text(encoding="utf-8")
        doc = json.loads(text)
    except (OSError, ValueError) as e:
        raise Refused("%s: %s" % (source, e))
    if not isinstance(doc, dict) or list(doc) != list(KEYS):
        raise Refused("%s: the keys must be %s, in that order" % (source, ", ".join(KEYS)))
    ids = [g.get("id") for g in doc["groups"] if isinstance(g, dict)]
    if len(ids) != len(doc["groups"]) or len(set(ids)) != len(ids) or not all(isinstance(i, str) and i for i in ids):
        raise Refused("%s: every group needs its own id" % source)
    for g in doc["groups"]:
        if not (isinstance(g.get("label"), str) and isinstance(g.get("on"), bool)
                and isinstance(g.get("nm"), (int, float)) and not isinstance(g.get("nm"), bool)):
            raise Refused("%s: group %s needs a label, a distance (nm) and on" % (source, g["id"]))
    used = list(doc["categories"].values()) + list(doc["types"].values()) + list(doc["typeOverrides"].values())
    used += [doc["military"], doc["first"]]
    unknown = sorted({str(u) for u in used if u not in ids})
    if unknown:
        raise Refused("%s: not a group: %s" % (source, ", ".join(unknown)))
    return doc, text


def _line(value, js):
    """One value on one line, as Python or as JavaScript."""
    if isinstance(value, dict):
        return "{" + ", ".join("%s: %s" % (json.dumps(k), _line(v, js)) for k, v in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(_line(v, js) for v in value) + "]"
    if value is True or value is False or value is None:
        text = json.dumps(value)
        return text if js else {"true": "True", "false": "False", "null": "None"}[text]
    return json.dumps(value)        # a number, or a string in ASCII with \u escapes: the same in both


def block(doc, js, indent=""):
    """The lines that go between a marker pair."""
    out = [("const NOTABLE_GROUPS = {" if js else "NOTABLE_GROUPS = {")]
    for key, value in doc.items():
        if isinstance(value, (dict, list)) and value:
            open_, close = ("{", "}") if isinstance(value, dict) else ("[", "]")
            out.append("    %s: %s" % (json.dumps(key), open_))
            items = (["%s: %s" % (json.dumps(k), _line(v, js)) for k, v in value.items()]
                     if isinstance(value, dict) else [_line(v, js) for v in value])
            out += ["        %s," % i for i in items]
            out.append("    %s," % close)
        else:
            out.append("    %s: %s," % (json.dumps(key), _line(value, js)))
    out.append("};" if js else "}")
    return [indent + line if line else line for line in out]


def marked(path, comment, doc, js):
    """`path`'s text with the block between its marker pair made current."""
    start, end = "%s >>> %s" % (comment, NAME), "%s <<< %s" % (comment, NAME)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        raise Refused("%s: %s" % (path.relative_to(ROOT), e))
    lines = text.split("\n")
    starts = [i for i, l in enumerate(lines) if l.strip().startswith(start)]
    ends = [i for i, l in enumerate(lines) if l.strip().startswith(end)]
    if len(starts) != 1 or len(ends) != 1 or ends[0] < starts[0]:
        raise Refused(
            "%s has no place for the groups: it needs one line starting '%s' and, below it, one starting '%s' "
            "(found %d and %d). Add the pair where the table belongs; this script will not pick a place."
            % (path.relative_to(ROOT), start, end, len(starts), len(ends)))
    first = lines[starts[0]]
    indent = first[:len(first) - len(first.lstrip())]
    return "\n".join(lines[:starts[0] + 1] + block(doc, js, indent) + lines[ends[0]:])


def app_contents():
    return json.dumps({
        "data": [{"filename": APP_TABLE.name, "idiom": "universal", "universal-type-identifier": "public.json"}],
        "info": {"author": "xcode", "version": 1},
    }, indent=2) + "\n"


def wanted(copy, doc, text):
    """{path: the text it should hold} for one copy."""
    if copy == "labels":
        return {LABELS: marked(LABELS, "#", doc, js=False)}
    if copy == "page":
        return {PAGE: marked(PAGE, "//", doc, js=True)}
    return {APP_TABLE: text, APP_CONTENTS: app_contents()}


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
        print("unknown: %s. Usage: notable-groups.py [--check] [--only labels|page|app]" % " ".join(extra))
        return 2
    try:
        doc, text = load()
    except Refused as e:
        print(e)
        return 1
    bad = 0
    for copy in ([only] if only else COPIES):
        try:
            want = wanted(copy, doc, text)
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
                print("%s: out of date: %s. Run python3 scripts/notable-groups.py%s" % (copy, names, extra))
            else:
                print("%s: matches shared/notable-groups.json" % copy)
            continue
        for p in old:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(want[p], encoding="utf-8")
        print("%s: %s (%s)" % (copy, names, "written" if old else "already current"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
