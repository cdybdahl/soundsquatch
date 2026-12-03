"""One-off, second pass: the app's English that its code builds ("Artist of the day", ["story", "The story"], fact("Formed", …)),
wrapped in T(). Only "…" literals outside templates and outside the match block; never a name, a genre, a title, a
code or anything the code compares or looks up by. Prints each one wrapped with its line; --apply writes it.

Usage: wrap_code_strings.py app/app.js [--apply]"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wrap_strings as w  # noqa: E402

# what stays as it is: genres (the house's and MusicBrainz's words), titles and names from examples, products and
# plugins, Discogs's formats and MusicBrainz's types (compared with what they send), codes
KEEP = set("""Alt-Country & Americana|Ambient|Art Rock & Prog|Blues|Chamber Pop|Classical|Country|Dream Pop|Electronic|Electronic & Ambient|Emo & Post-Hardcore|Folk|Folk & Country|Funk & Disco|Grunge & Garage|Hip-Hop|Indie Folk|Indie Pop|Indie Rock|Jazz|Jazz & Blues|Lo-Fi|Math Rock|Metal|Modern Classical|Noise & Experimental|Pop|Post-Punk & New Wave|Post-Rock|Psychedelic|Punk|Reggae & Dub|Rock|Shoegaze|Singer-Songwriter|Slowcore|Soul & R&B|Soul, Funk & Hip-Hop|Trip-Hop & Downtempo|World|Soundtrack
After Bach: Rondo|Before the Flood|Boxer (Remastered)|City and Colour|Doug Scharin|Either/Or: Expanded Edition|Godspeed You! Black Emperor|Good Night & Good Morning|Greatest Hits|I Could Live in Hope|Iron & Wine|Living Room Wiim|Low|Metheny Mehldau Quartet|Mogwai Young Team|Mumford & Sons|Native Sense|Native Sense: The New Duets (1997)|Part II|Part1|Quartet (2007)|Reckoning - Deluxe Edition|Sigur Rós|Slow Pulp|Spoon 2003|Track 02|Vol. 2|Young Team - 2008 Remaster|Young Team Deluxe|…: Music From the Motion Picture|– Live in…|Record Store Day|A and B|A feat. B|Artist - Album|3. Artist - Album|Artist – Album (2024)|Best of|Reissue|& Angel Olsen
AirPlay|Airplay|Apps|Archive|Archive |ArchiveLMA|Assistant|Bliss Mixer|Content-Type|Dlna|Discogs|ETag|Enter|Escape|HTTP |Hi-res|Home Assistant|Internet Archive|KEXP|LBFForYou|LLHome|Listen Later|ListenBrainz|ListenBrainz Fresh Releases|Lyrion|Lyrion's Favorites|Music & Artist Information|Music Assistant|My Music|Ogg|Opus|PFRBnm|Pitchfork|Pitchfork Reviews|Qobuz|Qobuz, |Qobuz: |Spotify|TIDAL, |WavPack|WiiM|Wiim|Wikimedia Commons|Wikipedia|X-Shelves|X-Soundsquatch-PIN|Don't Stop the Music and LastMix|Don't Stop the Music, with LastMix|Soundsquatch|Sound|Soundsquatch |It|Come|Run|Smart|Normal|Limited|Lossy|Transfer|Original|Coloured|Live|Compilation|EP|Album|Band|Person|Group|Producer|Taper|Session player|Format|Dig|Five|Four and up|Double LP and more|Vinyl|CD quality|dB|hr |min|(Live)
600 15px Inter, system-ui, sans-serif|(prefers-reduced-motion: reduce)|EP, Box set (less |k-own""".replace("\n", "|").split("|"))
CODE = re.compile(r"^[a-z]+[A-Z]\w*$|^[\w-]+:[\w:]+$|^[a-z]+_[a-z_]+$|^\.|^#|[{}<>=]|\?\s|https?:|^\W*$")
# the literal is compared, looked up by, or a key: left alone
BEFORE = re.compile(r"(===|!==|==|!=|\bcase|indexOf\(|includes\(|\.test\(|startsWith\(|endsWith\(|split\(|replace\(|\.get\(|\.has\(|\.set\(|querySelector(All)?\(|getAttribute\(|setAttribute\(|classList\.\w+\(|on\(|has\(|store\.\w+\(|device\.\w+\(|lms\(|api\(|fetch\(|dataset\.\w+\s*=|\[)\s*$")
AFTER = re.compile(r"^\s*(:|\]|===|!==|==|!=|\)\s*\?)")


def main():
    path, apply = sys.argv[1], "--apply" in sys.argv
    s = open(path).read()
    w.template_parts(s)
    mb, me = s.index("/* match: begin"), s.index("/* match: end */")
    edits = []
    for a, b in w.STRINGS:
        if mb <= a < me or s[a] != '"':
            continue
        t = s[a + 1:b - 1]
        if t in KEEP or "\\" in t or CODE.search(t) or not re.search(r"[A-Za-z]{2,}", t):
            continue
        if " " not in t.strip() and not re.match(r"^[A-Z][a-z]+$", t):
            continue  # one lower-case word is a value, not a label
        if re.fullmatch(r"[a-z][a-z ]*", t) and len(t.split()) < 2:
            continue
        before, after = s[max(0, a - 40):a], s[b:b + 12]
        if BEFORE.search(before) or AFTER.match(after) or before.endswith("T("):
            continue
        line = s[:a].count("\n") + 1
        edits.append((a, b, t, line))
    for a, b, t, line in edits:
        print(f"{line}\t{t}")
    print(f"{len(edits)} to wrap", file=sys.stderr)
    if apply:
        for a, b, t, line in reversed(edits):
            s = s[:a] + "T(" + s[a:b] + ")" + s[b:]
        open(path, "w").write(s)


if __name__ == "__main__":
    main()
