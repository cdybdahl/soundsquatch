"""One-off: wrap the app's visible English in T() so it can be translated.

A small JavaScript tokenizer finds the text parts of template literals (`…${…}…`, nested), skipping strings, comments
and regular expressions. In each template text part, a run of words standing alone between two tags (>Not heard
lately<) becomes >${T("Not heard lately")}<. Runs touching a ${…} are left for hand work (word order), and so is anything
outside a template. Also: aria-label/placeholder/title="Words" inside templates, toast("Words"), section("A", "B"),
sec("A", "B"), gathering(x, "Words").

Usage: wrap.py app.js [--apply]   (prints what it would wrap; --apply writes it)"""
import re
import sys

PUNCT_BEFORE_REGEX = set("(,=:[!&|?{};+-*%<>~^")
KEYWORDS_BEFORE_REGEX = {"return", "typeof", "case", "do", "else", "in", "of", "new", "delete", "void", "throw", "instanceof", "yield", "await"}


STRINGS = []  # (start, end) of every '…' / "…" literal outside templates' text, filled by template_parts


def template_parts(s):
    """(start, end) of every template literal text part, in order."""
    del STRINGS[:]
    out, i, n = [], 0, len(s)
    stack = []  # for each open ${: the brace depth inside it
    depth = 0
    last = ""  # last significant token: a punctuator char, "word", "num", "str", ")" or "]"
    while i < n:
        c = s[i]
        if stack and c == "}" and depth == stack[-1]:
            # back into the template that opened this ${
            stack.pop()
            i, opened = scan_template(s, i + 1, out, stack, None)
            if opened:
                stack.append(depth)
                last = "{"
            else:
                last = "str"
            continue
        if c in " \t\r\n":
            i += 1
            continue
        if s.startswith("//", i):
            j = s.find("\n", i)
            i = n if j < 0 else j
            continue
        if s.startswith("/*", i):
            i = s.index("*/", i + 2) + 2
            continue
        if c in "'\"":
            j = i + 1
            while s[j] != c:
                j += 2 if s[j] == "\\" else 1
            STRINGS.append((i, j + 1))
            i = j + 1
            last = "str"
            continue
        if c == "`":
            r = scan_template(s, i + 1, out, stack, None)
            i, opened = r
            if opened:
                stack.append(depth)
                last = "{"
            else:
                last = "str"
            continue
        if c == "/":
            regex = last == "" or (last in PUNCT_BEFORE_REGEX) or last in KEYWORDS_BEFORE_REGEX
            if regex:
                j, cls = i + 1, False
                while True:
                    ch = s[j]
                    if ch == "\\":
                        j += 2
                        continue
                    if ch == "[":
                        cls = True
                    elif ch == "]":
                        cls = False
                    elif ch == "/" and not cls:
                        break
                    elif ch == "\n":
                        raise SystemExit(f"regex ran off the line at {s[:i].count(chr(10)) + 1}")
                    j += 1
                j += 1
                while j < n and s[j].isalpha():
                    j += 1
                i = j
                last = "str"
                continue
            last = "/"
            i += 1
            continue
        if c == "{":
            depth += 1
            last = "{"
            i += 1
            continue
        if c == "}":
            depth -= 1
            last = "}"
            i += 1
            continue
        if c.isalpha() or c in "_$":
            j = i
            while j < n and (s[j].isalnum() or s[j] in "_$"):
                j += 1
            w = s[i:j]
            last = w if w in KEYWORDS_BEFORE_REGEX else "word"
            i = j
            continue
        if c.isdigit():
            j = i
            while j < n and (s[j].isalnum() or s[j] in "._"):
                j += 1
            i = j
            last = "num"
            continue
        if c in ")]":
            last = c
            i += 1
            continue
        last = c
        i += 1
    if stack:
        raise SystemExit("ended inside a template expression")
    return out


def scan_template(s, i, out, stack, _):
    """From just inside a template (after ` or the } closing a ${), to its end or its next ${: records the text part.
    Returns (next index, whether a ${ opened)."""
    start = i
    while True:
        ch = s[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "`":
            out.append((start, i))
            return i + 1, False
        if ch == "$" and s[i + 1] == "{":
            out.append((start, i))
            return i + 2, True
        i += 1


BRAND = {"Sound", "squatch", "Soundsquatch", "Squatch"}
RUN = re.compile(r">(\s*)([^<>]*?[A-Za-z][^<>]*?)(\s*)<")
ATTR = re.compile(r'\b(aria-label|placeholder|title)="([^"<>]*[A-Za-z][^"<>]*)"')


def wrap(s):
    parts = template_parts(s)
    edits = []  # (start, end, replacement, what)
    for a, b in parts:
        seg = s[a:b]
        for m in RUN.finditer(seg):
            text = m.group(2)
            bare_text = re.sub(r"&\w+;", "", text)
            if "\\" in text or not re.search(r"[A-Za-z]{2,}", bare_text) or text.strip() in BRAND:
                continue
            before, after = seg[:m.start() + 1], seg[m.end() - 1:]
            inline = re.search(r"<(?:em|b|i|strong|span)\b[^>]*>$|</(?:em|b|i|strong|span)>$", before) or re.match(r"</?(?:em|b|i|strong|span)\b", after)
            if inline and len(text.split()) <= 3:
                continue  # a piece of a styled heading ("From <em>the</em> shelf"): by hand, whole
            if re.fullmatch(r"[\w.]+\(.*\)", text.strip()):
                continue
            ts, te = a + m.start(2), a + m.end(2)
            edits.append((ts, te, "${T(" + js_str(text) + ")}", text))
        for m in ATTR.finditer(seg):
            ts, te = a + m.start(2), a + m.end(2)
            edits.append((ts, te, "${T(" + js_str(m.group(2)) + ")}", m.group(2)))
    return parts, edits


def js_str(t):
    return '"' + t.replace("\\", "\\\\").replace('"', '\\"') + '"'


CALLS = [
    (re.compile(r'\btoast\(\s*"((?:[^"\\]|\\.)*[A-Za-z](?:[^"\\]|\\.)*)"\s*\)'), lambda m: f'toast(T("{m.group(1)}"))'),
    (re.compile(r'\b(section|sec)\(\s*"((?:[^"\\]|\\.)+)",\s*"((?:[^"\\]|\\.)+)"'), lambda m: f'{m.group(1)}(T("{m.group(2)}"), T("{m.group(3)}")'),
    (re.compile(r'\bgathering\(\s*("(?:small|big)"),\s*"((?:[^"\\]|\\.)+)"\s*\)'), lambda m: f'gathering({m.group(1)}, T("{m.group(2)}"))'),
]


def main():
    path, apply = sys.argv[1], "--apply" in sys.argv
    s = open(path).read()
    parts, edits = wrap(s)
    edits.sort()
    for x, y in zip(edits, edits[1:]):
        if y[0] < x[1]:
            raise SystemExit(f"overlapping edits: {x[3]!r} / {y[3]!r}")
    out, at = [], 0
    for a, b, rep, _ in edits:
        out.append(s[at:a]); out.append(rep); at = b
    out.append(s[at:])
    t = "".join(out)
    n_calls = 0
    for rx, fn in CALLS:
        t, k = rx.subn(fn, t)
        n_calls += k
    print(f"{len(parts)} template parts, {len(edits)} texts wrapped, {n_calls} calls wrapped", file=sys.stderr)
    if apply:
        open(path, "w").write(t)
    else:
        for _, _, _, txt in edits[:60]:
            print(repr(txt))


if __name__ == "__main__":
    main()
