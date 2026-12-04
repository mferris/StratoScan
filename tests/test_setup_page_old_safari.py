#!/usr/bin/env python3
"""The browser setup page runs on Safari 12 (#104, 2026-12-04).

An iPhone 6 stops at iOS 12.5. Its Safari could not parse the setup page's
script, which used optional chaining (?.), so none of it ran: the page showed
a password box, never the field for the code on the screen, and its button
did nothing. That browser page is the way to set up a radar for anyone
without the app, including a phone too old to run it.

This reads every inline <script> in deploy/setup-ui.html, takes out its
comments and the text inside its strings, and fails on syntax or built-ins
Safari 12.0 lacks. With node to hand it also checks each script parses, and
that the page has a plain-ES5 script and a <noscript> line that say so when
the main script cannot run.

Run: python3 tests/test_setup_page_old_safari.py
"""
import json
import pathlib
import re
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
PAGE = ROOT / "deploy" / "setup-ui.html"
html = PAGE.read_text()
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def code_only(js):
    """The script with comments removed and the inside of every string and
    regex literal blanked, so a word in a message is not read as code. The
    ${...} parts of a template are kept, since they are code."""
    out, i, n = [], 0, len(js)
    last = ""          # the last significant character of code, to tell a regex from a division
    stack = []         # brace depth of each open template ${...}
    while i < n:
        c = js[i]
        if c == "/" and js.startswith("//", i):
            j = js.find("\n", i)
            i = n if j < 0 else j
            continue
        if c == "/" and js.startswith("/*", i):
            j = js.find("*/", i + 2)
            i = n if j < 0 else j + 2
            out.append(" ")
            continue
        if c in "'\"":
            j = i + 1
            while j < n and js[j] != c:
                j += 2 if js[j] == "\\" else 1
            out.append(c + c)
            i, last = j + 1, c
            continue
        if c == "`" or (c == "}" and stack and stack[-1] == 0):
            if c == "}":
                stack.pop()
            j = i + 1
            while j < n and js[j] != "`" and not js.startswith("${", j):
                j += 2 if js[j] == "\\" else 1
            out.append("``" if c == "`" else "}`")
            if js.startswith("${", j):
                out.append("${")
                stack.append(0)
                i = j + 2
            else:
                i = j + 1
            last = "`"
            continue
        if c == "/" and (last == "" or last in "(,=:[!&|?{};+-*%<>~^"):
            j, cls = i + 1, False
            while j < n and (js[j] != "/" or cls):
                if js[j] == "\\":
                    j += 1
                elif js[j] == "[":
                    cls = True
                elif js[j] == "]":
                    cls = False
                j += 1
            k = j + 1
            while k < n and js[k].isalpha():
                k += 1
            out.append("/" + js[i + 1:j] + "/" + js[j + 1:k])   # the pattern is kept: lookbehind lives there
            i, last = k, "/"
            continue
        if stack:
            if c == "{":
                stack[-1] += 1
            elif c == "}":
                stack[-1] -= 1
        out.append(c)
        if not c.isspace():
            last = c
        i += 1
    return "".join(out)


scripts = re.findall(r"<script>(.*?)</script>", html, re.S)
check(len(scripts) >= 2, f"the page has its {len(scripts)} inline scripts (an ES5 guard and the main one)")
check(not re.search(r"<script\s+src=", html), "and no script from a file, which this test would not see")

# What Safari 12.0 cannot parse or does not have. Each is a pattern over the
# code with strings and comments blanked.
FORBIDDEN = [
    (r"\?\.(?!\d)", "optional chaining ?."),
    (r"\?\?", "nullish coalescing ?? (and ??=)"),
    (r"(\|\||&&)=", "logical assignment ||= or &&="),
    (r"\.replaceAll\(", "String.prototype.replaceAll"),
    (r"\.at\(", "Array.prototype.at"),
    (r"\.findLast(Index)?\(", "Array.prototype.findLast"),
    (r"\.flat(Map)?\(", "Array.prototype.flat/flatMap (Safari 12 has them, 11 does not)"),
    (r"Promise\.(allSettled|any)\b", "Promise.allSettled / Promise.any"),
    (r"\.finally\(", "Promise.prototype.finally (Safari 11.1; kept out for older)"),
    (r"structuredClone\b", "structuredClone"),
    (r"\bglobalThis\b", "globalThis (Safari 12.1)"),
    (r"Object\.(hasOwn|fromEntries)\b", "Object.hasOwn / Object.fromEntries"),
    (r"\.replaceChildren\(", "Element.replaceChildren"),
    (r"\bqueueMicrotask\b", "queueMicrotask"),
    (r"\(\?<[=!]", "regex lookbehind"),
    (r"\b\d+_\d", "numeric separators"),
    (r"(^|[;{}\s])static\s*\{", "class static blocks"),
    (r"(^|[\s{;])#[A-Za-z_]\w*", "private class fields #name"),
    (r"\bclass\s+\w+[^{]*\{[^}]*^\s*\w+\s*=", "class fields"),
    (r"\{\s*\.\.\.|,\s*\.\.\.\w+\s*\}", "object spread or rest { ...x } (ES2018)"),
    (r"catch\s*\{", "optional catch binding (Safari 11.1; kept out for older)"),
    (r"\bimport\s*\(|^\s*import\s|^\s*export\s", "modules or dynamic import"),
    (r"\bBigInt\b|\b\d+n\b", "BigInt"),
    (r"\.matchAll\(|\.trimStart\(|\.trimEnd\(", "String.matchAll / trimStart / trimEnd"),
]

for n, raw in enumerate(scripts, 1):
    code = code_only(raw)
    for pattern, what in FORBIDDEN:
        hits = [m for m in re.finditer(pattern, code, re.M)]
        check(not hits, f"script {n}: no {what}")
        for m in hits[:3]:
            line = code[:m.start()].count("\n") + 1
            print(f"      line {line} of script {n}: {code.splitlines()[line - 1].strip()[:100]}")
    # Top-level await: an await outside any async function. Cheap check: the
    # script's own top level (depth 0) has no await.
    depth, top_await = 0, False
    for m in re.finditer(r"[{}]|\bawait\b", code):
        t = m.group(0)
        if t == "{":
            depth += 1
        elif t == "}":
            depth -= 1
        elif depth == 0:
            top_await = True
    check(not top_await, f"script {n}: no top-level await")

# Some built-ins Safari 12.0 lacks may be used only behind a test for them.
main = code_only(scripts[-1])
for name in ("AbortController", "AbortSignal"):
    uses = len(re.findall(r"\b" + name + r"\b", main))
    guarded = len(re.findall(r"typeof " + name + r" [!=]== ''", main))   # the string is blanked
    check(uses == 0 or guarded >= 1, f"{name} is only used after a test that it exists (Safari 12.0 has neither)")

# ---- the page says so when its script cannot run ------------------------------------------
guard = scripts[0]
check("could not run the setup page" in guard and "radar's own screen" in guard,
      "the first script carries the message for a browser that cannot run the page")
check(re.search(r"\b(let|const)\b|=>|`", code_only(guard)) is None,
      "and is plain ES5 itself (no let, const, arrows or templates)")
check("window.onerror" in guard and "addEventListener('load'" in guard and "window.SETUP_RAN" in guard,
      "it shows the message on an error, or at load if the main script never finished")
check(scripts[-1].rstrip().endswith("window.SETUP_RAN = true;"),
      "the main script marks that it ran on its very last line")
check(re.search(r'<div class="msg" id="scriptFail"></div>', html) is not None
      and html.index('id="scriptFail"') < html.index(scripts[0]),
      "the message has its place on the page before the guard runs")
check(re.search(r"<noscript>.*?radar's own screen.*?</noscript>", html, re.S) is not None,
      "and a <noscript> line says the same with scripts off")

# ---- each script is valid JavaScript ------------------------------------------------------
node = shutil.which("node")
if not node:
    print("skip parse checks (no node)")
else:
    src = json.dumps(scripts)
    js = ("const vm = require('vm'); const out = [];\n"
          f"for (const s of {src}) {{ try {{ new vm.Script(s); out.push(null); }} catch (e) {{ out.push(String(e)); }} }}\n"
          "console.log(JSON.stringify(out));")
    r = subprocess.run([node, "-e", js], capture_output=True, text=True, timeout=60)
    errs = json.loads(r.stdout) if r.returncode == 0 else [r.stderr] * len(scripts)
    for n, e in enumerate(errs, 1):
        check(e is None, f"script {n} parses as JavaScript" + ("" if e is None else f": {e}"))

    # The ES5 guard, run against a stand-in page: a failure shows the
    # message; a main script that ran leaves the page alone.
    run = r"""
const vm = require('vm');
function page(ran, how) {
  const el = { textContent: '', className: 'msg' }, handlers = {};
  const window = { SETUP_RAN: ran, addEventListener: (k, f) => { handlers[k] = f; } };
  const document = { getElementById: id => id === 'scriptFail' ? el : null };
  window.window = window; window.document = document;
  vm.runInNewContext(GUARD, window);
  if (how === 'error') window.onerror('SyntaxError: Unexpected token', 'setup', 1);
  else handlers.load();
  return el;
}
const a = page(false, 'error'), b = page(false, 'load'), c = page(true, 'error'), d = page(true, 'load');
console.log(JSON.stringify({
  onError: a.className === 'msg show err' && /could not run the setup page/.test(a.textContent),
  onLoad: b.className === 'msg show err',
  quietWhenRan: c.className === 'msg' && d.className === 'msg' && !c.textContent,
}));
""".replace("GUARD", json.dumps(guard))
    r = subprocess.run([node, "-e", run], capture_output=True, text=True, timeout=60)
    o = json.loads(r.stdout) if r.returncode == 0 else {}
    if r.returncode:
        print(r.stderr[-400:])
    check(o.get("onError") is True, "a script error before the main script finished shows the message")
    check(o.get("onLoad") is True, "so does a page that loaded without the main script ever running")
    check(o.get("quietWhenRan") is True, "a page whose main script ran shows nothing, whatever errs later")

print("old Safari checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
