"""One-off, fourth pass (what tests/untranslated.py found the others missed): whole labels in inline tags
(<b>Text size</b>), [number, "Label"] pairs, pageBar's lines, either-or branches ("A" : T("B")), and sort names
(key: ["Label", fn]). Never inside the match block."""
import re
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wrap_strings as w
import wrap_code_strings as c

p = sys.argv[1]
s = open(p).read()
parts = w.template_parts(s)
strs = dict(w.STRINGS)
mb, me = s.index("/* match: begin"), s.index("/* match: end */")
edits = []


def ok(t):
    return re.search(r"[A-Za-z]{2,}", t) and t not in c.KEEP and "\\" not in t and not c.CODE.search(t)


# 1. a whole label in an inline tag, in templates: <b>Text size</b>, <span>Your music, connected.</span>, <em>nothing to set</em>
for a, b in parts:
    seg = s[a:b]
    for m in re.finditer(r"<(b|em|span|i|strong)\b[^<>]*>([^<>$]*[A-Za-z]{2,}[^<>$]*)</\1>", seg):
        t = m.group(2)
        if t.strip() in w.BRAND or not ok(t.strip()) or re.fullmatch(r"&\w+;", t.strip()):
            continue
        edits.append((a + m.start(2), a + m.end(2), "${T(" + w.js_str(t) + ")}"))
# string literals in code
for a, b in w.STRINGS:
    if mb <= a < me or s[a] != '"' or s[a - 2:a] == "T(":
        continue
    t = s[a + 1:b - 1]
    if not ok(t):
        continue
    before, after = s[max(0, a - 60):a], s[b:b + 20]
    hit = (re.search(r"\[\s*-?[\d.]+,\s*$", before) and re.match(r"\s*\]", after)  # 2. [1.1, "Larger"]
           or re.search(r"pageBar\([^`]*?\[\s*(\"[^\"]*\",\s*)*$", before)  # 3. pageBar(x, ["Line", "line"])
           or (re.search(r"\?\s*$", before) and re.match(r"\s*:\s*(T\(|\"|`)", after))  # 4. c ? "A" : T("B")
           or (re.search(r":\s*T\(\"[^\"]*\"\)\s*:\s*$|\?\s*T\(\"[^\"]*\"\)\s*:\s*$", before))  # 4. c ? T("A") : "B"
           or re.search(r"\b\w+:\s*\[\s*$", before) and re.match(r",", after))  # 5. added: ["Recently added", fn]
    if hit:
        edits.append((a, b, "T(" + s[a:b] + ")"))
edits = sorted(set(edits))
for x, y in zip(edits, edits[1:]):
    assert y[0] >= x[1], (s[x[0]:x[1]], s[y[0]:y[1]])
for a, b, r in reversed(edits):
    s = s[:a] + r + s[b:]
print(len(edits), "wrapped", file=sys.stderr)
open(p, "w").write(s)
