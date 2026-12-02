"""How titles and names are matched: the one place the server says two spellings are the same record or the same
artist. The app has the same functions (app.js, between "match: begin" and "match: end"), and both must give the same
answer for every input: tests/match_cases.json holds the cases, tests/test_match.py runs them here and in Safari's
engine, and compares the two over every character.

The steps, the same on both sides:
  fold    lower case, accents off (é→e, ö→o), the letters that don't come apart that way spelled out (ø→o, æ→ae, ß→ss),
          compatibility forms made plain (ﬁ→fi, full-width Ａ→a, ² → 2). Letters of other scripts are kept as they are
          (千のナイフ stays 千のナイフ), never thrown away.
  keep    what counts in a key: a-z, 0-9 and the letters of other scripts; spaces, punctuation and symbols don't.
  plain   a title as records are matched: folded, without its (asides) or [asides] (unless that's all it is), "&" as
          "and", "Volume"/"Vol."/"Vol" alike and "Part"/"Pt." alike, then only what's kept.
  copies  an album's key, as it is stored (genres, credits, marks): plain's way with "artist|album", without the word
          equivalents (a stored key changes only when it must).

For a title of plain ASCII letters these give exactly what the old functions gave, so nothing stored under those keys
moves; only names with accents or other scripts (which the old ones mangled or emptied) get new keys, and
soundsquatch.py moves what was stored under the old ones (move_keys)."""
import re
import unicodedata

# combining marks taken off once letters are decomposed: the accents of Latin, Greek and Cyrillic
MARKS = re.compile("[̀-ͯ᪰-᫿᷀-᷿⃐-⃿︠-︯]")
SPELLED = {"ø": "o", "æ": "ae", "œ": "oe", "ß": "ss", "ł": "l", "đ": "d", "ð": "d", "þ": "th", "ı": "i", "ς": "σ"}
SPELL = re.compile("[" + "".join(SPELLED) + "]")
ASIDES = re.compile(r"[(\[].*?[)\]]")
SAME_WORD = {"volume": "vol", "part": "pt"}
SAME_GLUED = re.compile(r"^(volume|part)(\d+)$")  # "Part1", as MusicBrainz has Hall & Oates's
BARE = re.compile("[ \t\n\r\f\v\u00a0\u3000\"'\u201c\u201d\u2018\u2019`\u00b4]")  # what a title of punctuation alone ("!") is without
ASCII_OUT, ASCII_OUT_BAR, ASCII_WORDS = re.compile(r"[^a-z0-9]"), re.compile(r"[^a-z0-9|]"), re.compile(r"[a-z0-9]+")  # keep's answer for plain ASCII, faster


def keep(c):
    """Whether a character counts in a key (after fold): a-z and 0-9, and any letter beyond ASCII, but not Latin-1's
    punctuation and symbols, the general punctuation, symbol and arrow blocks, CJK punctuation, private use, the
    full-width forms' leftovers or anything beyond the first 65,536 (emoji: the app's strings can't tell those apart)."""
    n = ord(c)
    if n < 128:
        return 97 <= n <= 122 or 48 <= n <= 57
    return not (n < 0xC0 or n == 0xD7 or n == 0xF7 or 0x2000 <= n <= 0x2BFF or 0x2E00 <= n <= 0x2E7F or 0x3000 <= n <= 0x303F
                or 0xD800 <= n <= 0xF8FF or 0xFE10 <= n <= 0xFE6F or n >= 0xFF00)


def fold(s):
    """Lower case, accents off, the unaccented letters spelled out, compatibility forms made plain."""
    s = "" if s is None else str(s)
    if s.isascii():
        return s.lower()  # nothing to decompose or spell out: the same answer, sooner
    s = unicodedata.normalize("NFKD", s).lower()  # decomposed first: a full-width or maths "Ａ" is an "A" before it's lowered
    return unicodedata.normalize("NFC", SPELL.sub(lambda m: SPELLED[m.group(0)], MARKS.sub("", s)))  # put back together: Korean is syllables, not their parts


def squash(s):
    """Only what counts in a key (s already folded)."""
    if s.isascii():
        return ASCII_OUT.sub("", s)
    return "".join(c for c in s if keep(c))


def words(s):
    """The words of a folded string: runs of what counts, split at everything else."""
    if s.isascii():
        return ASCII_WORDS.findall(s)
    out, w = [], ""
    for c in s:
        if keep(c):
            w += c
        elif w:
            out.append(w)
            w = ""
    return out + [w] if w else out


def same_word(w):
    m = SAME_GLUED.match(w)
    return SAME_WORD[m.group(1)] + m.group(2) if m else SAME_WORD.get(w, w)


def plain(title):
    """A title as records are matched (see the top)."""
    t = fold(title).replace("&", " and ")
    k = "".join(map(same_word, words(ASIDES.sub("", t)))) or "".join(map(same_word, words(t)))  # "(together)": all asides, so the asides it is
    return k or BARE.sub("", t)  # nothing but punctuation (The Dismemberment Plan's "!"): the punctuation, less spaces and quotes


def copies(artist, album):
    """An album's stored key: "artist|album", folded, without asides, "&" as "and", only what counts."""
    s = ASIDES.sub("", fold(f"{artist}|{album}").replace("&", "and"))
    if s.isascii():
        return ASCII_OUT_BAR.sub("", s)
    return "".join(c for c in s if c == "|" or keep(c))


def title_word(title):
    """A song's title as its mark is stored (after the album's copies key): folded, without asides, only what counts."""
    return squash(ASIDES.sub("", fold(title)))


def loose(name):
    """An artist's name however it's punctuated or accented: "Godspeed You! Black Emperor" is Godspeed You Black
    Emperor, "Sigur Rós" Sigur Ros."""
    return squash(fold(name).replace("&", "and"))
