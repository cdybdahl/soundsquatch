/* Soundsquatch: the iPad's music app. Lyrion plays and keeps the library; soundsquatch.py on sasquatch-server
   serves this page, passes Lyrion's JSON-RPC through (/jsonrpc.js) and keeps the artist profiles (/api/…).
   No framework and no build step: plain script that older Safari reads (no lookbehind, no Array.at, no replaceAll). */
"use strict";

/* ───────────────────────── basics ───────────────────────── */
const $ = (s, el) => (el || document).querySelector(s);
const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const norm = s => String(s || "").trim().toLowerCase().replace(/\s+/g, " ");
/* Its words in the house's language (Lyrion's, Settings › Basic): the server puts that language's table on the page
   (app/lang/xx.json, as window.SQ_LANG) before this script. A word is looked up by its English, so the English reads
   here as it always did; one with no translation stays English. {name} in a word is filled in from what's given.
   "Soundsquatch" and "the squatch" are names, never translated. */
const LANG = window.SQ_LANG || {}, LOCALE = LANG["_locale"] || undefined; // dates and numbers in that language too
function T(s, v) {
  const t = typeof LANG[s] === "string" && LANG[s] ? LANG[s] : s;
  return v ? t.replace(/\{(\w+)\}/g, (m, k) => v[k] != null ? v[k] : m) : t;
}
// a word for a count, as the language counts ("1 album", "2 albums"; Polish has more forms than two): the table gives
// each form by its plural category, {"one": "album", "other": "albums"}
const PLURAL = (() => { try { return new Intl.PluralRules(LOCALE); } catch (e) { return null; } })();
function plural(n, w) {
  const forms = LANG["#" + w];
  if (!forms) return +n === 1 ? w : w + "s";
  const cat = PLURAL ? PLURAL.select(+n) : (+n === 1 ? "one" : "other");
  return forms[cat] || forms.other || w;
}
const nn = (n, w) => `${(+n || 0).toLocaleString(LOCALE)} ${plural(n, w)}`; // "1 album", "1,627 albums"
/* match: begin. How titles and names are matched: the server's match.py, line for line (see the top of that file); the
   two must agree on every input, which tests/test_match.py checks in this engine. Nothing in here touches the page. */
const MATCH_SPELLED = { "ø": "o", "æ": "ae", "œ": "oe", "ß": "ss", "ł": "l", "đ": "d", "ð": "d", "þ": "th", "ı": "i", "ς": "σ" };
const MATCH_SAME_WORD = { volume: "vol", part: "pt" };
const MATCH_ASIDES = /[(\[].*?[)\]]/g;
// what counts in a key: a-z, 0-9 and letters beyond ASCII; not punctuation, symbols, emoji (match.py's keep)
const keepC = c => {
  const n = c.charCodeAt(0);
  if (n < 128) return (n >= 97 && n <= 122) || (n >= 48 && n <= 57);
  return !(n < 0xC0 || n === 0xD7 || n === 0xF7 || (n >= 0x2000 && n <= 0x2BFF) || (n >= 0x2E00 && n <= 0x2E7F) || (n >= 0x3000 && n <= 0x303F)
    || (n >= 0xD800 && n <= 0xF8FF) || (n >= 0xFE10 && n <= 0xFE6F) || n >= 0xFF00);
};
// lower case, accents off, the unaccented letters spelled out (ø→o, æ→ae, ß→ss), compatibility forms made plain
const fold = s => { s = String(s == null ? "" : s); if (!/[^\x00-\x7f]/.test(s)) return s.toLowerCase(); // nothing to decompose or spell out
  s = (s.normalize ? s.normalize("NFKD") : s).toLowerCase();
  s = s.replace(/[\u0300-\u036f\u1ab0-\u1aff\u1dc0-\u1dff\u20d0-\u20ff\ufe20-\ufe2f]/g, "").replace(/[øæœßłđðþıς]/g, c => MATCH_SPELLED[c]);
  return s.normalize ? s.normalize("NFC") : s; }; // put back together: Korean is syllables, not their parts
const squash = s => { if (!/[^\x00-\x7f]/.test(s)) return s.replace(/[^a-z0-9]/g, ""); let o = ""; for (let i = 0; i < s.length; i++) if (keepC(s[i])) o += s[i]; return o; };
const matchWords = s => { if (!/[^\x00-\x7f]/.test(s)) return s.match(/[a-z0-9]+/g) || []; const out = []; let w = ""; for (let i = 0; i < s.length; i++) { if (keepC(s[i])) w += s[i]; else if (w) { out.push(w); w = ""; } } if (w) out.push(w); return out; };
const sameWords = ws => ws.map(w => { const m = /^(volume|part)(\d+)$/.exec(w); return m ? MATCH_SAME_WORD[m[1]] + m[2] : MATCH_SAME_WORD.hasOwnProperty(w) ? MATCH_SAME_WORD[w] : w; }).join(""); // "Part1" too
// a title as records are matched: folded, no (asides) unless that's all it is, "&" as "and", Volume/Vol. and Part/Pt. alike
const plain = s => { const t = fold(s).replace(/&/g, " and "); return sameWords(matchWords(t.replace(MATCH_ASIDES, ""))) || sameWords(matchWords(t)) // "(together)": all asides, so the asides it is
  || t.replace(/[ \t\n\r\f\v\u00a0\u3000"'\u201c\u201d\u2018\u2019`\u00b4]/g, ""); }; // nothing but punctuation ("!"): the punctuation, less spaces and quotes
// an album's stored key ("artist|album"; genres, credits, marks): folded, no asides, "&" as "and", only what counts
const copiesKey = (artist, album) => { const s = fold(artist + "|" + album).replace(/&/g, "and").replace(MATCH_ASIDES, ""); if (!/[^\x00-\x7f]/.test(s)) return s.replace(/[^a-z0-9|]/g, ""); let o = ""; for (let i = 0; i < s.length; i++) if (s[i] === "|" || keepC(s[i])) o += s[i]; return o; };
// a song's title as its mark is stored
const trackWord = s => squash(fold(s).replace(MATCH_ASIDES, ""));
// an artist's name however it's punctuated or accented ("Sigur Rós" is Sigur Ros)
const loose = s => squash(fold(s).replace(/&/g, "and"));
// Editions (match.py's bare and is_edition): a record whatever its edition. Spaces are named, as Python's \s is narrower
const MATCH_SP = "[ \\t\\n\\r\\f\\v]";
const EDITION_ALWAYS = "(?:super" + MATCH_SP + "+)?deluxe|remaster(?:ed)?|reissue|hi-?res|(?:collector['\u2019]?s|special|legacy|expanded|definitive|anniversary)"
  + MATCH_SP + "+edition|[0-9]{1,3}(?:st|nd|rd|th)" + MATCH_SP + "+anniversary"; // wherever they end a title
const EDITION_AFTER = EDITION_ALWAYS + "|expanded|anniversary|definitive|bonus|collector['\u2019]?s|special|legacy|edition|version"; // only after a dash, colon or slash
const EDITION_RULES = [
  "^(.+?)" + MATCH_SP + "+[-\u2013\u2014]" + MATCH_SP + "+[^-\u2013\u2014]*?\\b(?:" + EDITION_AFTER + ")\\b.*$", // "Young Team - 2008 Remaster"
  "^(.+?)" + MATCH_SP + "*[:/]" + MATCH_SP + "*(?:the" + MATCH_SP + "+)?(?:[0-9]{2,4}" + MATCH_SP + "+)?(?:" + EDITION_AFTER + ")\\b.*$", // "Either/Or: Expanded Edition"
  "^(.+?)" + MATCH_SP + "+(?:the" + MATCH_SP + "+)?(?:[0-9]{2,4}" + MATCH_SP + "+)?(?:" + EDITION_ALWAYS + ")\\b.*$"].map(p => new RegExp(p, "i")); // "Young Team Deluxe"
const EDITION_ANY = new RegExp("\\b(?:" + EDITION_AFTER + ")\\b", "i");
const MATCH_SPACES = new RegExp(MATCH_SP + "+", "g"), MATCH_ENDS = new RegExp("^" + MATCH_SP + "+|" + MATCH_SP + "+$", "g");
const mtrim = s => s.replace(MATCH_ENDS, "");
// a title without its edition and its (asides): "Reckoning - Deluxe Edition" and "Boxer (Remastered)" are Reckoning and Boxer
const bare = title => { const raw = title == null ? "" : String(title), t = mtrim(raw.replace(MATCH_ASIDES, "").replace(MATCH_SPACES, " ")); if (!t) return raw; // all asides: as it is
  for (let i = 0; i < EDITION_RULES.length; i++) { const m = EDITION_RULES[i].exec(t); if (m && mtrim(m[1])) return mtrim(m[1]); } return t; };
const isEdition = title => EDITION_ANY.test(title == null ? "" : String(title));
// Credits (match.py's credit_*): "A feat. B" is A's; "A & B", "A, B", "A and B" A's only when A is known (an artist on
// the shelves): "City and Colour", "Iron & Wine" and "Mumford & Sons" stay whole
const FEATURING = new RegExp(MATCH_SP + "+(?:feat\\.?|ft\\.?|featuring)" + MATCH_SP + "+", "i");
const TOGETHER = new RegExp(MATCH_SP + "+(?:with|&|and|x|vs\\.?|\\+)" + MATCH_SP + "+|" + MATCH_SP + "*[,;/]" + MATCH_SP + "*", "i");
const creditLead = s => { s = mtrim(s == null ? "" : String(s)); return mtrim(s.split(FEATURING)[0]) || s; };
const creditParts = s => { s = mtrim(s == null ? "" : String(s)); return s.split(FEATURING).join(", ").split(TOGETHER).map(mtrim).filter(Boolean); };
const creditArtist = (s, known) => { s = mtrim(s == null ? "" : String(s)); if (!s || known(s)) return s; const lead = creditLead(s); if (known(lead)) return lead;
  const first = mtrim(lead.split(TOGETHER)[0]); return first && first !== lead && known(first) ? first : lead; };
// Records on an artist's page: whether the service's record is one on the shelves (discItems): "Mogwai Young Team" is Young Team
const recordKey = (title, who) => { const k = plain(bare(title)), w = plain(who); return w && k.length > w.length + 3 && k.indexOf(w) === 0 ? k.slice(w.length) : k; };
// the shelves' "Native Sense" is the service's "Native Sense: The New Duets (1997)": a subtitle the tags left off (not a "Vol. 2" or "Part II")
const subtitleKey = (title, who) => { const m = String(title).match(/^(.{5,}?)\s*(?:[:(\[]|\s[-\u2013\u2014]\s)\s*(.*)$/); return m && !/\b(vol|volume|part|pt|disc|cd|book|chapter|act|[ivx]+|\d{1,2})\b/i.test(m[2]) ? recordKey(m[1], who) : "\u0000"; };
// the shelves' "Metheny Mehldau Quartet" (by Pat Metheny, Brad Mehldau) is the service's "Quartet (2007)": a title led by its own artists' names
const leadKey = (title, artists, who) => { const names = new Set(matchWords(fold(artists + " " + who))), w = matchWords(fold(title).replace(MATCH_ASIDES, ""));
  let i = 0; while (i < w.length - 1 && names.has(w[i])) i++; const k = plain(w.slice(i).join(" ")); return i && !names.has(w[i]) && k.length > 3 ? k : ""; };
// MusicBrainz's "Side Eye NYC V1.IV" is the service's "Side-Eye NYC (V1.IV)": the same words, one with brackets round some.
// The title's bracketed words kept (the brackets dropped), then as recordKey: an edition in them still goes ("(2011 Remaster)")
const wholeKey = (title, who) => recordKey(String(title || "").replace(/[()\[\]]/g, " "), who);
const shelfKeys = (title, artists, who) => [recordKey(title, who), wholeKey(title, who), leadKey(title, artists || "", who)].filter(Boolean);
const singleGroup = g => /\b(ep|single)/i.test(g || ""); // the service's sections: "Singles", "EPs"
// a subtitle folds only an album ("After Bach: Rondo", a single, isn't After Bach)
const serviceOwned = (seen, title, group, who) => seen.has(recordKey(title, who)) || seen.has(wholeKey(title, who)) || (!singleGroup(group) && seen.has(subtitleKey(title, who)));
// a title in another script altogether, its (asides) aside (Thai, Korean, Cyrillic…; not just accents, and not punctuation alone)
const otherScript = t => { const k = squash(fold(t).replace(MATCH_ASIDES, "")); return /[^\x00-\x7f]/.test(k) && !/[a-z]/.test(k); }; // letters beyond ASCII, and no Latin ones
// MusicBrainz's record of an album (its release group, with the date it first came out), by title
const rgOf = (title, rgs, year) => { // the same title; else one the beginning of the other ("Before the Flood" / "…: Music From the Motion Picture")
  const pick = rgs && rgs.picks && rgs.picks[plain(title)]; // the house's "Not this record?": that record, or none
  if (pick != null) return pick ? rgs.find(r => r.id === pick) : undefined;
  const t = plain(title), y = +year || 0, all = (rgs || []).filter(r => !y || !(+String(r.date || "").slice(0, 4) > y + 1)); // never a record that came out after the copy's own year
  const same = all.filter(r => plain(r.title) === t);
  if (same.length > 1) { // two of the name (Miles Davis's "Dig": the 1956 album and a 1975 compilation): the year's, else the plain album, else the first
    const yr = r => +String(r.date || "").slice(0, 4) || 9999;
    return same.find(r => y && yr(r) === y) || same.slice().sort((a, b) => (a.extra || []).length - (b.extra || []).length || yr(a) - yr(b))[0];
  }
  return same[0] || all.find(r => { const g = plain(r.title); return g.length > 3 && t.length > 3 && (t.indexOf(g) === 0 || g.indexOf(t) === 0); });
};
const firstYear = (title, rgs, year) => { const g = rgOf(title, rgs, year); return (g && +String(g.date || "").slice(0, 4)) || 0; };
// What kind of record (an artist page's Albums, EPs & singles, Live & sessions, Compilations), in this order:
//   1. the house's own tag (Lyrion's release type): an EP tagged an EP; an untagged record or one tagged an album goes on
//   2. MusicBrainz, when it knows this very record (rgOf): its Live and Compilation say so ("I Could Live in Hope" is no
//      live album); its EP or single only for a record with no tag (a house filing EPs with its albums keeps them there)
//   3. the streaming service's section for its own records ("Singles", "EPs"), when MusicBrainz has only a record whose
//      title begins the same ("After Bach: Rondo" is no After Bach)
//   4. the title: "Live at…", "(Live)", "Sessions", a date; "Greatest Hits", "Best of"; "EP"
// tag: "", "album", "ep", "comp", "live"; rg: MusicBrainz's group (rgOf); exact: its title is this one's; section: the service's
const recordKind = o => {
  const tag = o.tag || "", title = o.title || "", sec = o.section || "";
  if (tag && tag !== "album") return tag;
  const named = /live/i.test(sec) ? "live" : /compil/i.test(sec) ? "comp" : singleGroup(sec) ? "ep" : "";
  if (o.rg && (o.exact || !named)) { const extra = o.rg.extra || [];
    return extra.indexOf("Live") >= 0 ? "live" : extra.indexOf("Compilation") >= 0 ? "comp" : !tag && /^(ep|single)$/i.test(o.rg.type || "") ? "ep" : "album"; }
  if (named) return named;
  if (/^\d{4}-\d\d-\d\d|^live\b|[(\[\u2013-]\s*live\b|\bsessions?\b|\bpeel\b/i.test(title)) return "live"; // "Live at…", "– Live in…", "(Live)": not "I Could Live in Hope"
  if (/\b(best of|greatest hits|anthology|collection|singles|rarities|b-sides|early years)\b/i.test(title)) return "comp";
  if (!tag && /\b(ep|single)\b/i.test(title)) return "ep";
  return "album";
};
/* match: end */
// this device's own settings (room, sorts, filters); under the old "dvs-" names until first saved again
// where Soundsquatch is: "/" on its own port; inside Home Assistant (its sidebar, through ingress) a path of Home
// Assistant's, "/api/hassio_ingress/…/". Every address of the app's own ("/api/…", "/img?…", "/cover/…") goes under it
const BASE = location.pathname.replace(/[^\/]*$/, "") || "/";
const R = u => typeof u === "string" && BASE !== "/" && u.charAt(0) === "/" && u.charAt(1) !== "/" && u.indexOf(BASE) !== 0 ? BASE + u.slice(1) : u;
(function () {
  const f = window.fetch; if (f) window.fetch = (u, o) => f.call(window, R(u), o);
  const ES = window.EventSource; if (ES) { window.EventSource = function (u, o) { return new ES(R(u), o); }; window.EventSource.prototype = ES.prototype; }
})();
const store = { get(k, d) { try { let v = localStorage.getItem(k); if (v == null) v = localStorage.getItem(k.replace(/^sq-/, "dvs-")); return v == null ? d : JSON.parse(v); } catch (e) { return d; } }, set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} } };
// a room as the house's settings have it: its own name (else Lyrion's), and whether its volume is set on the device itself
// (a WiiM kept at full, an amplifier's input): no volume slider there
const houseRoom = id => (A.cfg && A.cfg.rooms && A.cfg.rooms[id]) || {};
const fixedVolume = id => !!houseRoom(id).fixed || (!!id && id === device.get("here-id", "")); // this device: its own volume

const ICONS = {
  compass: '<circle cx="12" cy="12" r="9"/><path d="M15.5 8.5l-2 5-5 2 2-5z"/>',
  mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21M8.5 21h7"/>',
  book: '<path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v15H6.5A2.5 2.5 0 0 0 4 20.5zM4 20.5A2.5 2.5 0 0 0 6.5 23H20v-5"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  power: '<path d="M12 3v8"/><path d="M6.3 6.6a8 8 0 1 0 11.4 0"/>',
  moon: '<path d="M20 14.5A8.5 8.5 0 0 1 9.5 4a8.5 8.5 0 1 0 10.5 10.5z"/>',
  apps: '<rect x="4" y="4" width="7" height="7" rx="2"/><rect x="13" y="4" width="7" height="7" rx="2"/><rect x="4" y="13" width="7" height="7" rx="2"/><circle cx="16.5" cy="16.5" r="3.5"/>',
  grid: '<rect x="4" y="4" width="7" height="7" rx="1"/><rect x="13" y="4" width="7" height="7" rx="1"/><rect x="4" y="13" width="7" height="7" rx="1"/><rect x="13" y="13" width="7" height="7" rx="1"/>',
  person: '<circle cx="12" cy="8" r="4"/><path d="M4 21c1.5-4 4.5-6 8-6s6.5 2 8 6"/>',
  tag: '<path d="M3 12V4h8l10 10-8 8z"/><circle cx="7.5" cy="8" r="1.3"/>',
  ticket: '<path d="M4 7.5A1.5 1.5 0 0 1 5.5 6h13A1.5 1.5 0 0 1 20 7.5V10a2 2 0 0 0 0 4v2.5a1.5 1.5 0 0 1-1.5 1.5h-13A1.5 1.5 0 0 1 4 16.5V14a2 2 0 0 0 0-4z"/><path d="M14.5 6v2.2M14.5 10.9v2.2M14.5 15.8V18"/>',
  tower: '<path d="M12 11v10M8.5 21L12 11l3.5 10M9.7 17h4.6"/><circle cx="12" cy="8.5" r="1.6"/><path d="M8.9 5.4a4.4 4.4 0 0 0 0 6.2M15.1 5.4a4.4 4.4 0 0 1 0 6.2M6.2 2.8a8.2 8.2 0 0 0 0 11.4M17.8 2.8a8.2 8.2 0 0 1 0 11.4"/>',
  radio_plus: '<circle cx="10" cy="13" r="1.8"/><path d="M7 10a4.3 4.3 0 0 0 0 6M13 10a4.3 4.3 0 0 1 0 6M4.4 7.4a8 8 0 0 0 0 11.2M15.6 7.4a8 8 0 0 1 0 11.2M19.5 2.5v6M16.5 5.5h6"/>',
  edit: '<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13.5 6.5l4 4"/>',
  search: '<circle cx="11" cy="11" r="6.5"/><path d="M16 16l5 5"/>',
  play: '<path d="M7 4.5v15l13-7.5z" fill="currentColor" stroke="none"/>',
  pause: '<rect x="6" y="4.5" width="4" height="15" rx="1" fill="currentColor" stroke="none"/><rect x="14" y="4.5" width="4" height="15" rx="1" fill="currentColor" stroke="none"/>',
  next: '<path d="M5 5v14l10-7z" fill="currentColor" stroke="none"/><path d="M18 5v14"/>',
  prev: '<path d="M19 5v14L9 12z" fill="currentColor" stroke="none"/><path d="M6 5v14"/>',
  queue: '<path d="M4 6h12M4 11h12M4 16h7M17 14v6M14 17h6"/>',
  next_up: '<path d="M4 6h16M4 11h10M15 15l4 3-4 3"/><path d="M4 16h7"/>',
  shuffle: '<path d="M4 7h3c5 0 5 10 10 10h3M4 17h3c2 0 3-1.5 4-3M14 9.5c1-1.5 2-2.5 3-2.5h3M18 4l3 3-3 3M18 14l3 3-3 3"/>',
  heart: '<path d="M12 20s-7-4.4-7-10a4 4 0 0 1 7-2.5A4 4 0 0 1 19 10c0 5.6-7 10-7 10z"/>',
  headphones: '<path d="M4 15v-3a8 8 0 0 1 16 0v3"/><rect x="3" y="14" width="4" height="6" rx="1.5"/><rect x="17" y="14" width="4" height="6" rx="1.5"/>',
  speaker: '<rect x="6" y="3" width="12" height="18" rx="2"/><circle cx="12" cy="14" r="3.2"/><circle cx="12" cy="7" r="1"/>',
  down: '<path d="M6 9l6 6 6-6"/>',
  up: '<path d="M6 15l6-6 6 6"/>',
  back: '<path d="M15 5l-7 7 7 7"/>',
  close: '<path d="M6 6l12 12M18 6L6 18"/>',
  dice: '<rect x="4" y="4" width="16" height="16" rx="3"/><circle cx="9" cy="9" r="1.2" fill="currentColor"/><circle cx="15" cy="15" r="1.2" fill="currentColor"/><circle cx="15" cy="9" r="1.2" fill="currentColor"/><circle cx="9" cy="15" r="1.2" fill="currentColor"/>',
  vol: '<path d="M4 9h4l5-4v14l-5-4H4z"/><path d="M16 9c1.5 1.5 1.5 4.5 0 6"/>',
  mixer: '<path d="M6 4v6M6 14v6M12 4v2M12 10v10M18 4v10M18 18v2"/><path d="M4 12h4M10 8h4M16 16h4"/>',
  disc: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="2.5"/>',
  heart_on: '<path d="M12 20s-7-4.4-7-10a4 4 0 0 1 7-2.5A4 4 0 0 1 19 10c0 5.6-7 10-7 10z" fill="currentColor"/>',
  squatch: '<path d="M13.4 1.8L15 2.8 15.7 4.6 15.3 6.2 16.4 7.6 16.8 10.6 16.2 13.2 17.6 16.6 17.7 20.4 19.4 21.2 19.4 22.2 15.8 22.2 15.9 17.4 13.8 15.2 12.2 18.2 10.2 21.2 11.4 22.2 7.8 22.2 8.4 20.6 9.6 17.4 9.8 13.6 9.4 11.6 7.6 14.2 6.4 14.6 6.2 13.6 7.2 11.2 8.6 7.6 10.2 4.8 11.6 2.6Z" stroke-width="1.4"/>',
  squatch_on: '<path d="M13.4 1.8L15 2.8 15.7 4.6 15.3 6.2 16.4 7.6 16.8 10.6 16.2 13.2 17.6 16.6 17.7 20.4 19.4 21.2 19.4 22.2 15.8 22.2 15.9 17.4 13.8 15.2 12.2 18.2 10.2 21.2 11.4 22.2 7.8 22.2 8.4 20.6 9.6 17.4 9.8 13.6 9.4 11.6 7.6 14.2 6.4 14.6 6.2 13.6 7.2 11.2 8.6 7.6 10.2 4.8 11.6 2.6Z" fill="currentColor" stroke-width="1"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  chev: '<path d="M9.5 5.5l6.5 6.5-6.5 6.5"/>',
  star: '<path d="M12 3.6l2.6 5.3 5.8.8-4.2 4.1 1 5.8L12 16.9l-5.2 2.7 1-5.8-4.2-4.1 5.8-.8z"/>',
  star_on: '<path d="M12 3.6l2.6 5.3 5.8.8-4.2 4.1 1 5.8L12 16.9l-5.2 2.7 1-5.8-4.2-4.1 5.8-.8z" fill="currentColor"/>',
  repeat: '<path d="M4 11V9a3 3 0 0 1 3-3h12M16 3l3 3-3 3M20 13v2a3 3 0 0 1-3 3H5M8 21l-3-3 3-3"/>',
  more: '<circle cx="5" cy="12" r="1.5" fill="currentColor"/><circle cx="12" cy="12" r="1.5" fill="currentColor"/><circle cx="19" cy="12" r="1.5" fill="currentColor"/>',
  radio: '<circle cx="12" cy="12" r="2"/><path d="M8.5 8.5a5 5 0 0 0 0 7M15.5 8.5a5 5 0 0 1 0 7M5.6 5.6a9 9 0 0 0 0 12.8M18.4 5.6a9 9 0 0 1 0 12.8"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  grip: '<path d="M9 6h.01M9 12h.01M9 18h.01M15 6h.01M15 12h.01M15 18h.01" stroke-width="3.2"/>',
  trash: '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12M9 7V4h6v3"/>',
  share: '<path d="M12 3v12M8 7l4-4 4 4"/><path d="M6 11H5a1 1 0 0 0-1 1v8a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-8a1 1 0 0 0-1-1h-1"/>',
  move: '<path d="M3 12h13M11 6l6 6-6 6"/><path d="M21 4v16"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M2 12h3M19 12h3M4.9 19.1L7 17M17 7l2.1-2.1"/>',
  ban: '<circle cx="12" cy="12" r="9"/><path d="M5.6 5.6l12.8 12.8"/>',
  list: '<path d="M8 6h12M8 12h12M8 18h12"/><circle cx="4" cy="6" r="1" fill="currentColor"/><circle cx="4" cy="12" r="1" fill="currentColor"/><circle cx="4" cy="18" r="1" fill="currentColor"/>',
  link: '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>'

};
const icon = n => `<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">${ICONS[n] || ""}</svg>`;

// where testers tell us: the Soundsquatch thread on the Lyrion forums
const FORUM = "https://forums.lyrion.org/forum/user-forums/3rd-party-software/1842759-announce-soundsquatch-beta-a-magazine-style-interface-for-all-your-music";

// the house's settings (/api/settings) and this device's own (localStorage, sq-dev-*)
// what this Lyrion has (the server asks it): a feature whose plugin is missing is off, whatever the setting
// the streaming service Lyrion has a plugin for, by its name (Qobuz, TIDAL)
const streams = () => !!(A.cfg ? A.cfg.service : true); // a streaming service, signed in (assumed until the app knows)
// what leans on MusicBrainz anew (labels, a person's bands and trail, people in search, choosing who an artist is):
// only where the server says so, until MusicBrainz and Soundsquatch agree on how much it asks
const mbx = () => !!(A.cfg && A.cfg.mb_extras);
const SVC = () => (A.cfg && A.cfg.service && A.cfg.service.label) || "Qobuz";
const has = k => !A.cfg || !A.cfg.have || A.cfg.have[k] !== false;
const NEEDS = { archive: "archive", stations: "radio" };
// what a Music Assistant house can't have: changing its files (Soundsquatch finds them through Lyrion), the turntable's
// captures filed into Lyrion's folders, the Internet Archive (a Lyrion plugin)
const MA_NOT = ["write_files", "turntable_capture", "prefer_captured", "capture_level"];
const on = (group, k) => !(group === "features" && A.cfg && A.cfg.backend === "ma" && MA_NOT.indexOf(k) >= 0)
  && (group !== "features" || !NEEDS[k] || has(NEEDS[k])) && (!A.cfg || !A.cfg[group] || A.cfg[group][k] !== false);
const device = { get: (k, d) => store.get("sq-dev-" + k, d), set: (k, v) => store.set("sq-dev-" + k, v) };
const A = { cfg: null, marks: { album: {}, track: {}, artist: {} }, npTab: "next", albums: [], byId: new Map(), artists: [], byArtist: new Map(), artistInfo: new Map(), genres: [], rooms: [], room: store.get("sq-room", ""),
  st: null, stAt: 0, curKey: "\u0000", profiles: new Map(), views: new Map(), home: null, homeAt: 0 };
// the room this screen plays in, once begin() has chosen it, and the first word of what it's playing: a page drawn
// sooner waits for them (the plugins' Discover shelves are asked as that room; Kindred spirits needs what's playing),
// never more than a few seconds
A.roomKnown = new Promise(r => { A.roomIs = r; });
A.stKnown = new Promise(r => { A.stIs = r; });
const roomSoon = () => Promise.race([A.roomKnown, new Promise(r => setTimeout(r, 10000))]);
const stSoon = () => Promise.race([A.stKnown, new Promise(r => setTimeout(r, 10000))]);

/* What the first page was drawn from, kept on this device: the next time it opens, the page is drawn at once from it,
   and the house's answers (asked for by index.html at the same moment) put it right when they come, redrawn only when
   something changed. A slow phone, or one whose Wi-Fi is still waking, shows the shelves without waiting. The day's
   front page and cover stories only on the same day. */
const SNAP_PATHS = ["/api/settings", "/api/library", "/api/physical", "/api/marks", "/api/focuses", "/api/found", "/api/stations", "/api/missing", "/api/archive/favorites", "/api/home", "/api/cover", "/api/explored"];
const SNAP_DAILY = ["/api/home", "/api/cover"];
const today = () => new Date().toDateString();
function snapRead(path) {
  try { const o = JSON.parse(localStorage.getItem("sq-snap:" + path) || "null"); return o && (SNAP_DAILY.indexOf(path) < 0 || o.day === today()) ? o : null; } catch (e) { return null; }
}
function snapWrite(path, text, tag) {
  try { localStorage.setItem("sq-snap:" + path, JSON.stringify({ text: text, tag: tag || "", day: today() })); } catch (e) {} // full, or a private window: the next open waits for the house
}
const snapReply = o => new Response(o.text, { status: 200, headers: o.tag ? { ETag: o.tag } : {} });
let snapFirst = true, snapStale = [], snapTimer = 0; // drawn from the device's copy only on the first page; what differed
// a reply index.html asked for before the script was read, taken up once (never a second time: it would be stale);
// on a first page drawn from the device's copy, that copy now, and the house's answer kept for next time
function early(path) {
  const e = window.SQ_EARLY, got = e && e[path];
  if (!got) return null;
  delete e[path];
  const net = got.catch(() => fetch(path)), kept = SNAP_PATHS.indexOf(path) >= 0 && snapFirst ? snapRead(path) : null;
  const keep = r => { if (r.ok && SNAP_PATHS.indexOf(path) >= 0) r.clone().text().then(t => { if (kept && t === kept.text) return; snapWrite(path, t, r.headers.get("ETag")); if (kept) houseSays(path, t); }).catch(() => {}); return r; };
  if (!kept) return net.then(keep);
  net.then(keep).catch(() => { if (path === "/api/library") toast(T("The house isn't answering: this is your library as it was")); });
  return Promise.resolve(snapReply(kept));
}
// the house answered differently from the device's copy: its settings taken quietly (they carry the turntable's last
// sound), anything else read again and the page drawn again, once the first page is up
function houseSays(path, text) {
  if (path === "/api/settings") { // its tabs follow (Radio, History, Podcasts switched since this copy was kept)
    try { A.cfg = JSON.parse(text); } catch (e) {}
    (A.ready || Promise.resolve()).then(applyHouse).catch(() => {});
    return;
  }
  snapStale.push(path);
  clearTimeout(snapTimer);
  snapTimer = setTimeout(() => { (A.ready || Promise.resolve()).then(redrawFromHouse); }, 400);
}
function redrawFromHouse() {
  if (!snapStale.length) return;
  snapStale = [];
  Promise.all([loadLibrary(), loadPhysical(), loadMarks(), loadFocuses(), loadFound(), loadLinks(), loadBans(), loadArchive(), loadStations().catch(() => null), loadMissing()]).then(() => {
    A.views.forEach(v => v.el.remove()); A.views.clear(); current = null;
    const sc = main().scrollTop; route(); main().scrollTop = sc;
  }).catch(() => {});
}
function api(path, body, again) {
  const headers = { "Content-Type": "application/json" }, pin = store.get("sq-pin", "");
  if (pin) headers["X-Soundsquatch-PIN"] = pin;
  const opts = body ? { method: "POST", headers: headers, body: JSON.stringify(body) } : {};
  return ((!body && !again && early(path)) || fetch(path, opts)).then(r => {
    if (r.status === 403 && body) return askPin(again).then(() => api(path, body, true)); // the house's PIN, asked once on this device
    if (r.status === 503 && !body && (again || 0) < 6) return new Promise(ok => setTimeout(ok, 3000)).then(() => api(path, body, (again || 0) + 1)); // the server just started: asked again shortly
    if (!r.ok) throw new Error("HTTP " + r.status); putBackSeen(r); return r.json(); });
}
function askPin(wrong) {
  return new Promise((ok, no) => {
    openSheet(`<div class="kicker">${T("This house has a PIN")}</div><h3>${wrong ? T("That isn't it") : T("The PIN, please")}</h3>
      <div class="seed-add"><input id="pin-in" type="password" inputmode="numeric" maxlength="20" autocomplete="off"><button class="btn" id="pin-go">${T("OK")}</button></div>
      <p class="plan-note">${T("Settings and changes to music files ask for it. This device remembers it.")}</p>
      <div class="acts col"><button class="btn ghost" id="pin-no">${T("Not now")}</button></div>`);
    const go = () => { store.set("sq-pin", $("#pin-in").value.trim()); closeSheet(); ok(); };
    $("#pin-go").addEventListener("click", go);
    $("#pin-in").addEventListener("keydown", e => { if (e.key === "Enter") go(); });
    $("#pin-no").addEventListener("click", () => { closeSheet(); no(new Error(T("no PIN"))); });
    $("#pin-in").focus();
  });
}
// ms: how long to wait before giving up (a phone's Wi-Fi can drop a request so it never answers nor fails)
function lms(player, cmd, ms) {
  if (A.hereAudio && player && player === device.get("here-id", "")) {
    if (hereSkip(cmd)) return Promise.resolve({}); // given with a fresh stream: heard at once, not after the buffer
    hereCutAt(cmd);
  }
  const ac = ms && window.AbortController ? new AbortController() : null, t = ac ? setTimeout(() => ac.abort(), ms) : 0;
  const opts = { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id: 1, method: "slim.request", params: [player, cmd] }) };
  if (ac) opts.signal = ac.signal;
  return fetch("/jsonrpc.js", opts)
    .then(r => {
      if (!r.ok) return r.json().catch(() => ({})).then(j => { const e = new Error("HTTP " + r.status); e.lyrion = true; e.said = j.said || ""; e.refused = !!j.refused; throw e; });
      shelvesTag(r.headers.get("X-Shelves")); putBackSeen(r); return r.json();
    }).then(j => j.result || {})
    .then(v => { clearTimeout(t); return v; }, e => { clearTimeout(t); throw e; });
}
// a command the music server didn't carry out, said so: its own reason when it gave one (Music Assistant: a room it can't
// group with this one), else that it didn't answer. Never the toast for having done it.
function noAnswer(e) { toast(e && e.refused && e.said ? T("{server} couldn't do that: {why}", { server: SERVER(), why: e.said }) : T("{server} didn't answer", { server: SERVER() })); }
// covers and pictures come from the server's own cache, at the sizes it keeps (soundsquatch.py COVER_SIZES, PICTURE_WIDTHS)
const COVER_SIZES = [150, 300, 600, 800], PICTURE_WIDTHS = [160, 320, 640, 1600];
const snap = (sizes, s) => sizes.filter(x => x >= s)[0] || sizes[sizes.length - 1];
// an album with no cover of its own: a plain dark square where its picture would be (never a broken image)
const NO_COVER = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 1 1'%3E%3Crect width='1' height='1' fill='%23221e1b'/%3E%3C/svg%3E";
const cover = (art, s) => !art ? NO_COVER : /^https?:/.test(art) ? pic(art, s || 300) : R(`/cover/${art}/${snap(COVER_SIZES, s || 300)}.jpg`); // a joining album's is its service's
// A cover or picture that fails (the server restarting under a page as it loads: Traefik's 502s, 2026-12-04) asks again
// after 2, 5 and 10 s, then gives up: a cover for the plain dark square, never a broken image. Images with their own
// onerror (an artist's letter, a picture that goes) keep their own way.
document.addEventListener("error", e => {
  const img = e.target;
  if (!img || img.tagName !== "IMG" || img.hasAttribute("onerror")) return;
  const src = (img.getAttribute("src") || "").replace(/[?&]r=\d+$/, "");
  if (!/\/cover\/|\/img\?/.test(src)) return;
  const n = +(img.dataset.retry || 0);
  if (n >= 3) { img.src = NO_COVER; return; } // a service's cover that never came too (Lettuce's "No" on the wall, 2026-12-30)
  img.dataset.retry = n + 1;
  setTimeout(() => { img.src = src + (src.indexOf("?") < 0 ? "?" : "&") + "r=" + (n + 1); }, [2000, 5000, 10000][n]);
}, true);
const pic = (u, w) => !u ? "" : R(u.charAt(0) === "/" ? u : "/img?u=" + encodeURIComponent(u) + (w ? "&w=" + snap(PICTURE_WIDTHS, w) : ""));
const artistHref = n => "#/artist/" + encodeURIComponent(shelfName(n)); // the shelves' spelling of a name, where they have it
// an album just added and still joining the shelves (the server's negative id) opens from its service until Lyrion has it
const albumHref = id => { const a = +id < 0 && A.byId && A.byId.get(+id); return a ? awayHref(a[2], a[1], a[4]) : "#/album/" + id; };
// a record off the shelves has a page too (from Qobuz), opened the same way wherever it's shown; the cover rides along to draw it at once
// a cover off the shelves (Listen later, the service's records): Spin it, and beside it the queue's button as on every
// album card (Chad, 2026-12-21: Good At Falling, on Listen later, had only Spin it)
const awayChip = (artist, album, cover) => { const v = esc(JSON.stringify([artist || "", album || "", cover || ""]));
  return `<button class="chip" data-act="awayChip" data-v="${v}" aria-label="${T("Spin it")}">${icon("play")}</button><button class="chip chip-add" data-act="awayAddTo" data-v="${v}" aria-label="${T("Add to…")}">${icon("queue")}</button>`; };
const awayHref = (artist, album, cover) => "#/away/" + encodeURIComponent(JSON.stringify([artist || "", album || "", cover || ""]));
const roomName = id => houseRoom(id).name || ((A.rooms.find(r => r.playerid === id) || {}).name) || (id && id === device.get("here-id", "") ? hereName() : T("a room")); // this device as a room: its own name before the rooms' list has it
const mmss = s => { s = Math.max(0, Math.round(s || 0)); return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0"); };
const paras = t => String(t || "").replace(/\r/g, "").replace(/&copy;?/g, "\u00a9").split(/\n\s*\n|\n/).map(p => p.trim()).filter(Boolean);
// paragraphs as a story prints them: a heading (the server marks Wikipedia's with §) set as one, a drop cap on the first
const prose = (list, ctx) => list.map(p => p.indexOf("\u00a7 ") === 0 ? `<h4 class="sub">${esc(p.slice(2))}</h4>` : `<p>${linked(p, ctx)}</p>`).join("");
// the first few paragraphs, the rest behind "Continue reading"
function folded(list, n, ctx) {
  while (n > 1 && n < list.length && String(list[n - 1]).indexOf("\u00a7 ") === 0) n--; // never end the shown part on a heading
  return dropcap(list.slice(0, n), ctx) + (list.length > n ? `<div class="rest" hidden>${prose(list.slice(n), ctx)}</div><button class="more-story" data-act="unfold">${T("Continue reading")}</button>` : "");
}
/* names in a story linked to the shelves: every artist on them, and (in a story about an artist or one of their
   records) that artist's own albums; each once a paragraph, the story's own artist never. A one-word name ("Low",
   "Come") only mid-sentence, where it can't be a word that opens one. */
const linkCache = {};
const reEsc = s => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const COMMON = ["live", "music", "christmas", "love", "home", "light", "air", "yes", "low"]; // one-word names that are words first (Low only mid-sentence, as below)
const relsOf = ctx => { const d = ctx && A.profiles.get(norm(ctx)); return (d && d.mb && d.mb.rels) || []; }; // the artist's people, from MusicBrainz
function linkRule(ctx) {
  const k = norm(ctx || "") + "|" + A.artists.length + "|" + relsOf(ctx).length + "|" + mbx();
  if (linkCache[k]) return linkCache[k];
  const albums = {}, artists = {}, people = {};
  // their members and kin by full name ("Doug Scharin"), to a person's page; those on the shelves are linked as artists below
  if (mbx()) relsOf(ctx).forEach(r => { if (r.mbid && r.name && r.name.indexOf(" ") > 0 && !onShelves(r.name)) people[esc(r.name)] = personHref(r); });
  (ctx ? albumsBy(ctx) : []).forEach(a => { const t = a[1].replace(/\s*[(\[].*$/, "").trim(); if (t.length >= 4 && norm(t) !== norm(ctx)) albums[esc(t).toLowerCase()] = [esc(t), albumHref(a[0])]; });
  A.artists.forEach(a => {
    const n = a[0], one = n.indexOf(" ") < 0;
    if ((ctx && norm(n) === norm(ctx)) || n.length < 3 || (one && n === n.toLowerCase()) || (one && COMMON.indexOf(n.toLowerCase()) >= 0 && n !== "Low")) return;
    artists[esc(n)] = artistHref(n);
  });
  const alt = names => names.sort((x, y) => y.length - x.length).map(reEsc).join("|");
  const edge = body => "(^|[^A-Za-z0-9&;])(" + body + ")(?=[^A-Za-z0-9]|$)";
  return (linkCache[k] = {
    albums: Object.keys(albums).length ? { to: albums, re: new RegExp(edge(alt(Object.keys(albums).map(t => albums[t][0]))), "gi") } : null,
    artists: Object.keys(artists).length ? { to: artists, re: new RegExp(edge(alt(Object.keys(artists))), "g") } : null,
    people: Object.keys(people).length ? { to: people, re: new RegExp(edge(alt(Object.keys(people))), "g") } : null
  });
}
function linked(text, ctx) {
  let html = esc(text);
  const rule = A.artists && A.artists.length ? linkRule(ctx) : null;
  if (!rule) return html;
  const done = {};
  const pass = (part, r, href, caseless) => part.replace(r.re, (m, pre, name, at) => {
    const key = caseless ? name.toLowerCase() : name, before = part.slice(0, at + pre.length).replace(/\s+$/, "");
    const opening = !before || /[.!?:"\u201c]$|&quot;$/.test(before);
    if (done[key] || (opening && name.indexOf(" ") < 0)) return m;
    done[key] = 1;
    return `${pre}<a class="inlink" href="${href(key)}">${name}</a>`;
  });
  if (rule.albums) html = pass(html, rule.albums, k => rule.albums.to[k][1], true); // the records first, whatever their capitals
  if (rule.artists) html = html.split(/(<a [^>]*>.*?<\/a>)/).map(part => part.indexOf("<a ") === 0 ? part : pass(part, rule.artists, k => rule.artists.to[k], false)).join("");
  if (rule.people) html = html.split(/(<a [^>]*>.*?<\/a>)/).map(part => part.indexOf("<a ") === 0 ? part : pass(part, rule.people, k => rule.people.to[k], false)).join("");
  return html;
}
function standfirst(t, n) {
  t = String(t || "").replace(/\s+/g, " ").trim();
  if (t.length <= n) return t;
  const cut = t.slice(0, n), i = cut.lastIndexOf(". ");
  return i > n * 0.4 ? cut.slice(0, i + 1) : cut.replace(/\s+\S*$/, "") + "…";
}
function seeded(seed) { let s = 0; for (let i = 0; i < seed.length; i++) s = (s * 31 + seed.charCodeAt(i)) >>> 0; return () => { s = (s * 1664525 + 1013904223) >>> 0; return s / 4294967296; }; }
function shuffled(list, rnd) { const a = list.slice(); for (let i = a.length - 1; i > 0; i--) { const j = Math.floor((rnd || Math.random)() * (i + 1)); const t = a[i]; a[i] = a[j]; a[j] = t; } return a; }

let toastT;
/* A piece that didn't come (a record's write-up, an artist's story): why, in the house's voice, and a way to look
   again past what was kept. why: "failed" (the lookup didn't get through), "none", "another" (the piece by that name
   was about another record), "no-mai" (the plugin that fetches them isn't in Lyrion). */
function missingNote(why, kind, v) {
  const it = kind === "review" ? T("this record") : "them";
  const line = {
    failed: `World hide-and-seek champion, still undefeated: the search for ${it} didn't get through this time. That one's on us, not Wikipedia.`,
    another: `Wikipedia's piece by this name turned out to be about another record, so it's left out.`,
    get "no-mai"() { return isMA() ? `No write-up found for this one yet.` : `Write-ups and stories come through Lyrion's Music &amp; Artist Information plugin. Install it and they'll turn up here.`; }
  }[why] || `The world hide-and-seek champion squatch is still searching for ${kind === "review" ? T("something written about this record") : T("more on them")}&hellip;`;
  return `<div class="piece-gone"><p class="dim">${line}</p>${why === "no-mai" ? "" : `<button class="more-story" data-act="lookAgain" data-v="${esc(kind + ":" + v)}">${T("Look again")}</button>`}</div>`;
}
function toast(msg) {
  if (A.putBack && Date.now() < A.putBack.until) return toastAct(msg, T("Put back"), A.putBack.fn); // the queue this replaced, a tap away
  const t = $("#toast"); t.textContent = msg; t.hidden = false; t.classList.add("on"); clearTimeout(toastT); toastT = setTimeout(() => { t.classList.remove("on"); setTimeout(() => { t.hidden = true; }, 300); }, 2600); }

/* The colour of a picture (its most vivid tones, averaged), for a page's accent: covers and portraits come from this
   same address, so the canvas may read them. */
// a cover's colour made light enough to read on the dark page and over the cover's own wash (Now Playing): judged by
// how bright it looks, not by its strongest channel, so a deep blue (More's) is lifted like any dark colour: first
// brightened as far as its hue allows, then paled toward white until it reads
const lum = c => c.reduce((s, v, i) => { v /= 255; return s + [0.2126, 0.7152, 0.0722][i] * (v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4)); }, 0);
function readable(r, g, b) {
  const mx = Math.max(r, g, b, 1), want = 0.4;
  let top = Math.max(mx, 170), c = [r, g, b].map(v => v * top / mx); // as it always was: lifted to the old floor
  while (lum(c) < want && top < 255) { top = Math.min(255, top + 8); c = [r, g, b].map(v => v * top / mx); } // brighter, only as far as it needs
  for (let t = 0.04; lum(c) < want && t <= 1; t += 0.04) c = [r, g, b].map(v => { const v0 = v * 255 / mx; return v0 + (255 - v0) * t; }); // then paler
  return c.map(v => Math.min(255, Math.round(v)));
}
function tint(img, el) {
  const go = () => {
    try {
      const c = document.createElement("canvas"); c.width = c.height = 24;
      const x = c.getContext("2d"); x.drawImage(img, 0, 0, 24, 24);
      const d = x.getImageData(0, 0, 24, 24).data;
      let r = 0, g = 0, b = 0, w = 0;
      for (let i = 0; i < d.length; i += 4) {
        const mx = Math.max(d[i], d[i + 1], d[i + 2]), mn = Math.min(d[i], d[i + 1], d[i + 2]);
        const sat = mx ? (mx - mn) / mx : 0, lum = mx / 255, wt = sat * sat * (lum > 0.25 && lum < 0.95 ? 1 : 0.1) + 0.002;
        r += d[i] * wt; g += d[i + 1] * wt; b += d[i + 2] * wt; w += wt;
      }
      r /= w; g /= w; b /= w;
      const mx = Math.max(r, g, b);
      if (mx < 24) { el.style.removeProperty("--accent"); return; } // a near-black cover has no colour to give: the house amber
      el.style.setProperty("--accent", "rgb(" + readable(r, g, b).join(",") + ")");
    } catch (e) {}
  };
  if (img.complete && img.naturalWidth) go(); else img.addEventListener("load", go, { once: true });
}

/* ───────────────────────── the library ───────────────────────── */
// an album: [id, album, artist, year, artwork, rank (0 newest), quality, artist id, [genres]]
// the shelves, read again only when they changed (the server's tag for them differs); a page kept open picks them up too
function loadLibrary() {
  return (early("/api/library") || fetch("/api/library")).then(r => {
    if (!r.ok) throw new Error("HTTP " + r.status);
    const tag = r.headers.get("ETag");
    if (tag && tag === A.libTag && A.albums.length) return false;
    return r.json().then(lib => { useLibrary(lib); A.libTag = tag; return true; });
  });
}
// what a change on this page alters elsewhere: every other page kept as drawn is let go, so the next visit draws it anew
function dropOtherViews() {
  Array.from(A.views.keys()).forEach(h => { const v = A.views.get(h); if (v !== current) { v.el.remove(); A.views.delete(h); } });
}
function freshShelves() {
  if (document.hidden) return;
  loadMissing();
  Promise.all([loadLibrary(), loadFound(), loadPhysical()]).then(r => r[0] || r[2]).then(changed => {
    if (!changed) return;
    Array.from(A.views.keys()).forEach(h => { const view = A.views.get(h); if (view !== current) { view.el.remove(); A.views.delete(h); } }); // drawn again when next opened
  }).catch(() => {});
}
// the server stamps its replies with the shelves' tag: when it moves (a scan done, something added), they're read again
let shelvesSeen = "";
function shelvesTag(tag) {
  if (!tag) return;
  if (shelvesSeen && tag !== shelvesSeen) freshShelves();
  shelvesSeen = tag;
}
function useLibrary(lib) {
  {
    A.albums = lib.albums; A.firsts = lib.firsts || {}; A.rated = lib.rated || {}; A.types = lib.types || {}; A.byId = new Map(lib.albums.map(a => [a[0], a]));
    lib.albums.forEach(a => (a[10] || []).forEach(v => { if (!A.byId.has(v[0])) A.byId.set(v[0], [v[0], v[1], a[2], v[3], v[4], a[5], v[2], a[7], a[8], v[5], [], v[6] || 0, a[0]]); })); // [11] when added, [12]: the album it is a pressing of
    A.byArtist = new Map();
    lib.albums.forEach(a => { const k = norm(a[2]); if (!A.byArtist.has(k)) A.byArtist.set(k, []); A.byArtist.get(k).push(a); });
    // an album by several ("A & B", or both credited): each of them has it; the albums an artist only appears on, apart
    A.joint = lib.joint || {};
    Object.keys(A.joint).forEach(id => { const a = A.byId.get(+id); if (!a) return; A.joint[id].forEach(n => { const k = norm(n); if (!A.byArtist.has(k)) A.byArtist.set(k, []); if (A.byArtist.get(k).indexOf(a) < 0) A.byArtist.get(k).push(a); }); });
    A.appears = new Map(Object.keys(lib.appears || {}).map(k => [k, lib.appears[k].map(id => A.byId.get(+id)).filter(Boolean)]));
    A.artists = lib.artists; // [name, id, albums, photo, kind]
    A.artistInfo = new Map(lib.artists.map(a => [norm(a[0]), a]));
    A.loose = new Map(); lib.artists.forEach(a => { if (!A.loose.has(loose(a[0]))) A.loose.set(loose(a[0]), norm(a[0])); });
    Object.keys(linkCache).forEach(k => { delete linkCache[k]; });
    // the house's records on the shelf (its Discogs collection): [release id, title, artist, year, cover, format,
    // label and number, added, the shelves' album it matches or 0 for one only on the shelf]
    usePhysical(A.physical || []);
    const g = {}; lib.albums.forEach(a => (a[8] || []).forEach(x => { g[x] = (g[x] || 0) + 1; }));
    A.genres = Object.keys(g).map(k => [k, g[k]]).sort((a, b) => b[1] - a[1]);
  }
}
// the house's records on the shelf, read apart from the shelves (a third of them, and changed at other times)
function loadPhysical() {
  return (early("/api/physical") || fetch("/api/physical")).then(r => {
    if (!r.ok) throw new Error("HTTP " + r.status);
    const tag = r.headers.get("ETag");
    if (tag && tag === A.physTag) return false;
    return r.json().then(d => { usePhysical(d.physical || []); A.physTag = tag; return true; });
  }).catch(() => false);
}
function usePhysical(list) {
  {
    A.physical = list; A.vinylOf = new Map(); A.vinylOnly = [];
    A.physWord = A.physical.some(r => /\b(CD|Cassette|DVD|Blu-ray)\b/.test(r[5] || "")) ? "physical" : "vinyl"; // what to call them: all records, or records and CDs
    const tab = $('#rail a[data-tab="vinyl"]');
    if (tab) { tab.querySelector("span").textContent = T("Vinyl"); }
    A.physical.forEach(r => { if (r[8]) { if (!A.vinylOf.has(r[8])) A.vinylOf.set(r[8], []); A.vinylOf.get(r[8]).push(r); } else A.vinylOnly.push(r); });
  }
}
// an album's versions, the one on the shelves first: [id, title, quality, year, art, source]
// an artist's shelves by kind, as MusicBrainz files their releases (else the title says): albums, EPs and singles, live
// and sessions (with their Archive shows), compilations; one heading only when there is more than one kind
const KINDS = [["album", T("Albums")], ["ep", T("EPs & singles")], ["live", T("Live & sessions")], ["comp", T("Compilations")]];
// a kind the house tagged that Soundsquatch has no shelf for (Lyrion's RELEASETYPE "BOOTLEG", "BOXSET"…; "t:BOOTLEG" from
// the server): a heading of its own, as Material gives it, named from the tag
const KIND_WORDS = { BOXSET: [T("Box sets"), "box set"], DJMIX: [T("DJ mixes"), "DJ mix"], MIXTAPE: [T("Mixtapes"), "mixtape"], SPOKENWORD: [T("Spoken word"), "spoken word record"],
  AUDIOBOOK: [T("Audiobooks"), "audiobook"], AUDIODRAMA: [T("Audio dramas"), "audio drama"], FIELDRECORDING: [T("Field recordings"), "field recording"], OTHER: [T("Other records"), "record"] };
function kindWord(k, one) {
  const t = k.slice(2), w = KIND_WORDS[t];
  if (w) return one ? w[1] : w[0];
  const s = t.replace(/_+/g, " ").toLowerCase().replace(/^./, c => c.toUpperCase());
  return one ? s.toLowerCase() : /(s|x|ch|sh)$/.test(s) ? s + "es" : /[^aeiou]y$/.test(s) ? s.slice(0, -1) + "ies" : s + "s";
}
const isTagKind = k => k.indexOf("t:") === 0;
// the kinds an artist's records fill, Soundsquatch's own first, then the house's own kinds by name
const kindsIn = (items, own) => own.concat(Object.keys(items).filter(isTagKind).sort().map(k => [k, kindWord(k)]));
// a record on the shelves' kind (the match block's recordKind)
const kindOf = (a, rgs) => recordKind({ tag: a[0] && A.types ? A.types[a[0]] : "", rg: rgOf(a[1], rgs, a[3]), title: a[1] });
// an artist's whole discography: the albums in your library and theirs on Qobuz that aren't, one list per kind, each in
// the order they first came out (MusicBrainz's date for the record, not the pressing's; else the shelves' year; Qobuz's
// own with no date known go last). Items: { a } a record on the shelves, { q } one on Qobuz, with y its year
function discItems(mine, p, also) {
  const who = (p.qobuz && p.qobuz.name) || p.name || "", out = { album: [], ep: [], live: [], comp: [] };
  const seen = new Set(), shelfBy = new Map(), hidden = []; // the albums they appear on are the house's too: listed under Appears on, never as the service's
  mine.concat(also || []).forEach(a => shelfKeys(a[1], a[2], who).forEach(k => { seen.add(k); if (!shelfBy.has(k)) shelfBy.set(k, a); }));
  Object.defineProperty(out, "hidden", { value: hidden, enumerable: false }); // the service's records taken as the shelves' (not one of the kinds)
  // a page Qobuz shares with namesakes (MONO's is a Japanese band's and a Korean singer's too): when the artist and every
  // record of theirs on the shelves are in Latin letters, the service's records in another script are the namesakes'
  const latin = !otherScript(who) && !mine.some(a => otherScript(a[1]));
  mine.forEach(a => { const k = kindOf(a, p.rgs); (out[k] = out[k] || []).push({ a, y: firstYear(a[1], p.rgs, a[3]) || a[3] || 0 }); });
  ((p.qobuz && p.qobuz.releases) || []).forEach(r => {
    const grp = r.group || "", L = linkOf([who, p.name], r.album);
    if (L && L.same) { hidden.push({ q: r, a: A.albums.find(a => albumKey(a) === L.album), link: true }); seen.add(recordKey(r.album, who)); return; } // the house said it's one of its own
    const owned = !(L && L.same === false) && serviceOwned(seen, r.album, grp, who); // the house said it isn't: listed whatever the matching thinks
    if (owned) { // noted only where the titles differ (another wording, a subtitle): the same title needs no second look
      const k = [recordKey(r.album, who), wholeKey(r.album, who)].concat(singleGroup(grp) ? [] : [subtitleKey(r.album, who)]).find(x => shelfBy.has(x)), a = k && shelfBy.get(k);
      if (a && plain(bare(a[1])) !== plain(bare(r.album))) hidden.push({ q: r, a });
    }
    if (owned || (latin && otherScript(r.album))) return; // on the shelves already, or another edition of one Qobuz has listed, or a namesake's
    seen.add(recordKey(r.album, who));
    const g = rgOf(r.album, p.rgs), k = recordKind({ rg: g, exact: g && plain(g.title) === plain(r.album), section: grp, title: r.album });
    (out[k] = out[k] || []).push({ q: r, y: firstYear(r.album, p.rgs) });
  });
  Object.keys(out).forEach(k => out[k].sort((x, y) => (x.y || 9999) - (y.y || 9999)));
  return out;
}
// All, Mine, Qobuz: which of the discography shows (this device remembers); only when there are both to choose between
// Yours: everything in the library, wherever it plays from (Qobuz's favourites too); More from Qobuz: theirs not in it yet
const DISC_F = () => [["all", T("All")], ["mine", T("Yours")], ["qobuz", T("More from {svc}", { svc: SVC() })]]; // the service named once the app knows it
function discBar(items) {
  const all = [].concat.apply([], Object.keys(items).map(k => items[k])), own = all.filter(x => x.a).length, q = all.length - own;
  if (!own || !q) return "";
  const f = device.get("disc", "all"), n = { all: all.length, mine: own, qobuz: q };
  return `<div class="disc-bar">${DISC_F().map(x => `<button class="${x[0] === f ? "on" : ""}" data-act="discFilter" data-v="${x[0]}">${x[1]} <span>${n[x[0]]}</span></button>`).join("")}</div>`;
}
const discF = items => discBar(items) ? device.get("disc", "all") : "all";
// what each kind holds, for the filter to hide a kind with none of what it shows
const discHas = list => (list.some(x => x.a) ? " k-own" : "") + (list.some(x => x.q) ? " k-q" : "");
const mark = (html, cls) => html.replace(/class="/, `class="${cls} `); // a card's first class list, with the filter's mark
// the service's records taken as the shelves' own, folded at the discography's foot: each with which album it was taken
// for, and Not the same record (or, for one the house linked itself, Undo)
function discHidden(items, who) {
  const h = items.hidden || []; if (!h.length) return "";
  return `<details class="disc-hidden"><summary>${T("{svc} versions of albums you have", { svc: esc(SVC()) })} <span>${h.length}</span></summary>${h.map(x =>
    `<div class="dh-row"><span><b>${esc(x.q.album)}</b><em>${x.a ? T("same as your {album}", { album: esc(x.a[1]) }) : ""}${x.link ? " &middot; " + T("matched by you") : ""}</em></span>
      <button class="pill" data-act="recApart" data-v="${esc(JSON.stringify([who, x.q.album, x.a ? albumKey(x.a) : "", x.link ? 1 : 0]))}">${x.link ? T("Undo") : T("Not the same record")}</button></div>`).join("")}</details>`;
}
function discography(mine, shows, p, realName) {
  const items = discItems(mine, p, appearsOn(realName)), card = x => x.a ? albumCard(x.a) : qCard({ artist: x.q.artist || realName, album: x.q.album, cover: x.q.cover });
  const kinds = kindsIn(items, KINDS).filter(k => items[k[0]].length || (k[0] === "live" && shows.length));
  if (!kinds.length) return "";
  const body = kinds.map(k => section("", k[1], `<div class="grid">${items[k[0]].map(x => mark(card(x), x.a ? "d-own" : "d-q")).join("")}${k[0] === "live" ? shows.map(x => mark(archCard(x), "d-own")).join("") : ""}</div>`,
    "", "disc-k" + discHas(items[k[0]]) + (k[0] === "live" && shows.length ? " k-own" : ""))).join("");
  return `<div class="disc" data-f="${discF(items)}"><header class="disc-head"><div class="kicker">${mine.length ? `In the library and on ${SVC()}` : `On ${SVC()}`}</div><h2>${T("Discography")}</h2>${discBar(items)}</header>${body}${discHidden(items, (p.qobuz && p.qobuz.name) || p.name || realName)}</div>`;
}
// the artist of the page on screen (its tags, its name for the pickers), not the last one drawn
const pageArtist = () => (current && current.el && current.el.artistTags) || null;
function newArrivals(n) { return A.albums.concat(on("features", "archive") ? A.archive.map(archRow) : []).filter(a => a[11]).sort(SORTS.added[1]).slice(0, n); }
// a new arrival; one the squatch found for you says so on its cover (the Found page has them all)
const arrivalCard = a => a.archive ? archCard(a.archive) : A.found && A.found.has(albumKey(a)) ? albumCard(a).replace('<div class="art">', `<div class="art"><span class="badge found-badge">${T("Found")}</span>`) : albumCard(a);
function versionsOf(a) {
  const main = A.byId.get(a[12] || a[0]) || a;
  return [[main[0], main[1], main[6], main[3], main[4], main[9]]].concat(main[10] || []);
}
// an artist's name however it's punctuated ("Godspeed You! Black Emperor" is the shelves' Godspeed You Black Emperor): the
// key the shelves know them by, else the name's own
const ak = name => { const k = norm(name); return !A.artistInfo || A.artistInfo.has(k) || A.byArtist.has(k) ? k : (A.loose && A.loose.get(loose(name))) || k; };
function shelfName(n) { const info = A.artistInfo && A.artistInfo.get(ak(n)); return info ? info[0] : n; }
const onShelves = name => A.artistInfo.has(ak(name));
// the albums an artist appears on (a guest, a song on a compilation), newest first; their own albums left out
// the others an album is by (beside the shelves' artist), each a link: " & Angel Olsen"
const alsoBy = (a, cls) => (/^various( artists?)?$/i.test(String(a[2]).trim()) ? [] : (A.joint || {})[a[0]] || []).filter(n => norm(n) !== norm(a[2])).map(n => ` &amp; <a ${cls ? `class="${cls}" ` : ""}href="${artistHref(n)}">${esc(n)}</a>`).join("");
const appearsOn = name => (A.appears && A.appears.get(ak(name)) || []).filter(a => albumsBy(name).indexOf(a) < 0).slice().sort((a, b) => (b[3] || 0) - (a[3] || 0));
const albumsBy = name => (A.byArtist.get(ak(name)) || []).slice().sort((a, b) => (a[3] || 9999) - (b[3] || 9999));

/* a profile asked for and not answered (a request lost in a restart, a proxy holding it): asked again rather than the
   page turning its disc for ever */
const answered = (pr, ms) => Promise.race([pr, new Promise((ok, no) => setTimeout(() => no(new Error("no answer")), ms))]);
const PROFILE_FRESH = 30 * 60 * 1000;
function profile(name) {
  const k = norm(name);
  const have = A.profiles.get(k);
  // kept a while, then asked again: the server fills in what it lacked (MusicBrainz busy when the wall first asked had
  // Lettuce's records with no years for days, the wall never reloading; 2026-12-30)
  if (have && (have.partial ? Date.now() - have._at < 1200 : Date.now() - have._at < PROFILE_FRESH)) return have._p || Promise.resolve(have);
  const p = answered(api("/api/artist?name=" + encodeURIComponent(name)), 15000).then(d => { d._at = Date.now(); if (d.rgs) d.rgs.picks = d.rg_picks || {}; A.profiles.set(k, d); return d; })
    .catch(e => { A.profiles.delete(k); throw e; });
  A.profiles.set(k, Object.assign(have || {}, { _p: p, partial: true, _at: Date.now() }));
  return p;
}

/* ───────────────────────── ratings (hearts and tags retired in 0.14) ─────────────────────────
   Kept by the server for the whole house (/api/marks). An album is known as the server's copies() knows it ("artist|album",
   lower case, no asides, letters and digits), so a mark survives a rescan and follows the best copy; a track adds its title. */
const albumKey = a => copiesKey(a[2], a[1]);
const trackKey = t => copiesKey(t.artist || "", t.album || "") + "|" + trackWord(t.title || "");
const markOf = (kind, k) => A.marks[kind][k] || [0, 0, []];
function loadMarks() { return api("/api/marks").then(m => { A.marks = Object.assign({ album: {}, track: {}, artist: {} }, m); }).catch(() => {}); }
function setMark(kind, k, change) {
  const was = markOf(kind, k), now = [change.heart != null ? +change.heart : was[0], change.rating != null ? change.rating : was[1], change.tags || was[2]];
  A.marks[kind][k] = now; refreshMarks(kind, k);
  api("/api/mark", Object.assign({ kind: kind, key: k }, change)).catch(() => { A.marks[kind][k] = was; refreshMarks(kind, k); toast(T("Couldn't save that")); });
}
// a mark on the page: <span class="mk" data-mark="kind|key" data-mk="heart|stars|tags|loved">; drawn again wherever it shows when it changes
function mk(kind, k, type) { return `<span class="mk mk-${type}" data-mark="${kind}|${esc(k)}" data-mk="${type}">${mkInner(type, markOf(kind, k))}</span>`; }
function mkInner(type, m) {
  if (type === "stars") return [1, 2, 3, 4, 5].map(n => `<button class="star ${n <= m[1] ? "on" : ""}" data-act="rate" data-v="${n}" aria-label="${rateWord(n)}">${rateIcon(n <= m[1])}</button>`).join("");
  return ""; // hearts and tags are retired (0.14): a rating, Lyrion's where it can be, is the one mark
}
/* A rating given: the squatches it lights do a little hop, one after another (not with Reduce motion, on this device or the system's). */
function hopIn(box, n) {
  if (document.documentElement.classList.contains("still") || (window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches)) return;
  Array.prototype.slice.call(box.querySelectorAll(".star"), 0, n || 5).forEach((b, i) => { b.style.setProperty("--i", i); b.classList.remove("hop"); void b.offsetWidth; b.classList.add("hop"); });
}
function squatchHop(mark, n) { document.querySelectorAll(".mk[data-mark]").forEach(el => { if (el.dataset.mark === mark) hopIn(el, n); }); }
function refreshMarks(kind, k) {
  document.querySelectorAll(`[data-mark="${kind}|${k}"]`).forEach(el => { el.innerHTML = mkInner(el.dataset.mk, markOf(kind, k)); });
}
function hearted(text, heart, open, close) { return (open || "") + esc(String(text || "").trim()) + (close || ""); } // a name (its heart is retired)
// the rating's mark: a walking sasquatch (the house's conceit), or a plain star with Settings' "Rate in squatches" off
const squatches = () => !(A.cfg && A.cfg.features && A.cfg.features.squatches === false);
const rateIcon = lit => icon((squatches() ? "squatch" : "star") + (lit ? "_on" : ""));
const rateWord = n => n + (squatches() ? (n === 1 ? " squatch" : " squatches") : (n === 1 ? " star" : " stars"));
// an album's rating, wherever it's kept: Lyrion's (Ratings Light, its tracks' average, read with the library) or the house's own
const albumRating = a => lyrionRates() ? +((A.rated || {})[a[0]] || 0) : markOf("album", albumKey(a))[1];
// an album's stars when Ratings Light is installed: Lyrion's, the average of its tracks' ratings, and a star tapped rates
// every track (asked first); without it, the house's own album stars
const lyrionRates = () => !!(A.cfg && A.cfg.have && A.cfg.have.ratings);
const albumStars = a => lyrionRates() ? `<span class="lr-stars" data-album="${a[0]}"><span class="lr-in">${lrInner(0)}</span><span class="lr-note"></span></span>` : mk("album", albumKey(a), "stars");
const lrInner = st => [1, 2, 3, 4, 5].map(n => `<button class="star ${n <= st ? "on" : n - 0.5 === st ? "on half" : ""}" data-act="lrRate" data-v="${n}" aria-label="${rateWord(n)}">${rateIcon(n - 0.5 <= st)}</button>`).join("");
// a song's own rating (Ratings Light, 0-100) on every row a library song shows in, unrated (none lit) too: one tap rates
// it, the same squatch again clears it (Chad, 2026-12-21: "make it easy", rated or not, wherever they show; issue #9,
// shinedou); bigger in its menu and in Now Playing. by: {artist, title} where there's no id
const trStars = (id, r, big, by) => !lyrionRates() || (!(+id > 0) && !by) ? ""
  : `<span class="tr-rate${big ? " full" : ""}" data-tid="${+id || 0}" data-r="${+r || 0}"${by ? ` data-artist="${esc(by.artist || "")}" data-title="${esc(by.title || "")}"` : ""}>${[1, 2, 3, 4, 5].map(n => `<button class="star ${n * 20 <= (+r || 0) ? "on" : ""}" data-act="trRate" data-v="${n}" aria-label="${rateWord(n)}">${rateIcon(n * 20 <= (+r || 0))}</button>`).join("")}</span>`;
const trRow = (id, r, by) => lyrionRates() && (+id > 0 || by) ? `<div class="tr-rate-row"><span>${T("Your rating")}</span>${trStars(id, r, true, by)}</div>` : "";
function trPaint(id, rating) { // every place this song shows, at once
  document.querySelectorAll(`.tr-rate[data-tid="${id}"]`).forEach(b => { b.dataset.r = rating; b.querySelectorAll(".star").forEach((s2, i) => { const on = (i + 1) * 20 <= rating; s2.classList.toggle("on", on); s2.innerHTML = rateIcon(on); }); });
}
// an album's rows get their squatches whichever comes first, the rows or the album's ratings (a phone drew the rows last)
function trFillRows(el) {
  if (!el.ratingsIn) return;
  el.querySelectorAll(".trk-rate[data-tid]").forEach(b => { if (!b.firstChild) b.innerHTML = trStars(b.dataset.tid, (A.trRatings || {})[b.dataset.tid] || 0); });
}
function lrPaint(box, r) {
  box.lr = r;
  $(".lr-in", box).innerHTML = lrInner(r.stars);
  $(".lr-note", box).textContent = !r.rated ? "No tracks rated yet" : r.rated === r.tracks ? `Its ${nn(r.tracks, "track")}, on average` : `${r.rated} of its ${nn(r.tracks, "track")} rated, on average`;
}
function lrFill(el, id) {
  if (!lyrionRates()) return;
  api("/api/ratings?album_id=" + id).then(r => { if (r.error) return; el.querySelectorAll(`.lr-stars[data-album="${id}"]`).forEach(b => lrPaint(b, r));
    A.trRatings = Object.assign(A.trRatings || {}, r.ratings || {}); el.ratingsIn = true; trFillRows(el); }).catch(() => {});
}
const markAt = t => { const el = t.closest(".mk"), i = el.dataset.mark.indexOf("|"); return [el.dataset.mark.slice(0, i), el.dataset.mark.slice(i + 1)]; };

/* ───────────────────────── pieces ───────────────────────── */
// a page still waiting on what it needs: the picture disc turning at 33⅓ in the middle of it
// a search that came back empty, said the squatch's way
const hidden = (what, name, who) => `<p class="dim hidden-from">Successfully hidden from the squatch: ${what}${name ? ` <button class="look-again" data-act="lookAgainArtist" data-v="${esc(name)}">${T("Look again")}</button>` : ""}${who ? " &middot; " + who : ""}</p>`;
/* An artist's story from Music & Artist Information: Wikipedia's, or Last.fm's where Wikipedia has none (its licence
   line made the credit, as it asks). {text, from} */
function storyOf(s) {
  s = String(s || "");
  const m = /\s*\(?\s*Read more on Last\.?fm[\s\S]*$/i.exec(s);
  return m ? { text: s.slice(0, m.index).trim(), from: "Last.fm" } : { text: s.trim(), from: "Wikipedia" };
}
const storyCredit = (from, who) => `<div class="credit">${from === "Last.fm" ? T("From Last.fm (CC BY-SA)") : T("From Wikipedia")}${who ? " &middot; " + who : ""}</div>`;
/* A story as drawn: whole, or (when it covers several artists of the name) the house's piece of it, or every piece with
   This is them under each until one is chosen. Kept by name so a choice redraws it at once. */
const storyKept = new Map();
function storyHTML(r, name) { // the choice made is undone from Not them? (the who sheet), not a link of its own
  const s = storyOf(r.story), parts = r.parts || [], who = r._who || "";
  if (!s.text) return "";
  if (!parts.length) return prose(paras(s.text), name) + storyCredit(s.from, who);
  if (r.pick != null && parts[r.pick]) return prose(paras(parts[r.pick]), name) + storyCredit(s.from, who);
  return `<p class="story-lead">${esc(r.lead)} ${T("Which one is yours?")}</p>` + parts.map((x, i) =>
    `<div class="story-part">${prose(paras(x), name)}<button class="btn ghost" data-act="storyPick" data-v="${i}">${T("This is them")}</button></div>`).join("") + storyCredit(s.from, who);
}
const storyBox = (r, name, who) => { r._who = who || ""; storyKept.set(norm(name), r); return `<div class="story-box" data-name="${esc(name)}">${storyHTML(r, name)}</div>`; };
const storyFull = (r, name) => storyOf(r.story).text ? storyBox(r, name) : missingNote(r.why, "story", name);
// no story from the service or Wikipedia's summary: the longer lookup asked at once, in its place (no button to find it)
const autoStoryBox = (name, real, who) => `<div class="auto-story" data-name="${esc(name)}" data-real="${esc(real)}" data-who="${esc(who || "")}">${gathering("small", T("The squatch is quietly gathering their story"))}</div>`;
function autoStory(el) {
  const box = el.querySelector(".auto-story"); if (!box) return;
  const who = box.dataset.who, none = () => hidden(T("no one seems to have written their story yet."), box.dataset.name, who);
  api("/api/story?name=" + encodeURIComponent(box.dataset.real)).then(r => {
    if (!box.isConnected) return;
    box.outerHTML = storyOf(r.story).text ? storyBox(r, box.dataset.real, who) : none();
  }).catch(() => { if (box.isConnected) box.outerHTML = none(); });
}
const gathering = (cls, words) => `<div class="gather ${cls || ""}"><img src="disc.png" alt=""><p>${words || T("Squatch is gathering the details")}&hellip;</p></div>`;
// the disc as a hype sticker on a cover's corner: the album has a take captured from the turntable
const capSticker = a => a[9] === "joining" ? `<span class="joining-tag">${T("Joining")}</span>` : a[9] === "vinyl" || (a[10] || []).some(v => v[5] === "vinyl") ? `<img class="cap-sticker" src="disc-128.png" alt="${T("Vinyl capture")}" title="${T("Vinyl capture")}">` : "";
function albumCard(a, cls) {
  if (!a) return "";
  if (a.archive) return archCard(a.archive, cls);
  if (a.vinyl) return vinylCard(a.vinyl, cls);
  const art = a[4] ? `<img loading="lazy" decoding="async" src="${cover(a[4], 300)}" alt="">` : `<div class="noart sq" title="${T("No cover found yet")}">${icon("squatch")}</div>`;
  return `<a class="card ${cls || ""}" href="${albumHref(a[0])}"><div class="art">${art}${capSticker(a)}<button class="chip" data-act="playAlbum" data-v="${a[0]}" aria-label="${T("Spin it")}">${icon("play")}</button>${+a[0] > 0 ? `<button class="chip chip-add" data-act="addTo" data-v="${ctxAttr({ k: "album", id: a[0] })}" aria-label="${T("Add to…")}">${icon("queue")}</button>` : `<button class="chip chip-add" data-act="awayAddTo" data-v="${esc(JSON.stringify([a[2] || "", a[1] || "", a[4] || ""]))}" aria-label="${T("Add to…")}">${icon("queue")}</button>`}</div>
    <div class="t">${esc(a[1])}</div><div class="s">${esc(a[2])}${(+a[3] || firstOut(a)) ? " &middot; " + (+a[3] || firstOut(a)) : ""}</div></a>`; // untagged: MusicBrainz's year
}
// a big artist photograph cropped around the faces in it (found by the server, once per picture), the faces about 40%
// down the frame so heads and a little air above them stay in; without a face, the stylesheet's crop from near the top
const focusCache = new Map();
function frameAt(img) {
  const f = img.focusAt, bw = img.clientWidth, bh = img.clientHeight, nw = img.naturalWidth, nh = img.naturalHeight;
  if (!f || f.y == null || !nw || !bw || !bh) return;
  const sc = Math.max(bw / nw, bh / nh), W = nw * sc, H = nh * sc;
  const at = (c, full, box, where) => full - box < 1 ? 50 : Math.max(0, Math.min(100, (c * full - where * box) / (full - box) * 100));
  img.style.objectPosition = at(f.x, W, bw, .5).toFixed(1) + "% " + at(f.y, H, bh, .4).toFixed(1) + "%";
}
function frameFaces(root) {
  (root || document).querySelectorAll("img[data-focus]:not([data-framed])").forEach(img => {
    img.setAttribute("data-framed", "");
    const u = img.getAttribute("data-focus");
    if (!focusCache.has(u)) focusCache.set(u, api("/api/focus?u=" + encodeURIComponent(u)).catch(() => ({})));
    focusCache.get(u).then(f => { img.focusAt = f; if (img.complete) frameAt(img); else img.addEventListener("load", () => frameAt(img)); if (sizeWatch) sizeWatch.observe(img); });
  });
}
// framed again whenever its size changes: shown from a hidden tab, the screen turned (where ResizeObserver is missing, on any tap)
const sizeWatch = window.ResizeObserver ? new ResizeObserver(list => list.forEach(e => frameAt(e.target))) : null;
const reframe = () => document.querySelectorAll("img[data-framed]").forEach(frameAt);
if (window.MutationObserver) new MutationObserver(() => frameFaces()).observe(document.documentElement, { childList: true, subtree: true });
window.addEventListener("resize", reframe);
if (!sizeWatch) document.addEventListener("click", () => setTimeout(reframe, 50));
function face(name, image, sub, cls) {
  // someone on the shelves wears their own picture (the one chosen for them), whatever another list offers: Qobuz's
  // similar artists can name a namesake ("LUNA", a singer, for Luna the band)
  const info = A.artistInfo.get(ak(name)), img = (info && info[3]) || image || "";
  const letter = esc(name.replace(/^the /i, "").slice(0, 1)); // a picture that won't load gives way to the letter
  const inner = img ? `<img loading="lazy" decoding="async" src="${esc(pic(img, 320))}" alt="" data-l="${letter}" onerror="var d=document.createElement('div');d.className='mono';d.textContent=this.getAttribute('data-l');this.parentNode.replaceChild(d,this)">` : `<div class="mono" title="${T("No clear photo yet. The squatch knows how that goes.")}">${letter}</div>`;
  const taste = !info && String(cls || "").indexOf("sm") < 0 ? `<button class="face-play" data-act="spinBest" data-v="${esc(name)}" aria-label="${T("Spin their best-known song")}">${icon("play")}</button>` : ""; // new to the house: hear them in one tap
  return `<a class="face ${cls || ""} ${info ? "own" : ""}" href="${artistHref(name)}"><div class="ph">${inner}${taste}</div>${mk("artist", norm(name), "loved")}<div class="t">${esc(name)}</div>${sub ? `<div class="s">${sub}</div>` : ""}</a>`;
}
function section(kicker, title, body, more, cls) {
  return `<section class="sec ${cls || ""}"><header><div><div class="kicker">${kicker}</div><h2>${title}</h2></div>${more || ""}</header>${body}</section>`;
}
const shelf = items => `<div class="shelf">${items.join("")}</div>`;
const dropcap = (list, ctx) => list.filter(p => p.indexOf("\u00a7 ") !== 0 || list.indexOf(p) > 0).map((p, i) => i === 0 ? `<p class="dc">${linked(p, ctx)}</p>` : prose([p], ctx)).join("");

/* ───────────────────────── the router: a page is kept once drawn, so going back is instant ───────────────────────── */
const main = () => $("#main");
let current = null;
/* ───────────────────────── the squatch's finds ───────────────────────── */
// albums added from something the squatch showed, not searched for: by their key, [key, artist, album, when, via, place]
// the house's word on records the matching can't settle (record_link on the server): [{who, svc, album, same}]
// a link saved; every artist page drawn afresh when next opened
// every artist page kept (the one showing too) drawn again where it stands: same tab, same place on the page, its
// pictures already loaded; one that can't be is dropped, and drawn afresh when it's next opened
function redrawArtists() {
  const top = main().scrollTop;
  Array.from(A.views.keys()).forEach(h => { const v = A.views.get(h); if (!/^(artist|mag)$/.test(v.kind)) return;
    if (v.el.redraw) v.el.redraw(); else if (v !== current) { v.el.remove(); A.views.delete(h); } });
  main().scrollTop = top;
}
function recLink(body, said) {
  return api("/api/record-link", body).then(r => { if (r.error) throw new Error(r.error); A.links = r.links || []; toast(said);
    redrawArtists(); })
    .catch(() => toast(T("The server didn't take it")));
}
// banned artists (Settings' ban list): never suggested anywhere (similar artists, kindred spirits, new and fresh
// releases, Beyond your library, the service's search results); their own page and the library's albums stay theirs
function loadBans() { return api("/api/bans").then(r => { A.banned = new Set((r.bans || []).filter(b => b.kind === "artist").map(b => b.key)); }).catch(() => { A.banned = A.banned || new Set(); }); }
const isBanned = name => !!(A.banned && name && A.banned.has(norm(name)));
// who's alike, as every page lists them: the profile's kin (the server's, by Squatchmix's rules: the service's similar
// artists, ListenBrainz's and members' other bands, the house's leans and bans), else the service's list as kept
const sims = p => ((p && (p.kin || (p.qobuz && p.qobuz.similar))) || []).filter(s => !isBanned(s.name));
// the line under one: whose they are (Wilco's Jeff Tweedy is "Of Wilco", not new), in your library, heard before, new
const simLine = s => s.tie ? (s.tie.kind === "member" ? T("Of {band}", { band: esc(s.tie.of) }) : s.tie.kind === "band" ? T("{name}'s band", { name: esc(s.tie.of) }) : s.tie.kind === "alias" ? T("{name} under another name", { name: esc(s.tie.of) }) : T("Shares members with {band}", { band: esc(s.tie.of) }))
  : onShelves(s.name) ? T("in your library") : s.heard ? T("heard before") : T("new to you");
const simNew = s => !s.tie && !s.heard && !onShelves(s.name);
const simFace = s => face(s.name, s.image, simLine(s), simNew(s) ? "new" : "");
const simOrder = list => list.filter(x => !onShelves(x.name)).concat(list.filter(x => onShelves(x.name))); // the new first: finding them is the point
// Beyond your library's line: whose they are, else the house's artists they're like
// a card in Beyond your library: with Not for me (less often in Squatchmix, and gone from the suggestions)
const beyondFace = b => face(b.name, b.image, beyondLine(b), b.tie ? "" : "new").replace('<div class="ph">', `<div class="ph"><button class="face-no" data-act="notForMe" data-v="${esc(b.name)}" aria-label="${T("Not for me")}" title="${T("Not for me")}">${icon("close")}</button>`);
const beyondLine = b => b.tie ? simLine(b) : (b.because || []).length ? T("like {names}", { names: esc(b.because.slice(0, 2).join(", ")) }) : "";
function loadLinks() { return api("/api/record-links").then(r => { A.links = r.links || []; }).catch(() => { A.links = A.links || []; }); }
const linkOf = (names, title) => (A.links || []).find(l => names.some(n => n && l.who === norm(n) && l.svc === recordKey(title, n)));
function loadFound() { return api("/api/found").then(r => { A.found = new Map((r.found || []).map(x => [x[0], x])); }).catch(() => { A.found = A.found || new Map(); }); }
const foundOf = a => a && a[1] && A.found ? A.found.get(copiesKey(a[2], a[1])) : null;
const foundAlbums = () => A.found && A.found.size ? A.albums.map(a => [a, foundOf(a)]).filter(x => x[1]).sort((x, y) => y[1][3] - x[1][3]) : [];
// where the squatch's find was, when it's known which page (named): otherwise only the day is said
const VIA_WORDS = {
  discover: p => p ? T("on Discover, in {shelf}", { shelf: p }) : T("on Discover"),
  artist: p => p ? T("on {name}'s page", { name: p }) : "",
  album: p => p ? T("on the page for {album}", { album: p }) : "",
  away: p => p ? T("on the page for {album}", { album: p }) : "",
  genre: p => p ? T("on the {genre} page", { genre: p }) : "",
  label: p => p ? T("on the page for the label {label}", { label: p }) : "",
  person: p => p ? T("on {name}'s credits page", { name: p }) : "",
  log: () => T("in the listening log"),
  playing: () => T("in Now Playing"),
  squatchmix: p => p ? T("from Squatchmix on {station}", { station: p }) : T("from Squatchmix")
};
function foundWords(f) {
  const when = new Date(f[3] * 1000).toLocaleDateString(LOCALE, { month: "short", day: "numeric" }), via = (VIA_WORDS[f[4]] || (() => ""))(f[5]);
  return when + (via ? ", " + via : "");
}
const foundChip = a => { const f = foundOf(a); return f ? `<a class="found-chip" href="#/found">${icon("squatch")} ${T("Found by the squatch,")} ${esc(foundWords(f))}</a>` : ""; };
// the letter being looked at, lit on the rail beside the page (Albums, Vinyl, a genre, Artists), as the page scrolls
function letterSpy() {
  if (A.letterRaf) return;
  A.letterRaf = requestAnimationFrame(() => {
    A.letterRaf = 0;
    const v = current && current.el, rail = v && v.querySelector(".letters"); if (!rail) return;
    const heads = v.querySelectorAll(".az-h[data-l], [id^='L-']"), line = main().getBoundingClientRect().top + 120;
    let L = heads.length ? heads[0].dataset.l || heads[0].id.slice(2) : "";
    for (const h of heads) { if (h.getBoundingClientRect().top <= line) L = h.dataset.l || h.id.slice(2); else break; }
    const m = main(); if (heads.length && m.scrollTop + m.clientHeight >= m.scrollHeight - 4) { const h = heads[heads.length - 1]; L = h.dataset.l || h.id.slice(2); } // at the end: the last letter, though its heading can't reach the top
    if (rail.dataset.on === L) return; // the same letter: nothing to restyle (every scroll frame did, on the wall's Pi)
    rail.dataset.on = L;
    rail.querySelectorAll("button").forEach(b => b.classList.toggle("on", b.dataset.v === L));
  });
}
// a finger on the rail: the letter under it, and on along it as it slides (as a phone's own lists do)
function letterTouch(e) {
  const rail = e.target && e.target.closest && e.target.closest(".letters"); if (!rail || !e.touches || !e.touches[0]) return;
  const r = rail.getBoundingClientRect(), at = document.elementFromPoint(r.left + r.width / 2, Math.max(r.top + 1, Math.min(r.bottom - 1, e.touches[0].clientY)));
  const b = at && at.closest && at.closest(".letters button");
  if (b && b.dataset.v !== A.letterAt) { A.letterAt = b.dataset.v; ACT.letter(b.dataset.v); letterSpy(); }
}
// the shelf a tap was on (its heading), for the page it opens to know where it was found; a sheet's own taps don't move it
let tapShelf = "";
function tapHeading(t) {
  for (let s = t; s && s.parentElement && !(s.classList && s.classList.contains("view")); s = s.parentElement) {
    for (let i = 0; i < s.children.length; i++) {
      const c = s.children[i], h = c.tagName === "HEADER" ? c.querySelector("h2") : /^H[23]$/.test(c.tagName) ? c : null;
      if (h && h !== t && !h.contains(t)) return ((h.childNodes[0] && h.childNodes[0].textContent) || h.textContent || "").trim().slice(0, 60);
    }
  }
  return "";
}
document.addEventListener("click", e => { if (e.target.closest && !e.target.closest("#sheet")) tapShelf = tapHeading(e.target); }, true);
// where an album being added was found, as the server notes it: {via, place}; from a search, Lyrion's menus or the
// house's own lists, none (the server notes only the squatch's)
const VIA_KIND = { discover: "discover", front: "discover", artist: "artist", mag: "artist", album: "album", genre: "genre", label: "label", person: "person", show: "show", history: "log", record: "record", away: "away" };
function foundVia(sheetShelf) {
  let pg = current || {}, shelf = sheetShelf != null ? sheetShelf : tapShelf;
  if (pg.kind === "away" && sheetShelf == null) { shelf = (pg.from && pg.from.shelf) || ""; pg = pg.from || {}; } // an album page off the shelves: the page it was opened from
  const via = VIA_KIND[pg.kind] || "";
  if (!via) return {};
  const h1 = pg.el && pg.el.querySelector("h1"), title = h1 ? h1.textContent.trim().slice(0, 80) : "";
  return { via, place: via === "discover" ? shelf : via === "genre" || via === "artist" ? (pg.arg || title) : title };
}
function route() {
  const h = location.hash || "#/", prev = current;
  if (current) { current.scroll = main().scrollTop; current.el.hidden = true; }
  const parts = h.slice(2).split("/"), kind = parts[0] || "discover", arg = decodeURIComponent(parts.slice(1).join("/"));
  document.querySelectorAll("#rail a").forEach(a => a.classList.toggle("on", a.dataset.tab === kind || (kind === "discover" && a.dataset.tab === "discover") ||
    (kind === "genre" && a.dataset.tab === "genres") || (kind === "record" && a.dataset.tab === "vinyl") || (kind === "playlist" && a.dataset.tab === "playlists") || (kind === "podcast" && a.dataset.tab === "spoken")
    || (a.classList.contains("rail-more") && MORE_TABS.indexOf(kind) >= 0)));
  const pk = $("#rail a.phone-pick.on"), mo = $("#rail a.rail-more"); if (pk && mo) mo.classList.remove("on"); // the phone's own tab lit, not More
  let v = A.views.get(h);
  const fresh = !v || (kind === "discover" && Date.now() - A.homeAt > 15 * 60000);
  if (!v) {
    v = { el: document.createElement("div"), scroll: 0, kind };
    v.el.className = "view v-" + kind;
    main().appendChild(v.el);
    A.views.set(h, v);
  }
  v.at = Date.now();
  v.el.hidden = false; current = v;
  if (fresh) { v.arg = arg; v.from = prev && prev !== v ? { kind: prev.kind, arg: prev.arg, el: prev.el, shelf: tapShelf } : null; } // where it was opened from: the squatch's finds say so
  if (fresh) { v.scroll = 0; ((magOn() && MAG[kind]) || VIEWS[kind] || VIEWS.discover)(v.el, arg); }
  setTimeout(letterSpy, 60);
  if (fresh && kind === "artist" && arg && A.artistInfo && !onShelves(arg)) noteExplored({ kind: "artist", name: arg });
  main().scrollTop = v.scroll;
  v.el.classList.remove("enter"); void v.el.offsetWidth; v.el.classList.add("enter");
  // keep the dozen most recent pages; the tabs' own pages always
  const old = Array.from(A.views.entries()).filter(e => e[1] !== v && ["artist", "album", "genre", "person", "playlist", "show"].indexOf(e[1].kind) >= 0).sort((a, b) => b[1].at - a[1].at).slice(12);
  old.forEach(e => { e[1].el.remove(); A.views.delete(e[0]); });
}
// an album's or an artist's page: the bar's small title only once the big one has scrolled away under it (the bar then
// stays at the top, frosted), so the two never show together
let headT = 0;
function watchHead() {
  if (headT) return;
  headT = requestAnimationFrame(() => {
    headT = 0;
    if (!current || ["album", "away", "artist", "show"].indexOf(current.kind) < 0) return; // an album off the shelves (away) as one on them
    const big = $(".al-title, .hero h1", current.el), bar = $(".mast", current.el);
    if (!big || !bar) return;
    current.el.classList.toggle("scrolled", big.getBoundingClientRect().bottom < bar.getBoundingClientRect().bottom);
  });
}
function back() { if (history.length > 1) history.back(); else location.hash = "#/"; }
// every page's bar: as tall as the rail's logo and level with it; a way back where there is one, the title, a line or two
// beside it, and the page's own controls at the right
function pageBar(title, lines, right, back, cls) {
  return `<header class="mast">${back ? `<button class="backbtn" data-act="back" aria-label="${T("Back")}">${icon("back")}</button>` : ""}<div class="mast-name">${title}</div>
    <div class="mast-line">${lines.filter(Boolean).map(l => `<span>${l}</span>`).join("")}</div><span class="mast-acts ${cls || ""}">${right || ""}</span>${cls && cls.indexOf("search-bar") >= 0 ? "" : `<button class="mast-search" data-act="searchOpen" aria-label="${T("Search")}">${icon("search")}</button>`}</header>`;
}

const VIEWS = {};

/* ───────────────────────── Discover ───────────────────────── */
VIEWS.discover = function (el) {
  if (emptyShelves(el)) return;
  const when = new Date().toLocaleDateString(LOCALE, { weekday: "long", month: "long", day: "numeric" });
  el.innerHTML = `${pageBar(`<img class="mast-logo" src="logo.png" alt=""><span>Sound<em>squatch</em></span>`, [esc(when) + " &middot; " + edition(), `${nn(A.albums.length, "album")} &middot; ${nn(A.artists.length, "artist")}`],
    `<a class="pill gear" href="#/settings" aria-label="${T("Settings")}">${icon("gear")}</a><button class="pill" data-act="pickArtist" aria-label="${T("Random artist")}">${icon("person")}<span class="pl">${T("Random artist")}</span></button><button class="pill" data-act="surprise" aria-label="${T("Random album")}">${icon("dice")}<span class="pl">${T("Random album")}</span></button>`)}
    <div id="d-hero" class="hero skeleton"></div><div id="d-body"></div>`;
  A.homeAt = Date.now();
  settlingStrip(el);
  Promise.all([api("/api/home").catch(() => null), api("/api/cover").catch(() => null), api("/api/explored").catch(() => null)]).then(r => { A.home = r[0]; A.cover = r[1]; A.explored = (r[2] && r[2].explored) || []; drawDiscover(el); });
};
// the lead story's words, where it has none of its own: the opening of the album's review, else a few lines on the
// artist (what a printed lead would carry, and what fills the column beside the shorter stories)
function leadWords(el, x) {
  const box = $(".fp-top .fp-story.lead", el);
  if (!box || !x || box.querySelector("p") || !(x.album_id || x.name)) return;
  const put = text => {
    const first = String(text || "").split(/\n\s*\n/).filter(s => s.trim() && s.charAt(0) !== "§")[0];
    if (!first || !box.isConnected || box.querySelector("p")) return;
    const p = document.createElement("p"); p.textContent = standfirst(first, 460);
    const acts = box.querySelector(".fp-lead-acts"); acts ? box.insertBefore(p, acts.nextSibling) : box.appendChild(p); // the words under the buttons: Spin it in sight with the headline
  };
  const artist = () => { const who = x.artist || x.name; if (who) profile(who).then(p => put((p.wiki && p.wiki.extract) || (p.qobuz && p.qobuz.bio))).catch(() => {}); };
  if (x.album_id) api("/api/review?id=" + x.album_id).then(r => { if (r.review) put(r.review); else artist(); }).catch(artist);
  else artist();
}
// no albums at all: Lyrion's first scan still running (how far), or no music folder yet (where to set one). Asked
// again every ten seconds; the page starts over once there are albums
function emptyShelves(el) {
  if (A.albums.length) return false;
  const head = `<img class="load-logo" src="logo.png" alt=""><div class="mast-name"><span>Sound<em>squatch</em></span></div>`;
  const look = () => lms("", ["serverstatus", 0, 0]).then(s => {
    if (!el.isConnected) return;
    if (+s["info total albums"] > 0 && !s.rescan) return location.reload();
    const scanning = s.rescan, done = +s.progressdone || 0, total = +s.progresstotal || 0;
    el.innerHTML = `<div class="loading empty-shelves">${head}${scanning
      ? `<h2>${SERVER()} is reading your music</h2><p>${esc(s.progressname || T("The first scan"))}${total ? `: ${done.toLocaleString()} of ${total.toLocaleString()}` : ""}. Your library fills in as soon as it's done.</p>`
      : `<h2>${T("Your library is empty")}</h2><p>${isMA() ? T("Music Assistant has no music yet. Add a music source in its own Settings (your music folder, a streaming service) and let it scan") : T("Lyrion has no music yet. Add your music folder in Lyrion's own Settings (Basic Settings, Media Folders) and let it scan")}; Soundsquatch picks the albums up by itself.</p>`}</div>`;
    setTimeout(look, 10000);
  }).catch(() => setTimeout(look, 10000));
  el.innerHTML = `<div class="loading">${head}<p>${T("Looking through your library&hellip;")}</p></div>`;
  look();
  return true;
}
/* A new house's first hours: Soundsquatch is still gathering what it knows about the shelves (MusicBrainz answers one
   question a second). The first time a screen opens then, it says so; until it's done, Discover carries a slim strip of
   how far it has got. Gone by itself once it has settled. */
function settlingStrip(el) {
  api("/api/settling").then(s => {
    if (s.settled || !el.isConnected || el.querySelector(".settling")) return;
    A.settling = s;
    const done = s.albums ? (s.profiled / Math.max(1, s.artists)) * 0.5 + (1 - s.genres_left / s.albums) * 0.25 + (1 - s.credits_left / s.albums) * 0.25 : 0;
    const html = `<button class="settling" data-act="settlingWhy"><span class="settling-t"><b>${T("The squatch is exploring your library")}</b><span>${s.profiled.toLocaleString()} of ${nn(s.artists, "artist")} &middot; ${timeLeft(s.minutes)} to go</span></span><span class="settling-bar"><i style="width:${Math.round(done * 100)}%"></i></span></button>`;
    const at = el.querySelector(".fp-plate") || el.querySelector(".mast");
    if (at) at.insertAdjacentHTML("afterend", html); else el.insertAdjacentHTML("afterbegin", html);
    if (!store.get("sq-settling-told", false)) { store.set("sq-settling-told", true); ACT.settlingWhy(); }
  }).catch(() => {});
}
const timeLeft = m => m < 45 ? "under an hour" : m < 150 ? "an hour or two" : m < 420 ? T("a few hours") : T("most of a day"); // loose on purpose: MusicBrainz sets the pace
function nowArtist() { const t = curTrack(); return t && t.artist ? splitArtist(t.artist) : ""; }
// the artist a credit is by: "A feat. B" is A's; "A & B", "A, B", "A and B" is A's only when A is in your library, as
// "City and Colour", "Iron & Wine" and "Mumford & Sons" are one artist each
const splitArtist = s => creditArtist(s, onShelves); // the match block's rule
function drawDiscover(el) {
  if (magOn()) return VIEWS.front(el);
  const h = A.home || { rotation: [], back: [], rediscover: [], connections: [], beyond: [], decade_albums: [] };
  // the lead: an artist picked at random when asked for (until "Back to what's playing"), else what is playing, else the artist of the day
  // the top: the day's cover stories, turning; a random artist in their place when one is asked for
  if (A.cover) A.cover.stories = A.cover.stories.filter(st => st.kind !== "night" || on("features", "archive"));
  if (A.heroAlbum) drawAlbumHero($("#d-hero", el), A.heroAlbum);
  else if (A.heroPick) drawHero($("#d-hero", el), A.heroPick, T("Picked at random from your library"));
  else if (on("discover", "cover") && coverStories().length) drawCover($("#d-hero", el));
  else drawHero($("#d-hero", el), h.spotlight, T("Artist of the day"));
  const parts = {}, put = (k, html) => { parts[k] = html; }; // set in the house's order below
  if (on("discover", "stations") && A.stations && A.stations.stations.length) put("stations", section(T("The radio"), T("Stations"), shelf(A.stations.stations.map(stationCard).concat([newStationCard()]))));
  else if (on("discover", "stations") && on("features", "stations") && A.stations && A.settling && !A.settling.settled) put("stations", section(T("The radio"), T("Stations"), `<p class="dim squatch-note">${T("Stations come once the squatch has sniffed out your biggest genres.")}</p>`));
  if (on("discover", "because")) put("because", `<div id="d-because"></div>`); // filled once what's playing is known (becauseFill)
  if (on("discover", "heard")) put("heard", `<div id="d-heard"></div>`); // filled from the listening log (heardFill)
  if (on("discover", "rotation") && h.rotation.length) put("rotation", section(T("From the listening log"), T("On rotation"), shelf(h.rotation.map(n => face(n, "", nn(albumsBy(n).length, "album") + " " + T("in your library"))))));
  if (on("discover", "back") && h.back.length) put("back", section(T("Not finished"), T("Pick up where you left off"), shelf(h.back.map(id => albumCard(A.byId.get(id))))));
  if (on("discover", "new") && (h.new || []).length) put("new", section(T("Recent releases"), T("New from your artists"), shelf(h["new"].map(newCard))));
  PLUG_SHELVES.forEach(p => { if (on("discover", p.k) && A.cfg && A.cfg.have && A.cfg.have[p.have]) put(p.k, `<div id="d-${p.k}"></div>`); });
  if (on("discover", "spotlight") && h.spotlight && (A.heroPick || A.heroAlbum || (on("discover", "cover") && coverStories().length))) put("spotlight", `<div id="d-spot"></div>`); // the artist of the day, when something else leads
  if (on("discover", "vinyl") && physicalShelf()) put("vinyl", section(T("Let's get physical"), T("From the record shelf"), physicalShelf(), `<a class="more" href="#/vinyl">${T("All of them")}</a>`));
  if (on("discover", "found") && foundAlbums().length) put("found", section(T("Found by the squatch"), T("Recent discoveries"), shelf(foundAlbums().slice(0, 20).map(x => albumCard(x[0]))), `<a class="more" href="#/found">${T("All of them")}</a>`));
  if (on("discover", "fresh")) put("fresh", section(T("Just in"), T("New in your library"), shelf(newArrivals(20).map(arrivalCard)), `<a class="more" href="#/albums" data-act="recentAll">${T("All of them")}</a>`));
  if (on("discover", "rediscover") && h.rediscover.length) put("rediscover", section(T("Not heard lately"), T("Rediscover"), `<div class="mosaic">${h.rediscover.slice(0, 12).map((id, i) => albumCard(A.byId.get(id), i === 0 ? "big" : "")).join("")}</div>`));
  if (on("discover", "connections") && h.connections.length) put("connections", section(T("Who played with whom"), T("Connections"), `<div class="links">${h.connections.slice(0, 6).map(linkCard).join("")}</div>`));
  if (on("discover", "a1001") && h.a1001 && h.a1001.album) put("a1001", section(T("1001 Albums You Must Hear Before You Die"), T("Today's album"), card1001(h.a1001), "", "a1001-sec"));
  const sounds = (h.sounds && h.sounds.albums || []).map(id => A.byId.get(id)).filter(Boolean);
  if (on("discover", "sounds") && sounds.length) put("sounds", section(T("By ear"), T("Sounds like what you've been playing"), shelf(sounds.map(a => albumCard(a))), "", "sounds"));
  if (on("discover", "kexp") && (h.kexp || []).length) put("kexp", section(T("Live on KEXP"), T("Your artists in the studio"), shelf(h.kexp.map(kexpCard)), "", "kexp"));
  if (on("discover", "explored") && (A.explored || []).length) put("explored", section(T("Where you've been"), T("Recently explored"), shelf(A.explored.map(exploredCard))));
  if (on("discover", "beyond") && h.beyond.length) put("beyond", section(T("Not in your library yet"), T("Beyond your library"), shelf(h.beyond.filter(b => !isBanned(b.name)).map(beyondFace)), "", "beyond"));
  if (on("discover", "archive") && A.archive.length) put("archive", section(T("From the Internet Archive"), T("Live in your library"), shelf(A.archive.map(x => archCard(x)).concat(archBrowseCard())), `<a class="more" href="#/albums" data-act="tagFilter" data-v="@archive">${T("All of them")}</a>`));
  const loved = shuffled(A.albums.filter(a => albumRating(a) >= 5), seeded(h.date || ""));
  if (on("discover", "loved") && loved.length) put("loved", section(T("Rated the highest"), squatches() ? T("Five squatches") : T("Five stars"), shelf(loved.slice(0, 20).map(a => albumCard(a))), `<a class="more" href="#/albums" data-act="tagFilter" data-v="@top">${T("All of them")}</a>`));
  if (on("discover", "round") && (h.round || []).length) { // albums turning a round number this month, the oldest anniversaries first, each with its age
    const groups = h.round.map(r => [r.age, r.albums.map(id => A.byId.get(id)).filter(Boolean)]).filter(g => g[1].length);
    const cards = [].concat.apply([], groups.map(g => g[1].map(a => `<div class="rn"><span class="rn-age">${g[0]}</span>${albumCard(a)}</div>`)));
    if (cards.length) put("round", section(T("Round numbers"), groups.length === 1 ? `${cap(inWords(groups[0][0]))} this month` : T("This month's anniversaries"), shelf(cards.slice(0, 24))));
  }
  if (on("discover", "decade") && h.decade_albums.length) put("decade", section(T("A decade, drawn at random"), `The ${h.decade}s`, shelf(h.decade_albums.map(id => albumCard(A.byId.get(id))))));
  if (on("discover", "genre") && h.genre) {
    const g = shuffled(A.albums.filter(a => a[4] && (a[8] || []).indexOf(h.genre) >= 0), seeded(h.date || "")).slice(0, 16);
    if (g.length) put("genre", section(T("Genre of the day"), esc(h.genre), shelf(g.map(a => albumCard(a))), `<a class="more" href="#/genre/${encodeURIComponent(h.genre)}">${T("The whole bin")}</a>`));
  }
  $("#d-body", el).innerHTML = discOrder(false).filter(k => parts[k]).map(k => parts[k]).join("");
  becauseFill(el, "#d-because", html => html);
  heardFill(el, "#d-heard", (k, h, body) => section(k, h, body));
  PLUG_SHELVES.forEach(p => { if ($("#d-" + p.k, el)) plugShelf(p).then(html => { const box = $("#d-" + p.k, el); if (box) box.outerHTML = plugMark(p, html); }); });
  if ($("#d-spot", el)) profile(h.spotlight).then(p => { const box = $("#d-spot", el); if (box) box.outerHTML = spotlightHtml(p); }).catch(() => {});
}
/* CrystalGipsy's Lyrion plugins, by their Material home shelves: flat lists of albums, each played by its item id
   ([tag, "playlist", "play", "item_id:N"]). Listen Later's own list, ListenBrainz's fresh releases for you, Pitchfork's
   Best New Music. A shelf the plugin leaves empty is left out. */
const PLUG_SHELVES = [
  { k: "listenlater", have: "ll_shelf", tag: "LLHome", kicker: T("For another day"), title: T("Listen later"), badge: "" },
  { k: "lbfresh", have: "lbf", tag: "LBFForYou", kicker: T("From ListenBrainz"), title: T("Fresh releases for you"), badge: "ListenBrainz" },
  { k: "pitchfork", have: "pfr", tag: "PFRHsa", kicker: T("From Pitchfork"), title: T("Highly rated"), badge: "Pitchfork" }]; // every album it scores 8.0 or more (Best New Music too): several a week, where Best New Music alone is a few a month
A.plug = {}; // each shelf's items as last read (five minutes)
function plugItems(p) {
  const hit = A.plug[p.tag];
  if (hit && Date.now() - hit.at < 300000) return Promise.resolve(hit.items);
  // asked as this screen's room, once it's chosen: a first page drawn sooner asked as no player, and Lyrion turned that
  // away (502), leaving the Magazine's front without Listen later and Highly rated (2026-12-15)
  return roomSoon().then(() => A.room ? lms(A.room, [p.tag, "items", 0, 30]) : { loop_loop: [] }).then(r => {
    const items = (r.loop_loop || []).filter(it => it.id != null && (+it.isaudio || it.type === "playlist" || it.type === "audio"));
    A.plug[p.tag] = { at: Date.now(), items: items };
    return items;
  }).catch(() => []);
}
// "Artist – Album (2024)", "Artist - Album", "3. Artist - Album": the artist and the title
function plugName(name) {
  const s = String(name || "").replace(/^\d+\.\s+/, ""), m = s.match(/^(.*?)\s+[\u2013\u2014-]\s+(.*)$/);
  const t = m ? m[2] : s, y = t.match(/^(.*?)\s*\((\d{4})\)$/);
  return { artist: m ? m[1] : "", title: y ? y[1] : t, year: y ? y[2] : "" };
}
// a plugin's picture: Lyrion's own path as it is, anyone else's through Lyrion's image proxy (which fetches any host)
const plugPic = u => !u ? "" : R(u.charAt(0) === "/" ? u : /^https?:/.test(u) ? "/imageproxy/" + encodeURIComponent(u) + "/image.jpg" : "");
// a plugin's record that's on the shelves is drawn as the shelves' own card: its cover, its page, its play chip
const plugOwned = n => n.artist && (A.albums || []).find(a => plain(a[1]) === plain(n.title) && plain(a[2]) === plain(n.artist));
function plugCard(p, it) {
  const n = plugName(it.name), own = plugOwned(n);
  if (own) return albumCard(own, "q");
  const img = plugPic(it.image), mine = n.artist && onShelves(n.artist);
  return `<a class="card q" href="${awayHref(n.artist, n.title, img)}"><div class="art">${img ? `<img loading="lazy" decoding="async" src="${esc(img)}" alt="">` : `<div class="noart sq" title="${T("No cover found yet")}">${icon("squatch")}</div>`}<button class="chip" data-act="plugPlay" data-v="${esc(JSON.stringify({ tag: p.tag, id: it.id, name: n.title }))}" aria-label="${T("Spin it")}">${icon("play")}</button>${n.artist && n.title ? `<button class="chip chip-add" data-act="awayAddTo" data-v="${esc(JSON.stringify([n.artist, n.title, img || ""]))}" aria-label="${T("Add to…")}">${icon("queue")}</button>` : ""}
    ${mine && p.badge ? `<span class="badge">${T("Your artist")}</span>` : p.badge ? `<span class="badge">${p.badge}</span>` : ""}</div><div class="t">${esc(n.title)}</div><div class="s">${esc(n.artist)}${n.year ? " &middot; " + n.year : ""}</div></a>`;
}
// a plugin's shelf as drawn, marked so it can be drawn again where it is (an empty one leaves a hidden marker): what
// the house adds (Listen later) shows at once on every page open, not after the next reload
const PLUG_WRAP = {}; // how each page sets a section ("front": the magazine's)
function plugMark(p, html, page) {
  const mark = `data-plug="${p.k}" data-page="${page || ""}"`;
  return html ? html.replace(/^(\s*<\w+)/, "$1 " + mark) : `<div ${mark} hidden></div>`;
}
function plugRefresh(k) {
  const p = PLUG_SHELVES.find(x => x.k === k); if (!p) return;
  delete A.plug[p.tag];
  document.querySelectorAll(`[data-plug="${k}"]`).forEach(node => {
    const page = node.dataset.page;
    plugShelf(p, page ? PLUG_WRAP[page] : undefined).then(html => { if (node.isConnected) node.outerHTML = plugMark(p, html, page); }).catch(() => {});
  });
}
function plugShelf(p, wrap) { // wrap: how the page sets a section (the magazine front has its own)
  return plugItems(p).then(items => {
    if (!items.length) return "";
    // artists already on the shelves first (for the fresh releases and reviews; Listen Later keeps its own order)
    const shown = items.filter(it => p.k === "listenlater" || !isBanned(plugName(it.name).artist)); // Listen later is the house's own list: as it is
    const sorted = p.k === "listenlater" ? shown : shown.filter(it => onShelves(plugName(it.name).artist)).concat(shown.filter(it => !onShelves(plugName(it.name).artist)));
    return (wrap || section)(p.kicker, p.title, shelf(sorted.map(it => plugCard(p, it))));
  });
}
function newCard(r) {
  if (isBanned(r.artist)) return ""; // banned: not suggested
  const when = new Date(r.date + "T12:00"), soon = when > new Date();
  const date = (soon ? "Out " : "") + when.toLocaleDateString(LOCALE, { month: "short", day: "numeric" });
  return `<a class="card q" href="${awayHref(r.artist, r.title, r.cover)}"><div class="art"><img loading="lazy" decoding="async" src="${esc(pic(r.cover, 320))}" alt="">
    ${r.owned ? `<span class="badge">${T("In your library")}</span>` : r.qobuz ? `<span class="badge">${SVC()}</span>` : ""}${soon ? "" : awayChip(r.artist, r.title, r.cover)}</div><div class="t">${esc(r.title)}</div><div class="s">${esc(r.artist)} &middot; ${date}</div></a>`;
}
/* the cover: the day's stories, a spread each, turning every ten seconds (still while touched; swipe or tap a dot) */
const NUM = ["no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
  "seventeen", "eighteen", "nineteen"], TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"];
function inWords(n) { return n < 20 ? NUM[n] : TENS[Math.floor(n / 10)] + (n % 10 ? "-" + NUM[n % 10] : ""); }
const cap = s => s.charAt(0).toUpperCase() + s.slice(1);
const MON = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"];
// a cover story as a magazine spread: its picture across the whole page, the headline over it, and a mark of its own kind
// (a date stamp, a gig ticket, a sticker)
function coverSlide(st, i) {
  let kicker, head, title, by, bg, href, acts, stamp, text = st.text || "", credit = "";
  const when = st.date ? MON[+st.date.slice(5, 7) - 1] + " " + (+st.date.slice(8, 10)) : "";
  if (st.kind === "day") {
    kicker = T("On this day"); head = st.years ? (st.years === 1 ? T("One year ago today") : T("{years} years ago today", { years: cap(inWords(st.years)) })) : T("Released today");
    title = st.title; by = esc(st.artist); bg = cover(st.art, 1600); href = albumHref(st.album_id);
    acts = `<button class="btn" data-act="playAlbum" data-v="${st.album_id}">${icon("play")} ${T("Spin it")}</button><a class="btn ghost" href="${href}">${T("The record")}</a>`;
    stamp = `<div class="stamp-date"><b>${when}</b><span>${st.date.slice(0, 4)}</span></div>`;
  } else if (st.kind === "night") {
    kicker = T("On this night"); head = T(st.years === 1 ? "One year ago tonight" : "{years} years ago tonight", { years: cap(inWords(st.years)) });
    title = st.artist; by = T("Live at {venue}", { venue: esc(st.venue) }) + (st.place ? ", " + esc(st.place) : ""); bg = st.bg ? pic(st.bg, 1600) : pic(st.image, 640); href = "#/show/" + encodeURIComponent(st.id);
    A.shows[st.id] = A.shows[st.id] || { id: st.id, artist: st.artist, venue: st.venue, date: st.date, title: st.title, image: pic(st.image, 640), ctx: null };
    acts = `<a class="btn" href="${href}">${icon("play")} ${T("The show")}</a>`;
    text = text || (st.others ? `One of ${st.others + 1} shows in your Archive collections recorded on this date.` : "");
    stamp = `<div class="ticket"><div class="t-top">${T("Admit one")}</div><b>${esc(st.artist)}</b><span>${esc(st.venue)}</span><div class="t-foot">${when} ${st.date.slice(0, 4)}${st.place ? " &middot; " + esc(st.place.split(",")[0]) : ""}</div></div>`;
    credit = st.credit || "";
  } else if (st.kind === "born" || st.kind === "died") {
    // one of the shelves' people: a birthday (the living), or the day they died
    const of = st.member ? "of " + esc(st.artist) : "";
    kicker = st.kind === "born" ? T("Born on this day") : T("Remembered");
    head = st.kind === "born" ? cap(inWords(st.years)) + " today" : T(st.years === 1 ? "One year ago today" : "{years} years ago today", { years: cap(inWords(st.years)) });
    title = st.name; by = [of ? cap(of) : "", st.kind === "died" && st.born ? st.born + "–" + st.died : ""].filter(Boolean).join(" &middot; ");
    bg = st.pic ? pic(st.pic, 1600) : ""; href = artistHref(st.member ? st.artist : st.name);
    acts = `<button class="btn" data-act="shuffleArtist" data-v="${esc(st.artist)}">${icon("shuffle")} ${st.member ? esc(st.artist) : T("Their records")}</button><a class="btn ghost" href="${href}">${st.member ? T("The band") : T("Their page")}</a>`;
    stamp = st.kind === "born" ? `<div class="stamp-born"><span>${T("Born")}</span><b>${when}</b><span>${st.date.slice(0, 4)}</span></div>`
      : `<div class="stamp-memory"><span>${T("In memory")}</span><b>${esc(st.name)}</b><i>${st.born ? st.born + " – " : ""}${st.died}</i></div>`;
  } else if (st.kind === "home" || st.kind === "shelf") { // from the record shelf: the cover as Discogs has it
    const r = st.rec;
    kicker = st.kind === "home" ? T("Came home") : T("From the record shelf");
    head = st.kind === "home" ? cap(inWords(st.years)) + (st.years === 1 ? " year" : " years") + " ago today" : shelfWhen(r);
    title = st.title; by = esc(st.artist) + (st.year ? " &middot; " + st.year : ""); bg = pic(st.art, 1200); href = recordHref(r);
    text = shelfText(st);
    acts = (r[8] ? `<button class="btn" data-act="playAlbum" data-v="${r[8]}">${icon("play")} ${T("Spin it")}</button>` : "") + `<a class="btn ${r[8] ? "ghost" : ""}" href="${href}">${T("The record")}</a>`;
    stamp = `<div class="stamp-record"><span>${"From"}</span><b>${"the"}</b><span>${"shelf"}</span></div>`;
  } else {
    kicker = T("Record of the day"); head = st.lately === false ? T("Pulled from your library") : T("Not heard lately"); title = st.title; by = esc(st.artist) + (st.year ? " &middot; " + st.year : ""); bg = cover(st.art, 1600); href = albumHref(st.album_id);
    acts = `<button class="btn" data-act="playAlbum" data-v="${st.album_id}">${icon("play")} ${T("Spin it")}</button><a class="btn ghost" href="${href}">${T("The record")}</a>`;
    stamp = `<div class="stamp-record"><span>${T("Record")}</span><b>${"of the"}</b><span>${"day"}</span></div>`;
  }
  return `<div class="slide k-${st.kind}${i === 0 ? " on" : ""}" data-i="${i}"><div class="sl-bg"><img src="${esc(R(bg))}" alt=""></div><div class="sl-shade"></div>
    ${stamp}<div class="sl-text"><div class="kicker">${kicker}</div><div class="sl-head">${esc(head)}</div><h1><a href="${href}">${esc(title)}</a></h1><div class="sl-by">${by}</div>
      ${text ? `<p class="stand">${esc(standfirst(text, 220))}</p>` : ""}<div class="acts">${acts}</div></div>${credit ? `<div class="sl-credit">Photo: ${esc(credit)}</div>` : ""}</div>`;
}
// the day's stories from the server, then the record shelf's
const coverStories = () => ((A.cover && A.cover.stories) || []).concat(shelfStories());
function drawCover(box) {
  const stories = coverStories();
  box.className = "cover";
  box.innerHTML = `<div class="slides">${stories.map(coverSlide).join("")}</div>${stories.length > 1 ? `<div class="dots">${stories.map((s, i) => `<button class="${i === 0 ? "on" : ""}" data-act="coverGo" data-v="${i}" aria-label="${T("Story {n}", { n: i + 1 })}"></button>`).join("")}</div>` : ""}`;
  box.querySelectorAll(".sl-bg img").forEach(img => tint(img, img.closest(".slide")));
  A.coverAt = 0; clearInterval(A.coverT);
  const first = +((/[?&]slide=(\d)/.exec(location.search) || [])[1] || 0); // ?slide=N opens on that story (for looking at each)
  if (first) setTimeout(() => coverGo(first), 0);
  if (stories.length > 1 && !device.get("still", false)) A.coverT = setInterval(() => { if (!box.isConnected) return clearInterval(A.coverT); if (Date.now() > (A.coverHold || 0)) coverGo((A.coverAt + 1) % stories.length); }, 10000);
  let x0 = null;
  box.addEventListener("touchstart", e => { A.coverHold = Date.now() + 20000; x0 = e.touches[0].clientX; }, { passive: true });
  box.addEventListener("touchend", e => { if (x0 == null) return; const dx = e.changedTouches[0].clientX - x0; x0 = null;
    if (Math.abs(dx) > 50) coverGo((A.coverAt + (dx < 0 ? 1 : stories.length - 1)) % stories.length); }, { passive: true });
}
function coverGo(i) {
  const box = $(".cover", current && current.el); if (!box) return;
  A.coverAt = +i;
  box.querySelectorAll(".slide").forEach(s => s.classList.toggle("on", +s.dataset.i === A.coverAt));
  box.querySelectorAll(".dots button").forEach((d, j) => d.classList.toggle("on", j === A.coverAt));
}
function heroMeta(p) {
  const mb = p.mb || {}, bits = [];
  if (mb.type) bits.push(mb.type === "Group" ? "Band" : mb.type);
  if (mb.area) bits.push(esc(mb.area));
  if (mb.begin) bits.push(mb.begin + (mb.end ? "–" + mb.end : mb.ended ? "–" : T(" – present")));
  return bits.join(" &middot; ");
}
function drawHero(box, name, kicker) {
  if (!box) return;
  if (!name) { box.className = "hero empty"; box.innerHTML = ""; return; }
  box.dataset.name = name;
  profile(name).then(p => {
    if (box.dataset.name !== name) return;
    const text = (p.wiki && p.wiki.extract) || (p.qobuz && p.qobuz.bio) || "";
    const albums = albumsBy(name);
    const bg = p.hero ? `<img class="hero-img" src="${esc(pic(p.hero, 1600))}" data-focus="${esc(p.hero)}" alt="">` : albums.length ? `<img class="hero-img blur" src="${cover(albums[0][4], 300)}" alt="">` : "";
    box.className = "hero";
    box.innerHTML = `${bg}<div class="hero-shade"></div><div class="hero-text"><div class="kicker">${kicker}</div>
      <h1>${hearted(p.qobuz && p.qobuz.name || name, mk("artist", norm(p.qobuz && p.qobuz.name || name), "heart"), `<a href="${artistHref(name)}">`, "</a>")}</h1><div class="meta">${heroMeta(p)}</div>
      ${text ? `<p class="stand">${esc(standfirst(text, 260))}</p>` : ""}
      <div class="acts"><a class="btn" href="${artistHref(name)}">${T("Read about them")}</a>${albums.length ? `<button class="btn ghost" data-act="shuffleArtist" data-v="${esc(name)}">${icon("shuffle")} ${T("Shuffle their albums")}</button>` : ""}
      ${A.heroPick ? `<button class="btn ghost" data-act="heroBack">${T("Back to the cover story")}</button>` : ""}</div></div>`;
    const img = $(".hero-img", box); if (img) tint(img, box);
  }).catch(() => { box.className = "hero empty"; });
}
// a record drawn at random, as Discover's lead: its cover, what Wikipedia says of it, and another a tap away
function drawAlbumHero(box, id) {
  const a = A.byId.get(id); if (!box || !a) return;
  box.dataset.name = "album:" + id;
  const paint = review => {
    if (box.dataset.name !== "album:" + id) return;
    box.className = "hero with-cover";
    box.innerHTML = `<img class="hero-img blur" src="${cover(a[4], 300)}" alt=""><div class="hero-shade"></div><img class="hero-cover" src="${cover(a[4], 800)}" alt="">
      <div class="hero-text"><div class="kicker">${T("Picked at random from your library")}</div>
      <h1>${hearted(a[1], mk("album", albumKey(a), "heart"), `<a href="${albumHref(a[0])}">`, "</a>")}</h1>
      <div class="meta"><a href="${artistHref(a[2])}">${esc(a[2])}</a>${a[3] ? " &middot; " + esc(a[3]) : ""}${(a[8] || []).length ? " &middot; " + a[8].map(esc).join(", ") : ""}</div>
      ${review ? `<p class="stand">${esc(standfirst(review, 260))}</p>` : ""}
      <div class="acts"><button class="btn" data-act="playAlbum" data-v="${a[0]}">${icon("play")} ${T("Spin it")}</button><a class="btn ghost" href="${albumHref(a[0])}">${T("The record")}</a>
      <button class="btn ghost" data-act="surprise">${icon("dice")} ${T("Another")}</button><button class="btn ghost" data-act="heroBack">${T("Back to the cover story")}</button></div></div>`;
    const img = $(".hero-img", box); if (img) tint(img, box);
  };
  paint("");
  albumData(id).then(d => { if (d.review) paint(d.review); }).catch(() => {});
}
// Kindred spirits on Discover, once the first word of what's playing is in (a page drawn before it came had none, and
// went without); nothing playing, the place is let go
function becauseFill(el, sel, wrap) {
  stSoon().then(() => {
    const who = nowArtist(), box = $(sel, el);
    if (!box) return;
    if (!who) return box.remove();
    return profile(who).then(p => { const b = $(sel, el); if (!b) return; const html = becauseHtml(p); if (html) b.outerHTML = wrap(html); else b.remove(); });
  }).catch(() => {});
}
// Worth a closer look: albums by artists from beyond the library you've let play again and again this month (the server
// counts: two or more heard right through), each a cover with Spin it and the queue's button (Your library keeps it)
function heardFill(el, sel, wrap) {
  api("/api/heard-new").then(r => {
    const box = $(sel, el); if (!box) return;
    const xs = (r.albums || []).filter(x => !A.artistInfo.get(ak(splitArtist(x.artist))) && !isBanned(splitArtist(x.artist))).slice(0, 12);
    if (!xs.length) return box.remove();
    const card = x => qCard({ artist: x.artist, album: x.album, cover: x.cover }).replace(`<div class="s">${esc(x.artist)}</div>`, `<div class="s">${esc(x.artist)} &middot; ${T("played {n} times", { n: x.n })}</div>`);
    box.outerHTML = wrap(T("The squatch suggests"), T("Worth a closer look"), shelf(xs.map(card)));
  }).catch(() => { const b = $(sel, el); if (b) b.remove(); });
}
function becauseHtml(p) {
  const sim = sims(p).slice();
  if (!sim.length) return "";
  sim.sort((a, b) => (onShelves(b.name) ? 1 : 0) - (onShelves(a.name) ? 1 : 0));
  const name = (p.qobuz && p.qobuz.name) || p.name;
  return section(T("Because you're listening to {name}", { name: esc(name) }), T("Kindred spirits"), shelf(sim.map(simFace)));
}
function spotlightHtml(p) {
  const name = (p.qobuz && p.qobuz.name) || p.name, text = (p.wiki && p.wiki.extract) || (p.qobuz && p.qobuz.bio) || "";
  return `<section class="sec spot"><a class="spot-pic" href="${artistHref(name)}">${p.hero ? `<img loading="lazy" src="${esc(pic(p.hero, 1600))}" data-focus="${esc(p.hero)}" alt="">` : ""}</a>
    <div class="spot-text"><div class="kicker">${T("Artist of the day")}</div><h2><a href="${artistHref(name)}">${esc(name)}</a></h2><div class="meta">${heroMeta(p)}</div>
    ${dropcap(paras(standfirst(text, 700)).slice(0, 2))}<div class="mini">${albumsBy(name).slice(0, 6).map(a => `<a href="${albumHref(a[0])}"><img loading="lazy" src="${cover(a[4], 150)}" alt=""></a>`).join("")}</div></div></section>`;
}
const REL = { "member of band": ["member of", "members include"], collaboration: [T("collaborated in"), "a collaboration with"], "is person": ["also performs as", "the person behind"],
  "supporting musician": ["played alongside", "backed by"], subgroup: [T("grew out of"), "spawned"], founder: ["founded", T("founded by")], "vocal supporting musician": ["sang with", "sung with by"],
  "instrumental supporting musician": ["played for", "backed by"], tribute: [T("a tribute to"), "honored by"], "named after": ["named after", "gave its name to"] };
function relWords(type, dir) { const r = REL[type]; return r ? (dir === "backward" ? r[1] : r[0]) : String(type || T("linked to")).replace(/_/g, " "); }
// what someone did on a record, as a sentence's verb: "produced and mixed", "played violin on"
const ROLE_VERB = { producer: "produced", "co-producer": "co-produced", mixing: "mixed", engineer: "engineered", recording: "recorded", arranger: "arranged",
  "instrument arranger": "arranged", "vocal arranger": T("arranged the voices on"), conductor: "conducted", remixer: "remixed", vocals: T("sang on"), "lead vocals": T("sang on"),
  "background vocals": T("sang backing on"), "choir vocals": T("sang in the choir on"), concertmaster: T("led the strings on") };
const NOT_MUSIC = /copyright|publish|legal|misc|booking|manage|label|liner|photo|design|art direction|illustrat/i;
function roleWords(roles) {
  roles = [].concat.apply([], roles.map(r => r.split(", "))).filter((r, i, all) => all.indexOf(r) === i && !NOT_MUSIC.test(r));
  if (!roles.length) return T("worked on");
  // the role's own verb; else by its kind ("additional producer", "assistant engineer", "additional programming")
  const verb = r => ROLE_VERB[r] || (/produc/i.test(r) ? (/co-|additional/i.test(r) ? "co-produced" : "produced") : /mix/i.test(r) ? "mixed" : /engineer/i.test(r) ? "engineered"
    : /recording/i.test(r) ? "recorded" : /programming/i.test(r) ? "programmed" : /arrang/i.test(r) ? "arranged" : "");
  const done = roles.filter(verb).map(verb), played = roles.filter(r => !verb(r)).map(r => r.replace(/ \(.*\)$/, ""));
  const verbs = done.filter((v, i) => done.indexOf(v) === i).slice(0, 2), plain = verbs.filter(v => !/ on$/.test(v));
  if (verbs.length) return verbs.length === 2 && plain.length === 2 ? verbs.join(" and ") : verbs[0];
  return `played ${played.slice(0, 2).join(" and ")} on`;
}
// someone the shelves' credits share: one of its own artists sitting in on another's record, a session player, or a
// producer with a name; a song of each (a record, for a producer), and a button that plays them one after another
const CONN_KIND = { guest: T("Sitting in"), player: T("Session player"), producer: T("Producer") };
function linkCard(c) {
  if (CONN_KIND[c.kind]) {
    const href = c.kind === "guest" ? artistHref(c.name) : personHref(c);
    const line = o => o.song ? `${esc(roleWords(o.roles))} &ldquo;${esc(o.song.replace(/^["“]+|["”]+$/g, ""))}&rdquo;, from <a href="${artistHref(o.artist)}">${esc(o.artist)}</a>&rsquo;s <a href="${albumHref(o.album_id)}"><i>${esc(o.album)}</i></a>`
      : `${esc(roleWords(o.roles))} <a href="${artistHref(o.artist)}">${esc(o.artist)}</a>&rsquo;s <a href="${albumHref(o.album_id)}"><i>${esc(o.album)}</i></a>`;
    const songs = c.on.map(o => [o.album_id, o.n, o.song]);
    const info = c.kind === "guest" && A.artistInfo.get(ak(c.name)), img = c.photo || (info && info[3]) || "";
    return `<div class="link pcon"><div class="pc-head"><a class="pc-ph" href="${href}">${img ? `<img loading="lazy" decoding="async" src="${esc(pic(img, 320))}" alt="" onerror="this.remove()">` : ""}<span>${esc(c.name.slice(0, 1))}</span></a>
      <div><div class="kicker">${CONN_KIND[c.kind]}</div><a class="pc-name" href="${href}">${esc(c.name)}</a></div></div>
      <ul>${c.on.map(o => `<li>${line(o)}</li>`).join("")}</ul>
      <div class="pc-foot"><button class="pill" data-act="playConnection" data-v="${esc(JSON.stringify(songs))}">${icon("play")}<span class="pl">${songs.length > 1 ? `Spin these ${songs.length}` : T("Spin it")}</span></button>
      ${c.more ? `<a class="pc-more" href="${personHref(c)}">and ${c.more} more of your artists</a>` : ""}</div>
      ${(c.beyond || []).length ? `<div class="pc-beyond"><div class="kicker">${T("Beyond your library")}</div>${c.beyond.map(w => `<a class="pc-work" href="${awayHref(w.artist, w.title, w.cover)}">
        <span class="pc-art">${w.cover ? `<img loading="lazy" src="${esc(pic(w.cover, 120))}" alt="" onerror="this.remove()">` : ""}</span><span><b>${esc(roleWords(w.roles).replace(/ on$/, ""))}</b><i>${esc(w.title)}</i><em>${esc(w.artist)}${w.date ? " &middot; " + w.date.slice(0, 4) : ""}</em></span></a>`).join("")}</div>` : ""}</div>`;
  }
  return `<div class="link">${face(c.a, "", "", "sm")}<div class="rel"><span>${esc(relWords(c.type, c.dir))}</span>${c.attrs && c.attrs.length ? `<em>${esc(c.attrs.join(", "))}</em>` : ""}</div>${face(c.b, "", "", "sm")}</div>`;
}

/* ───────────────────────── a record off the shelves ─────────────────────────
   Opened like any album, wherever it was found (Qobuz, a plugin's shelf, a credit, a new release): on the shelves after
   all, its own album page; else Qobuz's release, set as an album page is in each look, with Spin it, Spin next, Add to
   Queue and Add to the library. */
VIEWS.away = function (el, arg) {
  let x; try { x = JSON.parse(arg); } catch (e) { x = ["", arg, ""]; }
  const artist = x[0] || "", title = x[1] || "", mag = magOn(), more = artist ? albumsBy(artist).filter(a => !a.archive) : [];
  const art = c => c ? `<img src="${esc(pic(c, 800))}" alt="">` : `<div class="noart big sq" title="${T("No cover found yet")}">${icon("squatch")}</div>`;
  const acts = big => (big ? `<button class="btn" data-act="awayAct" data-v="play">${icon("play")} ${T("Spin it")}</button>` : `<button class="al-spin" data-act="awayAct" data-v="play">${icon("play")} ${T("Spin it")}</button>`) + addToBtn({ k: "away" }, big) + banBtn({ k: "away" }, big)
    + (more.length ? `<button class="${big ? "btn ghost" : "pill"}" data-act="recMine" data-v="${esc(JSON.stringify([artist, title]))}">${T("It's one of mine…")}</button>` : ""); // the same record as one on the shelves, by another name
  const wait = gathering("small", T("The squatch is quietly gathering the details")); // while the service (the tracks) and Wikipedia (the story) are asked
  const rows = `<div class="tracks loading-rows">${wait}</div>`;
  const storyWait = mag ? `<div class="aw-story mag-body mag-review"><div class="mag-dept">${T("The story")}</div>${wait}</div>` : `<div class="aw-story sec review"><div class="kicker">${T("About the record")}</div>${wait}</div>`;
  const by = artist ? `<a href="${artistHref(artist)}">${esc(artist)}</a>` : "";
  el.innerHTML = mag ? `<article class="mag mag-al">${magRun(T("The Records"))}
    <div class="al-open"><figure class="mag-cover"><div class="album-art">${art(x[2])}</div></figure>
      <div class="al-head"><div class="mag-dept">${T("Not in your library")}</div><h1 class="mag-head mag-head-album">${esc(title)}</h1>
        <p class="mag-deck mag-album-deck">${by ? "By " + by : ""}<span class="aw-year"></span>.</p><div class="mag-by aw-facts"></div>
        <div class="al-acts aw-acts">${acts(false)}</div></div></div>
    <div class="al-body"><div class="al-main"><div class="mag-dept">${T("The tracks")}</div>${rows}${storyWait}</div>
    <aside class="al-aside">${more.length ? `<div class="mag-recs"><div class="ff-h">${T("In your library")}</div>${more.map(a => `<a class="mr" href="${albumHref(a[0])}"><img loading="lazy" src="${cover(a[4], 150)}" alt=""><span class="y">${a[3] || "&mdash;"}</span><b>${esc(a[1])}</b></a>`).join("")}</div>` : ""}</aside></div></article>`
    : `${pageBar(esc(title || "Album"), [T("Not in your library"), esc(artist)], "", true)}<div class="album-bg">${x[2] ? `<img src="${esc(pic(x[2], 150))}" alt="">` : ""}</div><div class="album">
    <div class="album-art">${art(x[2])}</div>
    <div class="album-head"><div class="kicker al-kick aw-facts">${T("Not in your library")}</div><h1 class="al-title">${esc(title)}</h1><div class="byline">${by.replace("<a ", `<a class="by al-by" `)}</div>
      <div class="acts aw-acts">${acts(true)}</div>${rows}</div></div>
    ${storyWait}${more.length ? section(T("Already in your library"), T("More by {name}", { name: esc(artist) }), shelf(more.map(a => albumCard(a)))) : ""}`;
  const img = $(".album-art img", el); if (img) tint(img, el);
  api("/api/away?" + new URLSearchParams({ artist: artist, album: title, cover: x[2] || "", player: A.room || "" })).then(r => {
    if (!el.isConnected) return;
    if (r.album_id) { history.replaceState(null, "", albumHref(r.album_id)); A.views.delete(location.hash); return route(); } // on the shelves after all
    el.away = r;
    if (!r.error && (r.tracks.length || r.qid)) noteExplored({ kind: "album", name: r.album || title, artist: r.artist || artist, cover: r.cover || x[2] || "" });
    const t = $(".tracks", el);
    if (!r.error && !r.tracks.length && r.qid) { // Qobuz plays it by its id, but no search lists this edition's songs
      if (t) t.outerHTML = `<p class="dim">${SVC()} doesn't list this edition's songs here. Spin it plays the whole record.</p>`;
    } else if (r.error || !r.tracks.length) {
      if (t) t.outerHTML = `<p class="dim">${r.error === "no Qobuz" ? (isMA() ? `Not in your library, and Music Assistant has no streaming service to find it on.` : `Not in your library, and Lyrion has no ${SVC()} plugin to find it on.`) : r.error === "failed" ? `${SVC()} didn't answer. The squatch knocked twice.` : `${SVC()} doesn't have this one.`} <a href="#/search" data-act="findWork" data-v="${esc(artist + " " + title)}">${T("Search for it")}</a></p>`;
      $(".aw-acts", el).hidden = true;
    } else {
      t.outerHTML = `<div class="tracks${mag ? " mag-tracks" : ""}">${r.tracks.map((s, i) => `<div class="trk" data-act="awayTrack" data-v="${s.k}"><span class="n">${s.n}</span><span class="tt">${esc(s.title)}</span>${s.secs ? `<span class="d">${mmss(s.secs)}</span>` : ""}<button class="trk-more" data-act="awayTrackMenu" data-v="${i}" aria-label="${T("More")}">${icon("more")}</button></div>`).join("")}</div>`;
      const d = r.details, facts = [d.type && d.type !== "Album" ? d.type : "", r.year, d.label, d.genre, d.length ? d.length.replace(/^0:/, "") : ""].filter(Boolean);
      const fact = v => v === d.label ? labelLinks(v) : esc(v); // its label, a way in to what else the label put out
      const f = $(".aw-facts", el); if (f) f.innerHTML = mag ? facts.filter(v => v !== r.year).map(fact).join(" &middot; ") + ` &middot; On ${SVC()}` : [esc(T("Not in your library"))].concat(facts.map(fact)).join(" &middot; ");
      const y = $(".aw-year", el); if (y && r.year) y.textContent = ", " + r.year;
      if (!x[2] && r.cover) $(".album-art", el).innerHTML = art(r.cover);
    }
    return api("/api/review?" + new URLSearchParams({ artist: r.artist || artist, album: r.album || title }));
  }).then(rv => {
    const box = $(".aw-story", el); if (!box || !el.isConnected) return;
    const review = paras((rv && rv.review) || "");
    if (!review.length) return box.remove(); // nothing written about it: the place it held goes
    box.outerHTML = mag ? `<div class="mag-body mag-review"><div class="mag-dept">${T("The story")}</div>${folded(review, 3, artist)}<div class="credit">${T("From Wikipedia")}</div></div>`
      : `<section class="sec review"><div class="kicker">${T("About the record")}</div>${folded(review, 3, artist)}<div class="credit">${T("From Wikipedia")}</div></section>`;
  }).catch(() => { const t = $(".tracks.loading-rows", el), b = $(".aw-story", el); if (t) t.outerHTML = `<p class="dim">${SVC()} didn't answer. The squatch knocked twice.</p>`; if (b) b.remove(); });
};
/* ───────────────────────── an artist ───────────────────────── */
VIEWS.artist = function (el, name) {
  let drawn = "", tries = 0; // tries: before anything draws (drawn at once from a profile still being gathered, it was read before it was set: an empty page, 2026-12-15)
  const draw = p => {
    const sig = JSON.stringify([p.hero, p.qobuz, p.mb, p.wiki, p.photos, p.heard, p.partial && tries < 40, p.rgs, p.kexp]);
    if (sig === drawn) return; // nothing new: the page stays as it is, its pictures and scroll untouched
    drawn = sig;
    const realName = (p.qobuz && p.qobuz.name) || name, mine = albumsBy(name).length ? albumsBy(name) : albumsBy(realName);
    const shows = A.archive.filter(x => norm(x.artist) === norm(realName) || norm(x.artist) === norm(name)); // their Archive favourites stand with their albums
    const text = (p.qobuz && p.qobuz.bio) || (p.wiki && p.wiki.extract) || "";
    const allTags = (p.mb && p.mb.genres) || [], hidden = p.hidden_tags || [];
    const genres = allTags.filter(g => hidden.indexOf(g) < 0).slice(0, 5);
    el.artistTags = { name, all: allTags.slice(0, 16), hidden }; // the page's own: a page kept and shown again keeps its artist
    const bg = p.hero ? `<img class="hero-img" src="${esc(pic(p.hero, 1600))}" data-focus="${esc(p.hero)}" alt="">` : p.thumb ? `<img class="hero-img blur" src="${esc(pic(p.thumb, 320))}" alt="">`
      : mine.length ? `<img class="hero-img blur" src="${cover(mine[0][4], 300)}" alt="">` : "";
    const rels = {};
    ((p.mb && p.mb.rels) || []).forEach(r => { const w = relWords(r.type, r.dir); (rels[w] = rels[w] || []).some(x => x.name === r.name) || rels[w].push(r); });
    const heard = p.heard || {};
    const who = mbx() ? `<button class="who-edit" data-act="artistWho">${p.lock ? T("Chosen by you") : T("Not them?")}</button>` : ""; // the page's one way to say it's someone else: on the credit's line
    const log = heard.plays ? `<span class="mast-stat"><b>${heard.plays}</b> ${heard.plays === 1 ? "play" : "plays"}${heard.last ? " &middot; " + T("last {date}", { date: new Date(heard.last * 1000).toLocaleDateString(LOCALE, { month: "short", day: "numeric" }) }) : ""}</span>` : "";
    // the page in tabs, as an album's is (a long side column of facts kept their records a long scroll down: issue #10):
    // the records first, the story with its facts beside it, then similar artists and photos where there are some
    const hasSims = sims(p).length > 0, hasPics = !!(p.photos && p.photos.length > 1);
    const tabs = [["records", T("The records")], ["story", T("The story")]].concat(hasSims ? [["similar", T("Similar artists")]] : []).concat(hasPics ? [["photos", T("Photos")]] : []);
    let atab = store.get("sq-art-tab", "records"); if (!tabs.some(t => t[0] === atab)) atab = "records";
    // their credits page (what they played on, their bands), the way back from its "Their own records" (mikes)
    const full = mbx() && p.mb && p.mb.mbid ? `<a class="pill" href="${personHref({ mbid: p.mb.mbid, name: realName })}">${icon("list")}<span class="pl">${T("Full credits")}</span></a>` : "";
    el.innerHTML = `${pageBar(esc(realName), [T("Artist"), mine.length ? `${nn(mine.length, "album")} in your library` : "Not in your library yet"], log + full, true)}<div class="hero tall">${bg}<div class="hero-shade"></div><button class="pic-edit" data-act="artistPic" aria-label="${T("Change their picture")}">${icon("edit")}</button><div class="hero-text"><div class="kicker">${heroMeta(p) || T("Artist")}</div>
        <h1>${hearted(realName, mk("artist", norm(realName), "heart"))}</h1>${allTags.length ? `<div class="genres">${genres.map(g => `<span>${esc(g)}</span>`).join("")}<button class="g-edit" data-act="artistTags" aria-label="${T("Choose their tags")}">${icon("edit")}</button></div>` : ""}
        <div class="acts">${mine.length ? `<button class="btn" data-act="shuffleArtist" data-v="${esc(name)}">${icon("shuffle")} ${T("Shuffle")}</button>` : `<button class="btn" data-act="spinBest" data-v="${esc(realName)}">${icon("play")} ${T("Their best-known song")}</button>`}
        ${mine.length ? `<button class="btn ghost" data-act="artistRadio" data-v="${esc(name)}">${icon("radio")} ${T("Artist radio")}</button>` : ""}
        ${mine.length ? `<button class="btn ghost" data-act="playAlbum" data-v="${mine[mine.length - 1][0]}">${icon("play")} ${T("Latest in your library")}</button>` : ""}
        ${banBtn({ k: "artist", artist: realName }, true)}
        ${on("features", "stations") ? `<button class="btn ghost seed-btn ${isSeed(realName) ? "on" : ""}" data-act="seedSheet" data-v="${esc(realName)}" aria-label="${T("Add to a station")}">${icon("radio_plus")}</button>` : ""}</div></div></div>
      <nav class="mag-tabs ar-tabs">${tabs.map(t => `<button class="${t[0] === atab ? "on" : ""}" data-act="arTab" data-v="${t[0]}">${t[1]}</button>`).join("")}</nav>
      <div class="ar-pane" data-tab="records" ${atab === "records" ? "" : "hidden"}>
      ${discography(mine, shows, p, realName) || (mine.length || shows.length ? "" : p.partial && tries < 40 ? gathering("small", T("The squatch is digging through the crates")) : hidden(`${SVC()} doesn't seem to have their records.`, name))}
      ${appearsOn(realName).length ? section(T("On other people's records"), T("Appears on"), shelf(appearsOn(realName).map(a => albumCard(a)))) : ""}
      <div id="ar-arch">${archShelf(archArtistCache.get(norm(realName)) && archArtistCache.get(norm(realName)).done)}</div>
      ${(p.kexp || []).length ? section(T("Live on KEXP"), T("In the studio"), shelf(p.kexp.map(kexpCard))) : ""}
      </div>
      <div class="ar-pane" data-tab="story" ${atab === "story" ? "" : "hidden"}>
      <div class="cols"><article class="story">${text ? folded(paras(text), 2, realName) : p.partial && tries < 40 ? gathering("small", T("The squatch is quietly gathering their story")) : has("mai") ? autoStoryBox(name, realName, who) : hidden(T("no one seems to have written their story yet."), name, who)}
        ${text && has("mai") ? `<button class="more-story" data-act="story" data-v="${esc(realName)}">${T("The full story")}</button><div class="full-story"></div>` : ""}
        ${text ? `<div class="credit">${[p.qobuz && p.qobuz.bio ? (p.qobuz.service === "tidal" ? "TIDAL" : "Qobuz") : "", p.wiki && p.wiki.extract ? "Wikipedia" : "", p.mb && p.mb.mbid ? "MusicBrainz" : ""].filter(Boolean).join(", ").replace(/^/, "Sources: ")}${who ? " &middot; " + who : ""}</div>` : ""}</article>
      <aside class="side">${topSongs(realName, false)}${heard.plays ? `<div class="box"><div class="kicker">${T("The listening log")}</div><div class="stat"><b>${heard.plays}</b> plays, <b>${heard.finished}</b> heard through${heard.skipped ? `, <b>${heard.skipped}</b> skipped early` : ""}</div>${heard.last ? `<div class="dim">last ${new Date(heard.last * 1000).toLocaleDateString(LOCALE, { month: "short", day: "numeric" })}</div>` : ""}</div>` : ""}
        ${Object.keys(rels).map(w => `<div class="box"><div class="kicker">${esc(w.charAt(0).toUpperCase() + w.slice(1))}</div>${rels[w].slice(0, 12).map(r => `<a class="rel-name ${onShelves(r.name) ? "own" : ""}" href="${relHref(r)}">${esc(r.name)}${r.begin ? ` <span>${r.begin}${r.end ? "–" + r.end : ""}</span>` : ""}</a>`).join("")}</div>`).join("")}
        ${p.mb && p.mb.homepage ? `<div class="box"><div class="kicker">${T("Website")}</div><div class="dim">${esc(p.mb.homepage.replace(/^https?:\/\/(www\.)?/, "").replace(/\/$/, ""))}</div></div>` : ""}</aside></div>
      </div>
      ${hasSims ? `<div class="ar-pane" data-tab="similar" ${atab === "similar" ? "" : "hidden"}>` : ""}
      ${sims(p).length ? section(T("If you like {name}", { name: esc(realName) }), T("Similar artists"), shelf(simOrder(sims(p)).map(simFace))) : ""}
      ${hasSims ? `</div>` : ""}
      ${hasPics ? `<div class="ar-pane" data-tab="photos" ${atab === "photos" ? "" : "hidden"}>` : ""}
      ${p.photos && p.photos.length > 1 ? section("", T("Photos"), `<div class="photos">${p.photos.map(x => `<img loading="lazy" decoding="async" src="${esc(pic(x.url, 640))}" alt="">`).join("")}</div>`) : ""}
      ${hasPics ? `</div>` : ""}
      ${p.partial ? `<p class="dim center">${T("More is on its way from MusicBrainz and Wikipedia&hellip;")}</p>` : ""}`;
    autoStory(el);
    el.dataset.artist = realName;
    const ap = archiveOf(realName); // their shows, once the plugin has looked (cached; the first look takes seconds)
    ap.then(shows => { ap.done = shows; const box = $("#ar-arch", el); if (box && el.isConnected) box.innerHTML = archShelf(shows); });
    const img = $(".hero-img", el); if (img) tint(img, el);
  };
  // drawn at once from a profile fetched before; one never fetched turns the disc until it has something, then fills in as it comes
  const known = A.profiles.get(norm(name)), info = A.artistInfo.get(ak(name));
  if (known && known.name) draw(known);
  else el.innerHTML = `${pageBar(esc(name), [T("Artist")], "", true)}${gathering()}`;
  el.redraw = () => { const p = A.profiles.get(norm(name)); if (p && p.name && drawn) { drawn = ""; draw(p); } }; // the house's word on its records changed: drawn again where it stands
  const load = () => profile(name).then(p => {
    if (!el.isConnected) return;
    if (drawn || !p.partial || p.qobuz || p.wiki || p.hero || tries > 8) draw(p); // a profile with nothing in it yet keeps the disc turning, a while
    if (p.partial && tries++ < 40) setTimeout(load, tries < 10 ? 1200 : 4000);
  }).catch(() => { if (!el.isConnected) return; if (lost++ < 3) return load(); if (!drawn) el.innerHTML = `${pageBar(esc(name), [T("Artist")], "", true)}<div class="empty-state"><h1>${esc(name)}</h1><p>${T("Couldn't reach the artist desk.")}</p></div>`; });
  let lost = 0;
  load();
};
// the house's 1001 Albums project: today's album, large, with how far the project has come; on the shelves it's
// theirs (its page, played from there), else its page from the streaming service
/* an artist's three best-known songs (the service's most played): each plays on a tap, its ⋯ the rest; the house's own
   copy where the shelves have it. Fetched once a visit; the place held meanwhile, and gone when there are none */
const topKept = new Map();
function topSongs(name, mag) {
  const k = norm(name), got = topKept.get(k);
  if (got === undefined) {
    topKept.set(k, null);
    api("/api/top-songs?" + new URLSearchParams({ name: name, player: A.room || "" })).then(r => { topKept.set(k, r.songs || []); fillTop(k); })
      .catch(() => { topKept.set(k, []); fillTop(k); });
  }
  if (got && !got.length) return "";
  return `<div class="top-songs ${mag ? "mag-recs" : "box"}" data-k="${esc(k)}" data-name="${esc(name)}">${mag ? `<div class="ff-h">${T("Best known")}</div>` : `<div class="kicker">${T("Best known")}</div>`}${got ? topRows(k, got) : gathering("small", T("The squatch is humming the hits"))}</div>`;
}
const topArt = t => { const a = t.mine && A.byId.get(t.album_id); return a ? cover(a[4], 150) : t.cover ? pic(t.cover, 160) : ""; }; // the shelves' cover for the house's own copy
const topRows = (k, songs) => songs.map((t, i) => `<div class="ts" data-act="topPlay" data-v="${esc(k)}:${i}">${topArt(t) ? `<img loading="lazy" src="${esc(topArt(t))}" alt="">` : `<span class="noart"></span>`}
  <span class="ts-w"><b>${esc(t.title)}</b><em>${esc([t.artist, t.album].filter(Boolean).join(" \u00b7 "))}${t.mine ? T(" &middot; in your library") : ""}</em></span><button class="trk-more" data-act="topMenu" data-v="${esc(k)}:${i}" aria-label="${T("More")}">${icon("more")}</button></div>`).join("");
function fillTop(k) {
  const songs = topKept.get(k) || [];
  document.querySelectorAll(".top-songs").forEach(box => {
    if (box.dataset.k !== k) return;
    if (!songs.length) return box.remove();
    const g = box.querySelector(".gather"); if (g) g.outerHTML = topRows(k, songs);
  });
}
const songKey = (title, artist) => norm(String(title || "").replace(/\s*[(\[].*?[)\]]/g, "")) + "|" + norm(artist || ""); // "Song (2004 Remaster)" is Song
const topSong = v => { const at = v.lastIndexOf(":"), k = v.slice(0, at), songs = topKept.get(k) || []; return [songs[+v.slice(at + 1)], k]; };
function card1001(x) {
  const open = x.album_id ? albumHref(x.album_id) : awayHref(x.artist, x.album, x.image);
  const spin = x.album_id ? `<button class="btn" data-act="playAlbum" data-v="${x.album_id}">${icon("play")} ${T("Spin it")}</button>`
    : `<button class="btn" data-act="awayChip" data-v="${esc(JSON.stringify([x.artist, x.album]))}">${icon("play")} ${T("Spin it")}</button>`;
  return `<div class="a1001"><a class="a1001-art" href="${open}">${x.image ? `<img loading="lazy" src="${esc(pic(x.image, 640))}" alt="">` : `<div class="noart sq" title="${T("No cover found yet")}">${icon("squatch")}</div>`}</a>
    <div class="a1001-text"><div class="kicker">No. ${x.day} of 1001${x.album_id ? T(" &middot; in your library") : ""}</div><h3><a href="${open}">${esc(x.album)}</a></h3>
      <div class="a1001-by"><a href="${artistHref(x.artist)}">${esc(x.artist)}</a>${x.year ? ", " + esc(x.year) : ""}</div>
      ${(x.genres || []).length ? `<div class="genres">${x.genres.map(g => `<span>${esc(g)}</span>`).join("")}</div>` : ""}
      <div class="acts">${spin}<a class="btn ghost" href="${esc(x.page)}" target="_blank" rel="noopener">${T("Your project")}</a></div></div></div>`;
}
// a Live on KEXP session: its picture, who, when and how long; it opens to its setlist, to play or put next
function kexpCard(x) {
  const art = x.image ? `<img loading="lazy" decoding="async" src="${esc(pic(x.image, 320))}" alt="">` : `<div class="noart sq" title="${T("No cover found yet")}">${icon("squatch")}</div>`;
  return `<div class="card q kx" role="button" tabindex="0" data-act="kexpOpen" data-v="${esc(JSON.stringify(x))}"><div class="art">${art}<span class="badge">KEXP</span></div><div class="t">${esc(x.artist)}</div><div class="s">${esc(x.date)}${x.mins ? ` &middot; ${x.mins} min` : ""}</div></div>`;
}
function archShelf(shows) {
  return shows && shows.length ? section(T("The Internet Archive"), `${T("Live on the Archive")} <span class="count-inline">${shows.length}</span>`, shelf(shows.map(x => archCard(x)))) : "";
}
// a place explored: an artist's circle, or a record's cover
const exploredCard = x => x.kind === "artist" ? face(x.name, x.cover, "explored") : qCard({ artist: x.artist, album: x.name, cover: x.cover });
// a page off the shelves opened: noted for Recently explored (the server leaves out what the shelves have)
const noteExplored = x => api("/api/explored", x).catch(() => {});
function qCard(r) {
  const art = r.cover ? `<img loading="lazy" decoding="async" src="${esc(pic(r.cover, 320))}" alt="">` : `<div class="noart sq" title="${T("No cover found yet")}">${icon("squatch")}</div>`;
  return `<a class="card q" href="${awayHref(r.artist, r.album, r.cover)}"><div class="art">${art}<span class="badge">${SVC()}</span>${awayChip(r.artist, r.album, r.cover)}</div><div class="t">${esc(r.album)}</div><div class="s">${esc(r.artist)}</div></a>`;
}

/* ───────────────────────── the magazine (a mock-up, at #/mag/NAME) ─────────────────────────
   An artist's page as a printed music magazine would run it: a running head, a headline and its standfirst, a framed
   photograph with its caption, the story in two columns with a drop cap and a pull quote, a fact file in the margin,
   and a buyer's guide to their albums in your library. Not linked from anywhere yet: the artist page stays as it is. */
// the magazine look, on this device: the pages it has its own way of setting (the rest keep theirs, under a running head)
const magOn = () => (/[?&]look=magazine/.test(location.search) || device.get("look", "classic") === "magazine") && !/[?&]look=classic/.test(location.search); // ?look= for a screenshot of either
const MAG = {};
function magRun(section) {
  const issue = Math.floor((Date.now() - new Date("2026-01-01").getTime()) / 86400000) + 1;
  const when = new Date().toLocaleDateString(LOCALE, { weekday: "long", day: "numeric", month: "long" });
  return `<header class="mag-run"><button class="backbtn" data-act="back" aria-label="${T("Back")}">${icon("back")}</button><span class="mr-name">Soundsquatch</span><span class="mr-sec">${section}</span><span class="mr-date">No. ${issue} &middot; ${edition()} &middot; ${esc(when)}</span><button class="mast-search" data-act="searchOpen" aria-label="${T("Search")}">${icon("search")}</button></header>`;
}
VIEWS.mag = function (el, name) {
  el.innerHTML = `<div class="mag">${gathering()}</div>`;
  let tries = 0; // a name never asked of is looked up as it opens: drawn again as its story, pictures and records arrive
  const load = () => profile(name).then(p => {
    if (!el.isConnected) return;
    const realName = (p.qobuz && p.qobuz.name) || name, mine = albumsBy(name).length ? albumsBy(name) : albumsBy(realName);
    let text = (p.qobuz && p.qobuz.bio) || (p.wiki && p.wiki.extract) || "";
    const signed = /\n?\s*(?:©|&copy;?)\s*([^/\n]+?)\s*\/\s*TiVo\s*$/.exec(text), writer = signed ? signed[1].trim() : "";
    if (signed) text = text.slice(0, signed.index);
    const list = paras(text).filter(x => x.indexOf("\u00a7 ") !== 0);
    const mb = p.mb || {}, heard = p.heard || {};
    const sentences = text.replace(/\s+/g, " ").match(/[^.!?]+[.!?]+(\s|$)/g) || [];
    const deck = standfirst(list[0] || "", 170);
    const quote = sentences.slice(2).map(x => x.trim()).filter(x => x.length > 70 && x.length < 170).sort((a, b) => b.length - a.length)[0] || "";
    const once = {}, members = (mb.rels || []).filter(r => r.type === "member of band" && r.dir === "backward" && !once[r.mbid || norm(r.name)] && (once[r.mbid || norm(r.name)] = 1)).map(r => `<a class="inlink" href="${relHref(r)}">${esc(r.name)}</a>`);
    el.artistTags = { name, all: (mb.genres || []).slice(0, 16), hidden: p.hidden_tags || [] }; // for the pickers: their picture, their tags
    const tags = ((mb.genres || []).filter(g => (p.hidden_tags || []).indexOf(g) < 0)).slice(0, 4);
    // kindred artists, Qobuz's: the ones new to the house first (the point is finding them), then the ones already here
    const vinylOnly = (A.vinylOnly || []).filter(r => norm(r[2]) === norm(realName) || norm(r[2]) === norm(name)).sort((x, y) => (x[3] || 9999) - (y[3] || 9999));
    const sim = sims(p), like = simOrder(sim);
    const shows = A.archive.filter(x => norm(x.artist) === norm(realName) || norm(x.artist) === norm(name));
    const tab = (/[?&]tab=(\w+)/.exec(location.search) || [])[1] || (mine.length || shows.length ? store.get("sq-mag-tab", "story") : (el.magTab || "records")); // ?tab= for a screenshot // nothing on the shelves: their records elsewhere first
    // the records by kind, each kind by date: the studio ones on The records, every live one (theirs, and the tapes) on Live
    const yearOf = a => a[3] || +((/^(\d{4})-\d\d-\d\d/.exec(a[1]) || [])[1] || 0); // a tape's year from its dated title
    const byYear = list => list.slice().sort((a, b) => (yearOf(a) || 9999) - (yearOf(b) || 9999));
    const kinds = { album: [], ep: [], comp: [], live: [] };
    mine.forEach(a => { const k = kindOf(a, p.rgs); (kinds[k] = kinds[k] || []).push(a); });
    const studio = kindsIn(kinds, [["album", "LPs"], ["ep", T("EPs & singles")], ["comp", T("Compilations")]]).filter(k => kinds[k[0]].length);
    // the buyer's guide: the shelves' records and Qobuz's (the ones not on the shelves, marked), each kind in the order they came out
    const items = discItems(mine, p, appearsOn(realName)), f = discF(items), bar = discBar(items);
    const entry = x => x.a ? `<li class="d-own"><button class="mag-spin" data-act="playAlbum" data-v="${x.a[0]}" aria-label="${T("Spin it")}">${icon("play")}</button><button class="mag-spin mag-add" data-act="addTo" data-v="${ctxAttr({ k: "album", id: x.a[0] })}" aria-label="${T("Add to…")}">${icon("queue")}</button><a href="${albumHref(x.a[0])}"><img loading="lazy" src="${cover(x.a[4], 300)}" alt=""><span class="y">${x.y || "&mdash;"}</span><b>${esc(x.a[1])}</b><em>${[(x.a[8] || [])[0] || "", (x.a[10] || []).length ? (x.a[10].length + 1) + " " + T("versions") : ""].filter(Boolean).join(" &middot; ")}</em></a></li>`
      : `<li class="d-q"><button class="mag-spin" data-act="awayChip" data-v="${esc(JSON.stringify([x.q.artist || realName, x.q.album, x.q.cover || ""]))}" aria-label="${T("Spin it")}">${icon("play")}</button><button class="mag-spin mag-add" data-act="awayAddTo" data-v="${esc(JSON.stringify([x.q.artist || realName, x.q.album, x.q.cover || ""]))}" aria-label="${T("Add to…")}">${icon("queue")}</button><a class="mag-away" href="${awayHref(x.q.artist || realName, x.q.album, x.q.cover)}">${x.q.cover ? `<img loading="lazy" src="${esc(pic(x.q.cover, 320))}" alt="">` : `<span class="noart"></span>`}<span class="y">${x.y || "&mdash;"}</span><b>${esc(x.q.album)}</b><em class="q-tag">On ${SVC()}</em></a></li>`;
    const guideK = (k, word) => `<div class="disc-k${discHas(items[k])}"><h2>${word} <span>${items[k].length}</span></h2><ol>${items[k].map(entry).join("")}</ol></div>`;
    const recKinds = kindsIn(items, [["album", "LPs"], ["ep", T("EPs & singles")], ["comp", T("Compilations")]]).filter(k => items[k[0]].length);
    const kx = p.kexp || [], studioCount = recKinds.reduce((n, k) => n + items[k[0]].length, 0), liveCount = items.live.length + shows.length + kx.length;
    const credit = /wikimedia/.test(p.hero || "") ? "Wikimedia Commons" : /qobuz/.test(p.hero || "") ? "Qobuz" : /tidal/.test(p.hero || "") ? "TIDAL" : /discogs/.test(p.hero || "") ? "Discogs" : "";
    // a long story folds after its opening (The Beatles' ran 45 screens on an iPhone, their kindred artists after it all):
    // about 1,600 characters, two paragraphs at least, and only when there's a good deal more; Read more… opens the rest in place
    let shown = 0, upTo = 0;
    while (upTo < list.length && (upTo < 2 || shown < STORY_FOLD)) shown += list[upTo++].length;
    const rest = list.slice(upTo), fold = rest.reduce((n, x) => n + x.length, 0) > STORY_FOLD_MIN;
    const open = fold ? list.slice(0, upTo) : list, half = Math.min(Math.max(Math.ceil(open.length / 2), 2), open.length);
    const para = (x, i) => i === 0 ? `<p class="dc">${linked(x, realName)}</p>` : `<p>${linked(x, realName)}</p>`;
    const body = open.slice(0, half).map(para).join("")
      + (quote ? `<blockquote class="pull">&ldquo;${esc(quote.replace(/[.]$/, ""))}&rdquo;</blockquote>` : "")
      + open.slice(half).map((x, i) => para(x, i + half)).join("")
      + (fold ? `<div class="story-rest" hidden>${rest.map(x => `<p>${linked(x, realName)}</p>`).join("")}</div><button class="more-story" data-act="storyMore">${T("Read more…")}</button>` : "");
    const going = p.partial && tries < 40; // still asking: the disc turns where the story and the records will be
    const fact = (k, v) => v ? `<div class="ff-row"><dt>${k}</dt><dd>${v}</dd></div>` : "";
    el.innerHTML = `<article class="mag">
      ${magRun(T("The Artists"))}
      <div class="mag-dept">${T("Profile")}</div>
      <h1 class="mag-head">${esc(realName)}</h1>
      ${deck ? `<p class="mag-deck">${esc(deck)}</p>` : ""}
      <div class="mag-by">${T("Words")} <b>${writer ? esc(writer) + "</b> for <b>AllMusic" : p.qobuz && p.qobuz.bio ? "Qobuz" : "Wikipedia"}</b>${credit ? ` &middot; ${T("Photograph")} <b>${credit}</b>` : ""} &middot; ${mine.length ? `${T("Shelved")} <b>${nn(mine.length, "record")}</b>` : T("Not in your library yet")}${mbx() ? ` &middot; <button class="who-edit" data-act="artistWho">${p.lock ? T("Chosen by you") : T("Not them?")}</button>` : ""}</div>
      <nav class="mag-tabs">${[["story", T("The story"), ""], ["records", T("The records"), studioCount], ["live", "Live", liveCount]].filter(t => t[0] !== "live" || t[2]).map(t =>
        `<button class="${t[0] === tab ? "on" : ""}" data-act="magTab" data-v="${t[0]}">${t[1]}${t[2] ? ` <span>${t[2]}</span>` : ""}</button>`).join("")}
        <div class="mag-actbar">${mine.length ? `<button data-act="shuffleArtist" data-v="${esc(name)}">${icon("play")} ${T("Spin a record")}</button><button data-act="artistRadio" data-v="${esc(name)}">${icon("radio")} ${T("Their radio")}</button>` : `<button data-act="spinBest" data-v="${esc(realName)}">${icon("play")} ${T("Their best-known song")}</button>`}
          ${on("features", "stations") ? `<button class="seed-btn ${isSeed(realName) ? "on" : ""}" data-act="seedSheet" data-v="${esc(realName)}">${icon("radio_plus")} ${T("Add to a station")}</button>` : ""}${mbx() && mb.mbid ? `<button data-act="fullCredits" data-v="${esc(personHref({ mbid: mb.mbid, name: realName }))}">${icon("list")} ${T("Full credits")}</button>` : ""}<button data-act="banMenu" data-v="${ctxAttr({ k: "artist", artist: realName })}">${icon("ban")} ${T("Squatchblock")}</button>
          ${p.hero ? "" : `<button data-act="artistPic">${icon("person")} ${T("Choose a picture")}</button>`}</div></nav>
      <div class="mag-page" data-tab="story" ${tab === "story" || (tab === "live" && !liveCount) ? "" : "hidden"}>
      ${p.hero ? `<figure class="mag-fig"><button class="pic-edit" data-act="artistPic" aria-label="${T("Change their picture")}">${icon("edit")}</button><img src="${esc(pic(p.hero, 1600))}" data-focus="${esc(p.hero)}" alt=""><figcaption>${esc(realName)}${mb.area ? ", " + T("of {place}", { place: esc(mb.area) }) : ""}${mb.begin ? ", " + (mb.end ? `${mb.begin}–${mb.end}` : T("{year} to the present", { year: mb.begin })) : ""}.</figcaption></figure>` : ""}
      <div class="mag-cols">
        <div class="mag-body">${body || (going ? gathering("small", T("The squatch is quietly gathering their story")) : has("mai") ? autoStoryBox(name, realName) : hidden(T("no one seems to have written their story yet."), name))}${body && has("mai") ? `<button class="more-story"${fold ? " hidden" : ""} data-act="story" data-v="${esc(realName)}">${T("The full story")}</button><div class="full-story"></div>` : ""}</div>
        <aside class="mag-side"><div class="ff"><div class="ff-h">${T("Fact file")}</div><dl>
          ${fact(mb.type === "Person" ? T("Born") : T("Formed"), mb.begin ? esc(mb.begin) + (mb.area ? ", " + esc(mb.area) : "") : "")}
          ${fact(mb.end ? (mb.type === "Person" ? T("Died") : T("Disbanded")) : "", mb.end ? esc(mb.end) : "")}
          ${fact(T("Members"), members.length ? members.slice(0, 6).join(", ") + (members.length > 6 ? "…" : "") : "")}
          ${(mb.genres || []).length ? fact(T("Sounds like"), tags.map(esc).join(", ") + ` <button class="g-edit ff-edit" data-act="artistTags" aria-label="${T("Choose their tags")}">${icon("edit")}</button>`) : ""}
          ${fact(T("In the house"), heard.plays ? `${heard.plays} plays, ${heard.finished} heard through${heard.last ? ", " + T("last {date}", { date: new Date(heard.last * 1000).toLocaleDateString(LOCALE, { month: "short", day: "numeric" }) }) : ""}` : T(T("Not played yet")))}
        </dl></div>${topSongs(realName, true)}
        ${studio.length ? `<div class="mag-recs"><div class="ff-h">${T("The records")}</div>${studio.map(k => `<div class="mr-k">${k[1]}</div>${byYear(kinds[k[0]]).map(a =>
          `<a class="mr" href="${albumHref(a[0])}"><img loading="lazy" src="${cover(a[4], 150)}" alt=""><span class="y">${yearOf(a) || "&mdash;"}</span><b>${esc(a[1])}</b></a>`).join("")}`).join("")}</div>` : ""}
        ${vinylOnly.length ? `<div class="mag-recs"><div class="ff-h">Only on ${A.physWord}</div>${vinylOnly.map(r =>
          `<a class="mr" href="#/record/${r[0]}">${r[4] ? `<img loading="lazy" src="${esc(pic(r[4], 150))}" alt="">` : `<i class="mr-blank"></i>`}<span class="y">${r[3] || "&mdash;"}</span><b>${esc(r[1])}<em>${esc(r[5] || "")}</em></b></a>`).join("")}</div>` : ""}</aside>
      </div></div>
      <div class="mag-page" data-tab="records" ${tab === "records" ? "" : "hidden"}>
      ${recKinds.length ? `<section class="mag-guide disc" data-f="${f}"><div class="mag-dept">${T("Buyer's guide")}</div>${bar}${recKinds.map(k => guideK(k[0], k[1])).join("")}${discHidden(items, (p.qobuz && p.qobuz.name) || p.name || realName)}</section>` : going ? gathering("small", T("The squatch is digging through the crates")) : hidden(`${SVC()} doesn't seem to have their records.`, name)}
      ${appearsOn(realName).length ? `<section class="mag-guide"><div class="mag-dept">${T("Appears on")}</div><ol class="mag-appears">${appearsOn(realName).map(a => `<li class="d-own"><button class="mag-spin" data-act="playAlbum" data-v="${a[0]}" aria-label="${T("Spin it")}">${icon("play")}</button><button class="mag-spin mag-add" data-act="addTo" data-v="${ctxAttr({ k: "album", id: a[0] })}" aria-label="${T("Add to…")}">${icon("queue")}</button><a href="${albumHref(a[0])}"><img loading="lazy" src="${cover(a[4], 300)}" alt=""><span class="y">${a[3] || "&mdash;"}</span><b>${esc(a[1])}</b><em>${esc(a[2])}</em></a></li>`).join("")}</ol></section>` : ""}</div>
      ${liveCount ? `<div class="mag-page" data-tab="live" ${tab === "live" ? "" : "hidden"}><section class="mag-guide"><div class="mag-dept">${T("On stage")}</div>
        ${items.live.length ? `<div class="disc" data-f="${f}">${items.live.some(x => x.q) ? bar : ""}${guideK("live", T("Live records"))}</div>` : ""}
        ${shows.length ? `<h2>${T("From the Internet Archive")} <span>${shows.length}</span></h2><div class="grid">${shows.map(x => archCard(x)).join("")}</div>` : ""}
        ${kx.length ? `<h2>Live on KEXP <span>${kx.length}</span></h2><div class="grid">${kx.map(kexpCard).join("")}</div>` : ""}</section></div>` : ""}
      ${like.length ? `<section class="mag-like"><div class="mag-dept">${T("If you like {name}", { name: esc(realName) })}</div><h2>${T("Kindred spirits")} <span>${T("{n} new to you", { n: like.filter(simNew).length })}</span></h2>
        <div class="faces">${like.map(x => `<div>${simFace(x)}</div>`).join("")}</div></section>` : ""}
    </article>`;
    autoStory(el);
    if (p.partial && tries++ < 40) setTimeout(load, tries < 10 ? 1200 : 4000);
  }).catch(() => { if (!el.isConnected) return; if (lost++ < 3) return load(); el.innerHTML = `<div class="mag"><p class="dim">${T("The presses jammed.")}</p></div>`; });
  let lost = 0;
  el.redraw = () => { tries = 40; load(); }; // the house's word on its records changed: drawn again where it stands (the profile's kept)
  load();
};

/* the lead story as long as the column beside it: when its own words run short, it goes on about the artist (the band,
   for a member) a paragraph at a time, once the pictures beside it have loaded and their height is known */
function fillLead(el, lead) {
  const l = $(".fp-story.lead", el), also = $(".fp-also", el);
  const who = lead.kind === "born" || lead.kind === "died" ? (lead.member ? lead.artist : lead.name) : lead.kind === "pickArtist" ? lead.name : lead.artist;
  if (!l || !also || !who) return;
  const bottom = e => Math.max.apply(null, Array.from(e.children).map(c => c.getBoundingClientRect().bottom).concat([e.getBoundingClientRect().top]));
  const loaded = Array.from(also.querySelectorAll("img")).map(i => i.complete ? 1 : new Promise(r => { i.onload = i.onerror = r; }));
  Promise.all([whoIs(who), Promise.all(loaded)]).then(r => {
    const found = r[0][1], name = r[0][0], text = (found.qobuz && found.qobuz.bio) || (found.wiki && found.wiki.extract) || "";
    if (!text || !l.isConnected || bottom(l) >= bottom(also) - 120) return;
    const box = document.createElement("div");
    box.className = "fp-about";
    box.innerHTML = `<div class="mag-dept">${T("About {name}", { name: esc(lead.member ? lead.artist : name) })}</div>`;
    l.insertBefore(box, $(".fp-theirs", l));
    const ps = paras(text).filter(x => x.charAt(0) !== "\u00a7"); // not the section headings tidy() marks
    // a phone: the column is below, not beside, so matching its height made a very long page. One paragraph, the rest
    // a tap away (Read more), in place
    if (also.getBoundingClientRect().top >= l.getBoundingClientRect().bottom - 20) {
      // a few lines, however long the first paragraph (AllMusic's can run 1,900 characters, QA 2026-12-20)
      const head = standfirst(ps[0], 300), cut = head !== ps[0], rest = (cut ? [ps[0]] : []).concat(ps.slice(1));
      box.insertAdjacentHTML("beforeend", `<p class="fp-about-head">${esc(head)}</p>${rest.length ? `<div class="rest" hidden>${rest.map(x => `<p>${esc(x)}</p>`).join("")}</div><button class="more-story" data-act="unfoldAbout">${T("Read more")}</button>` : ""}`);
      return;
    }
    for (const para of ps) {
      if (bottom(l) >= bottom(also) - 120) break;
      const p = document.createElement("p");
      p.textContent = para;
      box.appendChild(p);
      if (box.querySelectorAll("p").length > 1 && bottom(l) > bottom(also) + 120) { p.remove(); break; } // not far past it either
    }
    if (!box.querySelector("p")) box.remove();
    else box.insertAdjacentHTML("beforeend", `<a class="more" href="${artistHref(lead.member ? lead.artist : name)}">${T("Their page")}</a>`);
  }).catch(() => {});
}

/* what a front-page story is about, so one set aside stays out whichever heading it would come back under: the
   album, a record on the shelf, a show, a person */
function storyKey(x) {
  if (x.album_id) return "a:" + x.album_id;
  if (x.kind === "night") return "show:" + (x.id || norm(x.artist || ""));
  if (x.title) return "t:" + norm(x.artist || "") + "|" + norm(x.title);
  return x.kind + ":" + norm(x.name || x.artist || "");
}
MAG.artist = (el, name) => VIEWS.mag(el, name);
MAG.discover = el => { A.homeAt = Date.now(); VIEWS.front(el); };
/* the front page as a magazine sets it (a mock-up, at #/front): the nameplate, the day's lead story with its picture and
   an index of the issue beside it, the other stories as shorter pieces, then the departments in columns: the radio, what
   the house is playing, new records, round numbers, records not heard lately; the artist of the day at the foot. */
VIEWS.front = function (el) {
  if (emptyShelves(el)) return;
  el.innerHTML = `<div class="mag"><p class="dim">${T("Going to press&hellip;")}</p></div>`;
  Promise.all([api("/api/home"), api("/api/cover").catch(() => ({ stories: [] })), A.stations ? Promise.resolve(A.stations) : loadStations().catch(() => null), api("/api/explored").then(x => { A.explored = x.explored || []; }).catch(() => {})]).then(r => {
    if (!el.isConnected) return;
    const h = r[0], hid = new Set(h.front_hidden || []), stories = (r[1].stories || []).filter(st => (st.kind !== "night" || on("features", "archive")) && !hid.has(storyKey(st))), st = (A.stations && A.stations.stations) || [];
    A.frontHidden = hid;
    const issue = Math.floor((Date.now() - new Date("2026-01-01").getTime()) / 86400000) + 1;
    const date = new Date().toLocaleDateString(LOCALE, { weekday: "long", day: "numeric", month: "long", year: "numeric" });
    // beside the lead's Spin it: another lead story in its place, a record or an artist drawn at random (nothing plays)
    const leadOthers = () => `<button class="fp-spin" data-act="surprise">${icon("dice")} ${T("Another record")}</button><button class="fp-spin" data-act="pickArtist">${icon("person")} ${T("Another artist")}</button>${picked || A.heroPick ? `<button class="fp-spin" data-act="heroBack">${T("Back to today's paper")}</button>` : ""}`;
    // every story can be heard from where it stands (QA 2026-12-20: a birthday or a show had only a link): the album, a
    // record of the artist's (the band's, for a member), the show's page with its Spin it
    const spinOf = x => {
      const who = x.member ? x.artist : x.name;
      if (x.album_id) return `<button class="fp-spin" data-act="playAlbum" data-v="${x.album_id}">${icon("play")} ${T("Spin it")}</button>`;
      if ((x.kind === "born" || x.kind === "died" || x.kind === "pickArtist") && who && albumsBy(who).length) return `<button class="fp-spin" data-act="spinRecordOf" data-v="${esc(who)}">${icon("play")} ${T("Spin a record")}</button>`;
      if (x.kind === "night" && x.id) return `<a class="fp-spin" href="#/show/${encodeURIComponent(x.id)}">${icon("play")} ${T("Hear the show")}</a>`;
      return "";
    };
    const story = (x, big) => {
      const ago = when => { // today, tonight
        if (!x.years) return "";
        const v = { years: cap(inWords(x.years)) }, one = x.years === 1;
        return when === "tonight" ? (one ? T("One year ago tonight") : T("{years} years ago tonight", v)) : (one ? T("One year ago today") : T("{years} years ago today", v));
      };
      const k = { day: [T("On this day"), ago("today"), x.title, x.artist, albumHref(x.album_id), cover(x.art, big ? 1600 : 600)],
        night: [T("On this night"), ago("tonight"), x.artist, T("Live at {venue}", { venue: x.venue }) + (x.place ? ", " + x.place.split(",")[0] : ""), "#/show/" + encodeURIComponent(x.id || ""), x.bg ? pic(x.bg, big ? 1600 : 640) : pic(x.image, 640)],
        record: [T("Record of the day"), x.lately === false ? T("Pulled from your library") : T("Not heard lately"), x.title, x.artist + (x.year ? ", " + x.year : ""), albumHref(x.album_id), cover(x.art, big ? 1600 : 600)],
        pick: [T("Picked at random"), T("From your library"), x.title, x.artist + (x.year ? ", " + x.year : ""), albumHref(x.album_id), cover(x.art, big ? 1600 : 600)],
        home: [T("Came home"), ago("today"), x.title, x.artist + (x.year ? ", " + x.year : ""), x.rec && recordHref(x.rec), x.art && pic(x.art, big ? 1200 : 600)],
        shelf: [T("From the record shelf"), x.rec && shelfWhen(x.rec), x.title, x.artist + (x.year ? ", " + x.year : ""), x.rec && recordHref(x.rec), x.art && pic(x.art, big ? 1200 : 600)],
        pickArtist: [T("Picked at random"), T("From your library"), x.name, nn(albumsBy(x.name).length, "album") + " " + T("in your library"), artistHref(x.name), ""],
        born: [T("Born on this day"), T("{years} today", { years: cap(inWords(x.years)) }), x.name, x.member ? T("Of {band}", { band: x.artist }) : "", artistHref(x.member ? x.artist : x.name), x.pic ? pic(x.pic, big ? 1600 : 640) : ""],
        shelfpick: [x.dept, x.when, x.title, x.artist + (x.year ? ", " + x.year : ""), albumHref(x.album_id), cover(x.art, big ? 1600 : 600)],
        died: [T("Remembered"), ago("today"), x.name, (x.member ? T("Of {band}", { band: x.artist }) + " · " : "") + (x.born ? x.born + "–" + x.died : ""), artistHref(x.member ? x.artist : x.name), x.pic ? pic(x.pic, big ? 1600 : 640) : ""] }[x.kind];
      if (!k) return "";
      const text = x.text ? standfirst(x.text, big ? 300 : 150) : x.kind === "night" && x.others ? T("One of {n} shows in your Archive collections recorded on this date.", { n: x.others + 1 })
        : x.rec ? shelfText(x) : "";
      const hide = big ? "" : `<button class="fp-hide" data-act="frontHide" data-v="${esc(storyKey(x))}" aria-label="${T("Take it off the front page")}">${icon("close")}</button>`;
      return `<article class="fp-story ${big ? "lead" : ""}${x.spare && !big ? " fp-spare" : ""}">${hide}<a href="${k[4]}">${k[5] ? `<figure${x.album_id || x.rec ? ` class="sq"` : ""}><img src="${esc(R(k[5]))}" alt=""></figure>` : ""}</a>
        <div class="mag-dept">${k[0]}</div><div class="fp-when">${esc(k[1])}</div><h2><a href="${k[4]}">${esc(k[2])}</a></h2><div class="fp-by">${esc(k[3])}</div>${big ? `<div class="fp-lead-acts">${spinOf(x)}${leadOthers()}</div>` : ""}${text ? `<p>${esc(text)}</p>` : ""}${big ? leadShelf(x, text) : spinOf(x)}</article>`;
    };
    // under the lead story, the artist's albums in your library (the band's, for a member): the story goes on from the
    // words to the music, and the column doesn't stop short beside a long one; fewer when the words are long
    const leadShelf = (x, text) => {
      const who = x.kind === "born" || x.kind === "died" ? (x.member ? x.artist : x.name) : x.kind === "pickArtist" ? x.name : x.artist;
      const theirs = who ? albumsBy(who).filter(a => a[0] !== x.album_id && a[4]) : [];
      const n = Math.min(theirs.length, (text || "").length > 220 ? 3 : 6);
      if (!n) return "";
      return `<div class="fp-theirs"><div class="mag-dept">${x.member ? `With ${esc(x.artist)}, in your library` : x.kind === "day" || x.kind === "record" || x.kind === "pick" ? `More by ${esc(who)}` : T("In your library")}</div>
        <div class="grid">${theirs.slice(-n).reverse().map(a => albumCard(a)).join("")}</div></div>`;
    };
    const picked = A.heroAlbum && A.byId.get(A.heroAlbum);
    let lead = picked ? { kind: "pick", album_id: picked[0], title: picked[1], artist: picked[2], art: picked[4], year: picked[3], text: "" }
      : A.heroPick ? { kind: "pickArtist", name: A.heroPick } : stories[0];
    const rest = shelfStories().filter(x => !hid.has(storyKey(x))).concat(picked || A.heroPick ? stories : stories.slice(1)); // the record shelf's, when there is one, at the head of the column
    const cards = ids => ids.map(id => A.byId.get(id)).filter(Boolean);
    // a column never left bare: without a record shelf (Discogs) or the Archive's shows, often only the lead comes, so
    // it's made up to three from what every house has, its shelves: an anniversary, the newest arrival, the decade and
    // the genre of the day, then a record at random (the same all day)
    const used = new Set([lead && lead.album_id].concat(rest.map(x => x.album_id)).filter(Boolean));
    // three beside the lead (with no lead story, the first of them leads), and one more when that leaves an odd number:
    // the spare is shown only where the column runs two across (an iPad upright), where an odd one left a hole beside
    // the last (Chad, 2026-12-24); beside the lead, or as a phone's list, any number sits well. The ones set aside
    // with their ✕ stay out
    const natural = Math.max(lead ? 3 : 4, rest.length), even = natural + ((natural + (lead ? 0 : 1)) % 2);
    let want = even;
    const add = (a, dept, when) => { if (rest.length < want && a && a[4] && !used.has(a[0]) && !hid.has("a:" + a[0])) { used.add(a[0]); rest.push({ kind: "shelfpick", dept: dept, when: when, album_id: a[0], title: a[1], artist: a[2], year: a[3], art: a[4] }); } };
    if (rest.length < want) {
      const day = seeded("column" + (h.date || ""));
      // one from each department, in turn; one set aside with its ✕ gives way to the next of its own department (another
      // round number, the next newest), not to the department below (Chad: Hotel California made way for a decade)
      const one = (pairs, dept) => { const n = rest.length; pairs.some(p => { add(p[0], dept, p[1]); return rest.length > n; }); }; // [album, its line]
      one([].concat.apply([], (h.round || []).map(g => cards(g.albums).map(a => [a, `${cap(inWords(g.age))} years old this month`]))), T("Round numbers"));
      one(A.albums.filter(a => a[11]).sort(SORTS.added[1]).slice(0, 20).map(a => [a, T("New in your library")]), T("Just in"));
      if (h.decade) shuffled(cards(h.decade_albums || []), day).forEach(a => add(a, T("A decade, drawn at random"), `The ${h.decade}s`));
      if (h.genre) shuffled(A.albums.filter(a => (a[8] || []).indexOf(h.genre) >= 0), day).forEach(a => add(a, T("Genre of the day"), h.genre));
      shuffled(A.albums, day).forEach(a => add(a, T("Picked at random"), T("From your library")));
    }
    if (rest.length > natural) rest[rest.length - 1].spare = true; // (the lead not yet taken from them: natural counts it)
    if (!lead) lead = rest.shift();
    const mini = (a, sub) => `<a class="fp-mini" href="${albumHref(a[0])}"><img loading="lazy" src="${cover(a[4], 150)}" alt=""><span><b>${esc(a[1])}</b><em>${esc(sub || a[2])}</em></span></a>`;
    const round = [].concat.apply([], (h.round || []).map(g => cards(g.albums).map(a => [g.age, a]))).slice(0, 6);
    const sections = [["radio", T("On the radio")], ["playing", T("What the house is playing")], ["new", T("New records")], ["round", T("Round numbers")], ["lately", T("Not heard lately")], ["artist", T("Artist of the day")]];
    const sec = (dept, title, body, cls) => `<section class="fp-sec ${cls || ""}"><div class="mag-dept">${dept}</div><h3>${title}</h3>${body}</section>`;
    // the sections in the house's order (Settings, Discover), each only while it's on and has something to show
    const P = {}, D = k => on("discover", k);
    if (D("fresh") && newArrivals(1).length) P.fresh = sec(T("Just in"), `${T("Recently added")} <a class="fp-all" href="#/albums" data-act="recentAll">${T("All of them")}</a>`, shelf(newArrivals(20).map(arrivalCard)));
    if (D("found") && foundAlbums().length) P.found = sec(T("Found by the squatch"), `${T("Recent discoveries")} <a class="fp-all" href="#/found">${T("All of them")}</a>`, shelf(foundAlbums().slice(0, 20).map(x => albumCard(x[0]))));
    const top = shuffled(A.albums.filter(a => albumRating(a) >= 5), seeded(h.date || ""));
    if (D("loved") && top.length) P.loved = sec(T("Rated the highest"), `${squatches() ? T("Five squatches") : T("Five stars")} <a class="fp-all" href="#/albums" data-act="tagFilter" data-v="@top">${T("All of them")}</a>`, shelf(top.slice(0, 20).map(a => albumCard(a))));
    if (D("vinyl") && physicalShelf()) P.vinyl = sec(T("Let's get physical"), `${T("From the record shelf")} <a class="fp-all" href="#/vinyl">${T("All of them")}</a>`, physicalShelf());
    if (D("a1001") && h.a1001 && h.a1001.album) P.a1001 = sec(T("1001 Albums You Must Hear Before You Die"), T("Today's album"), card1001(h.a1001));
    const sounds = (h.sounds && h.sounds.albums || []).map(id => A.byId.get(id)).filter(Boolean);
    if (D("sounds") && sounds.length) P.sounds = sec(T("By ear"), T("Sounds like what you've been playing"), shelf(sounds.map(a => albumCard(a))));
    if (D("explored") && (A.explored || []).length) P.explored = sec(T("Where you've been"), T("Recently explored"), shelf(A.explored.map(exploredCard)));
    if (D("kexp") && (h.kexp || []).length) P.kexp = sec(T("Live on KEXP"), T("Your artists in the studio"), shelf(h.kexp.map(kexpCard)));
    if (D("stations") && st.length) P.stations = sec(T("On the radio"), T("Stations"), shelf(st.map(stationCard).concat([newStationCard()])));
    else if (D("stations") && on("features", "stations") && A.settling && !A.settling.settled) P.stations = sec(T("On the radio"), T("Stations"), `<p class="dim squatch-note">${T("Stations come once the squatch has sniffed out your biggest genres.")}</p>`);
    if (D("spotlight") && h.spotlight) P.spotlight = `<section class="fp-artist" id="fp-artist"><div class="mag-dept">${T("Artist of the day")}</div></section>`;
    if (D("rotation") && (h.rotation || []).length) P.rotation = sec(T("What the house is playing"), T("On rotation"), `<div class="fp-faces">${h.rotation.slice(0, 8).map(n => face(n, "", nn(albumsBy(n).length, "album") + " " + T("in your library"))).join("")}</div>`);
    if (D("new") && (h["new"] || []).length) P["new"] = sec(T("New records"), T("Recent releases"), `<div class="fp-covers">${h["new"].slice(0, 6).map(newCard).join("")}</div>`);
    if (D("back") && (h.back || []).length) P.back = sec(T("Pick up where you left off"), T("Back to it"), shelf(cards(h.back).map(a => albumCard(a))));
    PLUG_SHELVES.forEach(p => { if (D(p.k) && A.cfg && A.cfg.have && A.cfg.have[p.have]) P[p.k] = `<div id="fp-${p.k}"></div>`; });
    if (D("round") && round.length) P.round = sec(T("Round numbers"), T("This month's anniversaries"), shelf(round.map(x => `<div class="rn"><span class="rn-age">${x[0]}</span>${albumCard(x[1])}</div>`)));
    if (D("because")) P.because = `<div id="fp-because"></div>`;
    if (D("heard")) P.heard = `<div id="fp-heard"></div>`;
    if (D("archive") && on("features", "archive")) P.archive = sec(T("From the Internet Archive"), T("Live in your library"), shelf(A.archive.map(x => archCard(x)).concat(archBrowseCard())));
    if (D("rediscover") && (h.rediscover || []).length) P.rediscover = sec(T("Not heard lately"), T("Rediscover"), `<div class="mosaic">${cards(h.rediscover.slice(0, 5)).map((a, i) => albumCard(a, i === 0 ? "big" : "")).join("")}</div>`);
    if (D("beyond") && (h.beyond || []).length) P.beyond = sec(T("Not in your library yet"), T("Beyond your library"), shelf(h.beyond.filter(b => !isBanned(b.name)).map(beyondFace)));
    if (D("connections") && (h.connections || []).length) P.connections = sec(T("Who played with whom"), T("Connections"), `<div class="links">${h.connections.slice(0, 6).map(linkCard).join("")}</div>`);
    if (D("decade") && (h.decade_albums || []).length) P.decade = sec(T("A decade, drawn at random"), `The ${h.decade}s`, shelf(cards(h.decade_albums).map(a => albumCard(a))));
    if (D("genre") && h.genre) P.genre = sec(T("Genre of the day"), `<a href="#/genre/${encodeURIComponent(h.genre)}">${esc(h.genre)}</a>`, shelf(shuffled(A.albums.filter(a => a[4] && (a[8] || []).indexOf(h.genre) >= 0), seeded(h.date || "")).slice(0, 16).map(a => albumCard(a))));
    // On rotation and Out lately side by side whenever one follows the other
    const order = discOrder(true).filter(k => P[k]), body = [];
    for (let i = 0; i < order.length; i++) {
      const k = order[i], n = order[i + 1];
      if ((k === "rotation" && n === "new") || (k === "new" && n === "rotation")) { body.push(`<div class="fp-pair">${P[k]}${P[n]}</div>`); i++; } else body.push(P[k]);
    }
    const frontBody = body.join("\n");
    el.innerHTML = `<article class="mag fp">
      <header class="fp-plate"><h1>Sound<em>squatch</em></h1>
        <div class="fp-line fp-tag"><a class="fp-gear" href="#/settings" aria-label="${T("Settings")}">${icon("gear")}</a><button class="fp-search" data-act="searchOpen">${icon("search")}<span>${T("Find something to listen to: an artist, an album, a song, a show")}</span></button></div>
        <div class="fp-house" hidden></div></header>
      <div class="fp-top"><div class="fp-leadcol">${lead ? story(lead, true) : `<p class="dim">${T("No stories today.")}</p>`}</div>
        <div class="fp-also">${rest.map(x => story(x, false)).join("")}</div></div>
      ${frontBody}
    </article>`;
    if (lead) fillLead(el, lead);
    PLUG_SHELVES.forEach(p => { if ($("#fp-" + p.k, el)) plugShelf(p, sec).then(html => { const box = $("#fp-" + p.k, el); if (box) box.outerHTML = plugMark(p, html, "front"); }).catch(() => {}); });
    PLUG_WRAP.front = sec;
    if (lead && lead.kind === "pickArtist") profile(lead.name).then(p => { // the artist picked: their picture over the lead
      const a = $(".fp-story.lead > a", el), img = p.hero || p.thumb; if (a && img && !a.querySelector("img")) a.innerHTML = `<figure><img src="${esc(pic(img, 1600))}" alt=""></figure>`;
    }).catch(() => {});
    becauseFill(el, "#fp-because", html => html.replace('<section class="sec', '<section class="sec fp-sec'));
    heardFill(el, "#fp-heard", (k, h, body) => sec(k, h, body));
    if (h.spotlight) profile(h.spotlight).then(p => {
      const box = $("#fp-artist", el); if (!box) return;
      const text = (p.qobuz && p.qobuz.bio) || (p.wiki && p.wiki.extract) || "";
      box.insertAdjacentHTML("beforeend", `<a class="fp-artist-body" href="${artistHref(h.spotlight)}">${p.hero ? `<img src="${esc(pic(p.hero, 1600))}" data-focus="${esc(p.hero)}" alt="">` : ""}<div class="fp-artist-text"><h2>${esc((p.qobuz && p.qobuz.name) || h.spotlight)}</h2><p>${esc(standfirst(paras(text)[0] || "", 150))}</p><span class="fp-more">${T("Read the profile")}</span></div></a>`);
      if (albumsBy(h.spotlight).length) box.insertAdjacentHTML("beforeend", `<div class="fp-artist-acts"><button class="pill" data-act="shuffleArtist" data-v="${esc(h.spotlight)}">${icon("shuffle")} ${T("Spin a record")}</button></div>`); // as the classic look's Artist of the day
    }).catch(() => {});
    leadWords(el, lead);
    settlingStrip(el);
    houseStrip(el);
  }).catch(() => { el.innerHTML = `<div class="mag"><p class="dim">${T("The presses jammed.")}</p></div>`; });
};
// a record on the shelf, as fully as an album's page: its cover and pressing, then tabs for its tracks (by side, with
// their credits and those the turntable has heard), its story, the credits, the pressing's particulars (labels, barcodes,
// the run-out groove), its videos and its plays; more by the artist at the foot. A back arrow to where you came from.
// which digital album a record is, when the matching got it wrong or found none: chosen here, kept by the record
function vinylLinkLine(r, alb) {
  const linked = pressDetails(r).linked, choices = albumsBy(r[2]).length;
  if (!linked && !choices && !alb) return "";
  return `<div class="rec-link-line dim">${linked ? (alb ? T("You chose this digital album.") : T("You said there's no digital copy.")) + " " : ""}<button class="link-btn" data-act="vinylPick" data-v="${r[0]}">${alb ? T("Not this album?") : T("The digital album is…")}</button>${linked ? ` &middot; <button class="link-btn" data-act="vinylLink" data-v="${r[0]}" data-what="forget">${T("Let it match again")}</button>` : ""}</div>`;
}
VIEWS.record = function (el, id) {
  const r = (A.physical || []).find(x => String(x[0]) === String(id));
  if (!r) { el.innerHTML = `${pageBar(T("Records"), [], "", true)}<p class="dim center">${T("That record isn't in the collection any more.")}</p>`; return; }
  const d = pressDetails(r), title = r[1].trim(), alb = r[8] && A.byId.get(r[8]), tab = store.get("sq-rec-tab", "tracks");
  const more = A.physical.filter(x => norm(x[2]) === norm(r[2]) && x[0] !== r[0]), digital = albumsBy(r[2]).filter(a => a[0] !== r[8] && !A.physical.some(x => x[8] === a[0]));
  const pane = (k, html) => `<div class="rec-pane" data-tab="${k}" ${tab === k ? "" : "hidden"}>${html}</div>`;
  el.innerHTML = `${pageBar(esc(title), [esc(r[2]), esc(shortFormat(r))], `<a class="pill" href="https://www.discogs.com/release/${r[0]}" target="_blank" rel="noopener">${T("Discogs")}</a>`, true)}
    <div class="record-page">
    <div class="record-art">${r[4] ? `<img src="${esc(pic(r[4], 1200))}" alt="">` : `<div class="noart sq" title="${T("No cover found yet")}">${icon("squatch")}</div>`}</div>
    <div class="record-text"><div class="kicker">${icon("disc")} ${alb ? `On ${esc(formatWord(r).toLowerCase())}` : `On ${esc(formatWord(r).toLowerCase())} only`}</div>
      <h1>${esc(title)}</h1><a class="record-by" href="${artistHref(r[2])}">${esc(r[2])}</a>
      ${vinylLinkLine(r, alb)}${alb ? `<a class="rec-digital" href="${albumHref(alb[0])}">${cover(alb[4], 150) ? `<img src="${cover(alb[4], 150)}" alt="">` : ""}<span><em>${T("Also in your library")}</em><b>${esc(alb[1])}</b><i>${[cap(sourceWords(alb[9])), alb[6] || ""].filter(Boolean).map(esc).join(" &middot; ")}</i></span></a>` : ""}
      <dl class="rec-facts">${[["Year", recordYear(r) && recordYear(r) !== r[3] ? T("{year} (this pressing {pressing})", { year: recordYear(r), pressing: r[3] }) : r[3] || ""], ["Format", r[5] + (d.t ? ", " + Array.from(new Set(d.t.split(/,\s*/))).join(", ") : "")], ["Label", r[6]],
        [T("Genre"), (d.s || d.g || []).join(", ")], ["Added", r[7] ? new Date(r[7] + "T12:00:00").toLocaleDateString(LOCALE, { month: "long", day: "numeric", year: "numeric" }) : ""]]
        .filter(x => x[1]).map(x => `<dt>${x[0]}</dt><dd>${esc(String(x[1]))}</dd>`).join("")}<dt class="rec-more-dt" hidden></dt></dl>
      <div class="acts">${alb ? `<button class="btn" data-act="playAlbum" data-v="${alb[0]}">${icon("play")} ${T("Spin the digital one")}</button>` : streams() ? `<a class="btn" href="${awayHref(r[2], title, r[4])}">${icon("play")} ${T("The digital one, on")} ${SVC()}</a>` : ""}
        ${A.tt && A.tt.record && A.tt.record.id === r[0] ? `<button class="btn ghost" data-act="openNp">${icon("disc")} ${T("On the turntable now")}</button>` : ""}</div>
      <p class="rec-stats dim"></p></div></div>
    <nav class="mag-tabs rec-tabs">${[["tracks", T("The tracks")], ["story", T("The story")], ["credits", T("Credits")], ["pressing", T("The pressing")], ["videos", T("Videos")], ["plays", T("Plays")]].map(t =>
      `<button class="${t[0] === tab ? "on" : ""}" data-act="recTab" data-v="${t[0]}">${t[1]}</button>`).join("")}</nav>
    ${["tracks", "story", "credits", "pressing", "videos", "plays"].map(k => pane(k, gathering("small"))).join("")}
    ${more.length || digital.length ? `<section class="sec rec-shelf"><div class="kicker">${T("Also yours")}</div><h2>More by ${esc(r[2])}</h2>${shelf(more.map(x => vinylCard(x)).concat(digital.map(a => albumCard(a))))}</section>` : ""}`;
  const img = $(".record-art img", el); if (img) tint(img, el);
  api("/api/record?id=" + r[0]).then(x => {
    if (!el.isConnected) return;
    const heard = {}; (x.spins || []).forEach(sp => sp.songs.forEach(s => { if (s[1]) heard[s[1]] = (heard[s[1]] || 0) + 1; }));
    const set = (k, html) => { const p = $(`.rec-pane[data-tab="${k}"]`, el); if (p) p.innerHTML = html; };
    const c = x.community || {}, plays = x.plays || {};
    $(".rec-stats", el).innerHTML = [plays.n ? `Played ${nn(plays.n, "time")} on the turntable, last ${esc(plays.last)}` : "", c.have ? `${c.have.toLocaleString()} have it on Discogs, ${c.want.toLocaleString()} want it` : "", c.votes ? `rated ${c.rating.toFixed(1)} by ${c.votes}` : ""].filter(Boolean).join(" &middot; ");
    let side = null;
    set("tracks", (x.tracks || []).length ? `<div class="tracks rec-tracks">${x.tracks.map(t => {
      if (t.type !== "track") return `<div class="disc">${esc(t.title)}</div>`;
      const s = (/^[A-Za-z]+/.exec(t.pos) || [""])[0].toUpperCase(), head = s && s !== side ? `<div class="disc">Side ${esc(s)}</div>` : ""; side = s || side;
      const playing = ttNowPos(r[0]) === t.pos; // on the turntable now: this song
      return `${head}<div class="trk ${playing ? "now" : ""}" data-pos="${esc(t.pos)}"><span class="n">${playing ? EQ : esc(t.pos)}</span><span class="tt">${esc(t.title)}${t.artists ? `<em>${esc(t.artists)}</em>` : ""}${t.credits.length ? `<em>${esc(t.credits.map(c => c[1] + ": " + c[0]).join("; "))}</em>` : ""}</span>
        ${heard[t.pos] ? `<span class="heard" title="${T("Heard on the turntable")}">${icon("disc")} ${heard[t.pos]}</span>` : ""}<span class="d">${esc(t.dur || "")}</span>${streams() ? `<button class="trk-more" data-act="findWork" data-v="${esc(r[2] + " " + t.title)}" aria-label="${T("Find this song")}">${icon("search")}</button>` : ""}</div>`;
    }).join("")}</div>` : `<p class="dim">${T("Discogs has no tracklist for it.")}</p>`);
    set("story", x.review || x.notes ? `<div class="mag-body">${x.review ? prose(paras(x.review), r[2]) : ""}${x.notes ? `<h4 class="sub">${T("From Discogs")}</h4>${prose(paras(x.notes), r[2])}` : ""}</div>` : `<p class="dim">${T("The world hide-and-seek champion squatch is still searching for something written about it&hellip;")}</p>`);
    const roles = {}; (x.credits || []).forEach(c => { (roles[c[1]] = roles[c[1]] || []).push(c[0] + (c[2] ? " (" + c[2] + ")" : "")); });
    set("credits", Object.keys(roles).length ? `<dl class="rec-credits">${Object.keys(roles).map(k => `<dt>${esc(k)}</dt><dd>${roles[k].map(n => `<a href="${artistHref(n.replace(/ \(.*$/, ""))}">${esc(n)}</a>`).join(", ")}</dd>`).join("")}</dl>` : `<p class="dim">${T("No credits on Discogs.")}</p>`);
    set("pressing", `<dl class="rec-credits">${[["Released", x.released], ["Country", x.country], ["Labels", (x.labels || []).map(l => l.join(" ")).join("; ")],
      ["Made by", (x.companies || []).map(c => c[1] + ": " + c[0]).join("; ")], ["Pressing", (d.d || []).join(", ")]].filter(v => v[1]).map(v => `<dt>${v[0]}</dt><dd>${esc(v[1])}</dd>`).join("")}
      ${(x.ids || []).map(i => `<dt>${esc(i[0])}</dt><dd>${esc(i[1])}${i[2] ? ` <span class="dim">${esc(i[2])}</span>` : ""}</dd>`).join("")}</dl>`);
    set("videos", (x.videos || []).length ? `<div class="rec-videos">${x.videos.map(v => `<a href="${esc(v[0])}" target="_blank" rel="noopener">${icon("play")}<span>${esc(v[1])}</span>${v[2] ? `<i>${mmss(v[2])}</i>` : ""}</a>`).join("")}</div>` : `<p class="dim">${T("No videos on Discogs.")}</p>`);
    set("plays", (x.spins || []).length ? `<ol class="rec-plays">${x.spins.slice().reverse().map(sp => `<li><b>${new Date(sp.start * 1000).toLocaleString(LOCALE, { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}</b>
      <span>${sp.songs.map(s => esc((s[1] ? s[1] + " " : "") + s[0])).join(" &middot; ")}</span></li>`).join("")}</ol>` : `<p class="dim">${T("The turntable hasn't heard it yet.")}</p>`);
  }).catch(() => {});
};
MAG.album = function (el, id) {
  const a = A.byId.get(+id) || [+id, "", "", 0, "", 0, "", 0, []];
  const title = a[1], artist = a[2], more = albumsBy(artist).filter(x => x[0] !== a[0] && !x.archive);
  const vers = versionsOf(a), tab = store.get("sq-mag-album-tab", "tracks");
  const pane = (k, html) => `<div class="mag-page" data-tab="${k}" ${tab === k ? "" : "hidden"}>${html}</div>`;
  // the opening spread: the cover large on the left; on the right what it is, the standfirst, the particulars, then
  // one row of buttons (Spin it first) and the house's marks
  el.innerHTML = `<article class="mag mag-al">${magRun(T("The Records"))}
    <div class="al-open">
      <figure class="mag-cover"><div class="album-art">${a[4] ? `<img src="${cover(a[4], 800)}" alt="">` : `<div class="noart big sq" title="${T("No cover found yet")}">${icon("squatch")}</div>`}${title ? capSticker(a) : ""}${title && on("features", "write_files") ? `<button class="art-edit" data-act="artEdit" data-v="${a[0]}" aria-label="${T("Change the cover")}">${icon("edit")}</button>` : ""}</div></figure>
      <div class="al-head"><div class="mag-dept mag-kind">${T("The record")}</div>
        <h1 class="mag-head mag-head-album">${title ? hearted(title, mk("album", albumKey(a), "heart")) : "&hellip;"}</h1>
        <p class="mag-deck mag-album-deck">${artist ? `${T("By")} <a href="${artistHref(artist)}">${esc(artist)}</a>${alsoBy(a)}` : ""}${a[3] ? `, ${a[3]}` : ""}.</p>
        <div class="mag-by">${[a[6] && a[9] !== "vinyl" ? (a[9] === "local" ? `<button class="q-btn" data-act="soundSheet" data-v="${a[0]}"><b>${esc(a[6])}</b></button>` : `<b>${esc(a[6])}</b>`) : "", `<span class="mag-len"></span>`, vers.length > 1 ? `<button class="ver-chip" data-act="versions" data-v="${a[0]}">${versionWords(a, vers.length)}</button>` : cap(sourceWords(a[9])), vinylChip(a), foundChip(a)].filter(Boolean).join(" &middot; ")}</div>
        <div class="al-heard"></div>
        <div class="al-acts"><button class="al-spin" data-act="playAlbum" data-v="${a[0]}">${icon("play")} ${T("Spin it")}</button>${title ? addToBtn({ k: "album", id: a[0] }) + moreOfBtn({ k: "album", id: a[0] }) + banBtn({ k: "album", id: a[0] }) : ""}</div>
        <dl class="al-marks"><div><dt>${T("Genres")}</dt><dd class="genres">${(a[8] || []).map(g => `<a href="#/genre/${encodeURIComponent(g)}">${esc(g)}</a>`).join("") || `<span class="dim">${T("None yet")}</span>`}</dd></div>
          ${title ? `<div><dt>${T("Your rating")}</dt><dd class="al-marks-in">${albumStars(a)}</dd></div>` : ""}</dl></div>
    </div>
    <div class="al-body"><div class="al-main">
    <nav class="mag-tabs">${[["tracks", T("The tracks")], ["story", T("The story")], ["credits", T("Credits")], ["plays", T("Plays")]].filter(t => (t[0] !== "credits" || on("features", "credits")) && (t[0] !== "plays" || (title && on("features", "history")))).map(t =>
      `<button class="${t[0] === tab ? "on" : ""}" data-act="magTab" data-v="${t[0]}" data-store="sq-mag-album-tab">${t[1]}</button>`).join("")}</nav>
    ${pane("tracks", `<div class="tracks mag-tracks loading-rows">${"<div class='trk ph'></div>".repeat(8)}</div>`)}
    ${pane("story", `<div class="mag-body mag-review"><p class="dim">${T("Looking for its story&hellip;")}</p></div>`)}
    ${pane("credits", `<div class="mag-credits"><p class="dim">${T("Finding the credits&hellip;")}</p></div>`)}
    ${pane("plays", `<div class="al-plays-box"><p class="dim">${T("Reading the listening log&hellip;")}</p></div>`)}
    </div>
    <aside class="al-aside">${more.length ? `<div class="mag-recs"><div class="ff-h">More by ${esc(artist)}</div>${more.slice().sort((x, y) => (x[3] || 9999) - (y[3] || 9999)).map(x =>
      `<a class="mr" href="${albumHref(x[0])}"><img loading="lazy" src="${cover(x[4], 150)}" alt=""><span class="y">${x[3] || "&mdash;"}</span><b>${esc(x[1])}</b></a>`).join("")}</div>` : ""}</aside></div>
    <div class="al-sounds"></div><div class="al-like"></div>
  </article>`;
  const img = $(".mag-cover img", el); if (img) tint(img, el);
  if (title) lrFill(el, a[0]);
  profile(artist).then(p => {
    const k = $(".mag-kind", el); if (k && title) { const kd = kindOf(a, p.rgs); k.textContent = isTagKind(kd) ? "The " + kindWord(kd, true) : { album: T("The LP"), ep: T("The EP"), live: "Live", comp: T("The compilation") }[kd]; }
    // at the foot, as on the artist's page: those like them, in circles, the ones new to the house first
    const sim = sims(p), like = simOrder(sim);
    const box = $(".al-like", el);
    if (box && like.length) box.outerHTML = `<section class="mag-like"><div class="mag-dept">${T("If you like {name}", { name: esc(artist) })}</div><h2>${T("Kindred spirits")} <span>${T("{n} new to you", { n: like.filter(simNew).length })}</span></h2>
      <div class="faces">${like.map(x => `<div>${simFace(x)}</div>`).join("")}</div></section>`;
  }).catch(() => {});
  albumData(id).then(d => {
    if (!el.isConnected) return;
    const by = d.artist || artist, multi = d.tracks.some(t => t.disc && t.disc !== d.tracks[0].disc), various = d.tracks.some(t => t.artist && norm(t.artist) !== norm(by));
    const total = d.tracks.reduce((s, t) => s + t.duration, 0);
    const head = trackHeads(d.tracks, multi, n => a[9] === "vinyl" ? `Side ${esc(+n ? String.fromCharCode(64 + +n) : n)}` : `Disc ${esc(n)}`); // a captured record's sides by their letters; a CD's discs
    $(".mag-tracks", el).outerHTML = `<div class="tracks mag-tracks">${d.tracks.map((t, i) => {
      return `${head(t, i)}<div class="trk" data-act="playTrack" data-v="${d.id}:${i}"><span class="n">${esc(t.n || i + 1)}</span><span class="tt">${esc(t.title)}${various && t.artist ? `<em>${esc(t.artist)}</em>` : ""}</span>${mk("track", trackKey(t), "loved")}<span class="trk-rate" data-tid="${t.id}"></span><span class="d">${mmss(t.duration)}</span><button class="trk-more" data-act="trackMenu" data-v="${d.id}:${i}" aria-label="${T("More")}">${icon("more")}</button></div>`;
    }).join("")}</div>`;
    trFillRows(el); albumMarkNow();
    const len = $(".mag-len", el); if (len) len.textContent = `${nn(d.tracks.length, "track")}, ${Math.round(total / 60)} minutes`;
    if (!title) { $(".mag-head", el).textContent = d.album; }
    const story = r => {
      const list = paras(r.review || ""), box = $(".mag-review", el); if (!box) return;
      const words = list.filter(x => x.indexOf("\u00a7 ") !== 0); // its headings set as headings, never as text
      // a line someone said of it, pulled out: a quotation (opened after a space or a colon, closed before punctuation or a
      // space), set across both columns midway, never straight after a heading
      const q = (/(?:^|[\s:(])["\u201c]([^"\u201c\u201d]{70,190})["\u201d](?=[\s.,;:)]|$)/.exec(words.slice(1).join(" ")) || [])[1];
      let at = Math.max(1, Math.floor(list.length / 2));
      while (at > 1 && String(list[at - 1]).indexOf("\u00a7 ") === 0) at--;
      box.innerHTML = words.length ? dropcap(list.slice(0, at), artist) + (q ? `<blockquote class="pull">&ldquo;${esc(q.replace(/[,]$/, ""))}&rdquo;</blockquote>` : "") + prose(list.slice(at), artist) + `<p class="mag-src">${T("From Wikipedia")}</p>` : missingNote(r.why, "review", id);
      const deck = $(".mag-album-deck", el); if (deck && words.length) deck.insertAdjacentHTML("beforeend", ` ${esc(standfirst(words[0], 160))}`);
    };
    el.paintReview = story;
    if (d.review != null) story(d); else api("/api/review?id=" + encodeURIComponent(id)).then(r => { if (el.isConnected) story(r); }).catch(() => story({ review: "", why: "failed" }));
    if (on("features", "credits")) Promise.all([creditsFor(a[0]).catch(() => null), tagCreditsFor(a[0])]).then(([c, tg]) => { const box = $(".mag-credits", el); if (box && el.isConnected) box.innerHTML = creditsHtml(c, a, tg) || `<p class="dim">${T("No credits known for it.")}</p>`; });
    trackCredits(el, a[0], d, ".mag-tracks");
    if (title) albumPlays(el, a[0], d, ".mag-tracks");
    if (title) soundsLike(el, a[0], true);
  }).catch(() => { const t = $(".mag-tracks", el); if (t) t.outerHTML = `<p class="dim">${T("Couldn't load the tracks.")}</p>`; });
};

/* ───────────────────────── an album ───────────────────────── */
VIEWS.album = function (el, id) {
  // the page is drawn at once from the library's own row; the tracks, the review and kindred artists arrive into it
  const a = A.byId.get(+id) || [+id, "", "", 0, "", 0, "", 0, []];
  const title = a[1], artist = a[2], more = albumsBy(artist).filter(x => x[0] !== a[0]);
  el.innerHTML = `${pageBar(esc(title || "Album"), ["Album", esc(artist)], `<button class="pill" data-act="playAlbum" data-v="${a[0]}" aria-label="${T("Spin it")}">${icon("play")}<span class="pl">${T("Spin it")}</span></button>`, true)}<div class="album-bg">${a[4] ? `<img src="${cover(a[4], 150)}" alt="">` : ""}</div><div class="album">
    <div class="album-art">${a[4] ? `<img src="${cover(a[4], 800)}" alt="">` : `<div class="noart big sq" title="${T("No cover found yet")}">${icon("squatch")}</div>`}${title ? capSticker(a) : ""}${title && on("features", "write_files") ? `<button class="art-edit" data-act="artEdit" data-v="${a[0]}" aria-label="${T("Change the cover")}">${icon("edit")}</button>` : ""}</div>
    <div class="album-head"><div class="kicker al-kick">${[a[3] || "", a[6] ? (a[9] === "local" || a[9] === "vinyl" ? `<button class="q q-btn" data-act="soundSheet" data-v="${a[0]}">${esc(a[6])}</button>` : `<span class="q">${esc(a[6])}</span>`) : "", versionsOf(a).length > 1 ? `<button class="ver-chip" data-act="versions" data-v="${a[0]}">${versionWords(a, versionsOf(a).length)}</button>` : "", vinylChip(a), foundChip(a)].filter(Boolean).join(" &middot; ")}</div>
      <h1 class="al-title">${title ? hearted(title, mk("album", albumKey(a), "heart")) : ""}</h1><div class="byline">${artist ? hearted(artist, mk("artist", norm(artist), "heart"), `<a class="by al-by" href="${artistHref(artist)}">`, "</a>") : `<a class="by al-by" href="#/"></a>`}${title ? alsoBy(a, "by al-by") : ""}</div>
      <div class="al-heard"></div>
      ${title && (a[8] || []).length ? `<div class="genres">${(a[8] || []).map(g => `<a href="#/genre/${encodeURIComponent(g)}">${esc(g)}</a>`).join("")}</div>` : ""}
      ${title ? `<div class="al-marks">${albumStars(a)}</div>` : ""}
      <div class="acts"><button class="btn" data-act="playAlbum" data-v="${a[0]}">${icon("play")} ${T("Spin it")}</button>${title ? addToBtn({ k: "album", id: a[0] }, true) + moreOfBtn({ k: "album", id: a[0] }, true) + banBtn({ k: "album", id: a[0] }, true) : ""}</div>
      <div class="tracks loading-rows">${"<div class='trk ph'></div>".repeat(8)}</div></div></div>
    <section class="sec review" id="al-review"><div class="kicker">${T("About the record")}</div>${gathering("small", T("The squatch is quietly gathering the details"))}</section><div id="al-credits"></div><div id="al-plays"></div><div id="al-sounds"></div>
    ${more.length ? section(T("Also in your library"), T("More by {name}", { name: esc(artist) }), shelf(more.map(x => albumCard(x)))) : ""}<div id="al-sim"></div>`;
  const img = $(".album-art img", el); if (img) tint(img, el);
  if (title) lrFill(el, a[0]);
  const showReview = r => {
    const review = paras(r.review || ""), box = $("#al-review", el); if (!box) return;
    box.outerHTML = `<section class="sec review" id="al-review"><div class="kicker">${T("About the record")}</div>${review.length ? folded(review, 3, artist) + `<div class="credit">${T("From Wikipedia")}</div>` : missingNote(r.why, "review", id)}</section>`;
  };
  el.paintReview = showReview;
  albumData(id).then(d => {
    if (!el.isConnected) return;
    const by = d.artist || artist, multi = d.tracks.some(t => t.disc && t.disc !== d.tracks[0].disc);
    const variousArtists = d.tracks.some(t => t.artist && norm(t.artist) !== norm(by));
    const total = d.tracks.reduce((s, t) => s + t.duration, 0);
    const head = trackHeads(d.tracks, multi, n => `Disc ${esc(n)}`);
    $(".tracks", el).outerHTML = `<div class="tracks">${d.tracks.map((t, i) => {
      return `${head(t, i)}<div class="trk" data-act="playTrack" data-v="${d.id}:${i}"><span class="n">${esc(t.n || i + 1)}</span><span class="tt">${esc(t.title)}${variousArtists && t.artist ? `<em>${esc(t.artist)}</em>` : ""}</span>${mk("track", trackKey(t), "loved")}<span class="trk-rate" data-tid="${t.id}"></span><span class="d">${mmss(t.duration)}</span><button class="trk-more" data-act="trackMenu" data-v="${d.id}:${i}" aria-label="${T("More")}">${icon("more")}</button></div>`;
    }).join("")}</div>`;
    trFillRows(el); albumMarkNow();
    $(".al-kick", el).insertAdjacentHTML("beforeend", (a[3] || a[6] ? " &middot; " : "") + T("{tracks} &middot; {min} min", { tracks: nn(d.tracks.length, "track"), min: Math.round(total / 60) }));
    if (!title) { $(".al-title", el).textContent = d.album; $(".al-by", el).textContent = by; $(".al-by", el).setAttribute("href", artistHref(by)); }
    if (title && on("features", "credits")) Promise.all([creditsFor(a[0]).catch(() => null), tagCreditsFor(a[0])]).then(([c, tg]) => { const box = $("#al-credits", el); if (box && el.isConnected) box.outerHTML = creditsHtml(c, A.byId.get(+id) || a, tg); });
    if (title) trackCredits(el, a[0], d, ".album-head .tracks");
    if (title) albumPlays(el, a[0], d, ".album-head .tracks");
    if (title) soundsLike(el, a[0], false);
    if (d.review != null) showReview(d);
    else api("/api/review?id=" + encodeURIComponent(id)).then(r => { if (el.isConnected) showReview(r); }).catch(() => showReview({ review: "", why: "failed" }));
    profile(by).then(p => {
      const box = $("#al-sim", el), sim = sims(p);
      if (box && sim.length) box.outerHTML = section(T("If you like this"), T("Kindred spirits"), shelf(sim.map(simFace)));
    }).catch(() => {});
  }).catch(() => { const t = $(".tracks", el); if (t) t.outerHTML = `<p class="dim">${T("Couldn't load the tracks.")}</p>`; });
};
// an album's tracks, kept for the session (and asked for as the finger lands on a cover)
const albumCache = new Map();
function albumData(id) {
  id = String(id);
  if (!albumCache.has(id)) albumCache.set(id, api("/api/album?id=" + encodeURIComponent(id)).catch(e => { albumCache.delete(id); throw e; }));
  return albumCache.get(id);
}

/* ───────────────────────── the Internet Archive (Lyrion's ArchiveLMA plugin) ─────────────────────────
   Its favourites stand on the shelves beside the albums (an "Archive" card, a filter on Albums, a Discover shelf); an
   artist's shows from the plugin's collections are on their page. A show opens in a sheet: its setlist, and the plugin's
   own Play, Queue and Favourite, so it plays exactly as it does from the plugin. */
A.archive = [];
function loadArchive() { return api("/api/archive/favorites").then(r => { A.archive = r.shows; }).catch(() => {}); }
// a show as an album row for the Albums page's sorts: [id, title, artist, year, art, rank, quality, artist id, genres] + .archive
// a favourite added since Soundsquatch has been watching leads Recently added (newest first); the older ones, undated, close it
function archRow(x, i) { const r = ["arch:" + i, T("Live at {venue}", { venue: x.venue }), x.artist, +(x.date || "").slice(0, 4) || 0, "", 1e6 + i, "Archive", 0, [], "archive", [], Math.round(x.added || 0)]; r.archive = x; return r; } // [11]: when it was made a favourite
// a record only on the shelf, as an album row for the Albums page (its cover and page from Discogs)
function vinylRow(r, i) { const row = ["vinyl:" + r[0], r[1], r[2], recordYear(r), "", 2e6 + i, r[5], 0, [], "vinyl", [], Math.round(Date.parse(r[7] || "") / 1000) || 0]; row.vinyl = r; return row; }
const formatWord = r => (r[5] || "Vinyl").replace(/^\d+× /, "").split(" ")[0];
// the format, short: LP, 2×LP, 12" EP, Box set (less "Vinyl", "Album" and "Compilation")
const shortFormat = r => (r[5] || "").replace(/\b(Vinyl|Album|Compilation)\b/g, "").replace(/× +/, "×").replace(/\s+/g, " ").trim() || formatWord(r);
/* the record shelf's stories for the day: one that came home on this date in an earlier year (when one did), and one pulled
   from the shelf, the same all day. As cover stories: { kind, rec, title, artist, year, art, album_id (when also digital) } */
function shelfStories() {
  const rs = A.physical || []; if (!rs.length) return [];
  const now = new Date(), md = ("0" + (now.getMonth() + 1)).slice(-2) + "-" + ("0" + now.getDate()).slice(-2), rnd = seeded("shelf" + now.toDateString());
  const as = (kind, r, more) => Object.assign({ kind: kind, rec: r, title: (r[1] || "").trim(), artist: r[2], year: recordYear(r), art: r[4], album_id: r[8] || 0 }, more);
  const home = shuffled(rs.filter(r => (r[7] || "").slice(5, 10) === md && +r[7].slice(0, 4) < now.getFullYear()), rnd);
  const out = home.length ? [as("home", home[0], { years: now.getFullYear() - +home[0][7].slice(0, 4), others: home.length - 1 })] : [];
  const pick = shuffled(rs.filter(r => r[4] && r !== home[0]), rnd)[0];
  return pick ? out.concat([as("shelf", pick)]) : out;
}
// the front page's records from the shelf, whenever there's a collection: a dozen, a different dozen each day
function physicalShelf() {
  const rs = (A.physical || []).filter(r => r[4]);
  return rs.length ? shelf(shuffled(rs, seeded("physical" + new Date().toDateString())).slice(0, 12).map(r => vinylCard(r))) : "";
}
// what a record is, in a line: 2×LP, Clear Vinyl · Temporary Residence TRR355LP
const pressLine = r => [shortFormat(r) + (pressDetails(r).t ? ", " + Array.from(new Set(pressDetails(r).t.split(/,\s*/))).join(", ") : ""), r[6]].filter(Boolean).join(" · "); // a box set's discs say their colour once
const shelfWhen = r => T(r[8] ? "On {format}" : "Only on {format}", { format: shortFormat(r) });
const shelfText = x => (x.kind === "home" ? `${x.others ? `One of ${nn(x.others + 1, "record")}` : "It"} came into the collection on this date in ${x.rec[7].slice(0, 4)}. ` : "") + pressLine(x.rec) + ".";
const STORY_FOLD = 1600, STORY_FOLD_MIN = 800; // an artist's story folds after this much, when this much more is left
const recordHref = r => r[8] ? albumHref(r[8]) : "#/record/" + r[0];
function vinylCard(r, cls) {
  const img = r[4] ? `<img loading="lazy" decoding="async" src="${esc(pic(r[4], 300))}" alt="">` : `<div class="noart sq" title="${T("No cover found yet")}">${icon("squatch")}</div>`;
  const fmt = shortFormat(r);
  return `<a class="card q ${cls || ""}" href="${recordHref(r)}"><div class="art">${img}<span class="badge">${esc(fmt)}</span>${r[8] ? `<button class="chip" data-act="playAlbum" data-v="${r[8]}" aria-label="${T("Spin it")}">${icon("play")}</button>` : ""}</div>
    <div class="t">${esc(r[1])}</div><div class="s">${esc(r[2])}${recordYear(r) ? " &middot; " + recordYear(r) : ""}</div></a>`;
}
// the physical collection as a tab of its own: every record, newest first (or by artist or year); those also among the
// digital albums open (and play) as those albums do, the rest open their own page
// the filters, one choice in each row, the rows together: which shelves, what format, what pressing, Discogs's genre, the decade
const COLOURED = /\b(clear|translucent|transparent|colou?red|splatter|marbled?|swirl|smoke|blue|red|white|green|yellow|pink|purple|orange|gold|silver|bone|cream|grey|gray|black ice)\b/i;
const pressDetails = r => r[9] || {};
// what a record on the shelf has beside it, digitally: "vinyl" a take captured from the turntable, "files" the house's own
// copy, "qobuz" only Qobuz's, "none" nothing (Qobuz may still have it: A.vinylQobuz says, once asked)
function digitalOf(r) {
  const a = r[8] && A.byId.get(r[8]), main = a && (A.byId.get(a[12] || a[0]) || a);
  if (!main) return "none";
  const src = [main[9]].concat((main[10] || []).map(v => v[5]));
  return src.indexOf("vinyl") >= 0 ? "vinyl" : src.some(x => x !== "qobuz" && x !== "vinyl") ? "files" : "qobuz";
}
// records with a spoiled capture (a channel dropped out): the server's list, matched by artist and title
const recaptureOf = r => (A.recapture || []).find(x => x.id ? x.id === r[0] : norm(x.album) === norm(r[1]) && norm(x.artist) === norm(r[2]));
// why a record needs another play, said plainly on its card: "Right channel dropped out · Sides A, B", "D4 missed"
const sidesWord = ss => ss.length > 1 ? T("Sides {s}", { s: ss.join(", ") }) : T("Side {s}", { s: ss[0] });
const recaptureWords = x => (x.reasons || []).map(w => {
  const one = (w.songs || []).length === 1, pos = one ? "“" + esc((w.names || [])[0] || w.songs[0]) + "”" : "", n = (w.songs || []).length, on = " &middot; " + sidesWord(w.sides);
  if (w.kind === "spoiled") return esc(w.why.charAt(0).toUpperCase() + w.why.slice(1)) + on;
  if (w.kind === "short") return one ? T("{song} cut short", { song: pos }) : T("{n} songs cut short", { n: n }) + on;
  if (w.kind === "missed") return one ? T("{song} missed", { song: pos }) : T("{n} songs missed", { n: n }) + on;
  return T("{sides} not captured yet", { sides: sidesWord(w.sides) });
}).join("<br>");
// To capture: first those Qobuz doesn't have, then the rest with nothing digital, then those only on Qobuz
const captureRank = r => { const d = digitalOf(r); return d === "qobuz" ? 2 : A.vinylQobuz && A.vinylQobuz[r[0]] === false ? 0 : 1; };
const captureWords = r => { const d = digitalOf(r); return d === "qobuz" ? `Only on ${SVC()}` : A.vinylQobuz && A.vinylQobuz[r[0]] === false ? `Not on ${SVC()}` : T("Nothing digital"); };
const VINYL_FACETS = [
  ["digital", T("Digital copy"), () => [["capture", T("To capture")], ["captured", T("Captured")]], (r, v) => { const d = digitalOf(r); return v === "capture" ? d === "none" || d === "qobuz" : d === "vinyl"; }],
  ["have", T("Library"), () => [["both", T("Also digital")], ["only", A.physWord === "vinyl" ? T("Only on vinyl") : T("Only physical")]], (r, v) => v === "both" ? !!r[8] : !r[8]],
  ["format", T("Format"), () => [["lp", "LP"], ["dlp", T("Double LP and more")], ["ep", '12" and EPs'], ["small", '7" and 10"'], ["box", T("Box sets")], ["cd", "CDs"], ["tape", T("Cassettes")]], (r, v) => {
    const f = r[5] || "", d = pressDetails(r);
    return v === "lp" ? /^Vinyl LP/.test(f) : v === "dlp" ? /^\d+× Vinyl/.test(f) : v === "ep" ? /12"|\bEP\b/.test(f) && !/LP/.test(f) : v === "small" ? /7"|10"/.test(f) : v === "box" ? !!d.box || /Box Set/.test(f) : v === "cd" ? /CD/.test(f) : /Cassette/.test(f);
  }],
  ["pressing", T("Pressing"), () => [["original", T("Original")], ["reissue", T("Reissue")], ["limited", T("Limited")], ["rsd", T("Record Store Day")], ["colour", T("Colored")], ["heavy", "180g"]], (r, v) => {
    const d = pressDetails(r), ds = (d.d || []).join("|"), t = d.t || "";
    return v === "original" ? !/Reissue|Repress|Remastered/.test(ds) : v === "reissue" ? /Reissue|Repress|Remastered/.test(ds) : v === "limited" ? /Limited|Numbered|Special Edition|Deluxe/.test(ds)
      : v === "rsd" ? /Record Store Day/.test(ds) : v === "colour" ? COLOURED.test(t) : /180/.test(t);
  }],
  // the house's genres, in the families the Albums page has (a record's own, or its digital album's), not Discogs's few broad ones
  ["genre", T("Genre"), () => genreFamilies().map(f => [f[0], f[0]]), (r, v) => FOCUS_TEST.genre([0, "", "", 0, "", 0, "", 0, pressDetails(r).h || []], v)],
  ["decade", T("Decade"), () => Array.from(new Set(A.physical.map(recordYear).filter(y => y > 1900).map(y => y - y % 10))).sort().map(d => [String(d), d + "s"]),
    (r, v) => { const y = recordYear(r); return y > 1900 && String(y - y % 10) === v; }]];
// the year the music came out: the digital album's, when it's among them (a reissue's pressing year says less), else the pressing's
// when the music came out (MusicBrainz's year, else the digital album's; the server's "fy"), else the pressing's own year
const recordYear = r => pressDetails(r).fy || (r[8] && A.byId.get(r[8]) && A.byId.get(r[8])[3]) || r[3];
VIEWS.vinyl = function (el) {
  if (!A.physical.length) { // not connected yet (or an empty collection): how to bring it in, here
    el.innerHTML = `${pageBar(T("Let's get physical"), [T("The collection"), T("not connected yet")])}<div class="vinyl-empty">${icon("disc")}
      <h2>${T("Your records, alongside digital albums")}</h2>
      <p>${T("Soundsquatch reads your collection from Discogs: albums you also have on vinyl are marked, and records you only have on vinyl are listed with the rest. On discogs.com, go to Settings, Developers, and press Generate new token; paste it here.")}</p>
      <div class="seed-add"><input data-discogs type="password" placeholder="${T("your Discogs token")}" autocomplete="off" autocorrect="off" autocapitalize="off" spellcheck="false"><button class="btn" data-act="discogsSave">${T("Read the collection")}</button></div>
      ${(A.cfg && A.cfg.discogs && A.cfg.discogs.error) ? `<p class="check bad">${esc(A.cfg.discogs.error)}</p>` : ""}</div>`;
    return;
  }
  const sort = store.get("sq-vsort", "artist"), st = digState("vinyl"); // a record shop's bins to begin with
  const capture = (st.digital || []).indexOf("capture") >= 0;
  const again = A.vAgain && (A.recapture || []).length > 0; // the records to capture again, alone (the line at the top)
  const rows = A.physical.filter(r => again ? recaptureOf(r) : digMatch("vinyl", r)).map(vinylRow).sort(SORTS[sort][1]);
  const nAgain = A.physical.filter(r => recaptureOf(r)).length;
  if (!A.takes) { A.takes = []; api("/api/turntable/takes").then(q => { A.takes = q.sides || []; if (A.takes.length && el.isConnected && current && current.el === el) VIEWS.vinyl(el); }).catch(() => {}); }
  const takesLine = takesNote();
  const againLine = nAgain ? `<button class="v-again${again ? " on" : ""}" data-act="vinylAgain">${icon("disc")} <span>${again ? T("Showing the records to capture again") : nAgain === 1 ? T("1 record to capture again") : T("{n} records to capture again", { n: nAgain })}</span><b>${again ? T("Show all") : T("Show")}</b></button>` : "";
  if (capture) rows.sort((x, y) => captureRank(x.vinyl) - captureRank(y.vinyl)); // stable: the chosen order within each
  if (!A.recapture) { A.recapture = []; api("/api/turntable/recapture").then(q => { A.recapture = q.records || []; if (A.recapture.length && el.isConnected && current && current.el === el) VIEWS.vinyl(el); }).catch(() => {}); }
  if (!A.vinylQobuz && streams()) api("/api/vinyl-qobuz").then(q => { A.vinylQobuz = q; if (capture && el.isConnected && current && current.el === el) VIEWS.vinyl(el); }).catch(() => {});
  const both = A.physical.filter(r => r[8]).length, picked = digCount("vinyl");
  A.vinylShown = rows.map(x => x.vinyl);
  el.innerHTML = `${pageBar(T("Let's get physical"), [T("The collection"), picked ? T("{n} of {all}", { n: rows.length.toLocaleString(LOCALE), all: nn(A.physical.length, "record") }) : `${nn(A.physical.length, "record")} &middot; ${both.toLocaleString(LOCALE)} ${T("also digital")}`])}
    ${takesLine}${digBar("vinyl", sort, "vinylSort", [rows.length, "record"], A.cfg && A.cfg.features && A.cfg.features.turntable_capture || ttOn() ? `<button class="pill" data-act="signalOpen">${icon("disc")}<span>${T("Signal check")}</span></button>` : "")}${againLine}
    ${ttOn() ? ttPanel() : ""}${rows.length ? `${ttOn() || again ? "" : vinylPull()}${(card => sort === "artist" && !capture && !again ? azShelves(rows, card) : `<div class="grid">${rows.map(card).join("")}</div>`)(x => capture ? vinylCard(x.vinyl).replace('<div class="t">', `<div class="cap-w cap-${captureRank(x.vinyl)}">${captureWords(x.vinyl)}</div><div class="t">`) : again && recaptureOf(x.vinyl) ? vinylCard(x.vinyl).replace('<div class="t">', `<div class="cap-w cap-0">${recaptureWords(recaptureOf(x.vinyl))}</div><div class="t">`) : vinylCard(x.vinyl))}` : `<p class="dim center">${T("None of the records are all of those.")}</p>`}`;
  setTimeout(ttAlertSheet, 400);
};
A.vinylShown = [];
/* the signal check: what each side recorded says of the chain (the cartridge and stylus, the tonearm, the amplifier, the
   interface), with anything worth looking into said plainly first */
function signalCheck(el) {
  if (!A.takes) { A.takes = []; api("/api/turntable/takes").then(q => { A.takes = q.sides || []; if (A.takes.length && $("#tt-signal")) signalCheck(document); }).catch(() => {}); }
  api("/api/turntable/signal").then(d => {
    const box = $("#tt-signal", el); if (!box) return;
    if (!(d.sides || []).length) { box.innerHTML = `<div class="kicker">${icon("disc")} ${T("The signal check")}</div><p class="dim">${T("No sides captured yet.")}</p>`; return; }
    const clean = Math.max(0, ...(d.sides || []).filter(x => !x.dropout && x.balance != null && Math.abs(x.balance) < 6).map(x => x.at)); // a dropout notice is done once a later side came through clean
    const done = new Set(d.done || []);
    const fresh = (d.alerts || []).filter(a => Date.now() / 1000 - a.at < 30 * 86400 && !done.has(a.id) && !(/^dropout/.test(a.key || "") && a.at < clean)).reverse();
    const v = (x, unit, dp) => x == null ? "&mdash;" : (x > 0 && unit === " dB" && dp == null ? "+" : "") + (+x).toFixed(dp == null ? 1 : dp) + unit;
    const when = t => new Date(t * 1000).toLocaleDateString(LOCALE, { month: "short", day: "numeric" });
    A.ttSetup = (d.setup || {}).text || ""; A.ttSetups = d.setups || []; A.ttSides = d.sides || [];
    box.innerHTML = `<div class="kicker">${icon("disc")} ${T("The signal check")}</div><h2>${T("How the turntable sounds")}</h2>
      <div class="tt-setup" id="tt-setup">${ttSetupLine()}</div>${takesNote()}${ttSetupsUsed().length > 1 ? `<button class="pill tt-compare" data-act="ttCompare">${icon("mixer")}<span>${T("Compare setups")}</span></button>` : ""}
      ${fresh.length ? fresh.map(a => `<div class="tt-alert"><button class="tt-alert-x" data-act="ttAlertDone" data-v="${esc(a.id)}" aria-label="${T("Dismiss")}">${icon("close")}</button><b>${esc(a.title)}</b><p>${esc(a.text)}</p><i>${when(a.at)}</i></div>`).join("") : `<p class="dim">${T("Nothing to look into: balance, hum, speed and levels are where they should be.")}</p>`}
      <div class="tt-tablewrap">${ttSideGroups(d.sides, v, when)}</div>
      <div class="tt-pickwrap">${ttPickBar()}</div>
      <p class="plan-note">${T("Balance is left over right (+ means the right is quieter); surface is the noise between songs; hum is 60 Hz above that noise; speed is against the house's own copies of the songs. One odd side is the pressing; the same thing side after side is the chain.")}</p>`;
  }).catch(() => {});
}
// the signal check's table: a record side to a group (its plays, newest first), each play its setup and notes
function ttSideGroups(sides, v, when) {
  const groups = new Map();
  sides.slice().reverse().forEach(x => { const k = (x.id || x.title || "?") + "|" + (x.side || ""); if (!groups.has(k)) groups.set(k, []); groups.get(k).push(x); });
  const row = x => `<div class="tt-row tap${ttAmiss(x) ? " amiss" : ""}${(A.ttPick || new Set()).has(x.at) ? " picked" : ""}" data-act="wave" data-v="${x.at}"><span><button class="tt-check" data-act="ttPick" data-v="${x.at}" aria-label="${T("Choose")}">${(A.ttPick || new Set()).has(x.at) ? icon("check") : ""}</button><b>${when(x.at)}</b><i>${x.setup ? esc(x.setup) : `<span class="faint">${T("No setup noted")}</span>`}</i>${x.notes ? `<i class="tt-note">${esc(x.notes.split("\n")[0])}</i>` : ""}</span>${x.dropout ? `<span class="bad">${x.dropout.ch === "right" ? T("Right out") : T("Left out")}</span>` : `<span class="${Math.abs(x.balance || 0) > 3 ? "bad" : ""}">${v(x.balance, " dB")}</span>`}<span>${v(x.noise, " dB", 0)}</span><span class="${(x.hum || 0) > 18 ? "bad" : ""}">${v(x.hum, " dB", 0)}</span><span>${x.clicks == null ? "&mdash;" : Math.round(x.clicks) + "/min"}</span><span class="${x.speed && Math.abs(x.speed - 1) > 0.006 ? "bad" : ""}">${x.speed ? ((x.speed - 1) * 100 >= 0 ? "+" : "") + ((x.speed - 1) * 100).toFixed(2) + "%" : "&mdash;"}</span><span class="${x.clipped > 50 ? "bad" : ""}">${v(x.peak, " dB", 1)}</span></div>`;
  const pick = A.ttPick || new Set();
  return `<div class="tt-sides"><div class="tt-row h"><span>${T("Played")}</span><span>${T("Balance")}</span><span>${T("Surface")}</span><span>${T("Hum")}</span><span>${T("Clicks")}</span><span>${T("Speed")}</span><span>${T("Peak")}</span></div>
    ${Array.from(groups.values()).slice(0, 14).map(g => { const x = g[0]; return `<div class="tt-group"><div class="tt-group-h">${x.id ? `<a href="#/record/${esc(String(x.id))}" data-act="closeSheet">${esc(x.title || T("A side"))}</a>` : esc(x.title || T("A side"))}${x.side ? ` &middot; ${T("side {s}", { s: esc(x.side) })}` : ""}${x.artist ? `<span class="dim"> &middot; ${esc(x.artist)}</span>` : ""}${g.length > 1 ? `<span class="dim"> &middot; ${T("{n} plays", { n: g.length })}</span>` : ""}</div>${g.map(row).join("")}</div>`; }).join("")}</div>`;
}
// the setups the sides were played on, the newest first
const ttSetupsUsed = () => { const seen = []; (A.ttSides || []).slice().reverse().forEach(x => { if (x.setup && seen.indexOf(x.setup) < 0) seen.push(x.setup); }); return seen; };
// a side with something wrong in it: a channel out, clipping, one channel well down, strong hum, the speed off
const ttAmiss = x => !!x.dropout || x.clipped > 50 || Math.abs(x.balance || 0) > 3 || (x.hum || 0) > 18 || (x.speed && Math.abs(x.speed - 1) > 0.006);
// repeat plays' takes waiting to be chosen: a line where it's seen (the Vinyl page, the signal check), opening the review
const takesNote = () => { const n = new Set((A.takes || []).map(x => x.rec)).size; return n ? `<button class="v-again" data-act="takesOpen">${icon("disc")} <span>${n === 1 ? T("1 record has new takes to choose from") : T("{n} records have new takes to choose from", { n: n })}</span><b>${T("Review")}</b></button>` : ""; };
function takesSheet() {
  const sides = A.takes || [], when = d => d ? new Date(d + "T12:00").toLocaleDateString(LOCALE, { month: "short", day: "numeric" }) : "";
  const fig = r => r ? [r.dropout ? `<span class="bad">${r.dropout.ch === "right" ? T("Right out") : T("Left out")}</span>` : r.balance != null ? `${T("Balance")} ${(r.balance > 0 ? "+" : "") + r.balance.toFixed(1)} dB` : "", r.noise != null ? `${T("Surface")} ${Math.round(r.noise)} dB` : "", r.clicks != null ? `${Math.round(r.clicks)}/min ${T("clicks")}` : "", r.clipped > 50 ? `<span class="bad">${T("clipping")}</span>` : ""].filter(Boolean).join(" &middot; ") : "";
  const card = (x, p, lib) => `<div class="take-card"><div><b>${lib ? T("In the library") : T("New take")}</b> <span class="dim">&middot; ${esc(when(p.day))}${p.setup ? " &middot; " + esc(p.setup) : ""}</span></div>
    <div class="dim take-songs">${p.songs.map(s => `${esc(s.pos)} ${esc(s.title)} <span class="faint">${mmss(s.secs)}</span>`).join("<br>")}</div>${!lib && p.signal ? `<div class="take-fig">${fig(p.signal)}</div>` : ""}
    <div class="acts">${!lib && p.signal ? `<button class="btn ghost" data-act="wave" data-v="${p.signal.at}">${T("Squatchwave")}</button>` : ""}<button class="btn" data-act="takesKeep" data-v="${esc(x.rec + "|" + x.side + "|" + p.key)}">${T("Keep this one")}</button></div></div>`;
  return `<div class="takes"><div class="kicker">${T("Repeat plays")}</div><h3>${T("Choose which take stays")}</h3><p class="dim">${T("The one you keep goes in the library; the others move to music-removed, never deleted.")}</p>
    ${sides.length ? sides.map(x => `<div class="sqw-panel"><h4>${esc(x.album)} &middot; ${T("side {s}", { s: esc(x.side) })} <span class="dim">&middot; ${esc(x.artist)}</span></h4><div class="take-cards">${x.library.songs.length ? card(x, x.library, true) : ""}${x.plays.map(p => card(x, p, false)).join("")}</div></div>`).join("") : `<p class="dim">${T("Nothing to choose: every take has been seen to.")}</p>`}</div>`;
}
// the turntable setup: one line, changed when the cartridge or headshell is; every side captured after carries it
const ttSetupLine = () => `<span class="dim">${T("Turntable setup")}</span> ${A.ttSetup ? `<b>${esc(A.ttSetup)}</b>` : `<span class="dim">&mdash;</span>`} <button class="linkish" data-act="ttSetup">${T("Change")}</button>`;
/* Squatchwave: a captured side drawn, and set against the house's digital copy of one of its songs */
const SQW = { acc: "#d9a55b", ink: "rgba(242,236,226,.78)", grid: "rgba(242,236,226,.08)", bad: "#e0705a" };
function sqwTimeline(w) {
  const W = 900, H = 170, n = w.levels.length || 1, x = i => i / n * W, y = d => 10 + (Math.max(-90, Math.min(0, d)) / -90) * (H - 30);
  const line = ch => w.levels.map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(v[ch]).toFixed(1)}`).join("");
  let g = "";
  if (w.dropout) g += `<rect x="${x(w.dropout.at)}" y="0" width="${x(w.dropout.until) - x(w.dropout.at)}" height="${H - 20}" fill="${SQW.bad}" opacity=".13"/><text x="${x(w.dropout.at) + 6}" y="14" style="fill:${SQW.bad};font-weight:600">${w.dropout.ch === "right" ? T("Right channel silent") : T("Left channel silent")} ${mmss(w.dropout.at)}–${mmss(w.dropout.until)}</text>`;
  [-20, -40, -60, -80].forEach(d => g += `<line x1="0" x2="${W}" y1="${y(d)}" y2="${y(d)}" stroke="${SQW.grid}"/><text x="${W + 6}" y="${y(d) + 4}">${d}</text>`);
  (w.songs || []).forEach(([t, name], i) => { const nx = (w.songs[i + 1] || [n])[0], room = Math.max(4, Math.floor((x(nx) - x(t)) / 6.2)); g += `<line x1="${x(t)}" x2="${x(t)}" y1="0" y2="${H - 20}" stroke="rgba(242,236,226,.22)" stroke-dasharray="2 3"/><text x="${x(t) + 4}" y="${H - 6}">${esc(name.length > room ? name.slice(0, room - 1) + "…" : name)}</text>`; });
  (w.clicks || []).forEach(c => g += `<line x1="${x(c).toFixed(1)}" x2="${x(c).toFixed(1)}" y1="${H - 24}" y2="${H - 18}" stroke="${SQW.acc}" opacity=".6"/>`);
  return `<svg class="sqw-chart" viewBox="0 0 ${W + 30} ${H}">${g}<path d="${line(0)}" fill="none" stroke="${SQW.ink}" stroke-width="1.2"/><path d="${line(1)}" fill="none" stroke="${SQW.acc}" stroke-width="1.2"/></svg>`;
}
function sqwWave(w) {
  const H = 150, c = w.wave.capture, d = w.wave.digital, m = Math.max(...c.map(Math.abs), ...d.map(Math.abs)) * 1.1 || 1;
  const p = arr => arr.map((v, i) => `${i ? "L" : "M"}${(i / (arr.length - 1) * 430).toFixed(1)},${(H / 2 - v / m * (H / 2 - 8)).toFixed(1)}`).join("");
  return `<svg class="sqw-chart" viewBox="0 0 430 ${H}"><line x1="0" x2="430" y1="${H / 2}" y2="${H / 2}" stroke="${SQW.grid}"/><path d="${p(d)}" fill="none" stroke="${SQW.ink}" stroke-width="1.4"/><path d="${p(c)}" fill="none" stroke="${SQW.acc}" stroke-width="1.4" opacity=".9"/><text x="0" y="${H - 2}">0 ms</text><text x="400" y="${H - 2}">40 ms</text></svg>`;
}
function sqwResponse(w) {
  const H = 170, b = w.response.bands, top = b[b.length - 1], lx = f => Math.log(f / 20) / Math.log(top / 20) * 430, y = v => H / 2 - Math.max(-9, Math.min(9, v)) / 9 * (H / 2 - 14);
  const p = arr => { let s = "", on = false; arr.forEach((v, i) => { if (v == null) { on = false; return; } s += `${on ? "L" : "M"}${lx(b[i]).toFixed(1)},${y(v).toFixed(1)}`; on = true; }); return s; };
  let g = `<rect x="0" y="${y(3)}" width="430" height="${y(-3) - y(3)}" fill="rgba(242,236,226,.04)"/>`;
  [-6, -3, 0, 3, 6].forEach(v => g += `<line x1="0" x2="430" y1="${y(v)}" y2="${y(v)}" stroke="${v ? SQW.grid : "rgba(242,236,226,.2)"}"/><text x="436" y="${y(v) + 4}">${v > 0 ? "+" : ""}${v}</text>`);
  [[50, "50"], [100, "100"], [500, "500"], [1000, "1k"], [5000, "5k"], [10000, "10k"]].filter(f => f[0] < top).forEach(([f, t]) => g += `<text x="${lx(f) - 8}" y="${H - 2}">${t}</text>`);
  return `<svg class="sqw-chart" viewBox="0 0 460 ${H}">${g}<path d="${p(w.response.left)}" fill="none" stroke="${SQW.ink}" stroke-width="1.6"/><path d="${p(w.response.right)}" fill="none" stroke="${SQW.acc}" stroke-width="1.6"/></svg>`;
}
function sqwNoise(w) {
  const W = 900, H = 190, NW = 860, pts = w.noise.points, lx = f => Math.log(f / 10) / Math.log(22000 / 10) * NW;
  const vs = pts.map(p => p[1]), hi = Math.ceil(Math.max(...vs) / 10) * 10 + 5, lo = Math.floor(Math.min(...vs) / 10) * 10;
  const y = v => 10 + (hi - Math.max(lo, Math.min(hi, v))) / (hi - lo || 1) * (H - 32);
  let g = ""; for (let v = hi - 5; v > lo; v -= 20) g += `<line x1="0" x2="${NW}" y1="${y(v)}" y2="${y(v)}" stroke="${SQW.grid}"/><text x="${NW + 6}" y="${y(v) + 4}">${v}</text>`;
  [[20, "20 Hz"], [60, "60"], [120, "120"], [1000, "1k"], [10000, "10k"]].forEach(([f, t]) => g += `<text x="${lx(f) - 6}" y="${H - 2}">${t}</text>`);
  [60, 120, 180, 240, 300].forEach(f => g += `<line x1="${lx(f)}" x2="${lx(f)}" y1="10" y2="${H - 22}" stroke="${SQW.bad}" stroke-dasharray="2 3" opacity=".35"/>`);
  const path = pts.map((p, i) => `${i ? "L" : "M"}${lx(p[0]).toFixed(1)},${y(p[1]).toFixed(1)}`).join("");
  return `<svg class="sqw-chart" viewBox="0 0 ${W + 30} ${H}">${g}<path d="${path}" fill="none" stroke="${SQW.acc}" stroke-width="1.3"/><text x="${lx(310) + 4}" y="22" style="fill:${SQW.bad}">${T("hum and its harmonics: every 60 Hz")}</text></svg>`;
}
function sqwSheet(w) {
  const key = (a, b) => `<div class="sqw-key"><span><i style="background:${SQW.ink}"></i>${a}</span><span><i style="background:${SQW.acc}"></i>${b}</span></div>`;
  const when = new Date(w.at * 1000).toLocaleDateString(LOCALE, { month: "short", day: "numeric", year: "numeric" });
  const tile = (big, small, bad) => `<div class="sqw-tile${bad ? " bad" : ""}"><b>${big}</b><span>${small}</span></div>`;
  const sp = w.speed ? (w.speed - 1) * 100 : null;
  const tiles = [w.dropout ? tile(mmss(w.dropout.until - w.dropout.at), w.dropout.ch === "right" ? T("right channel silent") : T("left channel silent"), true) : tile((w.balance > 0 ? "+" : "") + (+w.balance || 0).toFixed(1) + " dB", T("balance")),
    sp != null ? (Math.abs(sp) < 0.005 ? tile("0.00%", T("on speed")) : tile((sp >= 0 ? "+" : "") + sp.toFixed(2) + "%", sp > 0 ? T("speed (slow)") : T("speed (fast)"))) : "",
    (w.noise && w.noise.db != null) || typeof w.noise === "number" ? tile((w.noise && w.noise.db != null ? w.noise.db : w.noise) + " dB", T("surface noise")) : "",
    w.clicks_rate != null ? tile(Math.round(w.clicks_rate) + "/min", T("clicks")) : ""].join("");
  const chart = (title, note, svg, k) => `<div class="sqw-panel"><h4>${title}</h4><p>${note}</p>${svg}${k || ""}</div>`;
  const body = !w.kept ? `<p class="dim">${T("This side was captured before Squatchwave, so there's nothing to draw.")}</p>`
    : `${chart(T("The side, second by second"), T("Each channel's level. Ticks along the bottom are clicks."), sqwTimeline(w), key(T("Left"), T("Right")))}
      ${w.wave && w.response ? `<div class="sqw-two">${chart(T("Capture against the digital copy"), T("40 ms of {song}, lined up to the sample.", { song: esc(w.ref.title) }), sqwWave(w), key(T("Digital copy"), T("Your capture")))}
        ${chart(T("What the turntable adds"), T("Your capture's tone against the digital copy. Flat is faithful; the band is ±3 dB."), sqwResponse(w), key(T("Left"), T("Right")))}</div>`
        : `<p class="dim">${T("No digital copy of these songs in the library to compare with.")}</p>`}
      ${w.noise && w.noise.points ? chart(T("Between the songs"), T("The noise in the quietest moment: hiss across the top, hum as spikes at the bottom."), sqwNoise(w)) : ""}`;
  return `<div class="sqw" data-at="${w.at}"><button class="linkish sqw-back" data-act="signalOpen">${icon("back")} ${T("The signal check")}</button><div class="kicker">Squatchwave</div><h3>${esc(w.title || T("A side"))}${w.side ? " &middot; " + T("side {s}", { s: esc(w.side) }) : ""}</h3>
    <div class="dim">${esc(w.artist || "")}${w.artist ? " &middot; " : ""}${when}</div>
    <div class="sqw-tiles">${tiles}</div>${body}
    <div class="sqw-notes"><label>${T("Turntable setup")}<input data-sqw="setup" list="tt-setups" value="${esc(w.setup || "")}" placeholder="${T("Cartridge, headshell, tracking force")}">${ttSetupList()}</label>
      <label>${T("Notes")}<textarea data-sqw="notes" rows="3" placeholder="${T("What you heard, what you changed")}">${esc(w.notes || "")}</textarea></label>
      <button class="btn" data-act="sqwSave">${T("Save")}</button></div></div>`;
}
// the record on the turntable now, at the head of the Vinyl page
function ttPanel() {
  const t = A.tt, r = t.record || {}, song = t.song;
  return `<section class="vpull tt-panel"><a class="vpull-art" href="${r.href || "#/vinyl"}">${ttArt(t, 800) ? `<img src="${esc(ttArt(t, 800))}" alt="">` : `<div class="noart">${icon("disc")}</div>`}</a>
    <div class="vpull-text"><div class="kicker">${icon("disc")} ${T("On the turntable")}${t.state === "side over" ? " &middot; the side is over" : t.state === "record over" ? T(" &middot; that's the record") : ""}</div><h2>${r.title ? `<a href="${r.href}">${esc(r.title)}</a>` : "Listening&hellip;"}</h2>
      ${r.artist ? `<a class="vpull-by" href="${artistHref(r.artist)}">${esc(r.artist)}</a>` : ""}
      <p>${song ? `${song.pos ? esc(song.pos) + " &middot; " : ""}&ldquo;${esc(song.title)}&rdquo;` : ""}${r.plays ? ` <span class="dim">played ${nn(r.plays, "time")}</span>` : ""}</p>
      </div>
    <div class="tt-more"><canvas class="tt-vis" width="600" height="60"></canvas>${ttAsk(t)}${ttTracklist(t, true)}
      <div class="acts"><button class="btn" data-act="openNp">${T("Now playing")}</button><button class="btn ghost" data-act="ttRooms">${icon("speaker")} ${T("Hear it in a room")}</button><button class="btn ghost" data-act="ttNew">${icon("disc")} ${T("New record")}</button></div>
      ${ttSuggest(t)}</div></section>`;
}
// a record pulled from the shelf at random (from those the filters show), larger than the rest; Another pulls again
function vinylPull() {
  const rs = A.vinylShown.length ? A.vinylShown : A.physical;
  let r; do r = rs[Math.floor(Math.random() * rs.length)]; while (rs.length > 1 && r === A.vinylPulled);
  A.vinylPulled = r;
  const d = pressDetails(r), what = (d.s || d.g || []).slice(0, 3).join(", ");
  return `<section class="vpull"><a class="vpull-art" href="${recordHref(r)}">${r[4] ? `<img src="${esc(pic(r[4], 800))}" alt="">` : `<div class="noart sq" title="${T("No cover found yet")}">${icon("squatch")}</div>`}</a>
    <div class="vpull-text"><div class="kicker">${icon("disc")} ${T("Pulled from the shelf")}</div><h2><a href="${recordHref(r)}">${esc(r[1].trim())}</a></h2>
      <a class="vpull-by" href="${artistHref(r[2])}">${esc(r[2])}</a><p>${[recordYear(r) || "", what].filter(Boolean).map(esc).join(" &middot; ")}</p><p class="dim">${esc(pressLine(r))}</p>
      <div class="acts">${r[8] ? `<button class="btn" data-act="playAlbum" data-v="${r[8]}">${icon("play")} ${T("Spin it")}</button>` : streams() ? `<button class="btn" data-act="findWork" data-v="${esc(r[2] + " " + r[1])}">${icon("search")} ${T("Find this song")}</button>` : ""}
        <button class="btn ghost" data-act="vinylPull">${icon("dice")} ${T("Another")}</button></div></div></section>`;
}
// the line on an album's page when the house has it on the shelf too
// where a version plays from, in words: the turntable's own recording of the record marked as such
const sourceWords = s => s === "qobuz" ? "on Qobuz" : s === "tidal" ? "on TIDAL" : s === "vinyl" ? T("Vinyl, captured by Soundsquatch") : T("in your files");
const SOURCE = { qobuz: "Qobuz", tidal: "TIDAL", vinyl: T("Vinyl, captured by Soundsquatch"), local: T("Your files") };
// where the song playing comes from, by its address: Qobuz, the house's files, or the turntable's own recording
const isCapture = t => /^file:/.test(t.url || "") && /\/From%20vinyl\//.test(t.url);
function trackSource(t) {
  if (t.through) return `<span class="np-src">${T("Through {source}", { source: esc(t.through) })}</span>`; // played from outside the queue (Spotify Connect)
  const u = t.url || "", s = t.src ? (t.src === "local" && isCapture(t) ? "vinyl" : t.src) : /^qobuz:/.test(u) ? "qobuz" : /^file:/.test(u) ? (isCapture(t) ? "vinyl" : "local") : "";
  const name = SOURCE[s] || t.src_name || "";
  return name ? `<span class="np-src">${s === "vinyl" ? icon("disc") + " " : ""}${esc(name)}</span>` : "";
}
// the pressings button names the one open (the one Spin it plays), then how many there are
const versionWords = (a, n) => `${a[9] === "vinyl" ? icon("disc") + " " : ""}${SOURCE[a[9]] || SOURCE.local} &middot; ${nn(n, "version")}`; // versions of an album in the library; "pressing" is the vinyl's word
/* one pressing in the pressings sheet, each line led by where it plays from, then what tells it apart: the year and the
   sound for a digital copy; for the turntable's own recording, the pressing it was taken from (its year and label, from
   Discogs) and the day it was captured, with that pressing's own photograph marked with a record */
function versionRow(x, i, open) {
  const vinyl = x[5] === "vinyl", main = A.byId.get(x[0]) || [];
  const rec = vinyl ? ((A.vinylOf && A.vinylOf.get(main[12] || x[0])) || [])[0] : null;
  const at = main[11] ? new Date(main[11] * 1000) : null;
  const added = at ? at.toLocaleDateString(LOCALE, at.getFullYear() === new Date().getFullYear() ? { month: "short", day: "numeric" } : { month: "short", day: "numeric", year: "numeric" }) : "";
  const label = rec ? ((rec[9] || {}).ln || "").replace(/ \(\d+\)$/, "") : "";
  const bits = vinyl ? [rec && rec[3] ? rec[3] + " pressing" : "", esc(label), added ? "captured " + added : ""]
    : [x[3] || "", x[2] ? esc(x[2]) : ""];
  const art = vinyl && rec && rec[4] ? pic(rec[4], 160) : x[4] ? cover(x[4], 100) : "";
  return `<a class="room ${x[0] === open ? "on" : ""}" href="${albumHref(x[0])}" data-act="closeSheet"><span class="room-go"><span class="ver-thumb">${art ? `<img class="ver-art" src="${esc(art)}" alt="">` : icon("disc")}${vinyl ? `<i class="ver-badge">${icon("disc")}</i>` : ""}</span>
    <span><b>${esc(x[1])}</b><em><strong>${SOURCE[x[5]] || SOURCE.local}</strong>${vinyl ? `<span class="ver-more">${bits.filter(Boolean).join(" &middot; ")}${i === 0 ? T(" &middot; shown") : ""}</span>` // its pressing and the day, on a line of their own
      : bits.filter(Boolean).map(b => " &middot; " + b).join("") + (i === 0 ? T(" &middot; shown") : "")}</em></span></span></a>`;
}
function vinylChip(a) {
  const rs = A.vinylOf && A.vinylOf.get(a[0]);
  // the physical record of it on the shelf (its page is the record's: the pressing, its sides, its plays), said as such
  return rs ? `<a class="vinyl-chip" href="#/record/${rs[0][0]}" title="${esc(rs.map(r => [r[5], r[6], r[3] || ""].filter(Boolean).join(", ")).join("; "))}">${icon("disc")} ${A.physWord === "vinyl" ? T("Your vinyl") : T("Your copy")}: ${esc(rs.map(r => shortFormat(r) + (r[3] ? ", " + r[3] : "")).join("; "))}</a>` : "";
}
A.shows = {}; // every show a card has been drawn for, by its archive.org identifier: what its page starts from
// the Archive shelf's last card: on to Live Archive, where you'd look for more (not a link in the header)
const archBrowseCard = () => `<a class="card arch-browse" href="#/archive"><div class="art"><div class="arch-browse-art">${icon("radio")}<span>Live Archive</span></div></div><div class="t">${T("Browse the Live Archive")}</div><div class="s">${T("Shows by anyone")}</div></a>`;
function archCard(x, cls) {
  const img = x.image ? `<img loading="lazy" decoding="async" src="${esc(R(x.image))}" alt="">` : `<div class="noart sq" title="${T("No cover found yet")}">${icon("squatch")}</div>`;
  if (x.id) { A.shows[x.id] = x; if (/^#\/?(discover)?$/.test(location.hash || "#/")) showWarm(x); } // offered on the front: its page fetched ahead

  const open = x.id ? `href="#/show/${encodeURIComponent(x.id)}"` : `data-act="archShow" data-v="${esc(JSON.stringify(x))}"`;
  return `<a class="card q ${cls || ""}" ${open}><div class="art">${img}<span class="badge">Archive</span></div>
    <div class="t">${esc(x.venue ? T("Live at {venue}", { venue: x.venue }) : x.title)}</div><div class="s">${esc(x.artist)}${x.date ? " &middot; " + esc(x.date) : ""}</div></a>`;
}

// a show offered on the front page: its details (archive.org) and setlist (the plugin) asked for ahead, one at a time
// and once a session each, so its page opens at once (Chad, 2026-12-23); the server keeps both
const SHOW_WARMED = new Set(), SHOW_WARM = [];
function showWarm(x) {
  if (!x.id || SHOW_WARMED.has(x.id) || SHOW_WARM.length > 12) return;
  SHOW_WARMED.add(x.id); SHOW_WARM.push(x);
  if (SHOW_WARM.length === 1) setTimeout(showWarmNext, 1500); // after the page itself has what it needs
}
function showWarmNext() {
  const x = SHOW_WARM[0]; if (!x) return;
  const done = () => { SHOW_WARM.shift(); if (SHOW_WARM.length) setTimeout(showWarmNext, 400); };
  Promise.all([api("/api/archive/details?id=" + encodeURIComponent(x.id)).catch(() => {}), x.ctx ? api("/api/archive/show", { ctx: x.ctx, player: A.room || "" }).catch(() => {}) : null]).then(done, done);
}
/* a show's own page, laid out as an album's: the picture, what and where, the buttons, the setlist with its lengths, then
   archive.org's notes on it and on the recording, more of the artist's shows, and their albums on the shelves */
/* Live Archive: the Live Music Archive's shows by anyone, shelf by shelf (on this day, close to home, this month, just
   added, most loved, by decade); each card is a show's page as any other (Chad, 2026-12-23: "no way to browse it") */
const ARCH_SHELVES = [["today", () => T("On this day"), () => T("Played on {date}, any year", { date: new Date().toLocaleDateString(LOCALE, { month: "long", day: "numeric" }) })],
  ["home", () => T("Close to home"), () => T("Played near you")],
  ["near", () => T("Kindred spirits"), () => T("Artists like the ones you love, never on your shelves")],
  ["month", () => T("Most played this month"), () => ""], ["new", () => T("Just added"), () => ""],
  ["later", () => T("Listen later"), () => ""], ["loved", () => T("Most loved of all time"), () => ""]];
VIEWS.archive = function (el) {
  el.innerHTML = `${pageBar(T("Live Archive"), [T("The Internet Archive"), T("from your collections")])}
    ${ARCH_SHELVES.map(([k, title, note]) => `<div class="arch-shelf" data-k="${k}">${section(note(), title(), `<div class="arch-body">${gathering("small", T("Asking the Archive"))}</div>`)}</div>`).join("")}
    <div class="arch-shelf" data-k="years">${section("", T("By year"), `<div class="gpicks arch-years"></div><div class="arch-body">${gathering("small", T("Asking the Archive"))}</div>`)}</div>`;
  el.querySelectorAll(".arch-shelf").forEach(box => box.dataset.k === "years" ? archYears(box) : archFill(box));
};
function archFill(box) {
  const k = box.dataset.k, arg = box.dataset.arg || "";
  api(`/api/archive/browse?kind=${k}${arg ? "&arg=" + encodeURIComponent(arg) : ""}`).then(r => {
    const body = $(".arch-body", box); if (!body) return;
    const shows = r.shows || [];
    if (!shows.length && k !== "years") { box.remove(); return; } // nothing there (or an older plugin): the shelf isn't shown
    body.innerHTML = shows.length ? shelf(shows.map(x => archCard(x))) : `<p class="dim">${r.error ? esc(r.error) : T("Nothing from then in your collections.")}</p>`;
    shows.slice(0, 6).forEach(showWarm);
  }).catch(() => { const body = $(".arch-body", box); if (body) body.innerHTML = `<p class="dim">${T("The Archive didn't answer. Try again in a bit.")}</p>`; });
}
function archYears(box) { // the years the collections have shows from, newest first; the one picked last time, else the newest
  api("/api/archive/browse?kind=years").then(r => {
    const ys = r.years || []; if (!ys.length) { box.remove(); return; }
    const want = store.get("sq-arch-year", ""), pick = ys.find(y => y.year === want) || ys[0];
    $(".arch-years", box).innerHTML = ys.map(y => `<button class="gpick ${y === pick ? "on" : ""}" data-act="archYear" data-v="${esc(y.item)}" data-y="${esc(y.year)}">${esc(y.year)}</button>`).join("");
    box.dataset.arg = pick.item; archFill(box);
  }).catch(() => box.remove());
}
VIEWS.show = function (el, id) {
  el.classList.add("v-album"); // an album's page in all but name: its bar, its layout
  let x = A.shows[id] || A.archive.filter(f => f.id === id)[0] || { id: id, artist: "", venue: "", date: "", title: "", image: "", ctx: null };
  const fav = () => A.archive.some(f => f.id === id);
  const draw = () => {
    const name = x.venue ? T("Live at {venue}", { venue: x.venue }) : (x.title || T("A show"));
    el.innerHTML = `${pageBar(esc(name), ["Archive", esc(x.artist)], `<button class="pill" data-act="archDo" data-v="play" aria-label="${T("Spin it")}">${icon("play")}<span class="pl">${T("Spin it")}</span></button>`, true)}
      <div class="album-bg">${x.image ? `<img src="${esc(R(x.image))}" alt="">` : ""}</div><div class="album" data-show="${esc(JSON.stringify(x))}">
      <div class="album-art">${x.image ? `<img src="${esc(R(x.image))}" alt="">` : `<div class="noart big sq" title="${T("No cover found yet")}">${icon("squatch")}</div>`}</div>
      <div class="album-head"><div class="kicker al-kick">${[(x.date || "").slice(0, 4), `<span class="q">Archive</span>`].filter(Boolean).join(" &middot; ")}</div>
        <h1 class="al-title">${esc(name)}</h1>${x.artist ? `<div class="byline">${hearted(x.artist, mk("artist", norm(x.artist), "heart"), `<a class="by al-by" href="${artistHref(x.artist)}">`, "</a>")}</div>` : ""}
        <div class="genres sh-when">${x.date ? `<span>${esc(new Date(x.date + "T12:00").toLocaleDateString(LOCALE, { weekday: "long", year: "numeric", month: "long", day: "numeric" }))}</span>` : ""}</div>
        <div class="acts"><button class="btn" data-act="archDo" data-v="play">${icon("play")} ${T("Spin it")}</button><button class="btn ghost" data-act="archDo" data-v="queue">${icon("queue")} ${T("Queue")}</button>
          <button class="btn ghost arch-fav" data-act="archDo" data-v="${fav() ? "unfav" : "fav"}" aria-label="${fav() ? T("In your library") : T("Add to your library")}">${icon(fav() ? "check" : "plus")}</button>
          ${shareBtn(x.artist + (x.venue ? " " + T("live at {venue}", { venue: x.venue }) : "") + (x.date ? ", " + x.date : ""), archiveLink(x.image) || "https://archive.org/details/" + id)}</div>
        <div class="tracks loading-rows">${"<div class='trk ph'></div>".repeat(8)}</div></div></div>
      <div id="sh-notes"></div><div id="sh-rec"></div><div id="sh-more"></div><div id="sh-albums"></div>`;
    const img = $(".album-art img", el); if (img) tint(img, el);
  };
  draw();
  api("/api/archive/details?id=" + encodeURIComponent(id)).then(d => {
    if (!el.isConnected || d.error) return;
    if (!x.artist) { x = Object.assign(x, { artist: d.creator, venue: d.venue, date: d.date, title: d.title }); draw(); }
    const total = d.tracks.reduce((n, t) => n + t.length, 0);
    $(".al-kick", el).insertAdjacentHTML("beforeend", ` &middot; ${nn(d.tracks.length, "track")}${total ? " &middot; " + Math.round(total / 60) + " min" : ""}`);
    if (d.place) $(".sh-when", el).insertAdjacentHTML("beforeend", `<span>${esc(d.place)}</span>`);
    const lengths = {}; d.tracks.forEach(t => { lengths[t.title.toLowerCase()] = t.length; });
    // the setlist the plugin plays (its order is the one "play from here" counts in), with archive.org's lengths
    const setlist = names => {
      const box = $(".tracks", el); if (!box) return;
      // files named only "Track 02", or by the date: the notes' own setlist, when it has as many songs, names them instead
      const generic = n => /^(track|tr|t)?\s*\d+$/i.test(n.trim()) || /\b(19|20)\d\d\b/.test(n);
      const fromNotes = d.setlist && d.setlist.length === names.length && names.filter(generic).length >= names.length / 2;
      if (fromNotes) names = d.setlist;
      box.outerHTML = `<div class="tracks">${names.map((n, i) => { const len = lengths[n.toLowerCase()] || (names.length === d.tracks.length ? d.tracks[i].length : 0);
        return `<div class="trk" data-act="archDo" data-v="track" data-i="${i}"><span class="n">${i + 1}</span><span class="tt">${esc(n)}</span><span class="d">${len ? mmss(len) : ""}</span></div>`; }).join("")}</div>${fromNotes ? `<div class="credit tracks-note">${T("Titles from the show's notes")}</div>` : ""}`;
    };
    const withCtx = ctx => { x.ctx = ctx; const h = $("[data-show]", el); if (h) h.dataset.show = JSON.stringify(x);
      api("/api/archive/show", { ctx: ctx, player: A.room }).then(r => setlist(r.tracks.length ? r.tracks : d.tracks.map(t => t.title))).catch(() => setlist(d.tracks.map(t => t.title))); };
    if (x.ctx) withCtx(x.ctx);
    else archiveOf(d.creator).then(shows => { const hit = shows.filter(s => s.id === id)[0]; if (hit) withCtx(hit.ctx); else setlist(d.tracks.map(t => t.title)); });
    // archive.org's notes, unless they are only the setlist again
    const notes = paras(d.notes), titles = {}; d.tracks.forEach(t => { titles[t.title.toLowerCase()] = 1; });
    const repeats = notes.filter(l => titles[l.replace(/^(d\d+)?t?\d+[\s.):-]*/i, "").trim().toLowerCase()]).length;
    if (notes.length && repeats < notes.length * 0.6) $("#sh-notes", el).outerHTML = `<section class="sec review"><div class="kicker">${T("About the show")}</div>${folded(notes, 3)}<div class="credit">${T("From archive.org")}</div></section>`;
    const rec = [["Source", d.source], ["Lineage", d.lineage], ["Taper", d.taper], ["Transfer", d.transferer], ["Running time", d.runtime]].filter(r => r[1] && r[1] !== "None");
    if (rec.length) $("#sh-rec", el).outerHTML = section(T("How it was taped"), T("The recording"), `<dl class="credits">${rec.map(r => `<dt>${r[0]}</dt><dd>${esc(r[1])}</dd>`).join("")}</dl><div class="credit"><a href="${esc(d.url)}" target="_blank" rel="noopener">archive.org/details/${esc(id)}</a></div>`, "", "credits-sec");
    archiveOf(d.creator).then(shows => { const box = $("#sh-more", el), more = shows.filter(s => s.id !== id); if (box && more.length) box.outerHTML = section(T("From the Internet Archive"), `More ${esc(d.creator)} live <span class="count-inline">${more.length}</span>`, shelf(more.slice(0, 40).map(s => archCard(s)))); });
    const mine = albumsBy(d.creator); if (mine.length) $("#sh-albums", el).outerHTML = section(T("Also in your library"), T("Albums by {name}", { name: esc(d.creator) }), shelf(mine.map(a => albumCard(a))));
  }).catch(() => { const t = $(".tracks", el); if (t) t.outerHTML = `<p class="dim">${T("The Archive isn't answering.")}</p>`; });
};
const archArtistCache = new Map();
function archiveOf(name) {
  const k = norm(name);
  if (!archArtistCache.has(k)) archArtistCache.set(k, api("/api/archive/artist?name=" + encodeURIComponent(name)).then(r => r.shows).catch(() => { archArtistCache.delete(k); return []; }));
  return archArtistCache.get(k);
}
function openArchive(x) {
  const fav = A.archive.some(f => f.title === x.title);
  openSheet(`<div class="qs arch" data-show="${esc(JSON.stringify(x))}">${x.image ? `<img src="${esc(R(x.image))}" alt="">` : ""}<div><div class="kicker">${T("The Internet Archive")}</div>
    <h3>${esc(x.venue ? T("Live at {venue}", { venue: x.venue }) : x.title)}</h3><a class="dim" href="${artistHref(x.artist)}" data-act="closeSheet">${esc(x.artist)}</a>${x.date ? `<div class="dim">${esc(new Date(x.date + "T12:00").toLocaleDateString(LOCALE, { year: "numeric", month: "long", day: "numeric" }))}</div>` : ""}
    <div class="acts col"><button class="btn" data-act="archDo" data-v="play">${icon("play")} ${T("Spin it in {room}", { room: esc(roomName(A.room)) })}</button><button class="btn ghost" data-act="archDo" data-v="queue">${icon("queue")} ${T("Queue it")}</button>
    <button class="btn ghost arch-fav" data-act="archDo" data-v="${fav ? "unfav" : "fav"}">${icon(fav ? "check" : "plus")} ${fav ? T("In your library") : T("Add to your library")}</button>${shareBtn(x.artist + (x.venue ? " " + T("live at {venue}", { venue: x.venue }) : "") + (x.date ? ", " + x.date : ""), archiveLink(x.image), "wide")}</div></div></div>
    <div class="kicker setlist-h">${T("Setlist")}</div><div class="setlist"><p class="dim">${T("Asking the Archive&hellip;")}</p></div>`);
  api("/api/archive/show", { ctx: x.ctx, player: A.room }).then(r => {
    const box = $("#sheet .setlist"); if (!box) return;
    box.innerHTML = r.tracks.length ? r.tracks.map((t, i) => `<button class="trk" data-act="archDo" data-v="track" data-i="${i}"><span class="n">${i + 1}</span><span class="tt">${esc(t)}</span></button>`).join("") : `<p class="dim">${T("No tracks listed.")}</p>`;
  }).catch(() => { const box = $("#sheet .setlist"); if (box) box.innerHTML = `<p class="dim">${T("The Archive isn't answering.")}</p>`; });
}

/* ───────────────────────── sharing: a Qobuz album's or an Archive show's public address ─────────────────────────
   The device's own share sheet where the page may use it (only on a secure, https page), else a small one of ours:
   the link, Copy, Messages, Mail. */
function qobuzLink(cover) { const m = decodeURIComponent(cover || "").match(/\/images\/covers\/[^\/]+\/[^\/]+\/([A-Za-z0-9]+)_\d+\.jpg/); return m ? "https://open.qobuz.com/album/" + m[1] : ""; }
function archiveLink(image) { const m = decodeURIComponent(image || "").match(/archive\.org\/services\/img\/([^\/?#]+)/); return m ? "https://archive.org/details/" + m[1] : ""; }
const shareBtn = (title, url, cls) => url ? `<button class="btn ghost share ${cls || ""}" data-act="share" data-v="${esc(JSON.stringify({ title: title, url: url }))}" aria-label="${T("Share")}">${icon("share")}</button>` : "";
function shareIt(x) {
  if (navigator.share && window.isSecureContext) { navigator.share({ title: x.title, url: x.url }).catch(() => {}); return; }
  const body = encodeURIComponent(x.title + " " + x.url);
  openSheet(`<div class="kicker">${T("Share")}</div><h3>${esc(x.title)}</h3><input class="share-url" readonly value="${esc(x.url)}">
    <div class="acts col"><button class="btn" data-act="copyLink">${T("Copy link")}</button><a class="btn ghost" href="sms:&body=${body}">${T("Messages")}</a>
    <a class="btn ghost" href="mailto:?subject=${encodeURIComponent(x.title)}&body=${encodeURIComponent(x.url)}">${T("Mail")}</a><button class="btn ghost" data-act="closeSheet">${T("Done")}</button></div>`);
}

/* ───────────────────────── stations: the chill mix's way, for every bin ───────────────────────── */
A.stations = null;
function loadStations() { return api("/api/stations").then(r => { A.stations = r; return r; }); }
function stationCard(st) {
  return `<div class="card q station" data-act="stationSheet" data-v="${esc(st.key)}"><div class="art"><div class="gm">${st.arts.map(u => `<img loading="lazy" src="${cover(u, 150)}" alt="">`).join("")}</div>
    <div class="st-name">${esc(st.name)}</div></div><div class="s">${esc(st.blurb)}</div><div class="s st-reach">${st.beyond ? T("Beyond your library") : T("From your library")}</div></div>`;
}
function openStation(k) {
  const st = (A.stations && A.stations.stations || []).find(x => x.key === k); if (!st) return;
  const n = st.dig ? digAlbums(st.dig).length : 0, can = st.dig ? n > 0 : st.seeds.length > 0;
  // on the phone the whole screen (sheet "full"); first what it does (Spin), then how it reaches, then its seeds with the
  // field to add one above them, so a station with thirty seeds doesn't hide it
  openSheet(`<div class="st-sheet" data-station="${esc(st.key)}"><div class="st-top"><div class="kicker">${T("Station")}</div></div>
    <h3>${esc(st.name)}</h3>${st.blurb ? `<div class="dim">${esc(st.blurb)}</div>` : ""}
    <div class="acts col">${can ? `<button class="btn" data-act="stationGo" data-v="${esc(st.key)}">${icon("radio")} ${T("Spin it in {room}", { room: esc(roomName(A.room)) })}</button>` : st.dig ? `<p class="dim">${T("Nothing in your library fits its dig now.")}</p>` : `<p class="dim">${T("Add a seed artist or two to spin it.")}</p>`}
    ${apOn() && !st.dig && st.beyond && st.seeds.length ? `<button class="btn ghost" data-act="stationPreview" data-v="${esc(st.key)}">${icon("list")} ${T("What it would play")}</button>` : ""}</div>
    ${toggle("stationBeyond", st.key, st.beyond, T("Beyond your library"), T("on, {mix} can bring in music you don't own; off, only what's in your library", { mix: MIX(), Mix: MIX(1) }))}
    ${st.beyond && !st.dig && apOn() ? toggle("stationDeep", st.key, st.deep, T("Deep squatch"), T("on, the least-known artists like its seeds, mostly ones you've never heard")) : ""}
    <p class="plan-note">${st.dig ? (st.beyond ? T("Songs from the {n} albums that match its dig, then {mix} picks similar music.", { mix: MIX(), n: n.toLocaleString(LOCALE) })
        : T("Only songs from the {n} albums that match its dig, worked out again each time it starts.", { n: n.toLocaleString(LOCALE) }))
      : st.beyond ? T("Three of its seed artists, nine of their tracks, then {mix} picks similar music.", { mix: MIX(), Mix: MIX(1) }) : T("Only its seed artists and similar artists from your library.")}</p>
    ${st.dig ? "" : `<div class="kicker seeds-h">${T("Seed artists")} <span class="count-inline">${st.seeds.length}</span></div>
    ${apOn() && st.seeds.length < 3 ? `<p class="plan-note">${T("Add three or more artists who set the mood. Then What it would play shows what {mix} brings in, before anything plays.", { mix: MIX(), Mix: MIX(1) })}</p>` : ""}
    <div class="seed-add"><input id="seed-in" list="seed-list" placeholder="${T("Add an artist from your library")}" autocomplete="off" autocorrect="off" autocapitalize="off" spellcheck="false" enterkeyhint="done">
      <datalist id="seed-list">${A.artists.map(a => `<option value="${esc(a[0])}">`).join("")}</datalist><button class="pill" data-act="seedAdd">${T("Add")}</button></div>
    <div class="seeds">${st.seeds.map(n => `<span class="seed"><a href="${artistHref(n)}" data-act="closeSheet">${esc(n)}</a><button data-act="seedRemove" data-v="${esc(n)}" aria-label="Take ${esc(n)} off">${icon("close")}</button></span>`).join("")}</div>`}
    <div class="station-foot"><button class="pill" data-act="stationRename">${T("Rename")}</button><button class="pill danger" data-act="stationDelete">${T("Delete the station")}</button></div></div>`, "full");
  const input = $("#seed-in"); if (input) input.addEventListener("keydown", e => { if (e.key === "Enter") ACT.seedAdd(); });
}
/* ───────────────────────── autoplay: Soundsquatch's own radio ─────────────────────────
   In place of Lyrion's Don't Stop the Music with LastMix (dead since Last.fm's API went Pro-only), where the house has
   it on (Settings, Squatchmix: its switch, each room's, and how it picks; never with Music Assistant). Less often / More
   often, why each song the radio added came (Up next), and a station's preview: what it would play, played nowhere. */
const apOn = () => !!(A.cfg && A.cfg.autoplay && A.cfg.autoplay.on);
// its name: Squatchmix where the house has it on; elsewhere what keeps a queue going is Lyrion's (Don't Stop the Music)
const MIX = cap => apOn() ? "Squatchmix" : cap ? T("Autoplay") : T("autoplay");
const apSeg = (k, cur, opts, act) => `<span class="seg">${opts.map(o => `<button class="${cur === o[0] ? "on" : ""}" data-act="${act || "apSet"}" data-v="${k}:${o[0]}">${o[1]}</button>`).join("")}</span>`;
const apRow = (label, note, ctl) => `<div class="set-row ap-row"><span><b>${label}</b><em>${note}</em></span>${ctl}</div>`;
const AP_OUTSIDE = [[0, T("None")], [20, T("A few")], [35, T("Some")], [60, T("Lots")]], AP_AGREE = [[3, T("Close")], [2, T("Balanced")], [1, T("Wander")]];
function apSettings(c) {
  const a = c.autoplay || {};
  const sw = toggle("apToggle", "enabled", a.enabled !== false, "Squatchmix", a.enabled !== false ? T("Soundsquatch's own radio, for stations and the rooms you turn it on in") : T("Off: stations and rooms' radio use Lyrion's Don't Stop the Music"));
  if (a.enabled === false) return section(T("For every device in the house"), "Squatchmix", `<p class="plan-note">${T("What plays when a station reaches beyond your library, or a room's queue runs out with its radio on: artists like the seeds, from your library and beyond it. Music on Squatchblock never plays.")}</p>${sw}`);
  return section(T("For every device in the house"), "Squatchmix", `<p class="plan-note">${T("What plays when a station reaches beyond your library, or a room's queue runs out with its radio on: artists like the seeds, from your library and beyond it. Music on Squatchblock never plays.")}</p>
    ${sw}
    <div class="kicker ban-h">${T("Rooms")}</div><div id="set-aprooms"><p class="dim">${T("Asking the rooms&hellip;")}</p></div>
    <div class="set-row"><span><b>${T("Squatchmix default")}</b><em>${T("How the squatch picks what's next in new rooms.")}</em></span><span class="seg">${[["songs", T("Songs")], ["albums", T("Albums")]].map(x => `<button class="${(c.radio_default || "songs") === x[0] ? "on" : ""}" data-act="setRadioDefault" data-v="${x[0]}">${x[1]}</button>`).join("")}</span></div>
    <div class="kicker ban-h">${T("How it picks")}</div>
    ${apRow(T("Beyond your library"), T("how many songs come from music you don't own"), apSeg("outside", a.outside, AP_OUTSIDE))}
    ${apRow(T("How close to the seeds"), T("how many seeds must agree on an artist from beyond your library"), apSeg("agree", a.agree, AP_AGREE))}
    ${toggle("apToggle", "deep", a.deep, T("Deeper cuts"), T("an artist new to you starts past their best-known songs"))}
    <div class="kicker ban-h">${T("Where likenesses come from")}</div>
    ${toggle("apToggle", "lb", a.lb, "ListenBrainz", T("similar artists from its listeners' sessions: only a lookup, nothing of yours is sent"))}
    ${toggle("apToggle", "qobuz", a.qobuz, T("The streaming service"), T("its own similar artists"))}
    ${toggle("apToggle", "members", a.members, T("Members' other bands"), T("from MusicBrainz"))}
    ${toggle("apToggle", "history", a.history, T("What the house plays"), T("artists played often come up a little more"))}
    <div class="kicker ban-h">${T("Repeats")}</div>
    ${apRow(T("The same song"), T("once it's played through, it rests"), apSeg("rest_days", a.rest_days, [[7, T("A week")], [14, T("Two weeks")], [30, T("A month")], [60, T("Two months")]]))}
    ${apRow(T("The same artist"), T("songs in between"), apSeg("spacing", a.spacing, [[4, "4"], [8, "8"], [12, "12"]]))}
    ${apRow(T("One artist in a day"), T("at most, in one room"), apSeg("day_cap", a.day_cap, [[2, "2"], [4, "4"], [6, "6"]]))}
    ${apRow(T("Christmas music"), T("songs and albums with Christmas in their names"), `<span class="seg">${[["never", T("Never")], ["december", T("December only")], ["always", T("Any time")]].map(o => `<button class="${(a.xmas === true ? "december" : a.xmas === false ? "always" : a.xmas) === o[0] ? "on" : ""}" data-act="apXmas" data-v="${o[0]}">${o[1]}</button>`).join("")}</span>`)}
    <p class="plan-note">${T("An early skip (under 45 seconds) makes a song less likely, and its artist a little; it counts for less as the months pass. Several skips inside a minute don't count: that's someone running through the queue.")}</p>
    <div id="set-leans"></div>`);
}
// each room's on and off, the same as its radio button on Now Playing: a room with Lyrion's own radio says so
// (asked of each room as the page opens; a switch flipped is drawn from what it was set to, at once)
function drawApRooms(el, asked) {
  const box = $("#set-aprooms", el); if (!box || !apOn()) return;
  const rooms = (A.rooms || []).slice().sort((a, b) => roomName(a.playerid).localeCompare(roomName(b.playerid)));
  if (!rooms.length) { box.innerHTML = `<p class="dim">${T("No rooms are on just now.")}</p>`; return; }
  const paint = () => { box.innerHTML = rooms.map(r => { const v = A.radio[r.playerid];
    return toggle("apRoom", r.playerid, isSq(v), esc(roomName(r.playerid)), v === "sqa" ? T("Squatchmix albums when its queue runs out") : v === "sq" ? T("Squatchmix when its queue runs out") : v ? T("Lyrion's Don't Stop the Music for now") : T("Off: its queue just ends")); }).join(""); };
  if (asked) return paint();
  Promise.all(rooms.map(r => readRadio(r.playerid).catch(() => ""))).then(paint);
}
// Less often / More often, listed under Autoplay's settings, each to undo
function drawLeans(el) {
  if (!apOn()) return;
  api("/api/autoplay").then(r => {
    const box = $("#set-leans", el); if (!box) return;
    A.apWhy = r.why || {};
    const row = l => `<span class="ban"><span>${icon(l.way === "less" ? "down" : "up")} ${esc(l.label)}</span><button data-act="leanUndo" data-kind="${l.kind}" data-artist="${esc(l.label)}" data-v="${esc(l.key)}" aria-label="${T("As before")}">${icon("close")}</button></span>`;
    const less = (r.leans || []).filter(l => l.way === "less"), more = (r.leans || []).filter(l => l.way === "more");
    box.innerHTML = `<div class="kicker ban-h">${T("Less often")} <span class="count-inline">${less.length}</span></div>${less.length ? `<div class="bans">${less.map(row).join("")}</div>` : `<p class="dim">${T("None yet: from Now Playing, a song's menu or an artist's Squatchblock.")}</p>`}
      ${more.length ? `<div class="kicker ban-h">${T("More often")} <span class="count-inline">${more.length}</span></div><div class="bans">${more.map(row).join("")}</div>` : ""}`;
  }).catch(() => {});
}
// the buttons for an artist (less often, more often, beside Ban), or, in a song's menu, for the song and its artist alike:
// two rows, Less often and More often, each with This song and the artist (the artist's were only behind Ban before)
const leanBtn = (way, artist, title, words, kind) => `<button class="pill" data-act="leanDo" data-v="${way}" data-kind="${kind || (title ? "track" : "artist")}" data-artist="${esc(artist)}" data-title="${esc(title || "")}">${words}</button>`;
// less or more often: the song, its album (Chad, 2026-12-21: albums first-class), its artist; an album's own sheet the album and artist
const leanRows = (artist, title, album, albumOnly) => !apOn() ? "" : title || album ? `<div class="leans">${["less", "more"].map(w => `<div class="lean-row"><span>${icon(w === "less" ? "down" : "up")} ${w === "less" ? T("Less often") : T("More often")}</span>
    <span class="lean-pills">${title && !albumOnly ? leanBtn(w, artist, title, T("This song")) : ""}${album ? leanBtn(w, artist, album, T("This album"), "album") : ""}${artist ? leanBtn(w, artist, "", esc(artist)) : ""}</span></div>`).join("")}</div>`
  : `<button class="btn ghost" data-act="leanDo" data-v="less" data-kind="artist" data-artist="${esc(artist)}" data-title="">${icon("down")} ${T("Less often")}</button>
  <button class="btn ghost" data-act="leanDo" data-v="more" data-kind="artist" data-artist="${esc(artist)}" data-title="">${icon("up")} ${T("More often")}</button>`;
// a station's autoplay as it would go now: the artists new to you and from your library, with why, and songs it might
// pick; How far and How close tried here without changing the house's settings
function stationPreview(k, over, tries) {
  const st = (A.stations && A.stations.stations || []).find(x => x.key === k); if (!st) return;
  over = over || {}; const a = Object.assign({}, A.cfg.autoplay || {}, over);
  const head = `<div data-preview="${esc(k)}"><div class="kicker">${T("What it would play")}</div><h3>${esc(st.name)}</h3>
    ${apRow(T("Beyond your library"), "", apSeg("outside", a.outside, AP_OUTSIDE, "apTry"))}${apRow(T("How close to the seeds"), "", apSeg("agree", a.agree, AP_AGREE, "apTry"))}`;
  if (!tries) openSheet(head + gathering("", T("Squatch is listening for likenesses")) + `</div>`);
  api("/api/autoplay/preview", { key: k, opts: over, n: 14 }).then(r => {
    const box = $("#sheet [data-preview]"); if (!box || box.dataset.preview !== k) return;
    if (r.error) { box.innerHTML = head + `<p class="dim">${esc(r.error)}</p></div>`; return; }
    const art = x => `<span class="ap-art"><a href="${artistHref(x.name)}" data-act="closeSheet"><b>${esc(x.name)}</b></a><em>${x.why.length ? T("like {who}", { who: esc(x.why.slice(0, 2).join(T(" and "))) }) + (x.agree > 2 ? T(" and {n} more", { n: x.agree - 2 }) : "") : ""}</em><button class="pill" data-act="artistBan" data-v="${esc(x.name)}" aria-label="${T("Squatchblock, less often, more often")}">${icon("more")}</button></span>`;
    const beyond = r.artists.filter(x => !x.mine && !x.seed).slice(0, 14), mine = r.artists.filter(x => x.mine && !x.seed).slice(0, 10);
    box.innerHTML = head + `${r.pending ? `<p class="plan-note">${T("Still fetching likenesses for {n} of its seeds: this fills in over the next minute.", { n: r.pending })}</p>` : ""}
      ${a.outside ? `<div class="kicker ban-h">${T("New to you")}</div><div class="ap-arts">${beyond.map(art).join("") || `<p class="dim">${T("None yet.")}</p>`}</div>
        ${(r.left || []).length ? `<p class="plan-note">${T("Left out, as famous ones you've passed on: {who}.", { who: r.left.map(x => esc(x.name) + (x.heard ? " (" + nn(x.heard, "play") + ")" : "")).join(", ") })}</p>` : ""}` : ""}
      <div class="kicker ban-h">${T("From your library")}</div><div class="ap-arts">${mine.map(art).join("") || `<p class="dim">${T("None yet.")}</p>`}</div>
      <div class="kicker ban-h">${T("Songs it might pick")}</div><div class="ap-songs">${r.songs.map(x => { const d = ` data-artist="${esc(splitArtist(x.artist))}" data-title="${esc(x.title)}"`;
        return `<div class="ap-song"><div class="ap-song-top"><span><b>${esc(x.title)}</b><em>${esc(x.artist)}${x.outside ? ` &middot; <span class="ap-new">${T("new to you")}</span>` : ""}</em><i>${esc(x.why)}</i></span><button class="pill ap-song-more" data-act="apSongOpen" aria-label="${T("Squatchblock, less often")}">${icon("more")}</button></div>
        <div class="ap-song-acts" hidden><button class="pill" data-act="apSongDo" data-v="less"${d}>${T("Less often")}</button><button class="pill" data-act="apSongDo" data-v="track"${d}>${T("Squatchblock this track")}</button><button class="pill" data-act="apSongDo" data-v="artist"${d}>${esc(T("Squatchblock {who}", { who: splitArtist(x.artist) }))}</button></div></div>`; }).join("") || `<p class="dim">${T("Nothing yet.")}</p>`}</div>
      <div class="acts col"><button class="btn" data-act="stationGo" data-v="${esc(k)}">${icon("radio")} ${T("Spin it in {room}", { room: esc(roomName(A.room)) })}</button><button class="btn ghost" data-act="apAgain" data-v="${esc(k)}">${T("Another look")}</button><button class="btn ghost" data-act="stationSheet" data-v="${esc(k)}">${T("Back to the station")}</button></div></div>`;
    box.apOver = over;
    if (r.pending && (tries || 0) < 6) setTimeout(() => { const b = $("#sheet [data-preview]"); if (b && b.dataset.preview === k) stationPreview(k, over, (tries || 0) + 1); }, 10000);
  }).catch(() => { const box = $("#sheet [data-preview]"); if (box) box.innerHTML = head + `<p class="dim">${T("The server didn't answer.")}</p></div>`; });
}

// an artist among a station's seeds, anywhere: the + is lit
const isSeed = name => !!(A.stations && name && A.stations.stations.some(st => st.seeds.some(x => norm(x) === norm(name))));
function seedSheet(name) { // stations to add the artist to, or a new one; nothing changes until the button at the foot
  const list = (A.stations && A.stations.stations) || [];
  openSheet(`<div class="kicker">${T("Station seed")}</div><h3>${esc(name)}</h3>
    ${list.length ? `<div class="seed-lbl">${T("Add to existing")}</div><div class="gpicks" data-artist="${esc(name)}">${list.map(st => { const was = st.seeds.some(x => norm(x) === norm(name)); return `<button class="gpick ${was ? "on" : ""}" data-was="${was ? 1 : ""}" data-act="seedToggle" data-v="${esc(st.key)}">${esc(st.name)}</button>`; }).join("")}</div>` : ""}
    <div class="seed-add"><input id="st-new" type="text" maxlength="60" placeholder="${T("Create new station")}" autocomplete="off" autocorrect="off" spellcheck="false"></div>
    <p class="plan-note">${T("Highlighted stations use this artist as a seed. Tap a station to add or remove them. A new station starts with them as its seed.")}</p><div class="acts col"><button class="btn" id="seed-go" data-act="seedGo" data-v="${esc(name)}">${T("Done")}</button></div>`);
  const input = $("#st-new");
  input.addEventListener("input", seedLabel);
  input.addEventListener("keydown", e => { if (e.key === "Enter") ACT.seedGo(name); });
}
// the foot button says what it will do: a new name typed creates that station, a newly picked station gets the artist
function seedLabel() {
  const go = $("#seed-go"), input = $("#st-new"); if (!go || !input) return;
  const added = Array.from(document.querySelectorAll("#sheet .gpick")).some(b => b.classList.contains("on") && !b.dataset.was);
  go.textContent = input.value.trim() ? T("Create new station") : added ? T("Add to station") : T("Done");
}
function stationEdit(body, words) {
  return api("/api/station-edit", body).then(r => { if (r.error) { toast(r.error); return r; } return loadStations().then(() => { if (words) toast(words); redrawDiscover(); redrawStations(); return r; }); });
}
function redrawDiscover() { const v = A.views.get("#/"); if (v && v === current) drawDiscover(v.el); else if (v) { v.el.remove(); A.views.delete("#/"); } }
/* Stations, a page of their own (the rail's tab, both looks): every station, and a new one. Discover keeps its shelf */
VIEWS.stations = function (el) {
  const draw = () => {
    const st = A.stations && A.stations.stations || [], ideas = A.stations && A.stations.ideas || [];
    el.innerHTML = `${pageBar(T("Stations"), [st.length ? nn(st.length, "station") : "&nbsp;", esc(roomName(A.room))], `<button class="pill" data-act="stationNew" aria-label="${T("New station")}">${icon("radio_plus")}<span class="pl">${T("New station")}</span></button>`)}
      ${!st.length && A.settling && !A.settling.settled ? `<p class="dim squatch-note st-page-note">${T("Stations come once the squatch has sniffed out your biggest genres.")}</p>` : ""}
      <div class="grid st-grid">${st.map(stationCard).join("")}${newStationCard()}</div>
      ${ideas.length ? `<div class="st-ideas-h"><h2>${T("Station ideas for you")}</h2><p class="dim">${T("Artists in your library that no station plays yet.")}</p></div>
      <div class="grid st-grid">${ideas.map(ideaCard).join("")}</div>` : ""}`;
  };
  if (A.stations) draw(); else { el.innerHTML = `${pageBar(T("Stations"), ["&nbsp;"])}<div class="st-page-note">${gathering("small")}</div>`; }
  loadStations().then(() => { if (el.isConnected) draw(); }).catch(() => {});
};
function redrawStations() { const v = A.views.get("#/stations"); if (v && v === current) VIEWS.stations(v.el); else if (v) { v.el.remove(); A.views.delete("#/stations"); } }
/* station ideas for you, from the library: around an artist with kin on the shelves, or a genre with no station; the server's
   facts, named here (its genre, or Like the artist) */
const ideaName = x => x.genre || T("Like {who}", { who: x.around || x.seeds[0] });
const ideaBlurb = x => T("{a}, {b}, {c} and their like.", { a: x.seeds[0], b: x.seeds[1], c: x.seeds[2] });
const ideaCard = x => `<div class="card q station st-idea" data-act="ideaSheet" data-v="${esc(x.id)}"><div class="art"><div class="gm">${x.arts.map(u => `<img loading="lazy" src="${cover(u, 150)}" alt="">`).join("")}</div>
  <div class="st-name">${esc(ideaName(x))}</div></div><div class="s">${esc(ideaBlurb(x))}</div><div class="s st-reach">${T("{n} artists", { n: x.seeds.length })}</div></div>`;
function openIdea(id) {
  const x = (A.stations && A.stations.ideas || []).find(i => i.id === id); if (!x) return;
  openSheet(`<div class="st-sheet"><div class="kicker">${T("Station idea")}</div><h3>${esc(ideaName(x))}</h3>
    <p class="plan-note">${x.around ? T("{who} and artists like them in your library, none on a station yet.", { who: esc(x.around) }) : T("{genre} in your library, with no station yet.", { genre: esc(x.genre) })}</p>
    <div class="kicker seeds-h">${T("Seed artists")} <span class="count-inline">${x.seeds.length}</span></div>
    <div class="seeds">${x.seeds.map(n => `<span class="seed seed-ro"><a href="${artistHref(n)}" data-act="closeSheet">${esc(n)}</a></span>`).join("")}</div>
    <div class="acts col"><button class="btn" data-act="ideaTake" data-v="${esc(x.id)}">${icon("radio_plus")} ${T("Make it a station")}</button>
      <button class="btn ghost" data-act="ideaNo" data-v="${esc(x.id)}">${T("Not this one")}</button></div></div>`);
}
const newStationCard = () => `<div class="card q station new-station" data-act="stationNew"><div class="art"><div class="st-plus">+</div><div class="st-name">${T("New station")}</div></div><div class="s">${T("Seeded from artists you choose")}</div></div>`;

/* ───────────────────────── albums, artists, genres ───────────────────────── */
// by when each joined the shelves (albums and Archive shows alike), by artist, title or year
const SORTS = { added: [T("Recently added"), (a, b) => (b[11] || 0) - (a[11] || 0) || a[5] - b[5]], artist: [T("Artist"), (a, b) => azCmp(azKey(a[2]), azKey(b[2])) || (firstOut(a) || 9999) - (firstOut(b) || 9999) || byName(a[1], b[1])], title: [T("Title"), (a, b) => byName(a[1], b[1])],
  year: [T("Year"), (a, b) => (b[3] - a[3]) || byName(a[2], b[2])] };
/* The Artist sort as a record shop's bins: by artist ("The Smiths" under S, Ásgeir under A, "65daysofstatic" under #),
   each artist's records in the order they first came out (MusicBrainz's year where it's earlier than the album's own: a
   2011 remaster of a 1975 record sits in 1975), a heading for each letter and the letters to jump to beside them. */
const azKey = n => fold(String(n || "")).replace(/^the\s+/, "").trim();
const azCmp = (a, b) => a < b ? -1 : a > b ? 1 : 0;
const azLetter = n => { const c = azKey(n).charAt(0).toUpperCase(); return c >= "A" && c <= "Z" ? c : "#"; };
// when a record first came out: an album's from MusicBrainz or its own year; a record on the shelf the year of the album
// it matches (the original, not this pressing), else its own
function firstOut(a) {
  if (a.vinyl) { const d = a.vinyl[8] && A.byId.get(a.vinyl[8]); return pressDetails(a.vinyl).fy || (d ? firstOut(d) : +a[3] || 0); }
  return (A.firsts && A.firsts[a[0]]) || +a[3] || 0;
}
// a list already in the Artist sort, as the bins: a heading per letter (each a way to jump: the letters beside them on a
// wide screen, a tap on a heading on a phone) and the records under it
function azShelves(list, card) {
  const groups = [];
  list.forEach(a => { const L = azLetter(a[2]); if (!groups.length || groups[groups.length - 1].L !== L) groups.push({ L, items: [] }); groups[groups.length - 1].items.push(a); });
  const jump = groups.length > 1 ? `<div class="letters">${groups.map(g => `<button data-act="letter" data-v="${g.L}">${g.L}</button>`).join("")}</div>` : "";
  let built = 0; // the first screens' letters built at once, the rest as they come near (lazyGrid)
  return jump + groups.map(g => { const eager = built < LAZY_FIRST || g.items.length <= 6; if (eager) built += g.items.length;
    return `<h2 class="az-h" data-l="${g.L}"><button data-act="azPick" aria-label="${T("Jump to a letter")}">${g.L}</button></h2>${lazyGrid(g.items, card, eager)}`; }).join("");
}
/* A big grid of cards built only as it comes near the screen: Albums drew all 1,652 cards (each with its buttons and
   icons) at once, six seconds of the wall Pi's time and a stutter through every scroll (2026-12-24). A letter's shelf
   waits empty at about its height until it's within a couple of screens; a long unlettered grid grows as its end comes
   near. Every heading is there from the start, so the letter rail and its jumps work as before. */
const LAZY = new Map(), LAZY_FIRST = 60, LAZY_STEP = 48;
let lazyN = 0, lazyIO = null, lazyQueued = false;
function lazyRowsHeight(n) {
  // a card already built, measured: its grid's columns and a row's height with the gap; a guess only before there's one
  const c = document.querySelector(".view:not([hidden]) .grid .card"), g = c && c.parentNode;
  if (c && c.offsetHeight) { const cols = getComputedStyle(g).gridTemplateColumns.split(" ").length || 1; return Math.round(Math.ceil(n / cols) * (c.offsetHeight + (parseFloat(getComputedStyle(g).rowGap) || 26))); }
  const w = (main() && main().clientWidth) || 1000, inner = w - 2 * Math.min(48, Math.max(20, innerWidth * .034));
  const cols = Math.max(1, Math.floor((inner + 20) / (168 + 20))), colW = (inner - (cols - 1) * 20) / cols;
  return Math.round(Math.ceil(n / cols) * (colW + 56 + 26)); // the square cover, its two lines, the gap
}
// a grid with its first `first` cards; the rest held by a placeholder as tall as they'll be, which builds them a step at a
// time (LAZY_STEP) as it comes near, so neither a letter's shelf nor a long grid is built all at once
function lazyCards(items, card, first) {
  // the wall (or a device set to Lighter drawing) only: an iPad or a phone draws them all at once without trouble, and a
  // whole grid keeps the browser's own find in the page finding every album (Chad: the others were fine as they were)
  const root = document.documentElement;
  if (!root.classList.contains("wall") && !root.classList.contains("lite")) first = items.length;
  if (items.length <= first + 6) return `<div class="grid">${items.map(card).join("")}</div>`;
  const id = "lz" + (++lazyN); LAZY.set(id, { items, card, at: first });
  lazySoon();
  return `<div class="grid" data-lz-grid="${id}">${items.slice(0, first).map(card).join("")}</div><div class="lz-more" data-lz="${id}" style="height:${lazyRowsHeight(items.length - first)}px"></div>`;
}
const lazyGrid = (items, card, eager) => lazyCards(items, card, eager ? items.length : 0);
const lazyFlat = (items, card) => lazyCards(items, card, LAZY_FIRST);
function lazyFill(t) {
  const x = LAZY.get(t.dataset.lz); if (!x) { if (lazyIO) lazyIO.unobserve(t); return; }
  const g = document.querySelector(`[data-lz-grid="${t.dataset.lz}"]`), next = x.items.slice(x.at, x.at + LAZY_STEP);
  if (g) g.insertAdjacentHTML("beforeend", next.map(x.card).join(""));
  x.at += next.length;
  if (x.at < x.items.length && g) { t.style.height = lazyRowsHeight(x.items.length - x.at) + "px"; if (lazyIO) { lazyIO.unobserve(t); lazyIO.observe(t); } return; } // still near: the next step
  LAZY.delete(t.dataset.lz); if (lazyIO) lazyIO.unobserve(t); t.remove();
}
function lazySoon() {
  if (lazyQueued) return; lazyQueued = true;
  setTimeout(() => {
    lazyQueued = false;
    const ts = document.querySelectorAll(".lz-more[data-lz]");
    if (!window.IntersectionObserver) { ts.forEach(lazyFill); return; }
    if (!lazyIO) lazyIO = new IntersectionObserver(es => es.forEach(e => { if (!e.target.isConnected) return lazyIO.unobserve(e.target); if (e.isIntersecting) lazyFill(e.target); }), { root: main(), rootMargin: "1600px 0px" });
    ts.forEach(t => { if (!t.dataset.lzOn) { t.dataset.lzOn = "1"; lazyIO.observe(t); } });
  }, 0);
}
function byName(a, b) { a = norm(a).replace(/^the /, ""); b = norm(b).replace(/^the /, ""); return a < b ? -1 : a > b ? 1 : 0; }
/* a library view (Lyrion's Library Views, or the Virtual Library Creator's): chosen per room in Lyrion; when the room on
   screen has one, the Albums and Artists pages show only what's in it, and say so */
A.view = null;
function loadView() {
  const room = A.room || "";
  if (!room) { A.view = null; return Promise.resolve(); }
  return lms(room, ["playerpref", "libraryId", "?"]).then(r => {
    const id = r._p2 || "";
    if (!id) { A.view = null; return; }
    if (A.view && A.view.id === id) return;
    return lms("", ["albums", 0, 100000, "library_id:" + id]).then(a => { A.view = { id, ids: new Set((a.albums_loop || []).map(x => +x.id)) }; });
  }).catch(() => { A.view = null; });
}
const inView = a => !A.view || A.view.ids.has(+a[0]) || (a[10] || []).some(v => A.view.ids.has(+v[0]));
const viewChip = () => A.view ? `<span class="view-chip" title="${T("Chosen for this room in Lyrion")}">${icon("list")} ${T("A library view:")} ${nn(A.view.ids.size, "album")}</span>` : "";
VIEWS.albums = function (el) {
  loadMissing(); // what the service dropped, asked again each visit (the link fills in when it answers)
  const sort = store.get("sq-sort", "artist"); // a record shop's bins to begin with
  if (!A.heard && digState("albums").heard) loadHeard().then(() => { if (current && current.el === el) VIEWS.albums(el); });
  // the shelves' albums, and beside them the records only on vinyl and the Archive's shows: Dig narrows them all
  const liveRows = A.archive.map(archRow), vinylRows = A.vinylOnly.map(vinylRow);
  const all = A.albums.filter(inView).concat(liveRows, vinylRows), list = all.filter(focusMatch).sort(SORTS[sort][1]);
  A.digShown = list;
  const nv = list.filter(a => a.vinyl).length, nl = list.filter(a => a.archive).length, own = list.length - nv - nl;
  const countText = (digCount("albums") ? T("{n} of {all}", { n: list.length.toLocaleString(LOCALE), all: nn(all.length, "album") })
    : nn(own, "album") + (nv || nl ? " + " + [nv ? nv.toLocaleString(LOCALE) + " " + T("vinyl") : "", nl ? nl.toLocaleString(LOCALE) + " " + T("live") : ""].filter(Boolean).join(", ") : ""))
    + (A.view ? " &middot; " + viewChip() : "");
  el.innerHTML = `${pageBar(T("Albums"), [T("The library"), countText], `<a class="chip-link" href="#/removed">${T("Recently removed")}</a><a class="chip-link" href="#/fixes">${T("Needs fixing")}</a><span class="gone-link">${goneLink()}</span>`)}
    ${digBar("albums", sort, "sortAlbums", [list.length, "album"])}
    ${!list.length ? `<p class="dim center">${T("None of the records are all of those.")}</p>` : document.documentElement.classList.contains("wall") ? wallPages(list, sort) : sort === "artist" ? azShelves(list, a => albumCard(a)) : lazyFlat(list, a => albumCard(a))}`;
  if (document.documentElement.classList.contains("wall") && A.albPageTop) { A.albPageTop = false; main().scrollTop = 0; }
};
/* The wall's Albums: pages of WALL_PAGE records with Previous and Next, not one long scroll (Chad, 2026-12-24: the Pi
   stuttered through 1,652 covers however they were built). A page fits the screen, so there's no scrolling and paging
   both (Chad: 30 fits): one grid with no letter headings (each letter started a new row), the letter rail lit for the
   letters on the page and turning to the page where a letter starts. A new filter or order starts at page one. */
const WALL_PAGE = 30;
function wallPages(list, sort) {
  const sig = sort + "|" + list.length + "|" + (list[0] ? list[0][0] : "");
  if (A.albPageSig !== sig) { A.albPageSig = sig; A.albPage = 0; }
  const pages = Math.max(1, Math.ceil(list.length / WALL_PAGE)), p = Math.min(Math.max(0, A.albPage || 0), pages - 1);
  const part = list.slice(p * WALL_PAGE, (p + 1) * WALL_PAGE);
  const pager = pages < 2 ? "" : `<div class="wall-pager"><button class="btn ghost" data-act="albPage" data-v="${p - 1}" ${p ? "" : "disabled"}>${icon("back")} ${T("Previous")}</button>
    <span>${T("Page {n} of {pages}", { n: p + 1, pages: pages })}</span><button class="btn ghost" data-act="albPage" data-v="${p + 1}" ${p < pages - 1 ? "" : "disabled"}>${T("Next")} <span class="flip">${icon("back")}</span></button></div>`;
  let rail = "";
  if (sort === "artist") {
    const letters = [], here = new Set(part.map(a => azLetter(a[2])));
    list.forEach(a => { const L = azLetter(a[2]); if (letters[letters.length - 1] !== L) letters.push(L); });
    if (letters.length > 1) rail = `<div class="letters">${letters.map(L => `<button data-act="albLetter" data-v="${L}" class="${here.has(L) ? "on" : ""}">${L}</button>`).join("")}</div>`;
  }
  return pager + rail + `<div class="grid wall-grid">${part.map(a => albumCard(a)).join("")}</div>`;
}
/* ───────────────────────── Focus: the Albums page's filters, combined ─────────────────────────
   Any of the chosen within a facet, all the facets together: post-rock and slowcore, from the nineties, hi-res, not
   heard in a year. Kept on this device; a focus can be named and kept among the filter chips, and played as a mix. */
const FACETS = [
  ["genre", T("Genre"), () => genreFamilies().map(f => [f[0], f[0]])],
  ["decade", T("Decade"), () => Array.from(new Set(A.albums.filter(a => a[3] >= 1900).map(a => a[3] - a[3] % 10))).sort().map(d => [String(d), d + "s"])],
  ["sound", T("Sound"), () => [["hires", "Hi-res"], ["cd", "CD"], ["lossy", T("Lossy")]]],
  ["source", T("Plays from"), () => [["local", T("Your files")], ["qobuz", T("Qobuz")], ["tidal", "TIDAL"], ["vinyl", T("Vinyl capture")], ["shelf", T("On the record shelf")], ["archive", T("The Archive")]].filter(o => o[0] !== "shelf" || A.physical.length).filter(o => o[0] !== "archive" || A.archive.length)],
  ["copies", T("Versions"), () => A.albums.some(a => (a[10] || []).length) ? [["versions", T("With other versions")]] : []],
  ["marks", T("Rating"), () => [["top", T("Five")], ["rated", T("Four and up")]]],
  ["heard", T("Listening"), () => [["never", T("Never played")], ["year", T("Not in a year")], ["lately", T("In the last month")]]]];
const FOCUS_TEST = {
  genre: (a, v) => { const fam = v === "Your own" ? ((genreFamilies().find(f => f[0] === v) || [0, []])[1]).map(x => x[0]) : familyOf(v); return (a[8] || []).some(g => fam.indexOf(g) >= 0); },
  decade: (a, v) => a[3] >= 1900 && String(a[3] - a[3] % 10) === v,
  sound: (a, v) => { const q = a[6] || "", m = /^(\d+)\/([\d.]+)/.exec(q); return v === "hires" ? !!m && (+m[1] > 16 || +m[2] > 48) : v === "cd" ? q === "CD" : /^(mp3|aac|ogg|opus|wma)/i.test(q); },
  copies: a => (a[10] || []).length > 0,
  source: (a, v) => v === "shelf" ? !!a.vinyl || (!a.archive && A.vinylOf.has(a[0])) : v === "archive" ? !!a.archive : v === "vinyl" ? !a.archive && (a[9] === v || (a[10] || []).some(x => x[5] === v)) : !a.archive && a[9] === v,
  marks: (a, v) => albumRating(a) >= (v === "top" ? 5 : 4),
  heard: (a, v) => { const h = (A.heard || {})[albumKey(a)], now = Date.now() / 1000; return v === "never" ? !h : v === "year" ? !h || h[0] < now - 365 * 86400 : !!h && h[0] > now - 30 * 86400; }
};
A.focus = store.get("sq-focus", {});
(() => { // the old single filter (Every album, Five stars, Live from the Archive…), once, as the dig it now is
  const old = store.get("sq-genre", null), map = { "@top": ["marks", "top"], "@loved": ["marks", "top"], "@rated": ["marks", "rated"], "@archive": ["source", "archive"], "@vinyl": ["source", "shelf"], "@versions": ["copies", "versions"] };
  if (old === null) return;
  if (map[old]) A.focus = { [map[old][0]]: [map[old][1]] }; // a single genre or tag: let go (Dig's genres are its families)
  store.set("sq-focus", A.focus); try { localStorage.removeItem("sq-genre"); } catch (e) {}
})();
/* ───────────────────────── Dig: every page of records filtered the same way ─────────────────────────
   Albums, Vinyl and a genre's page share one bar: the sorts, Dig (its filters, opened in place under the bar, the
   records changing behind them as they're picked), each filter on as a chip to take off, and Spin these. Any of the
   chosen within a group, all the groups together. Each page keeps its own (on this device); a dig kept by name is the
   house's, and its page's presets. */
// a genre family picked, the genres in it to narrow it further (Rock: Post-Rock, Slowcore, Shoegaze…), the most filled first
function subGenres(page, lists) {
  const fams = digState(page).genre || [], c = {};
  if (!fams.length) return [];
  const own = fams.reduce((o, f) => o.concat(f === "Your own" ? ((genreFamilies().find(x => x[0] === f) || [0, []])[1]).map(x => x[0]) : familyOf(f)), []);
  lists.forEach(l => (l || []).forEach(g => { if (own.indexOf(g) >= 0) c[g] = (c[g] || 0) + 1; }));
  return Object.keys(c).sort((x, y) => c[y] - c[x]).map(g => [g, g]);
}
const withSub = (fs, sub) => { const i = fs.findIndex(f => f[0] === "genre"); return i < 0 ? fs : fs.slice(0, i + 1).concat([sub], fs.slice(i + 1)); };
const DIG = {
  albums: () => withSub(FACETS.map(f => [f[0], f[1], f[2], FOCUS_TEST[f[0]]]), ["sub", T("Within it"), () => subGenres("albums", A.albums.map(a => a[8])), (a, v) => (a[8] || []).indexOf(v) >= 0]).filter(f => f[2]().length),
  genre: () => DIG.albums().filter(f => f[0] !== "genre" && f[0] !== "sub"),
  artists: () => DIG.albums(), // an artist is shown when any album of theirs fits: the albums' own filters, asked of each
  vinyl: () => withSub(VINYL_FACETS.map(f => [f[0], f[1], () => f[2]().filter(o => A.physical.some(r => f[3](r, o[0]))), f[3]]),
    ["sub", T("Within it"), () => subGenres("vinyl", A.physical.map(r => pressDetails(r).h)), (r, v) => (pressDetails(r).h || []).indexOf(v) >= 0]).filter(f => f[2]().length > (f[0] === "sub" ? 0 : 1))
};
const DIG_KEY = { albums: "sq-focus", vinyl: "sq-vfocus", genre: "sq-gfocus", artists: "sq-afocus" };
function digState(page) {
  if (page === "albums") return A.focus;
  A.digs = A.digs || {};
  if (!A.digs[page]) {
    let st = store.get(DIG_KEY[page], null);
    if (!st && page === "vinyl") { const old = store.get("sq-vf", {}); st = {}; Object.keys(old).forEach(k => { if (old[k]) st[k] = [old[k]]; }); } // its single picks, as a dig
    A.digs[page] = st || {};
  }
  return A.digs[page];
}
function digSet(page, st) { if (page === "albums") A.focus = st; else (A.digs = A.digs || {})[page] = st; store.set(DIG_KEY[page], st); }
const digCount = page => { const st = digState(page); return Object.keys(st).reduce((n, f) => n + (st[f] || []).length, 0); };
function digMatch(page, x, state) {
  const st = state || digState(page);
  return DIG[page]().every(f => !(st[f[0]] || []).length || st[f[0]].some(v => f[3](x, v)));
}
const stripTags = h => String(h).replace(/<[^>]*>/g, "").trim();
// a dig in words, its filters' names ("Rock, 1990s, Not in a year"), for a station made from it
function digWords(page, st) {
  const out = [];
  DIG[page]().forEach(f => (st[f[0]] || []).forEach(v => { const o = f[2]().find(c => String(c[0]) === String(v)); out.push(o ? stripTags(o[1]) : v); }));
  return out.join(", ");
}
// the albums a dig finds now (a station made from it starts from them): the shelves' albums, or a record's digital one
function digAlbums(dig) {
  if (!dig) return [];
  if (dig.page === "vinyl") return A.physical.filter(r => r[8] && digMatch("vinyl", r, dig.f)).map(r => r[8]);
  return A.albums.filter(a => digMatch(dig.page === "genre" ? "albums" : dig.page || "albums", a, dig.f)).map(a => a[0]);
}
function digBar(page, sort, sortAct, found, extra) { // found: how many the dig finds now, [n, word]; extra: buttons after Dig
  const st = digState(page), fs = DIG[page](), open = A.digOpen === page, chips = [];
  fs.forEach(f => (st[f[0]] || []).forEach(v => { const o = f[2]().find(c => String(c[0]) === String(v)); chips.push(`<button class="dig-chip" data-act="digPick" data-v="${esc(page + "|" + f[0] + "|" + v)}">${esc(o ? stripTags(o[1]) : v)} ${icon("close")}</button>`); }));
  const kept = focusSaved().map((k, i) => [k, i]).filter(x => (x[0].page || "albums") === page);
  return `<div class="digbar">${sort ? `<div class="seg">${Object.keys(SORTS).map(k => `<button class="${k === sort ? "on" : ""}" data-act="${sortAct}" data-v="${k}">${SORTS[k][0]}</button>`).join("")}</div>` : ""}
    <button class="pill dig-btn ${open || chips.length ? "on" : ""}" data-act="digOpen" data-v="${page}">${icon("tag")}<span>${T("Dig")}${chips.length ? " &middot; " + chips.length : ""}</span></button>${extra || ""}
    ${chips.join("")}${chips.length && page !== "vinyl" || chips.length && A.vinylShown.some(r => r[8]) ? `<button class="pill" data-act="digPlay" data-v="${page}">${icon("shuffle")}<span>${T("Spin these")}</span></button>` : ""}${chips.length && found ? `<span class="dig-count">${nn(found[0], found[1])}</span>` : ""}</div>
    ${open ? `<div class="dig-panel">
      ${kept.length ? `<div class="facet"><div class="kicker">${T("Kept digs")}</div><div class="gpicks">${kept.map(x => `<span class="gpick kept"><button data-act="digUse" data-v="${page}|${x[1]}">${esc(x[0].name)}</button><button data-act="digForget" data-v="${page}|${x[1]}" aria-label="${T("Forget it")}">${icon("close")}</button></span>`).join("")}</div></div>` : ""}
      ${fs.map(f => `<div class="facet"><div class="kicker">${f[1]}</div><div class="gpicks">${f[2]().map(o => `<button class="gpick ${(st[f[0]] || []).map(String).indexOf(String(o[0])) >= 0 ? "on" : ""}" data-act="digPick" data-v="${esc(page + "|" + f[0] + "|" + o[0])}">${o[1]}</button>`).join("")}</div></div>`).join("")}
      <div class="dig-foot">${chips.length ? `<button class="btn ghost" data-act="digClear" data-v="${page}">${T("Clear the dig")}</button>
        <div class="seed-add"><input class="dig-name" type="text" maxlength="40" placeholder="${T("Name this dig to keep it")}" autocomplete="off" spellcheck="false"><button class="btn ghost" data-act="digKeep" data-v="${page}">${T("Keep")}</button><button class="btn ghost" data-act="digStation" data-v="${page}">${icon("radio_plus")} ${T("Make it a station")}</button></div>` : ""}
        <button class="btn" data-act="digOpen" data-v="${page}">${T("Done")}</button></div></div>` : ""}`;
}
// the page drawn again where it was (its scroll kept, the panel as it was)
function digRedraw(page) {
  const y = main().scrollTop;
  if (page === "albums") { const v = A.views.get("#/albums"); if (v && v !== current) { v.el.remove(); A.views.delete("#/albums"); } }
  if (current && current.kind === (page === "genre" ? "genre" : page)) VIEWS[current.kind](current.el, current.arg);
  main().scrollTop = y; letterSpy();
}
const focusOn = () => Object.keys(A.focus).filter(f => (A.focus[f] || []).length).length;
const focusMatch = a => digMatch("albums", a);
// kept for the whole house (the server's); this device's own, from before, sent up the first time
const focusSaved = () => A.focusesSaved || [];
function loadFocuses() {
  return api("/api/focuses").then(r => {
    A.focusesSaved = r.list || [];
    const mine = store.get("sq-focus-saved", []);
    if (mine.length) { const have = A.focusesSaved.map(f => norm(f.name)); keepFocuses(A.focusesSaved.concat(mine.filter(f => have.indexOf(norm(f.name)) < 0))); store.set("sq-focus-saved", []); }
  }).catch(() => { A.focusesSaved = store.get("sq-focus-saved", []); });
}
function keepFocuses(list) { A.focusesSaved = list; dropOtherViews(); return api("/api/focuses", { list }).catch(() => toast(T("The server didn't keep that"))); }
function loadHeard() { return api("/api/heard-albums").then(h => { A.heard = h; }).catch(() => { A.heard = {}; }); }
function focusList() { return A.albums.filter(focusMatch).concat(A.archive.map(archRow).filter(focusMatch)); }
function openFocus() {
  const n = focusList().length, saved = focusSaved();
  openSheet(`<div class="focus"><div class="kicker">${T("Dig through your library")}</div><h3>${nn(n, "album")}</h3>
    ${FACETS.map(f => `<div class="facet"><div class="kicker">${f[1]}</div><div class="gpicks">${f[2]().map(o => `<button class="gpick ${(A.focus[f[0]] || []).indexOf(o[0]) >= 0 ? "on" : ""}" data-act="focusPick" data-f="${f[0]}" data-v="${esc(o[0])}">${esc(o[1])}</button>`).join("")}</div></div>`).join("")}
    <div class="acts col"><button class="btn" data-act="focusShow">${T("Show them")}</button><button class="btn ghost" data-act="focusPlay" ${n ? "" : "disabled"}>${icon("shuffle")} ${T("Spin a mix")}</button>${focusOn() ? `<button class="btn ghost" data-act="focusClear">${T("Clear the dig")}</button>` : ""}</div>
    ${focusOn() ? `<div class="seed-add"><input id="focus-name" type="text" maxlength="40" placeholder="${T("Name this dig to keep it")}" autocomplete="off" spellcheck="false"><button class="btn ghost" data-act="focusSave">${T("Keep")}</button></div>` : ""}
    ${saved.length ? `<div class="kicker facet">${T("Kept digs")}</div><div class="seeds">${saved.map((f, i) => `<span class="seed"><a href="#/albums" data-act="focusUse" data-v="${i}">${esc(f.name)}</a><button data-act="focusForget" data-v="${i}" aria-label="Forget ${esc(f.name)}">${icon("close")}</button></span>`).join("")}</div>` : ""}</div>`);
  const box = $("#focus-name"); if (box) box.addEventListener("keydown", e => { if (e.key === "Enter") ACT.focusSave(); });
}
function focusChanged() {
  store.set("sq-focus", A.focus);
  const go = () => { const v = A.views.get("#/albums"); if (v) { v.el.remove(); A.views.delete("#/albums"); } if (location.hash === "#/albums") route(); };
  (A.focus.heard && A.focus.heard.length && !A.heard ? loadHeard() : Promise.resolve()).then(go);
}
// an album in a filter: a genre, or @top (rated five), @rated (four and up)
function albumIn(a, f) {
  if (!f) return true;
  if (f === "@versions") return (a[10] || []).length > 0;
  if (f === "@vinyl") return A.vinylOf.has(a[0]);
  if (f === "@top" || f === "@loved") return albumRating(a) >= 5;
  if (f === "@rated") return albumRating(a) >= 4;
  if (f.charAt(0) === "#") return false;
  return (a[8] || []).indexOf(f) >= 0;
}
VIEWS.artists = function (el) {
  // Dig: the artists any of whose albums fit (Spin these and a station play those albums)
  const dug = digCount("artists"), fits = dug ? A.albums.filter(inView).filter(a => digMatch("artists", a)) : null;
  const fitBy = fits ? new Set([].concat.apply([], fits.map(a => [norm(a[2])].concat(((A.joint || {})[a[0]] || []).map(norm))))) : null;
  if (fits) A.digShown = fits;
  const letters = [], seen = A.view ? new Set(A.albums.filter(inView).map(a => norm(a[2]))) : null;
  const shown = A.artists.filter(a => (!seen || seen.has(norm(a[0]))) && (!fitBy || fitBy.has(norm(a[0]))));
  const body = shown.map(a => {
    const L = (a[0].replace(/^the /i, "").charAt(0).toUpperCase().match(/[A-Z]/) || ["#"])[0];
    const anchor = letters.indexOf(L) < 0 ? (letters.push(L), ` id="L-${L}"`) : "";
    return `<div${anchor} data-n="${esc(norm(a[0]))}">${face(a[0], a[3], nn(a[2], "album"))}</div>`;
  }).join("");
  const all = seen ? A.artists.filter(a => seen.has(norm(a[0]))).length : A.artists.length;
  el.innerHTML = `${pageBar(T("Artists"), [T("The library"), `${dug ? T("{n} of {all}", { n: shown.length.toLocaleString(LOCALE), all: nn(all, "artist") }) : T("{n} album artists", { n: all.toLocaleString(LOCALE) })}${A.view ? " &middot; " + viewChip() : ""}`])}
    ${digBar("artists", "", "", [shown.length, "artist"])}
    ${shown.length ? `<div class="letters">${letters.map(L => `<button data-act="letter" data-v="${L}">${L}</button>`).join("")}</div><div class="faces">${body}</div>` : `<p class="dim center">${T("No artist has an album that's all of those.")}</p>`}`;

};
// the house's genres in families, as a record shop files its bins; a genre added by hand files under Your own
const GENRE_FAMILIES = [
  ["Rock", ["Indie Rock", "Post-Rock", "Math Rock", "Slowcore", "Shoegaze", "Art Rock & Prog", "Noise & Experimental", "Psychedelic", "Post-Punk & New Wave", "Punk", "Emo & Post-Hardcore", "Lo-Fi", "Grunge & Garage", "Metal", "Rock"]],
  ["Pop", ["Indie Pop", "Dream Pop", "Chamber Pop", "Pop"]],
  ["Folk & Country", ["Indie Folk", "Folk", "Singer-Songwriter", "Alt-Country & Americana"]],
  ["Soul, Funk & Hip-Hop", ["Soul & R&B", "Funk & Disco", "Hip-Hop"]],
  ["Jazz & Blues", ["Jazz", "Blues"]],
  ["Electronic & Ambient", ["Electronic", "Trip-Hop & Downtempo", "Ambient"]],
  ["Classical", ["Modern Classical", "Classical"]],
  ["Elsewhere", ["Reggae & Dub", "World", "Soundtrack"]]];
function genreFamilies() { // [[family, [[genre, count]…]]…], only the bins with albums in them
  const counts = {}; A.genres.forEach(g => { counts[g[0]] = g[1]; });
  const filed = {}; GENRE_FAMILIES.forEach(f => f[1].forEach(g => { filed[g] = 1; }));
  return GENRE_FAMILIES.map(f => [f[0], f[1].filter(g => counts[g]).map(g => [g, counts[g]])])
    .concat([["Your own", A.genres.filter(g => !filed[g[0]])]]).filter(f => f[1].length);
}
const familyOf = name => (GENRE_FAMILIES.find(f => f[0] === name) || [name, []])[1];
VIEWS.genres = function (el) {
  const tile = (href, name, list, sub) => {
    const four = shuffled(list.filter(a => a[4]), seeded(name)).slice(0, 4);
    return `<a class="gtile" href="${href}"><div class="gm">${four.map(a => `<img loading="lazy" src="${cover(a[4], 200)}" alt="">`).join("")}</div><div class="gt"><h3>${esc(name)}</h3><span>${sub}</span></div></a>`;
  };
  // genres still coming in (a new house): said so, under the bar
  api("/api/settling").then(st => {
    if (st.settled || !(st.genres_left > 0) || !el.isConnected || el.querySelector(".squatch-note")) return;
    el.querySelector(".mast").insertAdjacentHTML("afterend", `<p class="dim center squatch-note">The squatch is still sorting the bins: genres for ${(st.albums - st.genres_left).toLocaleString()} of ${nn(st.albums, "album")} so far. He has big hands; it takes a while.</p>`);
  }).catch(() => {});
  el.innerHTML = `${pageBar(T("Genres"), [T("The house's own bins"), nn(A.genres.length, "genre")])}` + genreFamilies().map(f => {
    const all = A.albums.filter(a => (a[8] || []).some(g => f[1].some(x => x[0] === g)));
    return section(`${nn(f[1].length, "bin")} &middot; ${nn(all.length, "album")}`, `<a href="#/genre/${encodeURIComponent("@" + f[0])}">${esc(f[0])}</a>`,
      `<div class="gtiles">${f[1].map(g => tile(`#/genre/${encodeURIComponent(g[0])}`, g[0], A.albums.filter(a => (a[8] || []).indexOf(g[0]) >= 0), g[1] + " albums")).join("")}</div>`);
  }).join("");
};
VIEWS.genre = function (el, g) {
  const fam = g.charAt(0) === "@" ? (g === "@Your own" ? genreFamilies().filter(f => f[0] === "Your own").map(f => f[1].map(x => x[0]))[0] || [] : familyOf(g.slice(1))) : [g];
  const gsort = store.get("sq-gsort", "added"), inGenre = A.albums.filter(a => (a[8] || []).some(x => fam.indexOf(x) >= 0)), list = inGenre.filter(a => digMatch("genre", a)).sort(SORTS[gsort][1]);
  A.digShown = list;
  if (g.charAt(0) === "@") g = g.slice(1);
  const counts = {}; list.forEach(a => { counts[a[2]] = (counts[a[2]] || 0) + 1; });
  const top = Object.keys(counts).filter(n => onShelves(n)).sort((a, b) => counts[b] - counts[a]).slice(0, 24);
  el.innerHTML = `${pageBar(esc(g), [T("Genre"), `${nn(list.length, "album")} &middot; ${nn(Object.keys(counts).length, "artist")}`], `<button class="pill" data-act="shuffleGenre" data-v="${esc(g)}" aria-label="${T("Spin one at random")}">${icon("dice")}<span class="pl">${T("Spin one at random")}</span></button>`, true)}
    ${section(T("In this genre"), T("Artists"), shelf(top.map(n => face(n, "", nn(counts[n], "album")))))}
    ${section(digCount("genre") ? T("{n} of {all}", { n: list.length.toLocaleString(LOCALE), all: nn(inGenre.length, "album") }) : SORTS[gsort][0], T("Albums"), digBar("genre", gsort, "genreSort", [list.length, "album"])
      + (!list.length ? `<p class="dim center">${T("None of the records are all of those.")}</p>` : gsort === "artist" ? azShelves(list, a => albumCard(a)) : `<div class="grid">${list.map(a => albumCard(a)).join("")}</div>`))}
    <div class="g-beyond">${section(T("Beyond your library"), T("More in {genre}", { genre: esc(g) }), gathering("small", T("The squatch is sniffing out the rest of the scene")))}</div>`;
  // the genre beyond your library: who the house's own in it point to most, and aren't on the shelves
  api("/api/genre-beyond", { artists: Object.keys(counts).filter(n => onShelves(n)).sort((a, b) => counts[b] - counts[a]).slice(0, 60) }).then(r => {
    const box = $(".g-beyond", el); if (!box || !el.isConnected) return;
    const xs = (r.artists || []).filter(x => !isBanned(x.name));
    box.innerHTML = xs.length ? section(T("Beyond your library"), T("More in {genre}", { genre: esc(g) }), shelf(xs.map(beyondFace))) : "";
  }).catch(() => { const box = $(".g-beyond", el); if (box) box.innerHTML = ""; });
};

/* ───────────────────────── credits ─────────────────────────
   Who made each album, from MusicBrainz (/api/credits): the release's own credits and each recording's. Every name opens
   that person's page (#/person/MBID/name): what of theirs is in your library, and what else they are credited on. */
const creditCache = new Map();
function creditsFor(id) {
  id = String(id);
  if (!creditCache.has(id)) creditCache.set(id, api("/api/credits?id=" + encodeURIComponent(id)).catch(e => { creditCache.delete(id); throw e; }));
  return creditCache.get(id);
}
// the order a sleeve reads in: who produced and recorded it, who played on it, who made it look as it does
const ROLE_ORDER = ["producer", "co-producer", "executive producer", "additional producer", "recording", "engineer", "audio engineer", "assistant engineer", "additional engineer",
  "mixing", "mastering", "arranger", "conductor", "orchestra", "lead vocals", "vocals", "background vocals", "performer", "programming", "design and illustration", "art direction",
  "design", "graphic design", "illustration", "photography", "liner notes"];
function roleRank(r) { const i = ROLE_ORDER.indexOf(r); return i >= 0 ? i : r.indexOf("vocal") >= 0 ? 15 : ["design", "photo", "art", "liner"].some(w => r.indexOf(w) >= 0) ? 30 : 18; }
/* who the album's own files name, by role (Lyrion's reading of the tags: track artists, composers, conductors, bands,
   and roles set up in Lyrion, such as a PERFORMER tag); never fails: nothing known is an empty list */
const tagCreditCache = new Map();
function tagCreditsFor(id) {
  id = String(id);
  if (!tagCreditCache.has(id)) tagCreditCache.set(id, api("/api/tag-credits?id=" + encodeURIComponent(id)).catch(() => { tagCreditCache.delete(id); return { roles: [] }; }));
  return tagCreditCache.get(id);
}
const roleWord = r => r.charAt(0).toUpperCase() + r.slice(1).replace(/^Trackartist$/, "Track artist").replace(/^Albumartist$/, "Album artist");
// the tags' names MusicBrainz doesn't already give (one name once: MusicBrainz's, with its instrument)
function tagOnly(tg, c) {
  const mb = new Set(((c && c.people) || []).map(p => norm(p.name)));
  return ((tg && tg.roles) || []).map(r => [r[0], r[1].filter(p => !mb.has(norm(p.name)))]).filter(r => r[1].length);
}
// a name from the tags: their page in the library (as an artist, or the records they appear on)
const tagLink = (p, extra) => `<a class="pname ${onShelves(p.name) ? "own" : ""}" href="${artistHref(p.name)}">${esc(p.name)}</a>${extra ? `<span class="ptracks">${extra}</span>` : ""}`;
const personHref = p => `#/person/${p.mbid}/${encodeURIComponent(p.name)}`;
// someone an artist is tied to (a member, a band they were in): their artist page when the shelves have them, else
// their person page (what they played on and the bands they were in), never an empty artist page
const relHref = r => onShelves(r.name) || !r.mbid || !mbx() ? artistHref(r.name) : personHref(r);
function personLink(p, extra) { return `<a class="pname ${onShelves(p.name) ? "own" : ""}" href="${personHref(p)}">${esc(p.name)}</a>${extra ? `<span class="ptracks">${extra}</span>` : ""}`; }
function trackList(ts) { return ts.length ? ts.length > 6 ? `${nn(ts.length, "track")}` : (ts.length === 1 ? "track " : "tracks ") + ts.join(", ") : ""; }
const labelHref = name => "#/label/" + encodeURIComponent(name);
const labelLinks = names => !mbx() ? esc(names) : String(names).split(/,\s*/).filter(Boolean).map(n => `<a class="inlink" href="${labelHref(n)}">${esc(n)}</a>`).join(", ");
/* a record label: what the shelves have of it, and the rest of what it put out (MusicBrainz), newest first */
VIEWS.label = function (el, arg) {
  const name = arg || ""; // the router has decoded it
  el.innerHTML = `${pageBar(esc(name), [T("Label"), "&nbsp;"], "", true)}<div class="hist">${gathering("", T("The squatch is flipping through the label's catalog"))}</div>`;
  api("/api/label?name=" + encodeURIComponent(name)).then(L => {
    if (!el.isConnected) return;
    if (L.error) { $(".hist", el).innerHTML = L.error === "busy" || L.error === "failed" ? `<p class="dim center">${T("MusicBrainz isn't answering. The squatch knocked twice.")}</p>` : `<p class="dim center">${T("MusicBrainz doesn't know that label. The squatch checked twice.")}</p>`; return; }
    const mine = L.releases.filter(w => w.album_id && A.byId.get(w.album_id)).map(w => A.byId.get(w.album_id)), rest = L.releases.filter(w => !(w.album_id && A.byId.get(w.album_id)));
    const meta = [L.type, L.area, L.begin ? L.begin + (L.end ? "–" + L.end : "") : ""].filter(Boolean).map(esc).join(" &middot; ");
    el.innerHTML = `${pageBar(esc(L.name), [meta || T("Label"), `${mine.length} in your library &middot; ${L.releases.length} releases`], "", true)}
      ${mine.length ? section(T("In the library"), T("In your library"), `<div class="grid">${mine.map(a => albumCard(a)).join("")}</div>`) : ""}
      ${rest.length ? section(T("Beyond your library"), T("From the label"), `<div class="grid">${rest.map(w => workCard(Object.assign({ roles: [w.type].filter(Boolean) }, w))).join("")}</div>`) : `<p class="dim center">${T("Nothing more from them on MusicBrainz.")}</p>`}`;
  }).catch(() => { const h = $(".hist", el); if (h) h.innerHTML = `<p class="dim center">${T("MusicBrainz isn't answering. The squatch knocked twice.")}</p>`; });
};
function creditsHtml(c, a, tg) {
  const notThis = a && mbx() ? ` &middot; <button class="link-btn" data-act="albumRgPick" data-v="${a[0]}">${T("Not this record?")}</button>` : "";
  const tags = tagOnly(tg, c);
  const tagDl = tags.length ? `<dl class="credits">${tags.map(r => `<dt>${esc(roleWord(r[0]))}</dt><dd>${r[1].map(p => tagLink(p, trackList(p.tracks))).join("<br>")}</dd>`).join("")}</dl>` : "";
  if (!c || !c.people || !c.people.length) {
    const none = notThis ? `<div class="credit al-rg-line">${T("MusicBrainz knows no credits for it")}${notThis}</div>` : "";
    return tagDl ? section(T("Who made it"), T("Credits"), `${tagDl}<div class="credit">${T("From your tags")}</div>${none}`, "", "credits-sec") : none;
  }
  const byRole = {};
  c.people.forEach(p => p.roles.forEach(r => { (byRole[r[0]] = byRole[r[0]] || []).push(personLink(p, trackList(r[1]))); }));
  const roles = Object.keys(byRole).sort((a, b) => roleRank(a) - roleRank(b) || (a < b ? -1 : 1));
  return section(T("Who made it"), T("Credits"), `<dl class="credits">${roles.map(r => `<dt>${esc(r.charAt(0).toUpperCase() + r.slice(1))}</dt><dd>${byRole[r].join("<br>")}</dd>`).join("")}</dl>
    <div class="credit">${[c.label ? labelLinks(c.label) : "", esc((c.date || "").slice(0, 4))].filter(Boolean).join(" &middot; ")}${c.label || c.date ? " &middot; " : ""}${T("From MusicBrainz")}${notThis}</div>
    ${tagDl ? `<div class="credits-src">${T("From your tags")}</div>${tagDl}` : ""}`, "", "credits-sec");
}
VIEWS.person = function (el, arg) {
  const cut = arg.indexOf("/"), mbid = arg.slice(0, cut), name = arg.slice(cut + 1);
  el.innerHTML = `${pageBar(esc(name), [T("Credits"), "&nbsp;"], "", true)}<div class="hist">${gathering()}</div>`;
  const ask = local => api(`/api/person?mbid=${encodeURIComponent(mbid)}&name=${encodeURIComponent(name)}${local ? "&local=1" : ""}`);
  // the shelves' part at once from the house's own credits, then the rest from MusicBrainz
  ask(true).then(p => { draw(p); if (p.pending) ask(false).then(p => { draw(p); bandsFill(p); }).catch(() => {}); else bandsFill(p); }).catch(() => { $(".hist", el).innerHTML = `<p class="dim center">${T("MusicBrainz isn't answering.")}</p>`; });
  // each band they were in as a place to go: its picture, its name, and its records to open (the shelves' own marked)
  function bandsFill(p) {
    const box = $(".person-bands", el); if (!box) return;
    api(`/api/person-bands?mbid=${encodeURIComponent(mbid)}&name=${encodeURIComponent(name)}`).then(r => {
      if (!box.isConnected) return;
      const role = b => { const x = (p.bands || []).find(y => y.mbid === b.mbid) || {}; return [x.begin ? x.begin + (x.end ? "–" + x.end : "") : "", x.role].filter(Boolean).map(esc).join(" &middot; "); };
      const rec = (b, g) => g.album_id ? albumCard(A.byId.get(g.album_id)) || "" : `<a class="card q" href="${awayHref(b.name, g.title, g.cover)}"><div class="art"><div class="noart sq" title="${T("No cover found yet")}">${icon("squatch")}</div>
        <img loading="lazy" decoding="async" src="${esc(pic(g.cover, 320))}" alt="" onerror="this.remove()"></div><div class="t">${esc(g.title)}</div><div class="s">${[g.date.slice(0, 4), g.type === "Album" ? "" : g.type].filter(Boolean).join(" &middot; ")}</div></a>`;
      box.innerHTML = (r.bands || []).map(b => `<div class="pband">
        <a class="pband-head" href="${artistHref(b.name)}">${b.photo ? `<img loading="lazy" src="${esc(pic(b.photo, 160))}" alt="">` : `<i class="mono">${esc(b.name.replace(/^the /i, "").slice(0, 1))}</i>`}
          <b>${esc(b.name)}${role(b) ? `<span>${role(b)}</span>` : ""}</b></a>
        <button class="rel-play" data-act="spinBest" data-v="${esc(b.name)}" aria-label="${T("Spin their best-known song")}">${icon("play")}</button>
        ${b.records.length ? shelf(b.records.map(g => rec(b, g))) : `<p class="dim">${T("No records of theirs on MusicBrainz yet.")}</p>`}</div>`).join("")
        + (r.busy ? `<p class="dim hidden-from">${T("MusicBrainz is swamped; some of their records are missing.")} <button class="look-again" data-act="lookAgainHere">${T("Look again")}</button></p>` : "");
    }).catch(() => {});
  }
  function draw(p) {
    if (!el.isConnected) return;
    if (p.error) { $(".hist", el).innerHTML = `<p class="dim center">${T("MusicBrainz doesn't know them.")}</p>`; return; }
    const meta = [p.type === "Group" ? "Band" : p.type, p.area, p.begin ? p.begin + (p.end ? "–" + p.end : "") : ""].filter(Boolean).map(esc).join(" &middot; ");
    const mine = p.shelves.map(s => [A.byId.get(s.album_id), s.roles]).filter(x => x[0]);
    // and every record Lyrion credits them on: their own, and those they appear on (a drummer's sessions)
    albumsBy(p.name).concat(appearsOn(p.name)).forEach(a => { if (!mine.some(x => x[0][0] === a[0])) mine.push([a, [norm(a[2]) === norm(p.name) ? T("their record") : T("appears on")]]); });
    const bands = mbx() ? p.bands || [] : [];
    const rest = p.work.filter(w => !w.owned);
    el.innerHTML = `${pageBar(esc(p.name), [meta || T("Credits"), T("{n} in your library", { n: mine.length }) + " &middot; " + nn(p.work.length, "credit")],
        (p.artist ? `<a class="pill" href="${artistHref(p.artist)}">${icon("person")}<span class="pl">${T("Their own records")}</span></a>` : ""), true)}
      ${bands.some(b => b.band) ? `<div class="acts person-acts"><button class="btn" data-act="playTrail" data-v="${esc(JSON.stringify({ mbid: p.mbid, name: p.name }))}">${icon("play")} ${T("Spin their work")}</button>
        ${on("features", "stations") ? `<button class="btn ghost" data-act="trailStation" data-v="${esc(JSON.stringify({ name: p.name, bands: bands.filter(b => b.band).map(b => b.name) }))}">${icon("radio_plus")} ${T("Make it a station")}</button>` : ""}</div>` : ""}
      ${p.photo ? `<div class="person-ph"><img decoding="async" src="${esc(pic(p.photo, 320))}" alt="" onerror="this.parentNode.remove()"></div>` : ""}
      ${p.disambiguation ? `<p class="person-note">${esc(p.disambiguation)}</p>` : ""}
      ${bands.some(b => b.band) ? section(T("Bands and groups"), T("Their bands"), `<div class="person-bands">${gathering("small", T("The squatch is pulling their records"))}</div>`) : ""}
      ${bands.some(b => !b.band) ? section(p.type === "Group" ? T("The band") : T("Bands and groups"), p.type === "Group" ? T("Members") : T("Associated with"), `<div class="assoc">${bands.filter(b => !b.band).map(b =>
        `<a class="rel-name ${onShelves(b.name) ? "own" : ""}" href="${b.band ? artistHref(b.name) : relHref(b)}">${b.band ? `<button class="rel-play" data-act="spinBest" data-v="${esc(b.name)}" aria-label="${T("Spin their best-known song")}">${icon("play")}</button>` : ""}${esc(b.name)}${b.begin || b.role ? ` <span>${[b.begin ? b.begin + (b.end ? "–" + b.end : "") : "", b.role].filter(Boolean).map(esc).join(" &middot; ")}</span>` : ""}${onShelves(b.name) ? ` <em>${T("in your library")}</em>` : ""}</a>`).join("")}</div>`) : ""}
      ${mine.length ? section(T("In the library"), T("In your library"), `<div class="grid">${mine.map(x => albumCard(x[0]).replace('<div class="s">', `<div class="role">${esc(x[1].join(", "))}</div><div class="s">`)).join("")}</div>`) : ""}
      ${rest.length ? section(T("Beyond your library"), T("Also worked on"), `<div class="grid">${rest.map(workCard).join("")}</div>`) : ""}
      ${p.pending ? `<p class="dim center">${T("Asking MusicBrainz what else they worked on&hellip;")}</p>` : !mine.length && !rest.length ? `<p class="dim center">${T("No other credits on MusicBrainz.")}</p>` : ""}`;
  }
};
function workCard(w) {
  return `<a class="card q" href="${awayHref(w.artist, w.title, w.cover)}"><div class="art"><div class="noart sq" title="${T("No cover found yet")}">${icon("squatch")}</div>
    ${w.cover ? `<img loading="lazy" decoding="async" src="${esc(pic(w.cover, 320))}" alt="" onerror="this.remove()">` : ""}</div>
    <div class="role">${esc(w.roles.join(", "))}</div><div class="t">${esc(w.title)}</div><div class="s">${esc(w.artist || "")}${w.date ? (w.artist ? " &middot; " : "") + w.date.slice(0, 4) : ""}</div></a>`;
}
// who is credited on one track: the recording's own credits, and those of the record's that name the track
// [[name, mbid, role]], in the order a sleeve reads in
function trackPeople(c, t, i) {
  const tn = plain(t.title), tr = c.tracks.find(x => plain(x.title) === tn) || c.tracks[i];
  if (!tr) return [];
  const out = (tr.people || []).slice();
  c.people.forEach(p => p.roles.forEach(r => { if (r[1].indexOf(tr.n) >= 0 && !out.some(x => x[1] === p.mbid && x[2] === r[0])) out.push([p.name, p.mbid, r[0]]); }));
  return out.sort((a, b) => roleRank(a[2]) - roleRank(b[2]));
}
// an album page's tracks, each with its own credits behind a small button (the row itself plays the track)
function trackCredits(el, id, d, sel) {
  if (!on("features", "credits")) return;
  Promise.all([creditsFor(id).catch(() => null), tagCreditsFor(id)]).then(([c, tg]) => {
    if (!el.isConnected) return;
    const rows = el.querySelectorAll(sel + " .trk"), tags = tagOnly(tg, c);
    d.tracks.forEach((t, i) => {
      // MusicBrainz's for the track, then the tags' (a name on every track is the record's: in its credits, not each song's)
      const who = (c && c.tracks ? trackPeople(c, t, i) : []).concat(...tags.map(r => r[1].filter(p => p.at.indexOf(i) >= 0).map(p => [p.name, "", roleWord(r[0])])));
      const row = rows[i], at = row && $(".d", row); // before the length: the lengths stay in line
      if (who.length && at) at.insertAdjacentHTML("beforebegin", `<button class="trk-who" data-act="trackWho" data-v="${esc(JSON.stringify(who))}" aria-label="${T("Who's on it")}">${icon("person")}</button>`);
    });
  });
}
// the albums on the shelves that sound most like this one (Bliss Mixer, from the house's own files)
function soundsLike(el, id, mag) {
  if (!(A.cfg && A.cfg.have && A.cfg.have.bliss)) return;
  api("/api/sounds-like?id=" + id).then(r => {
    const list = (r.albums || []).map(x => A.byId.get(x)).filter(Boolean), box = $(mag ? ".al-sounds" : "#al-sounds", el);
    if (!box || !el.isConnected || !list.length) return;
    box.outerHTML = mag ? `<section class="mag-like al-sounds-sec"><div class="mag-dept">${T("By ear")}</div><h2>${T("Sounds like this")}</h2>${shelf(list.map(a => albumCard(a)))}</section>`
      : section(T("By ear"), T("Sounds like this"), shelf(list.map(a => albumCard(a))));
  }).catch(() => {});
}
// an album's listening, from the log: how often and when (under the title), each listen (the Plays tab, or a section on
// Classic), and on each track how often it was heard
function albumPlays(el, id, d, sel) {
  if (!on("features", "history")) return;
  api("/api/album-plays?id=" + id).then(r => {
    if (!el.isConnected || r.error) return;
    const len = d.tracks.length, whole = r.listens.filter(x => x.n >= len).length;
    const day = t => new Date(t * 1000).toLocaleDateString(LOCALE, { month: "short", day: "numeric", year: new Date(t * 1000).getFullYear() === new Date().getFullYear() ? undefined : "numeric" });
    const line = !r.plays ? T("Not played yet") : [`Played ${r.plays === 1 ? "once" : r.plays + " times"}`, "last " + day(r.last), whole ? `${whole === 1 ? "once" : whole === 2 ? "twice" : whole + " times"} the whole way through` : ""].filter(Boolean).join(" &middot; ");
    el.querySelectorAll(".al-heard").forEach(h => { h.innerHTML = line; });
    const rows = el.querySelectorAll(sel + " .trk");
    d.tracks.forEach((t, i) => { const n = r.tracks[trackWord(t.title)], row = rows[i], at = row && $(".trk-who", row) || (row && $(".d", row)); if (n && at && !$(".trk-n", row)) at.insertAdjacentHTML("beforebegin", `<span class="trk-n" title="Heard ${nn(n, "time")}">${n}&times;</span>`); });
    const list = r.listens.length ? `<ol class="al-plays">${r.listens.map(x => `<li><b>${new Date(x.t * 1000).toLocaleString(LOCALE, { weekday: "short", month: "short", day: "numeric", year: new Date(x.t * 1000).getFullYear() === new Date().getFullYear() ? undefined : "numeric", hour: "numeric", minute: "2-digit" })}</b>
      <span>${esc(roomByName(x.room))}${x.who && x.who !== "household" ? " &middot; " + esc(x.who) : ""}</span><em class="${x.n >= len ? "whole" : ""}">${x.n >= len ? T("The whole album") : `${x.n} of ${nn(len, "track")}`}</em></li>`).join("")}</ol>` : `<p class="dim">${T("The listening log hasn't heard it yet.")}</p>`;
    const box = $(".al-plays-box", el); if (box) box.innerHTML = list;
    const sec = $("#al-plays", el); if (sec && r.listens.length) sec.outerHTML = section(T("The listening log"), T("Plays"), list, "", "al-plays-sec");
  }).catch(() => {});
}
// the credits of the song playing, for Now Playing's Credits tab: its own, then the record's
function npCredits(t) {
  const a = A.albums.find(x => norm(x[1]) === norm(t.album) && norm(x[2]) === norm(t.artist)) || A.albums.find(x => norm(x[1]) === norm(t.album));
  if (!a) return Promise.resolve(`<p class="dim">${T("Credits are shown for albums in your library.")}</p>`);
  return Promise.all([creditsFor(a[0]).catch(() => false), tagCreditsFor(a[0]), albumData(a[0]).catch(() => null)]).then(([c, tg, d]) => {
    const tags = tagOnly(tg, c);
    if (!(c && c.people.length) && !tags.length) return `<p class="dim">${c === false ? T("MusicBrainz isn't answering.") : T("MusicBrainz has no credits for this record.")}</p>`;
    const tn = plain(t.title), tr = c && c.tracks.find(x => plain(x.title) === tn);
    const own = tr ? trackPeople(c, t, -1) : [], whole = [];
    if (c) c.people.forEach(p => p.roles.forEach(r => { if (!r[1].length) whole.push([p.name, p.mbid, r[0]]); }));
    // the tags': this song's by its place on the record, the record's (on every song) after
    const at = d && d.tracks ? d.tracks.findIndex(x => String(x.id) === String(t.id)) : -1;
    const tOwn = [], tWhole = [];
    tags.forEach(r => r[1].forEach(p => { if (!p.at.length) tWhole.push([p.name, "", roleWord(r[0])]); else if (at >= 0 && p.at.indexOf(at) >= 0) tOwn.push([p.name, "", roleWord(r[0])]); }));
    const rows = list => list.map(x => `<div class="npc"><span>${esc(x[2])}</span>${x[1] ? personLink({ name: x[0], mbid: x[1] }) : tagLink({ name: x[0] })}</div>`).join("");
    const mbPart = (own.length ? `<div class="npc-h">${T("This track")}</div>${rows(own)}` : "") + (whole.length ? `<div class="npc-h">${T("The record")}</div>${rows(whole)}` : "");
    const tagPart = (tOwn.length ? `<div class="npc-h">${T("This track")}</div>${rows(tOwn)}` : "") + (tWhole.length ? `<div class="npc-h">${T("The record")}</div>${rows(tWhole)}` : "");
    return (mbPart && tagPart ? mbPart + `<div class="credits-src">${T("From your tags")}</div>` + tagPart : mbPart || tagPart) || `<p class="dim">${T("No credits for this track.")}</p>`;
  });
}

/* ───────────────────────── playlists: Lyrion's own ───────────────────────── */
const plId = v => /^\d+$/.test(String(v)) ? +v : String(v); // the server's own number, or a service's playlist's "s…" id (Music Assistant)
function playlistsList() { return api("/api/playlists").then(r => { r.playlists.forEach(p => { if (p.songs) p.name = T("Your songs"); }); A.playlists = r.playlists; return r.playlists; }); }
function forgetPlaylists() { Array.from(A.views.keys()).filter(h => h.indexOf("#/playlist") === 0).forEach(h => { const v = A.views.get(h); if (v !== current) { v.el.remove(); A.views.delete(h); } }); }
VIEWS.playlists = function (el) {
  el.innerHTML = `${pageBar(T("Playlists"), [SERVER() + T("'s playlists"), "&nbsp;"], `<button class="pill" data-act="plNew" aria-label="${T("New playlist")}">${icon("list")}<span class="pl">${T("New playlist")}</span></button>`)}<div class="gtiles"></div>`;
  playlistsList().then(list => {
    $(".mast-line span:last-child", el).innerHTML = `${nn(list.length, "playlist")}`;
    $(".gtiles", el).innerHTML = list.length ? list.map(p => `<a class="gtile" href="#/playlist/${p.id}"><div class="gm">${p.arts.map(u => `<img loading="lazy" src="${esc(pic(u, 300))}" alt="" onerror="this.remove()">`).join("")}</div>
      <div class="gt"><h3>${esc(p.name)}</h3><span>${p.count != null ? nn(p.count, "track") + " &middot; " : ""}${p.source ? T("From {svc}", { svc: esc(p.source) }) : ""}</span></div></a>`).join("")
      : `<p class="dim">${T("No playlists yet. Make one with New playlist, save the queue as one from Now Playing, or add an album to one from its page.")}</p>`;
  }).catch(() => {});
  const kept = focusSaved();
  if (kept.length) (A.heard ? Promise.resolve() : loadHeard()).then(() => {
    if (!el.isConnected) return;
    const was = A.focus;
    el.insertAdjacentHTML("beforeend", section(T("Albums that fit, kept up to date"), T("Kept digs"), `<div class="gtiles">${kept.map((f, i) => {
      A.focus = f.f; const list = focusList(); A.focus = was;
      const four = shuffled(list.filter(a => a[4]), seeded(f.name)).slice(0, 4);
      return `<div class="gtile focus-tile"><a href="#/albums" data-act="focusUse" data-v="${i}"><div class="gm">${four.map(a => `<img loading="lazy" src="${cover(a[4], 200)}" alt="">`).join("")}</div>
        <div class="gt"><h3>${esc(f.name)}</h3><span>${nn(list.length, "album")}</span></div></a><button class="chip" data-act="focusMix" data-v="${i}" aria-label="${T("Spin a mix")}">${icon("play")}</button></div>`;
    }).join("")}</div>`));
  });
};
VIEWS.playlist = function (el, id) {
  const known = (A.playlists || []).find(p => String(p.id) === String(id)), name = known ? known.name : T("Playlist");
  // what may be done to it here (the server says: a service's own is changed only on the service, or through Music
  // Assistant when it marks it editable; Music Assistant can't move songs within one)
  let can = known && known.can ? known.can : [];
  const may = w => can.indexOf(w) >= 0, menuOk = () => may("rename") || may("delete");
  el.innerHTML = `${pageBar(esc(name), [known && known.source ? T("From {svc}", { svc: esc(known.source) }) : known && known.songs ? T("Songs you've liked") : T("Playlist"), "&nbsp;"], `<button class="pill" data-act="playPlaylist" data-v="${id}:0">${icon("play")}<span class="pl">${T("Spin it")}</span></button>
    ${menuOk() ? `<button class="pill" data-act="playlistMenu" data-v="${id}" aria-label="${T("More")}">${icon("more")}</button>` : ""}`, true)}<div class="pltracks" ${may("move") ? `data-drag="playlist:${id}"` : ""}><div class="trk ph"></div><div class="trk ph"></div></div>`;
  api("/api/playlist?id=" + encodeURIComponent(id)).then(r => {
    if (!el.isConnected) return;
    if (!known && r.name) $(".mast-name", el).textContent = r.songs ? T("Your songs") : r.name; // opened before the list was known (a link, a reload)
    if (!known && r.songs) $(".mast-line span", el).textContent = T("Songs you've liked");
    if (!known) { // opened before the list was known: what it is, and what may be done, from its own answer
      can = r.can || [];
      if (r.source) $(".mast-line span", el).innerHTML = T("From {svc}", { svc: esc(r.source) });
      if (menuOk()) $(".mast-acts", el).insertAdjacentHTML("beforeend", `<button class="pill" data-act="playlistMenu" data-v="${id}" aria-label="${T("More")}">${icon("more")}</button>`);
      if (may("move")) $(".pltracks", el).setAttribute("data-drag", "playlist:" + id);
    }
    const total = r.tracks.reduce((s, t) => s + t.duration, 0);
    $(".mast-line span:last-child", el).innerHTML = `${nn(r.tracks.length, "track")} &middot; ${total >= 3600 ? Math.floor(total / 3600) + " hr " : ""}${Math.round(total % 3600 / 60)} min`;
    $(".pltracks", el).innerHTML = r.tracks.length ? r.tracks.map((t, i) => `<div class="nx plrow" data-i="${i}">${may("move") ? `<span class="grip">${icon("grip")}</span>` : ""}
      <button class="nx-go" data-act="playPlaylist" data-v="${id}:${i}">${t.art ? `<img loading="lazy" src="${cover(t.art, 150)}" alt="">` : t.remote_art ? `<img loading="lazy" src="${esc(pic(t.remote_art, 160))}" alt="">` : `<span class="noimg"></span>`}
      <span><b>${esc(t.title)}</b><em>${esc(t.artist)}${t.album ? " &middot; " + esc(t.album) : ""}</em></span></button>${/^file:/.test(t.url || "") ? trStars(t.id, t.rating) : ""}<span class="pd">${mmss(t.duration)}</span>
      ${may("remove") ? `<button class="nx-x" data-act="plRemove" data-v="${id}:${i}" aria-label="${T("Remove")}">${icon("close")}</button>` : ""}</div>`).join("") : `<p class="dim">${T("This playlist is empty.")}</p>`;
  }).catch(() => { $(".pltracks", el).innerHTML = `<p class="dim">${SERVER()} didn't answer.</p>`; });
};
function openPlaylistPicker(what) {
  playlistsList().then(list => {
    const own = list.filter(p => (p.can || []).indexOf("add") >= 0); // the ones songs may be added to here
    openSheet(`<div data-what="${esc(what)}"><div class="kicker">${T("Add to")}</div><h3>${T("A playlist")}</h3><div class="rooms">
      <button class="room-go pl-new" data-act="plPick" data-v="">${icon("list")}<span><b>${T("New playlist&hellip;")}</b><em>${T("name it next")}</em></span></button>
      ${own.map(p => `<button class="room-go" data-act="plPick" data-v="${p.id}">${icon("list")}<span><b>${esc(p.name)}</b><em>${nn(p.count, "track")}</em></span></button>`).join("")}</div></div>`);
  });
}

/* ───────────────────────── recently removed: albums taken off the shelves, and put back ───────────────────────── */
/* ───────────────────────── gone: albums the streaming service dropped ─────────────────────────
   A release the service no longer streams leaves your favourites, and Lyrion's next look takes it off the shelves; the
   server notices one that left without being removed here. Each can be found again (the same record as the service
   has it now: a remaster, a reissue) and put back in one tap, its rating and history following it, or let go. */
function loadMissing() { return api("/api/missing").then(r => { A.missing = r.missing || []; document.querySelectorAll(".gone-link").forEach(b => { b.innerHTML = goneLink(); }); }).catch(() => {}); }
const goneLink = () => (A.missing || []).length ? `<a class="chip-link warn" href="#/missing">Gone from ${esc(SVC())} (${A.missing.length})</a>` : "";
VIEWS.found = function (el) {
  const all = foundAlbums();
  el.innerHTML = `${pageBar(T("Found by the squatch"), [nn(all.length, "album"), T("albums you added from Soundsquatch's suggestions, newest first")], "", true)}
    ${all.length ? `<div class="grid found-grid">${all.map(x => albumCard(x[0]).replace(/<\/a>$/, `<div class="s fw">${esc(foundWords(x[1]))}</div></a>`)).join("")}</div>`
      : `<p class="dim center">${T("Nothing yet. Add a record from Discover, an artist's page or the listening log, and it shows here.")}</p>`}`;
};
VIEWS.missing = function (el) {
  el.innerHTML = `${pageBar(T("Gone from {svc}", { svc: esc(SVC()) }), [T("Wandered off into the woods"), T("the service stopped streaming them")], "", true)}<div class="hist"><div class="trk ph"></div></div>`;
  loadMissing().then(() => {
    if (!el.isConnected) return;
    $(".hist", el).innerHTML = (A.missing || []).length ? `<p class="plan-note">${esc(SVC())} stopped streaming these, so they left your favorites and your library. Often the same record is still there in another edition.</p>` + A.missing.map(x =>
      `<div class="hrow rm"><span class="ht">${new Date(x.gone * 1000).toLocaleDateString(LOCALE, { month: "short", day: "numeric" })}</span>
        ${x.art ? `<img loading="lazy" src="${cover(x.art, 150)}" alt="" onerror="this.outerHTML='<span class=noimg></span>'">` : `<span class="noimg"></span>`}<span class="hw"><b>${esc(x.title)}</b><em>${esc(x.artist)}${x.year ? " &middot; " + x.year : ""}</em></span>
        <span class="gone-acts"><button class="pill" data-act="repairFind" data-v="${esc(x.k)}">${T("Find it")}</button><button class="pill ghost" data-act="repairDrop" data-v="${esc(x.k)}">${T("Dismiss")}</button></span></div>`).join("") : `<p class="dim center">${T("Nothing has gone missing.")}</p>`;
  });
};
VIEWS.removed = function (el) {
  el.innerHTML = `${pageBar(T("Recently removed"), [T("Removed from your library"), isMA() ? T("each can go back into Music Assistant's library") : T("files kept in music-removed")], "", true)}<div class="hist"><div class="trk ph"></div></div>`;
  api("/api/removals").then(r => {
    if (!el.isConnected) return;
    $(".hist", el).innerHTML = r.removals.length ? r.removals.map(x => {
      const what = [x.qobuz ? `${SVC()} favorite` : "", x.files ? `${nn(x.files, "file")} in music-removed` : ""].filter(Boolean).join(" &middot; ");
      return `<div class="hrow rm"><span class="ht">${new Date(x.at * 1000).toLocaleDateString(LOCALE, { month: "short", day: "numeric" })}</span>
        ${x.art ? `<img loading="lazy" src="${cover(x.art, 150)}" alt="">` : `<span class="noimg"></span>`}<span class="hw"><b>${esc(x.album)}</b><em>${esc(x.artist)} &middot; ${what || T("no files kept")}</em></span>
        ${x.restored ? `<span class="ho">${T("back in your library")}</span>` : `<button class="pill" data-act="restore" data-v="${x.id}">${T("Put back")}</button>`}</div>`;
    }).join("") : `<p class="dim center">${T("Nothing has been removed.")}</p>`;
  }).catch(() => { $(".hist", el).innerHTML = `<p class="dim center">${T("The server didn't answer.")}</p>`; });
};

/* ───────────────────────── needs fixing ─────────────────────────
   What's wrong in the library's own data, each with the fix it needs, picked by the house and written to the files
   (the house's rule: fix the data, not the logic; the app guesses nothing): artists spelled two ways, albums in pieces,
   missing or disagreeing years, no cover, placeholder names, the genres of the old import. Every change to files can
   be put back from Recent edits. Streamed albums' names are their service's: listed, not changed. */
function albumEditFlow(edits, label) {
  return api("/api/album-edit", { edits, dry: true, label }).then(r => {
    if (r.error) return toast(r.error);
    const files = r.albums.reduce((n, x) => n + x.files, 0);
    if (!files) return toast(T("Nothing to change: the files say so already"));
    return ask({ kicker: T("Your files"), title: esc(label), note: T("{n} files will be changed, and Lyrion will look again. Each change can be put back from Needs fixing.", { n: files }), ok: T("Change them") })
      .then(ok => ok && api("/api/album-edit", { edits, label, background: true }).then(r2 => { // written behind the page
        if (r2.error) return toast(r2.error);
        toast(T("Changing {n} files: Lyrion looks again when they're done", { n: files }));
      }));
  }).catch(() => toast(T("The server didn't take it")));
}
// a one-tap fix on Needs fixing: its row gone at once (a section left empty with it), the files written behind the page
// (queued on the server; Lyrion looks again once they're all done), put back from Recent edits
function fixNow(t, edits, label) {
  const row = t && t.closest(".hrow"), list = row && row.parentNode, next = row && row.nextSibling, sec = row && row.closest(".sec"), at = sec && sec.nextSibling, holder = sec && sec.parentNode;
  if (row) row.remove();
  const emptied = sec && !sec.querySelector(".hrow");
  if (emptied) sec.remove();
  const back = () => { if (emptied && holder) holder.insertBefore(sec, at); if (list) list.insertBefore(row, next); }; // turned down: the row where it was
  api("/api/album-edit", { edits, label, background: true }).then(r => { if (r.error) { toast(r.error); back(); } })
    .catch(() => { toast(T("The server didn't take it")); back(); });
}
function albumEditSheet(id) {
  const a = A.byId.get(+id); if (!a) return;
  ask({ kicker: T("Edit details"), title: esc(a[1]), note: T("Written to this album's files. Disc: its number, or one of so many (1/2)."),
    fields: [{ label: T("Title"), value: a[1], max: 200 }, { label: T("Artist"), value: a[2], max: 200 }, { label: T("Year"), value: a[3] ? String(a[3]) : "", max: 4 }, { label: T("Disc"), value: "", placeholder: "1/2", max: 5 }], ok: T("Next") })
    .then(v => {
      if (!v) return;
      const f = {};
      if (v[0] !== a[1]) f.album = v[0];
      if (v[1] && v[1] !== a[2]) f.artist = v[1];
      if (v[2] !== (a[3] ? String(a[3]) : "")) f.year = v[2];
      if (v[3]) f.disc = v[3];
      if (!Object.keys(f).length) return;
      albumEditFlow([{ id: a[0], fields: f }], `${a[2]} — ${a[1]}`);
    });
}
VIEWS.fixes = function (el) {
  el.innerHTML = `${pageBar(T("Needs fixing"), [T("fixed in your files, each change can be put back")], "", true)}<div class="fixes">${gathering("small", T("The squatch is going through the shelves"))}</div>`;
  api("/api/fixes").then(r => {
    if (!el.isConnected) return;
    A.fixes = r;
    if (!r.ready) { setTimeout(() => { if (el.isConnected) VIEWS.fixes(el); }, 5000); return; } // just started: the shelves not in yet (the placeholder stays)
    const box = $(".fixes", el), alb = x => `<a href="${albumHref(x.id)}"><b>${esc(x.album)}</b></a><em>${esc(x.artist)}${x.year ? " &middot; " + x.year : ""}${x.local ? "" : " &middot; " + T("streamed")}</em>`;
    const btn = (act, v, words, ghost) => `<button class="pill ${ghost ? "ghost" : ""}" data-act="${act}" data-v="${esc(typeof v === "string" ? v : JSON.stringify(v))}">${words}</button>`;
    const sec = (kicker, title, note, rows, more, head) => rows.length ? section(kicker, title, `${note ? `<p class="plan-note">${note}</p>` : ""}<div class="hist">${rows.join("")}</div>${more || ""}`, head || "") : "";
    const parts = [];
    parts.push(`<p class="plan-note fix-motto">If you don't have Mojo Nixon, your metadata needs some fixin'</p>`); // the house's line, never translated; on the page, as the bar's lines hide on narrow screens
    if (!r.writes) parts.push(`<p class="plan-note">${T("Changing music files is switched off (Settings, Features): the fixes below can't be written until it's on.")}</p>`);
    parts.push(sec(T("One artist, two names"), T("Spelled two ways"), T("The same artist under names that differ by case, punctuation or a symbol. Choose the one to keep: your files with the others are changed to it, and streamed albums with the others are shown under it here (the service keeps its own)."),
      r.spelled.map(g => `<div class="hrow fix spell">${g.names.map((n, i) => { const others = g.names.filter((_, j) => j !== i);
          const ids = others.reduce((xs, o) => xs.concat(o.albums.filter(x => x.local).map(x => x.id)), []), streamed = others.filter(o => o.albums.some(x => !x.local)).map(o => o.name);
          return `<div class="sp-one"><span class="hw"><b>${esc(n.name)}</b><em>${nn(n.albums.length, "album")}${n.albums.every(x => !x.local) ? " &middot; " + T("streamed") : ""}</em></span>${btn("fixSpell", { name: n.name, ids, streamed }, T("Use this one"))}</div>`; }).join("")}</div>`)));
    const ov = Object.keys(r.overlays || {}); // (year_overlays: a list, each with its album's name)
    parts.push(sec(T("Shown here only"), T("Streamed names, your spelling"), T("Streamed albums shown in Soundsquatch under your spelling; the service keeps its own."),
      ov.map(k => `<div class="hrow fix"><span class="hw"><b>${esc(r.overlays[k])}</b><em>${T("the service says “{name}”", { name: esc(k) })}</em></span><span class="gone-acts">${btn("overlayUndo", k, T("Put back"), true)}</span></div>`)
        .concat((r.year_overlays || []).map(x => `<div class="hrow fix"><span class="hw"><b>${esc(x.album || x.k.split("|")[1])}</b><em>${esc(x.artist)}${x.artist ? " &middot; " : ""}${T("shown as {year}; the service's own year differs", { year: x.year })}</em></span><span class="gone-acts">${btn("yearOverlayUndo", x.k, T("Put back"), true)}</span></div>`))));
    parts.push(sec(T("One album, a disc each"), T("In pieces"), T("Albums whose discs are filed as albums of their own (the disc in the title). Made one: the title without the disc, and each disc's number in its files."),
      r.pieces.map(p => `<div class="hrow fix"><span class="hw"><b>${esc(p.title)}</b><em>${esc(p.artist)} &middot; ${p.discs.map(d => T("disc {n}", { n: d.disc })).join(", ")}</em></span>
        <span class="gone-acts">${btn("fixPieces", p, T("Make it one album"))}</span></div>`)));
    const withMb = r.noyear.filter(x => x.mb && x.local);
    parts.push(sec(T("Lost in time"), T("Missing dates"), T("Albums whose files carry no year. MusicBrainz's, or the date in the title, written in when you choose it."),
      r.noyear.map(x => `<div class="hrow fix" data-id="${x.id}"><span class="hw">${alb(x)}</span><span class="gone-acts">${x.titled ? btn("fixYear", { id: x.id, year: x.titled }, T("{year}, as the title says", { year: x.titled })) : ""}${x.mb && x.mb !== x.titled ? btn("fixYear", { id: x.id, year: x.mb }, T("{year}, MusicBrainz's", { year: x.mb })) : ""}${btn("albumEdit", String(x.id), T("Edit…"), true)}</span></div>`),
      "", withMb.length ? btn("fixYearsMb", withMb.map(x => [x.id, x.mb]), T("Use MusicBrainz's dates ({n})", { n: withMb.length })) : ""));
    parts.push(sec(T("Two years for one record"), T("Years that disagree"), T("Copies of one record with years far apart (a reissue tagged with its own year). Choose the record's year: your files are changed to it, and streamed copies are shown with it here (the service keeps its own)."),
      r.years.map(g => { const ys = [...new Set(g.copies.map(x => x.year).filter(Boolean))].sort(); return `<div class="hrow fix"><span class="hw">${g.copies.map(alb).join("")}</span>
        <span class="gone-acts">${ys.map(y => btn("fixYears", { ids: g.copies.filter(x => x.local && x.year !== y).map(x => x.id), keys: g.copies.filter(x => !x.local && x.year !== y).map(x => x.k), year: y }, String(y))).join("")}</span></div>`; })));
    // songs Lyrion named by their files (no title tag): the title proposed in a field to look over, one album at a time
    parts.push(sec(T("Named by their files"), T("Songs with file names for titles"), T("Their files carry no title, so Lyrion shows the file's name. Look over the titles below (change any), then write them into the files."),
      (r.filenames || []).map(x => `<div class="hrow fix fn-album" data-album="${x.id}"><span class="hw">${x.id ? `<a href="${albumHref(x.id)}"><b>${esc(x.album)}</b></a>` : `<b>${esc(x.album)}</b>`}<em>${esc(x.artist)} &middot; ${nn(x.songs.length, "song")}</em>
        <span class="fn-list">${x.songs.map(t => `<label class="fn-song"><span class="dim">${esc(t.now)}</span><input type="text" maxlength="200" data-id="${t.id}" value="${esc(t.title)}" autocomplete="off" spellcheck="false"></label>`).join("")}</span></span>
        <span class="gone-acts">${btn("fixFileTitles", String(x.id), T("Use these titles"))}</span></div>`)));
    parts.push(sec(T("Names that aren't names"), T("Placeholders"), T("Artists or titles left as a placeholder (Unknown, No Album, music)."),
      r.placeholder.map(x => `<div class="hrow fix"><span class="hw">${alb(x)}</span><span class="gone-acts">${x.local ? btn("albumEdit", String(x.id), T("Edit…"), true) : ""}</span></div>`)));
    parts.push(sec(T("Nothing to look at"), T("No cover"), T("Each can be given one from its own page (its menu, Change the cover)."),
      r.nocover.slice(0, 60).map(x => `<div class="hrow fix"><span class="hw">${alb(x)}</span></div>`), r.nocover.length > 60 ? `<p class="dim">${T("and {n} more", { n: r.nocover.length - 60 })}</p>` : ""));
    const g = r.genres || {};
    if (g.imported || g.busy || g.looked || g.used) parts.push(section(T("From the old Deepvalley Times file"), T("Genres to look at again"), `<div class="regenre">${regenreHtml(g)}</div>`));
    parts.push(sec(T("What you changed"), T("Recent edits"), "", (r.edits || []).map(x => `<div class="hrow fix"><span class="ht">${new Date(x.at * 1000).toLocaleDateString(LOCALE, { month: "short", day: "numeric" })}</span><span class="hw"><b>${esc(x.label)}</b><em>${nn(x.files, "file")}</em></span><span class="gone-acts">${btn("fixUndo", String(x.at), T("Put back"), true)}</span></div>`)));
    parts.push(`<p class="plan-note">${T("Also: albums that look filed under the wrong artist are in Settings, House; albums the service dropped are on the Gone list.")}</p>`);
    box.innerHTML = parts.join("") + (parts.some(x => x.indexOf('class="sec') >= 0) ? "" : `<p class="dim center">${T("Nothing's broken. Suspicious.")}</p>`);
    if (g.busy) regenrePoll(el); // its line kept up to date where it is; the page is never drawn again for it
  }).catch(() => { const b = $(".fixes", el); if (b) b.innerHTML = `<p class="dim center">${T("The server didn't answer.")}</p>`; });
};
function regenrePoll(el) {
  setTimeout(() => {
    const box = $(".regenre", el); if (!box || !el.isConnected) return;
    api("/api/regenre", { what: "list", n: 0 }).then(r => {
      const st = r.state || {}, b = $(".regenre", el); if (!b) return;
      b.innerHTML = regenreHtml(st);
      if (st.busy) regenrePoll(el);
    }).catch(() => regenrePoll(el));
  }, 8000);
}
function regenreHtml(g) {
  if (g.busy) return `<p class="plan-note">${T("Looking at MusicBrainz: {done} of {total}…", { done: g.done || 0, total: g.total || "…" })}</p>`;
  if (g.looked) return `<p class="plan-note">${T("{n} albums would change; the rest agree.", { n: g.changes || 0 })}</p><div class="regenre-list"></div>
    <div class="acts"><button class="btn" data-act="regenre" data-v="use">${T("Use MusicBrainz's")}</button><button class="btn ghost" data-act="regenreList">${T("See the changes")}</button></div>`;
  if (g.used) return `<p class="plan-note">${T("{n} albums' genres changed to MusicBrainz's.", { n: g.used })}</p><div class="acts"><button class="btn ghost" data-act="regenre" data-v="undo">${T("Put the old ones back")}</button></div>`;
  return `<p class="plan-note">${T("{n} albums' genres came once from the Deepvalley Times' file and were never looked at again (the Beatles were Classical). Genres you set yourself are left alone.", { n: g.imported })}</p>
    <div class="acts"><button class="btn" data-act="regenre" data-v="look">${T("Look again at MusicBrainz")}</button></div>`;
}
/* ───────────────────────── settings ─────────────────────────
   The house's (saved on the server, for every screen): connections, features, Discover's sections. This device's own
   (saved here only): the room it starts in, its text size, its lighter drawing, its motion. */
// the connections a house sets; the rest (music folders, removed music, house genres, the Qobuz player) are found
// the connections a house sets; the rest (music folders, removed music, the Qobuz player) are found
const CONN = [["lms_url", T("Lyrion"), T("its address, as the server reaches it"), "lms_ok"],
  ["ma_url", T("Music Assistant"), T("to use it as the music server instead of Lyrion: its address and a long-lived token (its Settings, Profile). Empty: Lyrion"), "ma_ok"],
  ["listening_db", T("Listening log"), T("your own listening recorder, if you have one; otherwise Soundsquatch keeps the log"), "listening_ok"]];
const FEATS = [["squatches", T("Rate in squatches"), T("a walking sasquatch for each star; off, plain stars")], ["stations", T("Stations"), T("radio seeded from artists you choose")], ["archive_tab", T("Live Archive tab"), T("Live Archive in the sidebar, while the Internet Archive is on")], ["archive", T("Internet Archive"), T("shows from the ArchiveLMA plugin"), T("live shows from the Internet Archive's Live Music Archive: your favorites, each artist's shows, and On this night")],
  ["history", T("History"), T("the History tab, from the listening log")], ["netradio", T("Internet radio"), T("a Radio tab: Lyrion's internet radio stations and your Lyrion favorites"), T("a Radio tab: the stations saved in Music Assistant, and its radio sources (TuneIn, Radio Browser…) to find more")], ["credits", T("Credits"), T("who made each album, from MusicBrainz")], ["lyrics", T("Lyrics"), T("synced lyrics in Now Playing (LRCLIB)")],
  ["write_files", T("Change music files"), T("genres, titles and covers written into the files; Remove from the library moves them to music-removed. Off, genres are Soundsquatch's own and the files are never touched")],
  ["turntable_capture", T("Keep the turntable's songs"), T("each song the record player plays written as a tagged FLAC into the music folder (From vinyl), so the library has it")],
  ["prefer_captured", T("Vinyl captures first"), T("an album you've captured from the turntable plays the capture; off, it plays the best-sounding copy")],
  ["keep_repeats", T("Keep repeat plays"), T("Playing a record you've captured before keeps the new takes too, so you can compare them and choose which stays.")],
  ["capture_level", T("Even out quiet captures"), T("a captured side recorded quietly is raised to full level as it's filed (how much is worked out from each side; a stray click may clip); off, each capture is kept exactly as it was recorded")]];
// Lyrion's folder for each plugin Soundsquatch uses: its own settings page opens from Settings' list (VIEWS.lyrion)
const PLUGIN_DIR = { qobuz: "Qobuz", a1001: "1001Albums", bliss: "BlissMixer", kexp: "KEXP", tidal: "TIDAL", mai: "MusicArtistInfo", archive: "ArchiveLMA", radio: "LastMix",
  listenlater: "ListenLater", lbf: "ListenBrainzFreshReleases", pfr: "PitchforkReviews" };
const PLUGINS = [["qobuz", T("Qobuz"), T("Qobuz's releases and similar artists on artist pages, artists' short biographies, and search beyond your library (with a Qobuz subscription)")],
  ["a1001", T("1001 Albums"), T("today's album from your 1001albumsgenerator.com project, on Discover (its username in the plugin's settings)"), 1],
  ["bliss", T("Bliss Mixer"), T("\"Sounds like this\" on album pages and Discover, from how your own files sound (your files only, not streamed albums)"), 1],
  ["kexp", "KEXP", T("your artists' Live on KEXP sessions, on Discover and their pages"), 1],
  ["tidal", "TIDAL", T("TIDAL's releases and similar artists on artist pages, and search beyond your library (with a TIDAL subscription; Qobuz is used when both are installed)"), 1],
  ["mai", T("Music & Artist Information"), T("album reviews, artists' longer stories and more of their photographs")],
  ["archive", "ArchiveLMA", T("live shows from the Internet Archive: your favorites, each artist's shows, and On this night")],
  ["radio", T("Don't Stop the Music, with LastMix"), T("autoplay when a queue runs out, and the stations")],
  ["listenlater", T("Listen Later"), T("a Listen Later button on every album, and your saved list on Discover"), true],
  ["lbf", T("ListenBrainz Fresh Releases"), T("fresh releases for you on Discover, your artists first"), true],
  ["pfr", T("Pitchfork Reviews"), T("Pitchfork's highest-rated albums (8.0 and up) on Discover"), true]];
// a Lyrion that asks for a password: its username and password, under its address (the password is never sent back)
const loginFields = c => `<div class="conn-login"><input data-conn="lms_user" value="${esc(c.connections.lms_user || "")}" placeholder="${T("Lyrion username")}" autocomplete="off" autocapitalize="off" spellcheck="false">
  <input data-conn="lms_password" type="password" value="" placeholder="${c.lms_password_set ? T("password (unchanged)") : "password"}" autocomplete="off"></div>`;
const PLUGIN_FOR = { archive: "ArchiveLMA", stations: "Don't Stop the Music and LastMix" };
/* Discover's order: each look its own until the house drags one into Settings' list, then both follow it (each skipping
   what it doesn't draw); a section added since takes its place after the one it follows in the look's own order.
   The cover stories (the classic page's top, the front's lead) aren't in it: the page starts with them. */
// what finds new music near the top (Beyond your library, Worth a closer look, By ear): it had sat second to last (QA 2026-12-20)
const DISC_CLASSIC = ["a1001", "stations", "because", "beyond", "heard", "sounds", "rotation", "back", "new", "listenlater", "lbfresh", "pitchfork", "spotlight", "vinyl", "found", "fresh", "rediscover", "connections", "archive", "kexp", "loved", "round", "decade", "genre", "explored"];
const DISC_FRONT = ["a1001", "found", "fresh", "beyond", "heard", "sounds", "vinyl", "stations", "spotlight", "rotation", "new", "back", "listenlater", "lbfresh", "pitchfork", "round", "because", "archive", "kexp", "rediscover", "connections", "decade", "genre", "loved", "explored"];
function discOrder(mag) {
  const base = mag ? DISC_FRONT : DISC_CLASSIC, out = ((A.cfg && A.cfg.discover_order) || []).filter(k => base.indexOf(k) >= 0);
  if (!out.length) return base.slice();
  base.forEach((k, i) => { if (out.indexOf(k) >= 0) return; const prev = base.slice(0, i).reverse().find(x => out.indexOf(x) >= 0); out.splice(prev ? out.indexOf(prev) + 1 : 0, 0, k); });
  return out;
}
const DISC = [["cover", T("Cover stories")], ["stations", T("Stations")], ["because", T("Kindred spirits")], ["rotation", T("On rotation")], ["back", T("Back to it")], ["new", T("New from your artists")],
  ["spotlight", T("Artist of the day")], ["fresh", T("New in your library")], ["found", T("Found by the squatch")], ["rediscover", T("Rediscover")], ["loved", T("Rated the highest")], ["archive", T("Live in your library")], ["listenlater", T("Listen later")], ["lbfresh", T("Fresh releases (ListenBrainz)")], ["pitchfork", T("Highly rated (Pitchfork)")],
  ["connections", T("Connections")], ["beyond", T("Beyond your library")], ["round", T("Round numbers")], ["decade", T("A decade")], ["genre", T("Genre of the day")], ["vinyl", T("From the record shelf")], ["kexp", T("Live on KEXP")], ["sounds", T("Sounds like what you've played")], ["heard", T("Worth a closer look")], ["a1001", T("1001 Albums")], ["explored", T("Recently explored")]];
const toggle = (act, v, isOn, label, note) => `<button class="set-row toggle ${isOn ? "on" : ""}" data-act="${act}" data-v="${v}"><span><b>${label}</b>${note ? `<em>${note}</em>` : ""}</span><i class="sw"></i></button>`;
VIEWS.settings = function (el, arg) {
  if (SET_TABS.some(t => t[0] === arg)) device.set("settab", arg);
  el.innerHTML = `${pageBar(T("Settings"), [T("For the house"), T("and this device")])}<div class="settings"><p class="dim">${T("Asking the server&hellip;")}</p></div>`;
  // the rooms as Lyrion has them now: a player added since this screen opened is listed too
  Promise.all([api("/api/settings"), lms("", ["players", 0, 50]).then(r => { A.rooms = (r.players_loop || []).filter(p => p.connected); }).catch(() => {})]).then(r => { A.cfg = r[0]; drawSettings(el); if (arg === "house") { const pl = $("#set-plugins", el); if (pl) pl.scrollIntoView(); } }).catch(() => { $(".settings", el).innerHTML = `<p class="dim">${T("The server isn't answering.")}</p>`; });
};
// the house's Discogs collection: connected (whose, how many, when read) or how to connect it
// the turntable's listener: whether it's sending, what it knows of the house's files, where songs are kept; and, on
// Change, the two things it can't find for itself: Home Assistant's sensor for the lid, and the room the turntable is in
function ttRow(c) {
  const t = c.turntable || {}, ago = t.heard_at ? Math.round(Date.now() / 1000 - t.heard_at) : 0;
  const now = t.port_busy ? `<span class="check bad">port ${t.port} is taken by something else on this machine</span>` : t.listener ? `<span class="check good">${"listening"}</span>` : t.heard_at ? `<span class="check">last heard ${ago < 7200 ? Math.round(ago / 60) + " min" : Math.round(ago / 3600) + " h"} ago</span>` : `<span class="check">${T("no listener yet")}</span>`;
  return `<div class="set-field conn" data-k="turntable"><span><b>${T("The turntable")}</b><em>a listener on the amplifier's record-out (a Pi sending to port ${t.port}; see the README) names what the record player plays: ${t.indexing ? `fingerprinting the house's files, ${t.indexing[0]} of ${t.indexing[1]}` : `${(t.indexed || 0).toLocaleString()} of the house's songs fingerprinted`}, then Shazam.
    ${t.lid ? `The lid: ${esc(t.lid)}.` : T("No lid sensor: everything heard is taken for a record.")} ${t.room ? `It's in ${esc(roomName(t.room))}.` : ""}
    ${c.features.turntable_capture ? `Each side is kept, cut into tagged songs, in ${esc(t.capture)}.` : ""} ${(t.fields || []).length ? `Plays go to Discogs (${esc(t.fields.join(", "))}).` : T("Add Plays and Last played fields to your Discogs collection to have plays written there.")}</em></span>
    <span class="conn-now">${now}<button class="pill" data-act="connEdit">${T("Change")}</button></span>
    <input data-tt-lid type="text" value="${esc(t.lid || "")}" placeholder="${T("the lid's sensor in Home Assistant, e.g. binary_sensor.turntable_lid")}" autocomplete="off" autocorrect="off" autocapitalize="off" spellcheck="false">
    <select data-tt-room><option value="">${T("The turntable's room (where its speakers are)")}</option>${(A.rooms || []).filter(p => p.modelname !== "Group").map(p => `<option value="${esc(p.playerid)}" ${p.playerid === t.room ? "selected" : ""}>${esc(roomName(p.playerid))}</option>`).join("")}</select>
    <p class="plan-note">${T("The lid: a door or contact sensor on the turntable's lid (on while it's open). With none, whatever the amplifier plays is taken for a record. The room: so the room pickers can say the turntable is playing there.")}</p>
    <div class="acts"><button class="btn" data-act="ttSave">${T("Save")}</button></div></div>`;
}
function discogsRow(c) {
  const d = c.discogs || {};
  const now = d.set ? (d.error ? `<span class="check bad">${esc(d.error)}</span>` : d.user ? `<span class="check good">${esc(d.user)}'s collection: ${nn(d.records, "record")}</span>` : `<span class="check">${T("reading the collection&hellip;")}</span>`) : `<span class="check bad">${T("not connected")}</span>`;
  return `<div class="set-field conn" data-k="discogs"><span><b>Discogs</b><em>${T("your vinyl (and CDs) shown with your digital albums: each matched to its album here, the rest listed as records you have only on vinyl. Read once a day. When the turntable plays a record, its Plays and Last played fields are written (add custom fields of those names to your collection on Discogs)")}</em></span>
    <span class="conn-now">${now}<button class="pill" data-act="connEdit">${d.set ? T("Change") : T("Connect")}</button></span>
    <input data-discogs type="password" placeholder="${d.set ? T("a new token (leave empty to disconnect)") : T("your Discogs token")}" autocomplete="off" autocorrect="off" autocapitalize="off" spellcheck="false">
    <p class="plan-note">${T("On discogs.com: Settings, Developers, then Generate new token. Copy it here.")}</p>
    <div class="acts"><button class="btn" data-act="discogsSave">${T("Save and read the collection")}</button></div></div>`;
}
function scrobbleRow(c) {
  const s = c.scrobble || {};
  const ago = t => { const m = Math.round((Date.now() / 1000 - t) / 60); return m < 1 ? T("just now") : m < 60 ? T("{m} min ago", { m }) : m < 1440 ? T("{h} h ago", { h: Math.round(m / 60) }) : T("{d} days ago", { d: Math.round(m / 1440) }); };
  const now = s.on ? (s.error ? `<span class="check bad">${esc(s.error)}</span>` : `<span class="check good">${T("{n} sent", { n: s.sent.toLocaleString(LOCALE) })}${s.last ? ", " + T("the last {when}", { when: ago(s.last) }) : ""}</span>`) : `<span class="check bad">${T("not connected")}</span>`;
  return `<div class="set-field conn" data-k="scrobble"><span><b>${T("Scrobbles")}</b><em>${T("each play heard to the end (half the track, or four minutes) sent to a scrobble server, for its charts and history: your own (Maloja, Koito) or ListenBrainz. The first time, everything the listening log already holds goes too")}</em></span>
    <span class="conn-now">${now}<button class="pill" data-act="connEdit">${s.on ? T("Change") : T("Connect")}</button></span>
    ${(s.twice || []).length ? `<p class="plan-note ma-alert">${T("Music Assistant is scrobbling these plays too ({names}), so each would count twice. Turn one of them off: its own is under Settings, Music Assistant.", { names: esc(s.twice.join(", ")) })}</p>` : ""}
    <input data-scrobble-url type="url" value="${esc(s.url || "")}" placeholder="${T("the server's ListenBrainz address (empty to disconnect)")}" autocomplete="off" autocorrect="off" autocapitalize="off" spellcheck="false">
    <input data-scrobble-token type="password" placeholder="${s.set ? T("a new token (leave empty to keep it)") : T("its token for Soundsquatch")}" autocomplete="off" autocorrect="off" autocapitalize="off" spellcheck="false">
    <p class="plan-note">${T("Maloja: its address followed by /apis/listenbrainz, and an API key from its admin page. ListenBrainz: https://api.listenbrainz.org and the token on your settings page there.")}</p>
    <div class="acts"><button class="btn" data-act="scrobbleSave">${T("Save and send")}</button></div></div>`;
}
// Settings in four tabs, the one last used kept on each device; a new version is announced above them all
const SET_TABS = [["device", T("This device")], ["discover", T("Discover")], ["autoplay", "Squatchmix"], ["squatchblock", "Squatchblock"], ["house", T("House")], ["lyrion", T("Lyrion")], ["ma", T("Music Assistant")], ["help", T("Help")]];
const setTabShown = t => t === "lyrion" ? !isMA() : t === "ma" ? isMA() : t === "autoplay" ? !isMA() : true; // the music server's own tab: whichever it is
// Lyrion's own settings pages in a frame as tall as the page in it, so the whole page scrolls as one: they come through
// Soundsquatch's address (Handler.lyrion_web), so their height can be read, and kept as they change
function fitFrame(f) {
  // the page's own content (its body), not its window: a window as tall as the last page would never let the frame shrink
  const fit = () => { try { const b = f.contentDocument && f.contentDocument.body; if (b) f.style.height = Math.max(400, b.scrollHeight + 40) + "px"; } catch (e) {} };
  f.addEventListener("load", () => {
    fit();
    try { if (window.ResizeObserver) new ResizeObserver(fit).observe(f.contentDocument.body); } catch (e) {}
    setTimeout(fit, 600); setTimeout(fit, 2000); // its pictures and late scripts
  });
}
function lyrionFrame(box, page) {
  if (!box || $("iframe", box)) return;
  try { document.cookie = "sq_pin=" + encodeURIComponent(store.get("sq-pin", "")) + "; path=/lyrion-web; SameSite=Strict"; } catch (e) {} // a house with a PIN lets these pages through with it
  box.innerHTML = `<iframe scrolling="no" src="${R("/lyrion-web" + page)}" title="${T("Lyrion's settings")}"></iframe><div class="lyrion-save" hidden><button class="btn ghost lyrion-back" data-act="lyrionBack" hidden>${icon("back")} ${T("All plugins")}</button><button class="btn lyrion-ok" data-act="lyrionSave">${T("Save")}</button></div>`;
  const f = $("iframe", box), bar = $(".lyrion-save", box);
  fitFrame(f);
  // Lyrion's Save Settings, kept at the foot of its window, would be at the far end of a page this tall: Soundsquatch's
  // own Save stays at the foot of the screen in its place, and saves the page as Lyrion's would
  f.addEventListener("load", () => {
    try { const d = f.contentDocument, own = d.getElementById("saveSettings"), foot = d.getElementById("prefsSubmit");
      const away = !/\/plugins\/Extensions\//.test(f.contentWindow.location.pathname) && page.indexOf("/plugins/Extensions/") >= 0; // a plugin's page, opened from the list
      $(".lyrion-ok", bar).hidden = !own; $(".lyrion-back", bar).hidden = !away; bar.hidden = !own && !away;
      if (foot && own) foot.style.display = "none"; f.contentWindow.scrollTo(0, 0); } catch (e) { bar.hidden = true; }
  });
}
const setTab = () => { const t = device.get("settab", "device"); return SET_TABS.some(x => x[0] === t) && setTabShown(t) ? t : "device"; };
const inTab = (t, html) => `<div class="set-tab" data-tab="${t}">${html}</div>`;
// Discover's sections as a list in the page's order: a switch each, and a grip to drag one to another place
// the Discover sections made from Lyrion plugins: a Music Assistant house has none of them, so they aren't offered
const DISC_LYRION = ["a1001", "kexp", "sounds", "listenlater", "lbfresh", "pitchfork", "archive"];
const discOffered = k => !(isMA() && DISC_LYRION.indexOf(k) >= 0);
function discList(c) {
  const name = k => (DISC.find(d => d[0] === k) || [k, k])[1];
  return `<p class="plan-note">${T("Drag a section by its grip to move it; its switch shows or hides it. Both looks, Classic and Magazine, follow this order; the cover stories always open the page.")}</p>
    <div class="disc-list">${toggle("setDisc", "cover", c.discover.cover, name("cover"), T("always at the top"))}
    ${discOrder(magOn()).filter(discOffered).map(k => `<div class="dord" data-k="${k}"><span class="dgrip" aria-label="${T("Move")}">${icon("grip")}</span>${toggle("setDisc", k, c.discover[k], name(k))}</div>`).join("")}</div>
    ${(c.discover_order || []).length ? `<div class="acts"><button class="pill" data-act="discReset">${T("Back to each look's own order")}</button></div>` : ""}`;
}
function drawSettings(el) {
  const c = A.cfg, ok = t => /^(Lyrion |Music Assistant |connected|found|a player|made when)/.test(t || "");
  const rooms = A.rooms, start = device.get("room", ""); // a group (Lyrion's Groups plugin) too: some houses play in one most of the time
  $(".settings", el).innerHTML = `
    ${c.update ? section(T("A new version"), T("Soundsquatch {version}", { version: esc(c.update.version) }), `<div class="set-row update"><span><b>${T("It's out")}</b><em>${T("to update, on the machine it runs on, in its folder:")} <code>${T("docker compose pull &amp;&amp; docker compose up -d")}</code>${T(". Everything kept in ./data stays.")}</em></span><a class="pill" href="${esc(c.update.url)}" target="_blank" rel="noopener">${T("What's new")}</a></div>`) : ""}
    <div class="seg set-tabs">${SET_TABS.filter(t => setTabShown(t[0])).map(t => `<button class="${t[0] === setTab() ? "on" : ""}" data-act="setTab" data-v="${t[0]}">${t[1]}</button>`).join("")}</div>
    ${inTab("house", section(T("For every device in the house"), T("Features"), FEATS.filter(f => !(isMA() && MA_NOT.indexOf(f[0]) >= 0)).filter(f => (f[0] !== "prefer_captured" || on("features", "turntable_capture") || A.albums.some(capSticker)) && (f[0] !== "capture_level" || on("features", "turntable_capture"))).map(f => NEEDS[f[0]] && !has(NEEDS[f[0]])
      ? `<div class="set-row toggle missing"><span><b>${f[1]}</b><em>needs the ${PLUGIN_FOR[f[0]]} plugin in Lyrion</em></span><i class="sw"></i></div>`
      : toggle("setFeat", f[0], c.features[f[0]], f[1], isMA() && f[3] || f[2])).join("")))}
    ${inTab("house", section(T("For every device in the house"), T("Rooms"), rooms.map(p => { const r = c.rooms[p.playerid] || {};
        return `<div class="set-row"><span><b>${esc(roomName(p.playerid))}</b><em>${r.name ? esc(p.name) + " in " + SERVER() : T("as {server} names it", { server: SERVER() })}${r.fixed ? T(" &middot; volume set on the device") : ""}</em></span><button class="pill" data-act="roomEdit" data-v="${p.playerid}">${T("Change")}</button></div>`; }).join("") || `<p class="dim">${T("No players are connected to Lyrion.")}</p>`))}
    ${inTab("house", `<div id="set-trailcams"></div>`)}
    ${inTab("house", section(T("For every device in the house"), T("The queue"), `<div class="set-row"><span><b>${T("Queue retention")}</b><em>${T("The queue keeps this many albums or songs after they've played; an album counts as one. Full history is always retained on the History page.")}</em></span><span class="seg">${[[10, "10"], [25, "25"], [50, "50"], [100, "100"], [0, T("All")]].map(x => `<button class="${(c.queue_history || 0) === x[0] ? "on" : ""}" data-act="setQHist" data-v="${x[0]}">${x[1]}</button>`).join("")}</span></div>`))}
    ${inTab("discover", section(T("For every device in the house"), T("Discover"), discList(c)))}
    ${!isMA() ? inTab("autoplay", apSettings(c)) : ""}
    ${inTab("squatchblock", `<div id="set-bans"></div>`)}
    ${inTab("house", `<div id="set-suspects"></div><div id="set-misfiled"></div>`)}
    ${inTab("help", section(T("For every device in the house"), T("Backups"), `<p class="plan-note">${T("Each night Soundsquatch keeps a copy of what it can't fetch again (ratings, stations, the Squatchblock list, removals and settings); the last two weeks of them stay on the server.")}</p>
      <div class="set-row"><span><b>${T("Last copy")}</b><em id="bk-last">&hellip;</em></span><a class="pill" href="${R("/api/backup")}" download>${icon("share")}<span class="pl">${T("Download one now")}</span></a></div>
      <div class="set-row"><span><b>${T("Restore")}</b><em>${T("from a downloaded backup: it replaces what's here (removed albums are added to the list)")}</em></span><label class="pill bk-restore">${T("Choose a file")}<input type="file" accept=".json,application/json" hidden></label></div>`))}
    ${inTab("device", section(T("This device only"), T("This device"), `
      <div class="set-row"><span><b>${T("Starts in")}</b><em>${T("the room this device controls when it opens")}</em></span><select id="set-room"><option value="">${T("the last one used")}</option>${rooms.map(p => `<option value="${p.playerid}" ${p.playerid === start ? "selected" : ""}>${esc(roomName(p.playerid))}</option>`).join("")}</select></div>
      <div class="set-row"><span><b>${T("Text size")}</b><em>${T("everything larger or smaller on this device")}</em></span><div class="seg">${[[0.9, T("Smaller")], [1, T("Normal")], [1.1, T("Larger")], [1.2, T("Largest")]].map(z => `<button class="${z[0] === device.get("zoom", 1) ? "on" : ""}" data-act="setZoom" data-v="${z[0]}">${z[1]}</button>`).join("")}</div></div>
      ${matchMedia("(max-width: 760px)").matches ? `<div class="set-row"><span><b>${T("Fourth tab")}</b><em>${T("the tab beside Queue at the bottom of the screen")}</em></span><select id="set-phonetab">${PHONE_TABS.map(k => { const a = $(`#rail a[data-tab="${k}"]`); return a && (!a.hidden || k === "search") ? `<option value="${k}" ${$("#rail a.phone-pick") === a ? "selected" : ""}>${esc($("span", a).textContent)}</option>` : ""; }).join("")}</select></div>` : ""}
      ${toggle("setDev", "lite", device.get("lite", false), T("Lighter drawing"), T("no frosted glass or big blurs: smoother on a modest machine"))}
      ${toggle("setDev", "still", device.get("still", false), T("Reduce motion"), T("no slow zooms or shimmer, and the cover stories don't turn by themselves"))}
      <div class="set-row"><span><b>${T("Look")}</b><em>${T("Classic, or set like a printed music magazine")}</em></span><div class="seg">${[["classic", T("Classic")], ["magazine", T("Magazine")]].map(l => `<button class="${(magOn() ? "magazine" : "classic") === l[0] ? "on" : ""}" data-act="setLook" data-v="${l[0]}">${l[1]}</button>`).join("")}</div></div>
      ${toggle("setOsk", "", oskOn(), T("On-screen keyboard"), T("for a device without a keyboard of its own, like a wall display"))}`))}
    ${isMA() ? inTab("ma", `<div class="lm-page set-ma" id="ma-body"></div>`) : inTab("lyrion", `<div class="lyrion-frame" id="set-lyrion-frame"></div>`)}
    ${isMA() ? "" : inTab("house", section(T("Player settings"), esc(roomName(A.room)), `<div id="set-lyrion-room">${gathering("small")}</div>`))}
    ${inTab("house", section(T("For every device in the house"), T("Connections"), `${CONN.map(k => { const good = !!c.checks[k[3]];
        return `<div class="set-field conn ${good ? "" : "open"}" data-k="${k[0]}"><span><b>${k[1]}</b><em>${k[2]}</em></span>
        <span class="conn-now"><span class="check ${good ? "good" : "bad"}">${esc(c.checks[k[0]] || "")}</span><button class="pill" data-act="connEdit">${T("Change")}</button></span>
        <input data-conn="${k[0]}" value="${esc(c.connections[k[0]] || "")}" autocomplete="off" autocorrect="off" autocapitalize="off" spellcheck="false">
        ${k[0] === "lms_url" && (c.checks.lms_auth || c.connections.lms_user) ? loginFields(c) : ""}
        ${k[0] === "ma_url" ? `<input data-ma-token type="password" placeholder="${c.ma_token_set ? T("its token (unchanged)") : T("its long-lived token")}" autocomplete="off">` : ""}
        </div>`; }).join("")}
      ${isMA() ? "" : `<div class="set-field found"><span><b>${T("Found automatically")}</b><em>${T("nothing to set")}</em></span><span class="set-value">Music in ${esc(c.checks.music_dirs || "")} (Lyrion's own folders); removed albums go to ${esc(c.checks.removed_dir || "")}.${c.have && c.have.language && c.have.language !== "EN" ? ` Lyrion speaks ${esc(c.have.language)}: keeping and removing Qobuz albums need it set to English.` : ""}</span></div>`}
      <div class="acts conn-save"><button class="btn" data-act="saveConn">${T("Save and check")}</button></div>`))}
    ${inTab("house", section(T("For every device in the house"), T("Your records"), discogsRow(c) + ttRow(c) + scrobbleRow(c)))}
    ${isMA() ? "" : inTab("house", section(T("What Lyrion adds"), T("Lyrion's plugins <span id=\"set-plugins\"></span>"), `<p class="plan-note">${T("Soundsquatch only needs Lyrion. Each plugin below adds something; Soundsquatch finds them automatically and leaves out what a missing one would add. Install them in Lyrion's settings, below.")}</p>
      ${PLUGINS.map(x => `<div class="set-row plugin ${has(x[0]) ? "" : "absent"}" data-dir="${PLUGIN_DIR[x[0]] || ""}"><span><b>${esc(x[1])}</b><em>${x[2]}</em></span><span class="check ${has(x[0]) ? "good" : "bad"}">${has(x[0]) ? T("installed") : T("not installed")}</span></div>`).join("")}
      <div class="lm-list lm-web"><button class="lm-row lm-go" data-act="setTab" data-v="lyrion"><span class="lm-noart">${icon("gear")}</span><span class="lm-w"><b>${T("Lyrion's settings")}</b><em>${T("installing and updating plugins, music folders, and the rest of Lyrion's own")}</em></span></button></div>`))}
    ${inTab("house", section(T("For every device in the house"), T("PIN"), `<div class="set-row"><span><b>${c.pin ? T("A PIN is set") : T("No PIN")}</b><em>${c.pin ? T("settings and changes to music files ask for it, once on each device") : T("anyone on the network can change settings and music files")}</em></span><button class="pill" data-act="pinEdit">${c.pin ? T("Change") : T("Set one")}</button></div>`))}
    ${inTab("help", section(T("When something's wrong"), T("Diagnostics"), `<div class="set-row"><span><b>${T("A report for the forum thread")}</b><em>${T("versions, what was found, the last errors; no names, addresses or listening")}</em></span><button class="pill" data-act="diagnostics">${T("Show it")}</button></div>
      <div class="set-row"><span><b>${T("MusicBrainz use")}</b><em>${T("how often this house asks MusicBrainz, day by day, and what for")}</em></span><button class="pill" data-act="mbStats">${T("Show it")}</button></div>`))}
    <p class="dim center set-foot">Soundsquatch ${esc(c.version || "")} &middot; settings for the house are saved on the server; this device's are saved in this browser.</p>
    <p class="dim center set-foot"><a href="https://www.buymeacoffee.com/mryeti" target="_blank" rel="noopener">${T("Buy the sasquatch a beer")}</a></p>
    <p class="dim center set-foot">${T("Artists' and albums' stories, credits and labels come largely from MusicBrainz, run by the non-profit MetaBrainz Foundation:")} <a href="https://metabrainz.org/donate" target="_blank" rel="noopener">${T("donate to MetaBrainz")}</a></p>`;
  $(".settings", el).classList.toggle("editing", !!el.querySelector(".conn.open"));
  $(".settings", el).setAttribute("data-on", setTab());
  if (setTab() === "lyrion") lyrionFrame($("#set-lyrion-frame", el), "/plugins/Extensions/settings/basic.html");
  if (setTab() === "ma") maSettings($("#ma-body", el));
  api("/api/backups").then(b => { const e = $("#bk-last", el); if (e) e.textContent = b.last ? new Date(b.last * 1000).toLocaleString(LOCALE, { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) + ` · ${b.files.length} kept` : T("none yet (the first is made tonight)"); }).catch(() => {});
  const file = $(".bk-restore input", el);
  if (file) file.addEventListener("change", () => {
    const f = file.files[0]; if (!f) return;
    ask({ kicker: T("Backups"), title: T("Restore from {file}?", { file: esc(f.name) }), note: T("What it holds replaces what is here now."), ok: T("Restore"), danger: true }).then(ok => { if (!ok) { file.value = ""; return; }
    const rd = new FileReader();
    rd.onload = () => { let data; try { data = JSON.parse(rd.result); } catch (e) { return toast(T("That isn't a Soundsquatch backup")); }
      api("/api/import", data).then(r => { if (r.error) return toast(r.error); toast(`Restored: ${r.marks} marks, ${r.stations} stations, ${r.bans} blocked`); loadMarks(); loadStations().catch(() => {}); VIEWS.settings(current.el); }).catch(() => toast(T("The server didn't take it"))); };
    rd.readAsText(f); });
  });
  api("/api/bans").then(r => {
    const box = $("#set-bans", el); if (!box) return;
    const row = b => `<span class="ban"><span>${icon("ban")} ${esc(b.label)}</span><button data-act="banLift" data-v="${esc(b.key)}" data-kind="${b.kind}" aria-label="${T("Unblock")}">${icon("close")}</button></span>`;
    const arts = r.bans.filter(b => b.kind === "artist"), tracks = r.bans.filter(b => b.kind === "track");
    box.outerHTML = section(T("For every device in the house"), `${T("Squatchblock")} <span class="count-inline">${r.bans.length}</span>`,
      `<p class="plan-note">${T("{Mix} and stations skip these; music you play yourself still plays in full. Squatchblock from Now Playing or a track's menu; unblock here.", { mix: MIX(), Mix: MIX(1) })}</p>
      ${arts.length ? `<div class="kicker ban-h">${T("Artists")}</div><div class="bans">${arts.map(row).join("")}</div>` : ""}${tracks.length ? `<div class="kicker ban-h">${T("Tracks")}</div><div class="bans">${tracks.map(row).join("")}</div>` : ""}`);
  }).catch(() => {});
  drawLeans(el); drawApRooms(el);
  drawSuspects(el);
  drawMisfiled(el);
  const ptab = $("#set-phonetab", el); if (ptab) ptab.addEventListener("change", e => { device.set("phonetab", e.target.value); phoneTab(); toast(T("{tab} is the fourth tab", { tab: e.target.selectedOptions[0].textContent })); });
  drawTrailCams(el);
  $("#set-room", el).addEventListener("change", e => { device.set("room", e.target.value); toast(e.target.value ? `This device starts in ${roomName(e.target.value)}` : T("This device starts in the last room used")); });
  lyrionRoomSettings(el);
  pluginPages(el);
}
// beside each installed plugin in Settings, its own settings page (Lyrion's), opened inside Soundsquatch
function pluginPages(el) {
  if (isMA()) return;
  (A.lyrionPages ? Promise.resolve(A.lyrionPages) : api("/api/lyrion-pages").then(p => (A.lyrionPages = p))).then(pages => {
    el.querySelectorAll(".set-row.plugin[data-dir]").forEach(row => {
      const href = pages[row.dataset.dir]; if (!href || row.classList.contains("absent") || $(".plug-set", row)) return;
      row.insertAdjacentHTML("beforeend", `<a class="pill plug-set" href="#/lyrion${esc(href)}">${T("Its settings")}</a>`);
    });
  }).catch(() => {});
}
// the room's own settings as Lyrion keeps them (its alarm, sleep, audio, display…), as a Squeezebox Touch lists them
function lyrionRoomSettings(el) {
  const box = $("#set-lyrion-room", el); if (!box) return;
  lmMenu().then(menu => {
    if (!box.isConnected) return;
    const kids = n => menu.filter(x => (x.node || "") === n).sort((a, b) => (+a.weight || 0) - (+b.weight || 0));
    const list = kids("settings").concat(menu.filter(x => x.id === "playerpower")), adv = kids("advancedSettings");
    LMV.setroom = { items: list, base: null, title: roomName(A.room) }; LMV.setadv = { items: adv, base: null, title: T("Advanced") };
    box.innerHTML = (list.length ? `<div class="lm-list">${list.map((x, i) => lmRow(x, null, i, "setroom")).join("")}</div>` : "")
      + (adv.length ? `<div class="kicker lm-k2">${T("Advanced")}</div><div class="lm-list">${adv.map((x, i) => lmRow(x, null, i, "setadv")).join("")}</div>` : "");
  }).catch(() => { box.innerHTML = `<p class="dim">Lyrion didn't answer${A.room ? "" : T(": choose a room first")}.</p>`; });
}
function saveSettings(change, words) {
  return api("/api/settings", change).then(r => { A.cfg = r; if (current && current.kind === "settings") drawSettings(current.el); toast(words || T("Saved"));
    Array.from(A.views.keys()).forEach(h => { const v = A.views.get(h); if (v !== current) { v.el.remove(); A.views.delete(h); } }); applyHouse(); })
    .catch(() => toast(T("The server didn't save it")));
}
// what the house's settings change outside the pages that ask: the History tab, the Archive's shelf
function applyHouse() {
  // the rail's last tab: Radio (internet radio: Lyrion's, or Music Assistant's stations), only when the house has it on.
  // The music server's own settings live in Settings, its library on the shelves
  const srv = $("#rail a.rail-srv"), lm = srv && $("span", srv);
  if (srv) {
    srv.hidden = !on("features", "netradio");
    lm.textContent = T("Radio"); fitTab(lm);
  }
  const hist = $('#rail a[data-tab="history"]'); if (hist) hist.hidden = !on("features", "history");
  const arc = $("#rail a.rail-archive"); if (arc) { arc.hidden = !(on("features", "archive") && on("features", "archive_tab") && has("archive")); const w = $("span", arc); w.textContent = T("Live Archive"); fitTab(w); requestAnimationFrame(fitTabs); } // Live Archive: while the plugin is there, unless switched off
  const sta = $('#rail a[data-tab="stations"]'); if (sta) { sta.hidden = !on("features", "stations"); requestAnimationFrame(fitTabs); } // every tab measured again once it shows: the others make room
  const sp = $("#rail a.rail-spoken"), pods = spokenHas("podcasts"), books = spokenHas("audiobooks");
  if (sp) { // podcasts and audiobooks (Music Assistant's): one tab, named after what the house has, none when it has neither
    sp.hidden = !pods && !books;
    const w = $("span", sp); w.textContent = spokenTitle(); fitTab(w);
    const i = $(".ic", sp); if (i) i.outerHTML = icon(pods ? "mic" : "book");
  }
  if (!on("features", "archive")) A.archive = [];
  phoneTab();
}
// Trail Cams (#12): the small screens that asked for music, each with its room and the rooms after it (none: any room playing)
function drawTrailCams(el) {
  const box = $("#set-trailcams", el); if (!box) return;
  api("/api/trailcams").then(r => {
    const list = (r.cams || []).sort((a, b) => (a.name || a.cam).localeCompare(b.name || b.cam)); if (!box.isConnected) return;
    const add = `<div class="set-row"><span><b>${T("Add a Trail Cam")}</b><em>${T("A small satellite screen to control Soundsquatch.")}</em></span><a class="btn" href="${TRAILCAM_SETUP}" target="_blank" rel="noopener">${T("Set up")}</a></div>`;
    const rooms = (A.rooms || []).filter(p => !isGroup(p));
    const pick = (cam, k, val, none) => `<select data-cam="${esc(cam)}" data-k="${k}"><option value="">${none}</option>${rooms.map(p => `<option value="${esc(p.playerid)}" ${p.playerid === val ? "selected" : ""}>${esc(roomName(p.playerid))}</option>`).join("")}</select>`;
    // each screen: its name and state on a line of its own, then two settings under it, each a label and its choice as the
    // rest of Settings sets them: its room, and the rooms it shows in turn while that one is quiet (Chad: clumsy, 2026-12-24)
    box.innerHTML = section(T("For every device in the house"), "Trail Cams", add + list.map(c => {
      const then = c.then || [], here = c.room ? roomName(c.room) : "";
      const chain = [0, 1, 2].filter(i => i <= then.length).map(i => (i ? `<span class="tc-then">${T("then")}</span>` : "") + pick(c.cam, "then" + i, then[i] || "", i ? T("Add a room") : T("Any room playing"))).join("");
      return `<div class="tc-cam"><div class="tc-head"><span><b>${esc(c.name || c.cam)}</b><em>${c.live ? T("Online") : T("Last seen {date}", { date: new Date((c.seen || 0) * 1000).toLocaleDateString(LOCALE, { month: "short", day: "numeric" }) })}${c.pick ? " &middot; " + T("Showing {room} (picked on the screen)", { room: esc(roomName(c.pick)) }) : ""}${c.updating ? " &middot; " + T("Updating…") : ""}</em></span>${c.can_update && !c.updating ? `<button class="btn" data-act="camUpdate" data-v="${esc(c.cam)}">${T("Update")}</button>` : ""}</div>
        <div class="tc-line"><span>${T("Room")}</span><span class="tc-ctl">${pick(c.cam, "room", c.room, T("Choose a room"))}</span></div>
        ${c.room ? `<div class="tc-line"><span>${T("When {room} is quiet", { room: esc(here) })}</span><span class="tc-ctl">${chain}</span></div>` : ""}</div>`;
    }).join(""));
    box.querySelectorAll("select[data-cam]").forEach(sel => sel.addEventListener("change", () => {
      const cam = sel.dataset.cam, get = k => (box.querySelector(`select[data-cam="${cam}"][data-k="${k}"]`) || {}).value || "";
      const then = [0, 1, 2].map(i => get("then" + i)).filter(Boolean);
      api("/api/trailcam", { cam: cam, room: get("room"), then: get("room") ? then : [] }).then(x => { if (x.error) return toast(x.error); toast(T("Saved")); drawTrailCams(el); }).catch(() => toast(T("The server didn't save it")));
    }));
  }).catch(() => {});
}
const TRAILCAM_SETUP = "https://cdybdahl.github.io/soundsquatch/";  // the installer page: it needs HTTPS for the browser to reach the USB cable
// a queued song with an album to fill out: the library's, or a streamed song's from the service (not a radio stream)
const qHasAlbum = r => +r.album_id > 0 || (!!r.album && !/^https?:/.test(r.url || ""));
// the phone's fourth tab, this device's choice (Stations unless chosen; Search if the one chosen isn't there): the rest are behind More
const PHONE_TABS = ["stations", "search", "playlists", "history", "vinyl", "genres", "spoken", "radio"];
function phoneTab() {
  const want = device.get("phonetab", "stations"), links = Array.from(document.querySelectorAll("#rail a[data-tab]"));
  const pick = links.find(a => a.dataset.tab === want && (!a.hidden || want === "search")) || links.find(a => a.dataset.tab === "search");
  links.forEach(a => a.classList.toggle("phone-pick", a === pick));
  requestAnimationFrame(fitTabs);
}
// this device's settings, put to work: its text size, its drawing, its motion
function applyDevice() {
  // ?zoom= (the wall's page asks 1.2 for across the room): drawn larger by the browser itself, in place of a frame
  // magnified with a transform, which a Raspberry Pi redrew at every scroll
  const asked = +((/[?&]zoom=([\d.]+)/.exec(location.search) || [])[1] || 0);
  const z = asked >= .5 && asked <= 3 ? asked : device.get("zoom", 1), root = document.documentElement;
  root.style.zoom = z === 1 ? "" : z;
  root.classList.toggle("lite", device.get("lite", false) || /[?&]lite\b/.test(location.search));
  root.classList.toggle("still", device.get("still", false));
  root.classList.toggle("mag", magOn());
}

/* ───────────────────────── history ───────────────────────── */
// a History row's link: its album, else its artist; a play with neither (a stream naming no artist) is no link at all,
// not one to an empty artist page (the release check, 2026-12-24)
const histHref = x => x.album_id ? ` href="${albumHref(x.album_id)}"` : splitArtist(x.artist || "") ? ` href="${artistHref(splitArtist(x.artist))}"` : "";
VIEWS.history = function (el) {
  const days = store.get("sq-hist-days", 7);
  el.innerHTML = `${pageBar(T("History"), [T("The listening log"), days === 1 ? "today" : `the last ${days} days`],
    `<div class="seg">${[[1, T("Today")], [7, T("Week")], [30, T("Month")]].map(d => `<button class="${d[0] === days ? "on" : ""}" data-act="histDays" data-v="${d[0]}">${d[1]}</button>`).join("")}</div>`, false, "segs")}
    <div class="hist"><div class="trk ph"></div><div class="trk ph"></div><div class="trk ph"></div></div>`;
  api("/api/history?days=" + days).then(r => {
    if (!el.isConnected) return;
    const since = days === 1 ? new Date().setHours(0, 0, 0, 0) / 1000 : 0, plays = r.plays.filter(x => x.t >= since);
    const through = plays.filter(x => x.outcome === "finished").length;
    $(".mast-acts", el).insertAdjacentHTML("afterbegin", plays.length ? `<span class="mast-stat"><b>${plays.length}</b> plays &middot; ${Math.round(through / plays.length * 100)}% heard through</span>` : "");
    if (plays.length) $(".hist", el).insertAdjacentHTML("beforebegin", histStats(plays));
    const time = t => new Date(t * 1000).toLocaleTimeString(LOCALE, { hour: "numeric", minute: "2-digit" });
    const row = x => {
      const early = x.outcome === "skipped" && x.played < 45, href = histHref(x);
      return `<a class="hrow ${early ? "skip" : ""}"${href}><span class="ht">${time(x.t)}</span>
        ${x.art ? `<img loading="lazy" src="${cover(x.art, 150)}" alt="">` : `<span class="noimg"></span>`}<span class="hw"><b>${esc(x.title)}</b><em>${esc(x.artist)}${x.album ? " &middot; " + esc(x.album) : ""}</em>${x.why ? `<i class="nx-why">${esc(x.why)}</i>` : ""}</span>
        ${x.url ? `<button class="pill keep-log" data-act="keepLog" data-v="${esc(x.url)}" data-cover="${esc(/^https?:/.test(x.art || "") ? x.art : "")}" data-k="${esc(norm(x.artist + "|" + x.album))}" aria-label="${T("Add to the library")}">${icon("plus")}<span class="pl">${T("Add to library")}</span></button>` : ""}
        ${x.tid ? trStars(x.tid, x.rating) : ""}<span class="hr">${esc(roomByName(x.room))}${x.who && x.who !== "household" ? " &middot; " + esc(x.who) : ""}</span>${x.title ? `<button class="pill hist-more" data-act="histSong" data-artist="${esc(x.artist || "")}" data-title="${esc(x.title)}" data-src="${esc(x.src || "")}" aria-label="${T("More")}">${icon("more")}</button>` : ""}<span class="ho">${early ? T("skipped at {time}", { time: mmss(x.played) }) : x.library || x.album_id ? "" : T("beyond your library")}</span></a>`;
    };
    // an album listened to: four or more of its tracks one after another in the same room is one row (opened, its tracks)
    const items = [];
    plays.forEach(x => {
      const last = items[items.length - 1], k = x.album ? norm(x.artist + "|" + x.album) : "";
      if (k && last && last.k === k && last.room === x.room && last.list[last.list.length - 1].t - x.t < 1800) last.list.push(x);
      else items.push({ k, room: x.room, list: [x] });
    });
    const group = g => {
      const x = g.list[0], first = g.list[g.list.length - 1], n = {}; g.list.forEach(p => { n[norm(p.title)] = 1; });
      const count = Object.keys(n).length, href = histHref(x);
      return `<div class="hgrp" data-album="${x.album_id || ""}" data-n="${count}"><a class="hrow halb"${href}><span class="ht">${time(first.t)}</span>
        ${x.art ? `<img loading="lazy" src="${cover(x.art, 150)}" alt="">` : `<span class="noimg"></span>`}<span class="hw"><b>${esc(x.album)}</b><em>${esc(x.artist)}</em></span>
        <span class="hr">${esc(roomByName(x.room))}${x.who && x.who !== "household" ? " &middot; " + esc(x.who) : ""}</span><span class="ho hg-n">${nn(count, "track")}</span></a>${histAlbumActs(x)}
        <button class="hg-open" data-act="histOpen" aria-label="${T("Its tracks")}">${icon("more")}</button><div class="hg-list" hidden>${g.list.map(row).join("")}</div></div>`;
    };
    let day = "";
    $(".hist", el).innerHTML = plays.length ? items.map(g => {
      const d = new Date(g.list[0].t * 1000), label = dayLabel(d), head = label !== day ? `<div class="hist-day">${esc(label)}</div>` : ""; day = label;
      return head + (g.list.length >= 4 ? group(g) : g.list.map(row).join(""));
    }).join("") : `<p class="dim center squatch-note">No footprints ${days === 1 ? "today" : "in that time"}. Spin something and the trail starts here.</p>`;
    // the whole album, when every one of its tracks was heard (its tracks are kept by the server, so asking is quick)
    el.querySelectorAll(".hgrp[data-album]").forEach(g => {
      if (!g.dataset.album) return;
      albumData(g.dataset.album).then(d => { if (d.tracks && d.tracks.length && +g.dataset.n >= d.tracks.length) $(".hg-n", g).textContent = T("The whole album"); else if (d.tracks) $(".hg-n", g).textContent = `${g.dataset.n} of ${nn(d.tracks.length, "track")}`; }).catch(() => {});
    });
  }).catch(() => { $(".hist", el).innerHTML = `<p class="dim center">${T("The listening log isn't answering.")}</p>`; });
};
// an album heard in History: spun again, or queued (Chad, 2026-12-21: History's album rows led only to the album's page)
function histAlbumActs(x) {
  const pill = (act, v, ic, label) => `<button class="pill hist-alb" data-act="${act}" data-v="${esc(v)}" aria-label="${label}">${icon(ic)}</button>`;
  if (x.album_id) return pill("playAlbum", String(x.album_id), "play", T("Spin it")) + pill("addTo", JSON.stringify({ k: "album", id: x.album_id }), "queue", T("Add to…"));
  if (!x.album || !streams()) return "";
  const v = JSON.stringify([splitArtist(x.artist || ""), x.album, ""]);
  return pill("awayChip", v, "play", T("Spin it")) + pill("awayAddTo", v, "queue", T("Add to…"));
}
// what the span's listening comes to: time, plays, artists, tracks, albums, how much came from beyond your library, each
// room's hours (a bar each) and the artists most heard
function histStats(plays) {
  const sum = (list, f) => list.reduce((n, x) => n + f(x), 0), uniq = f => { const o = {}; plays.forEach(x => { o[f(x)] = 1; }); return Object.keys(o).length; };
  const secs = sum(plays, x => x.played || 0), beyond = plays.filter(x => !x.library).length;
  const hm = t => t >= 3600 ? Math.floor(t / 3600) + " h " + Math.round(t % 3600 / 60) + " min" : Math.round(t / 60) + " min";
  const rooms = {}; plays.forEach(x => { const r = roomByName(x.room); rooms[r] = (rooms[r] || 0) + (x.played || 0); });
  const roomList = Object.keys(rooms).sort((a, b) => rooms[b] - rooms[a]), top = rooms[roomList[0]] || 1;
  const arts = {}; plays.forEach(x => { if (x.artist) arts[x.artist] = (arts[x.artist] || 0) + (x.played || 0); });
  const best = Object.keys(arts).sort((a, b) => arts[b] - arts[a]).slice(0, 8);
  const tile = (n, w) => `<div class="hs-tile"><b>${n}</b><span>${w}</span></div>`;
  // discovery that stuck: of the artists Squatchmix brought in as new in the span, how many you kept an album of
  const fresh = {}; plays.forEach(x => { if (/^New to you/.test(x.why || "") && x.artist) fresh[norm(splitArtist(x.artist))] = 1; });
  const freshN = Object.keys(fresh).length, keptN = A.found ? Array.from(A.found.values()).filter(f => f[4] === "squatchmix" && fresh[norm(splitArtist(f[1]))]).map(f => norm(splitArtist(f[1]))).filter((v, i, a) => a.indexOf(v) === i).length : 0;
  return `<section class="sec hstats"><div class="hs-tiles">${tile(hm(secs), "listened")}${tile(plays.length.toLocaleString(), "plays")}${tile(uniq(x => norm(x.artist)).toLocaleString(), "artists")}
    ${tile(uniq(x => norm(x.artist + "|" + x.title)).toLocaleString(), "tracks")}${tile(uniq(x => norm(x.artist + "|" + x.album)).toLocaleString(), "albums")}${tile(Math.round(beyond / plays.length * 100) + "%", T("beyond your library"))}${freshN ? tile(`${keptN} / ${freshN}`, T("new artists kept")) : ""}</div>
    <div class="hs-cols"><div><div class="kicker">${T("By room")}</div>${roomList.map(r => `<div class="hs-bar"><span class="hs-name">${esc(r)}</span><span class="hs-track"><i style="width:${Math.max(2, rooms[r] / top * 100)}%"></i></span><span class="hs-val">${hm(rooms[r])}</span></div>`).join("")}</div>
    <div><div class="kicker">${T("Most heard")}</div>${best.map(a => `<a class="hs-bar" href="${artistHref(splitArtist(a))}"><span class="hs-name">${esc(a)}</span><span class="hs-track"><i style="width:${Math.max(2, arts[a] / arts[best[0]] * 100)}%"></i></span><span class="hs-val">${hm(arts[a])}</span></a>`).join("")}</div></div></section>`;
}
// the log keeps Lyrion's name for a room ("Living Room Wiim"); the app's own where it has one
function roomByName(n) { const p = A.rooms.find(r => r.name === n); return p ? roomName(p.playerid) : n; }
function dayLabel(d) {
  const today = new Date(); today.setHours(0, 0, 0, 0);
  const t = new Date(d); t.setHours(0, 0, 0, 0);
  const n = Math.round((today - t) / 864e5);
  return n === 0 ? "Today" : n === 1 ? "Yesterday" : d.toLocaleDateString(LOCALE, { weekday: "long", month: "long", day: "numeric" });
}

/* ───────────────────────── Lyrion's own menus: every app and plugin, as Lyrion describes them ─────────────────────────
   Lyrion hands any app its menus the way its own remotes have them (a command's "items", menu:1): each item says what
   it does, or borrows the list's own ("base") actions, filled in from the item's params. go opens the next level;
   play, add (to the end) and add-hold (next) play it; more opens what can be done with it; do runs a command (a
   setting); a search item asks for words (__TAGGEDINPUT__); checkbox and radio items are switches. One page draws any
   of it, so every plugin works here, those we've never met among them. A level is #/lms/<its command and params>. */
const lmEnc = o => encodeURIComponent(btoa(unescape(encodeURIComponent(JSON.stringify(o)))));
const lmDec = s => { try { return JSON.parse(decodeURIComponent(escape(atob(s)))); } catch (e) { return null; } };
const lmHref = (cmd, params, title, node) => "#/lms/" + lmEnc(node ? { n: node, t: title || "" } : { c: cmd, p: params || {}, t: title || "" });
// a go that acts rather than opens (Sleep's "15 minutes": a command, then the level drawn again)
const lmRuns = (x, a) => a && a.cmd && a.cmd.indexOf("items") < 0 && /^(refresh|parent|grandparent|home|nowPlaying)$/.test(x.nextWindow || a.next || "");
function lmAction(item, base, name) {
  const own = item.actions && item.actions[name];
  if (own === null || own === 0) return null;
  if (own) return { cmd: own.cmd, params: Object.assign({}, own.params || {}), next: own.nextWindow || item.nextWindow, player: own.player };
  const b = base && base.actions && base.actions[name];
  if (b && b.cmd && (!b.itemsParams || item[b.itemsParams])) return { cmd: b.cmd, params: Object.assign({}, b.params || {}, b.itemsParams ? item[b.itemsParams] : {}), next: b.nextWindow || item.nextWindow };
  return null;
}
const lmArgs = (cmd, params, extra) => { const out = cmd.slice(), p = Object.assign({}, params, extra || {}); Object.keys(p).forEach(k => { if (p[k] != null && k !== "_index" && k !== "_quantity") out.push(k + ":" + p[k]); }); return out; };
// a list level asked for: its command, then where to start and how many, then its params
const lmItems = (cmd, params, start, n) => lms(A.room || "", cmd.concat([start || 0, n || 200]).concat(lmArgs([], Object.assign({ menu: 1 }, params))));
function lmIcon(x) {
  const pp = x.presetParams || {}, u = x["icon-id"] != null ? String(x["icon-id"]) : x.icon || x.image || pp.icon || "";
  if (!u) return "";
  if (/^-?\d+$/.test(u) || /^[0-9a-f]{8}$/i.test(u)) return R(`/music/${u}/cover_150x150_m`);
  if (/^https?:/.test(u)) return pic(u, 160);
  return R(u.charAt(0) === "/" ? u : "/" + u);
}
// one item, drawn: what it is, and what can be done with it here
function lmRow(x, base, i, where) {
  const lines = String(x.text || x.name || "").split("\n"), img = lmIcon(x);
  const go = lmAction(x, base, "go"), play = lmAction(x, base, "play"), more = lmAction(x, base, "more");
  const doIt = x.actions && x.actions.do && x.actions.do.choices ? null : lmAction(x, base, "do");
  const search = !(doIt && x.input) && (x.input || (go && JSON.stringify(go.params).indexOf("__TAGGEDINPUT__") >= 0) || x.type === "search");
  const ref = `data-v="${where}:${i}"`;
  const art = img ? `<img loading="lazy" src="${esc(R(img))}" alt="" onerror="this.remove()">` : ""; // a picture only where the item has one
  const words = `<span class="lm-w"><b>${esc(lines[0])}</b>${lines[1] ? `<em>${esc(lines.slice(1).join(" · "))}</em>` : ""}</span>`;
  if (search) return `<form class="lm-search" data-act="lmSearch" ${ref}>${icon("search")}<input type="search" placeholder="${esc(lines[0] || T("Search"))}" autocomplete="off" autocapitalize="off"><button class="pill" type="submit">${T("Search")}</button></form>`;
  if (x.choiceStrings && doIt === null && x.actions && x.actions.do && x.actions.do.choices) // "one of these": the current one marked
    return `<div class="lm-row lm-choice">${words}<span class="seg">${x.choiceStrings.map((c, j) => `<button class="${+x.selectedIndex === j + 1 ? "on" : ""}" data-act="lmChoice" data-v="${where}:${i}:${j}">${esc(c)}</button>`).join("")}</span></div>`;
  if (x.input && (doIt || go)) { // a value typed: a name, or a time of day (an alarm)
    const time = (x.input._inputStyle || "") === "time" || /alarm/i.test(JSON.stringify((doIt || go).cmd));
    return `<form class="lm-search lm-input" data-act="lmInput" ${ref}><span class="lm-w"><b>${esc(lines[0])}</b></span><input type="${time ? "time" : "text"}" autocomplete="off" ${time ? 'value="07:00"' : `placeholder="${esc(lines[0])}"`}><button class="pill" type="submit">${time ? T("Add") : T("Set")}</button></form>`;
  }
  if (x.checkbox != null) return `<button class="lm-row lm-switch ${+x.checkbox ? "on" : ""}" data-act="lmCheck" ${ref}>${words}<i class="sw"></i></button>`;
  if (x.radio != null) return `<button class="lm-row lm-radio ${+x.radio ? "on" : ""}" data-act="lmDo" ${ref}>${words}<i class="rd"></i></button>`;
  if (x.node !== undefined && x.isANode) return `<a class="lm-row lm-go" href="${lmHref(null, null, lines[0], x.id)}">${art}${words}${icon("chev")}</a>`;
  const fact = !go && !play && !doIt && /^([^:]{2,32}):\s+(.+)$/.exec(lines[0]);
  if (fact) return `<div class="lm-row lm-fact"><span class="lm-fl">${esc(fact[1])}</span><span class="lm-fv">${esc(fact[2])}</span></div>`;
  if (!go && !play && !doIt) return `<div class="lm-row lm-text">${art}${words}</div>`;
  const tapPlays = play && (!go || x.goAction === "play" || x.type === "audio" || x.isaudio);
  const acts = play ? `<span class="lm-acts"><button data-act="lmPlay" ${ref} aria-label="${T("Spin")}">${icon("play")}</button><button data-act="lmNext" ${ref} aria-label="${T("Spin next")}">${icon("next_up")}</button><button data-act="lmAdd" ${ref} aria-label="${T("End of the queue")}">${icon("queue")}</button></span>` : "";
  return `<div class="lm-row"><button class="lm-go" data-act="${tapPlays ? "lmPlay" : doIt && !go ? "lmDo" : "lmGo"}" ${ref}>${art}${words}${go && !tapPlays && !acts ? icon("chev") : ""}</button>${acts}${more ? `<button class="lm-more" data-act="lmMore" ${ref} aria-label="${T("More")}">${icon("more")}</button>` : ""}</div>`;
}
// a track's or an album's menu from Lyrion carries its whole tag sheet (Album:, Year:, Duration:, External ID:…) and the
// plain moves (play, queue, favourite, Listen Later); the page shows the one and Add to… does the other, so in those
// menus only what the plugins add is kept (a bliss mix, an artist's story, its place on Qobuz…)
const LM_FACT = /^(artist|album ?artist|track ?artist|composer|conductor|band|performer|album|title|year|genre|duration|release ?type|external ?id|(album |track )?volume adjustment|replay ?gain|bit ?rate|sample ?(rate|size)|format|file ?(format|size|type)|type|url|location|path|modified|added|last played|play ?count|track( number)?|disc( number)?|comment|rating|musicbrainz[^:]*|label|bpm|channels|work|grouping)\s*:/i;
const LM_MOVE = /^(add to end|play next|play|play this (album|song)|add (album|track|song) to (listen later|wish list)|save to favorites|remove from favorites|show artwork|lyrics|comment|rating|more info)\b/i;
const lmPluginItem = x => { const t = String(x.text || "").split("\n")[0].trim(); return !!t && !LM_FACT.test(t) && !LM_MOVE.test(t); };
const LMV = {}; // the levels on screen and in the sheet: their items and base actions, by where they're drawn
function lmDraw(box, where, r, title, info) {
  if (info) r = Object.assign({}, r, { item_loop: (r.item_loop || []).filter(lmPluginItem), count: 0 });
  if (info && !r.item_loop.length) { LMV[where] = { items: [], base: null, title }; box.innerHTML = `<p class="dim">${T("Lyrion's plugins add nothing here.")}</p>`; return; }
  LMV[where] = { items: r.item_loop || [], base: r.base || null, title };
  const text = r.window && r.window.textarea ? `<p class="lm-textarea">${esc(r.window.textarea)}</p>` : "";
  box.innerHTML = text + (LMV[where].items.length ? `<div class="lm-list">${LMV[where].items.map((x, i) => lmRow(x, r.base, i, where)).join("")}</div>`
    : text ? "" : `<p class="dim">${T("Nothing here.")}</p>`) + (+r.count > LMV[where].items.length ? `<p class="dim center">${LMV[where].items.length} of ${r.count}</p>` : "");
}
/* Podcasts and audiobooks, from Music Assistant (its podcast and audiobook providers): what's under way first (Continue
   listening, each picked up where it was left), then the shows and the books. Its tab shows only when there are some. */
const spokenHas = k => !!(A.cfg && A.cfg.have && A.cfg.have[k] > 0);
const spokenTitle = () => spokenHas("podcasts") && spokenHas("audiobooks") ? T("Spoken word") : spokenHas("audiobooks") ? T("Audiobooks") : T("Podcasts");
function spokenTime(sec) {
  const m = Math.max(1, Math.round((sec || 0) / 60));
  return m >= 60 ? T("{h} h {m} min", { h: Math.floor(m / 60), m: m % 60 }) : T("{m} min", { m });
}
function spokenWhen(d) {
  if (!d) return "";
  const t = new Date(d + "T12:00:00"), same = t.getFullYear() === new Date().getFullYear();
  return t.toLocaleDateString(LOCALE, same ? { month: "short", day: "numeric" } : { month: "short", day: "numeric", year: "numeric" });
}
// how far along: a bar and the time left, or Heard
function spokenLeft(x) {
  if (x.done) return `<span class="sp-left">${icon("check")} ${T("Heard")}</span>`;
  if (!x.position || !x.duration) return x.duration ? `<span class="sp-left">${spokenTime(x.duration)}</span>` : "";
  const pc = Math.min(100, Math.round(100 * x.position / x.duration));
  return `<span class="sp-left"><i class="sp-bar"><b style="width:${pc}%"></b></i>${T("{time} left", { time: spokenTime(x.duration - x.position) })}</span>`;
}
const spokenPlayBtn = x => `<button class="sp-play" data-act="spokenPlay" data-v="${esc(x.uri)}" aria-label="${x.position && !x.done ? T("Resume") : T("Spin it")}">${icon("play")}</button>`;
VIEWS.spoken = function (el) {
  if (!spokenHas("podcasts") && !spokenHas("audiobooks")) { location.replace("#/"); return; }
  el.innerHTML = `${pageBar(spokenTitle(), [T("From Music Assistant"), "&nbsp;"])}<div class="sp-body">${gathering("small")}</div>`;
  api("/api/spoken").then(r => {
    const box = $(".sp-body", el); if (!box || !el.isConnected) return;
    const counts = [r.podcasts.length ? nn(r.podcasts.length, "podcast") : "", r.books.length ? nn(r.books.length, "audiobook") : ""].filter(Boolean).join(" &middot; ");
    $(".mast-line span:last-child", el).innerHTML = counts || "&nbsp;";
    const resume = r.resume.length ? section(T("Where you left off"), T("Continue listening"), `<div class="sp-rows">${r.resume.map(x => `<div class="sp-row">
        ${x.cover ? `<img class="sp-art" loading="lazy" src="${esc(pic(x.cover, 200))}" alt="">` : `<span class="sp-art sp-nocover">${icon(x.kind === "audiobook" ? "book" : "mic")}</span>`}
        <div class="sp-w"><b>${esc(x.name)}</b><em>${esc(x.show || (x.authors || []).join(", "))}</em>${spokenLeft(x)}</div>${spokenPlayBtn(x)}</div>`).join("")}</div>`) : "";
    const art = (u, ic) => u ? `<img loading="lazy" decoding="async" src="${esc(pic(u, 300))}" alt="">` : `<div class="noart sq">${icon(ic)}</div>`;
    const pods = r.podcasts.length ? section(T("Shows"), T("Podcasts"), `<div class="grid">${r.podcasts.map(p => `<a class="card" href="#/podcast/${encodeURIComponent(p.id)}"><div class="art">${art(p.cover, "mic")}</div>
        <div class="t">${esc(p.name)}</div><div class="s">${[esc(p.publisher), p.episodes ? nn(p.episodes, "episode") : ""].filter(Boolean).join(" &middot; ")}</div></a>`).join("")}</div>`) : "";
    const books = r.books.length ? section(T("Books"), T("Audiobooks"), `<div class="grid">${r.books.map(b => `<div class="card sp-book"><div class="art">${art(b.cover, "book")}<button class="chip" data-act="spokenPlay" data-v="${esc(b.uri)}" aria-label="${b.position && !b.done ? T("Resume") : T("Spin it")}">${icon("play")}</button></div>
        <div class="t">${esc(b.name)}</div><div class="s">${esc((b.authors || []).join(", "))}</div>${spokenLeft(b)}</div>`).join("")}</div>`) : "";
    box.innerHTML = resume + pods + books || `<p class="dim">${T("Nothing here.")}</p>`;
  }).catch(() => { const box = $(".sp-body", el); if (box) box.innerHTML = `<p class="dim">${T("{server} didn't answer", { server: SERVER() })}</p>`; });
};
VIEWS.podcast = function (el, id) {
  el.innerHTML = `${pageBar(T("Podcast"), ["&nbsp;", "&nbsp;"], "", true)}<div class="sp-body sp-pod">${gathering("small")}</div>`;
  api("/api/podcast?" + new URLSearchParams({ id })).then(p => {
    if (!el.isConnected) return;
    $(".mast-name", el).textContent = p.name || T("Podcast");
    $(".mast-line", el).innerHTML = `<span>${esc(p.publisher || "")}</span><span>${nn(p.episodes.length, "episode")}</span>`;
    const box = $(".sp-body", el);
    box.innerHTML = `${p.about ? `<div class="sp-about">${p.cover ? `<img class="sp-cover" src="${esc(pic(p.cover, 400))}" alt="">` : ""}<p>${esc(p.about)}</p></div>` : ""}
      <div class="sp-eps"></div><button class="pill sp-more" data-act="spokenMore" hidden>${T("Older episodes")}</button>`;
    A.podcastEps = p.episodes; spokenEpisodes(el);
  }).catch(() => { const box = $(".sp-body", el); if (box) box.innerHTML = `<p class="dim">${T("{server} didn't answer", { server: SERVER() })}</p>`; });
};
// a podcast's episodes, forty more each time (a show can have hundreds)
function spokenEpisodes(el) {
  const box = $(".sp-eps", el), more = $(".sp-more", el), eps = A.podcastEps || [];
  if (!box) return;
  const from = box.children.length, upto = Math.min(eps.length, from + 40);
  box.insertAdjacentHTML("beforeend", eps.slice(from, upto).map(e => `<div class="sp-ep ${e.done ? "done" : ""}">
    <div class="sp-w"><span class="sp-date">${[spokenWhen(e.date), e.duration ? spokenTime(e.duration) : ""].filter(Boolean).join(" &middot; ")}</span><b>${esc(e.name)}</b>${e.about ? `<p>${esc(e.about)}</p>` : ""}${e.position || e.done ? spokenLeft(e) : ""}</div>
    <div class="sp-acts">${spokenPlayBtn(e)}<button class="sp-mark" data-act="spokenMark" data-v="${esc(e.uri)}" data-played="${e.done ? 0 : 1}" aria-label="${e.done ? T("Mark as not heard") : T("Mark as heard")}">${icon("check")}</button></div></div>`).join(""));
  if (more) more.hidden = upto >= eps.length;
}
VIEWS.radio = function (el) {
  if (isMA()) return maRadio(el);
  el.innerHTML = `${pageBar(T("Radio"), [T("Internet radio"), esc(roomName(A.room))])}<div class="lm-page" id="lm-body">${gathering("small")}</div>`;
  lmMenu().then(menu => {
    const box = $("#lm-body", el); if (!box || !el.isConnected) return;
    const kids = n => menu.filter(x => (x.node || "") === n).sort((a, b) => (+a.weight || 0) - (+b.weight || 0));
    const part = (where, title, list) => { if (!list.length) return ""; LMV[where] = { items: list, base: null, title }; return `${title ? `<div class="kicker lm-k2">${esc(title)}</div>` : ""}<div class="lm-list">${list.map((x, i) => lmRow(x, null, i, where)).join("")}</div>`; };
    const favs = kids("home").filter(x => /favorites/i.test(x.id || ""));
    box.innerHTML = (part("radio", "", kids("radios")) + part("favs", T("Your Lyrion favorites"), favs)) || `<p class="dim">${T("Nothing here.")}</p>`;
  }).catch(() => { const box = $("#lm-body", el); if (box) box.innerHTML = `<p class="dim">Lyrion didn't answer${A.room ? "" : T(": choose a room first")}.</p>`; });
};
/* Lyrion's own settings (its plugins, music folders, each player's audio…), inside Soundsquatch: Lyrion's settings pages
   in a frame, opened at Manage Plugins (their menu at the top reaches every page). The browser reaches Lyrion itself, so
   at home only: off the network, or from a secure page, it says so. */
VIEWS.lyrion = function (el, arg) {
  if (isMA()) { location.replace("#/settings"); return; } // Music Assistant is the music server: there's no Lyrion to show
  // the page: Manage Plugins, or one plugin's own (#/lyrion/<its settings page>, from Settings' list of plugins)
  const page = arg && /^\/?(plugins|settings)\//.test(arg) ? "/" + arg.replace(/^\//, "") : "/plugins/Extensions/settings/basic.html";
  const dir = (/^\/plugins\/(\w+)\//.exec(page) || [])[1], key = Object.keys(PLUGIN_DIR).find(k => PLUGIN_DIR[k] === dir), named = key && PLUGINS.find(p => p[0] === key);
  const title = dir && dir !== "Extensions" ? (named ? named[1] : dir) : T("Lyrion's settings");
  el.innerHTML = `${pageBar(esc(title), [T("Lyrion"), dir && dir !== "Extensions" ? T("its settings") : T("plugins, music folders and the rest")], "", true)}
    <div class="lyrion-frame"></div>`;
  lyrionFrame($(".lyrion-frame", el), page);
};
VIEWS.lms = function (el, arg) {
  if (isMA()) { device.set("settab", "ma"); location.replace("#/settings"); return; } // Music Assistant's settings are in Settings now
  const o = arg ? lmDec(arg) : null;
  if (!o) { location.replace(on("features", "netradio") ? "#/radio" : "#/settings"); return; } // the Lyrion tab is gone: its radio is Radio, its settings in Settings
  if (o.n) { // a node of Lyrion's menu (one level of its radio, say)
    el.innerHTML = `${pageBar(esc(o.t || "Lyrion"), ["Lyrion", "&nbsp;"], "", true)}<div class="lm-page" id="lm-body">${gathering("small")}</div>`;
    lmMenu().then(menu => {
      const box = $("#lm-body", el); if (!box || !el.isConnected) return;
      const list = menu.filter(x => (x.node || "") === o.n).sort((a, b) => (+a.weight || 0) - (+b.weight || 0));
      LMV["node-" + o.n] = { items: list, base: null, title: "" };
      box.innerHTML = list.length ? `<div class="lm-list">${list.map((x, i) => lmRow(x, null, i, "node-" + o.n)).join("")}</div>` : `<p class="dim">${T("Nothing here.")}</p>`;
    }).catch(() => { const box = $("#lm-body", el); if (box) box.innerHTML = `<p class="dim">Lyrion didn't answer${A.room ? "" : T(": choose a room first")}.</p>`; });
    return;
  }
  el.innerHTML = `${pageBar(esc(o.t || "Apps"), ["Lyrion", "&nbsp;"], "", true)}<div class="lm-page" id="lm-body">${gathering("small")}</div>`;
  el.lmWhere = "v" + Math.random().toString(36).slice(2, 8);
  lmItems(o.c, o.p).then(r => { if (el.isConnected) lmDraw($("#lm-body", el), el.lmWhere, r, o.t); })
    .catch(() => { $("#lm-body", el).innerHTML = `<p class="dim">${SERVER()} didn't answer.</p>`; });
};
function lmRefresh() { // the level on screen drawn again (a setting changed, an item added or removed)
  closeSheet(); A.lmMenu = null;
  if (current && current.kind === "lms") VIEWS.lms(current.el, decodeURIComponent(location.hash.split("/lms/")[1] || ""));
}
// a value typed into a setting: the words (or a time of day, in seconds after midnight) put where Lyrion asks for them
document.addEventListener("submit", e => {
  const f = e.target.closest && e.target.closest("form.lm-input"); if (!f) return;
  e.preventDefault();
  const inp = $("input", f), got = lmItem(f.dataset.v), x = got[0]; if (!x || !inp.value) return;
  const a = lmAction(x, got[1], "do") || lmAction(x, got[1], "go"); if (!a) return;
  const val = inp.type === "time" ? String(+inp.value.split(":")[0] * 3600 + +inp.value.split(":")[1] * 60) : inp.value.trim();
  const params = {}; Object.keys(a.params).forEach(k => { params[k] = String(a.params[k]).replace("__TAGGEDINPUT__", val).replace("__INPUT__", val); });
  const cmd = a.cmd.map(c => String(c).replace("__TAGGEDINPUT__", val).replace("__INPUT__", val));
  lms(A.room || "", lmArgs(cmd, params)).then(() => { toast(T("Done")); lmRefresh(); }).catch(noAnswer);
}, true);
// a search item: the words put where Lyrion asks for them, and its next level opened
document.addEventListener("submit", e => {
  const f = e.target.closest && e.target.closest("form.lm-search"); if (!f || f.classList.contains("lm-input")) return;
  e.preventDefault();
  const words = $("input", f).value.trim(), got = lmItem(f.dataset.v), x = got[0]; if (!words || !x) return;
  const a = lmAction(x, got[1], "go") || { cmd: [], params: {} }; if (!a.cmd.length) return;
  const params = {}; Object.keys(a.params).forEach(k => { params[k] = String(a.params[k]).replace("__TAGGEDINPUT__", words); });
  if (JSON.stringify(a.params).indexOf("__TAGGEDINPUT__") < 0) params.search = words;
  closeSheet();
  location.hash = lmHref(a.cmd, params, `“${words}”`);
});
// Lyrion's own web pages (its server and plugin settings, a room's every setting), at the address this screen reaches it
// by: Soundsquatch's own setting names Lyrion as the server sees it (often 127.0.0.1), so its host becomes this page's
function lyrionWeb(path) {
  let u; try { u = new URL((A.cfg && A.cfg.connections && A.cfg.connections.lms_url) || "http://localhost:9000"); } catch (e) { u = new URL("http://localhost:9000"); }
  const host = /^(127\.|localhost$|\[?::1)/.test(u.hostname) ? location.hostname : u.hostname;
  return `${u.protocol}//${host}:${u.port || 9000}${path}`;
}
// the home menu, as Lyrion gives it for the room on screen (a menu of nodes and items), kept a minute
function lmMenu() {
  const k = A.room || "", hit = A.lmMenu;
  if (hit && hit.room === k && Date.now() - hit.at < 60000) return Promise.resolve(hit.items);
  return lms(k, ["menu", 0, 1000, "direct:1"]).then(r => { const items = (r.item_loop || []).map(x => Object.assign({ isANode: !x.actions || !Object.keys(x.actions).length }, x)); A.lmMenu = { room: k, at: Date.now(), items }; return items; });
}
const lmItem = v => { const k = v.lastIndexOf(":"), lvl = LMV[v.slice(0, k)]; return lvl ? [lvl.items[+v.slice(k + 1)], lvl.base, lvl] : [null]; };
// an item that adds to (or takes from) what the shelves hold, in a plugin's own words: the shelves follow at once
const lmAdds = x => { if (/favou?rite|my qobuz|library|collection/i.test(String(x.text || "")) && /\badd|remove|save/i.test(String(x.text || ""))) api("/api/shelves-follow", {}).then(() => setTimeout(freshShelves, 1500)).catch(() => {}); };
function lmRun(v, name, words) {
  const got = lmItem(v), x = got[0]; if (!x) return;
  if (name === "do" || name === "go") lmAdds(x);
  const a = lmAction(x, got[1], name); if (!a) return toast(T("Lyrion offers nothing for that"));
  const playing = /^(play|add|add-hold)$/.test(name);
  (playing && A.room ? inOrder() : Promise.resolve()).then(() => lms(A.room || "", lmArgs(a.cmd, a.params))).then(() => {
    if (words) toast(words);
    if (playing) setTimeout(poll, 600);
    if (a.next || x.nextWindow || name === "do" || name === "go") lmRefresh();
  }).catch(noAnswer);
}
/* ───────────────────────── Music Assistant's own settings ─────────────────────────
   With Music Assistant as the music server, its page (where Lyrion's is) holds its settings, drawn here: they describe
   themselves (type, label, options, range, category, advanced, what they depend on), so one drawing serves them all.
   A change is saved as it's made. #/lms is the list; #/ma/<kind>/<id> one thing's settings. */
const isMA = () => !!(A.cfg && A.cfg.backend === "ma");
const edition = () => isMA() ? T("Music Assistant Edition") : T("Lyrion Edition");
const SERVER = () => isMA() ? "Music Assistant" : "Lyrion"; // the music server, by name, in what the app says // on the masthead: which music server this one reads
// Music Assistant's own settings (its sources, players and the rest), in Settings' Music Assistant tab: each opens its page
function maSettings(box) {
  if (!box) return;
  box.innerHTML = gathering("small");
  api("/api/ma/config").then(r => {
    if (!box.isConnected) return;
    box.innerHTML = (r.groups || []).map(g => `<div class="kicker lm-k2">${esc(g.title)}</div><div class="lm-list">${g.items.map(i =>
      `<a class="lm-row lm-go" href="#/ma/${i.kind}/${encodeURIComponent(i.id)}"><span class="lm-w"><b>${esc(i.name)}</b>${i.error ? `<em class="ma-err">${esc(i.error)}</em>` : i.enabled === false ? `<em>${T("Switched off")}</em>` : ""}</span>${icon("chev")}</a>`).join("")}</div>`).join("")
      + `<div class="kicker lm-k2">${T("Music Assistant's own pages")}</div><div class="lm-list lm-web"><a class="lm-row lm-go" href="${esc(maWeb())}" target="_blank" rel="noopener"><span class="lm-noart">${icon("gear")}</span><span class="lm-w"><b>${T("Adding a source or a sign-in")}</b><em>${T("In Music Assistant's own pages: new music services and their logins")}</em></span></a></div>`;
  }).catch(() => { box.innerHTML = `<p class="dim">${T("Music Assistant didn't answer.")}</p>`; });
}
const maWeb = () => (A.cfg && A.cfg.ma_url) || ("http://" + location.hostname + ":8095");
const maCat = c => c === "generic" ? "" : /^protocol_/.test(c) ? "Through " + c.slice(9).replace(/^./, x => x.toUpperCase()).replace("Airplay", "AirPlay").replace("Dlna", "DLNA").replace("Wiim", "WiiM") : c.replace(/_/g, " ").replace(/^./, x => x.toUpperCase());
const maShown = (e, vals) => !e.depends_on || (e.depends_on_value != null ? vals[e.depends_on] === e.depends_on_value : !!vals[e.depends_on]);
function maEntry(e, i) {
  const v = e.value != null ? e.value : e.default_value, ref = `data-i="${i}"`, about = e.description ? `<em>${esc(e.description.split("\n")[0])}</em>` : "";
  const words = `<span class="lm-w"><b>${esc(e.label || e.key)}</b>${about}</span>`;
  if (e.type === "label") return `<p class="plan-note ma-note">${esc(e.label)}</p>`;
  if (e.type === "alert") return `<p class="plan-note ma-alert">${esc(e.label)}</p>`;
  if (e.type === "action") return `<div class="lm-row ma-row">${words}<button class="pill" data-act="maAction" ${ref}>${esc(e.action_label || "Run")}</button></div>`;
  if (e.type === "boolean") return `<button class="lm-row lm-switch ${v ? "on" : ""}" data-act="maSwitch" ${ref}>${words}<i class="sw"></i></button>`;
  if ((e.options || []).length && e.multi_value) return `<div class="lm-row ma-row">${words}<span class="seg ma-multi">${e.options.map(o => `<button class="${(v || []).indexOf(o.value) >= 0 ? "on" : ""}" data-act="maMulti" ${ref} data-o="${esc(JSON.stringify(o.value))}">${esc(o.title)}</button>`).join("")}</span></div>`;
  if ((e.options || []).length) return `<div class="lm-row ma-row">${words}<select class="ma-in" ${ref}>${e.options.map(o => `<option value="${esc(JSON.stringify(o.value))}" ${o.value === v ? "selected" : ""} ${o.disabled ? "disabled" : ""}>${esc(o.title)}</option>`).join("")}</select></div>`;
  if (e.type === "integer" || e.type === "float") return `<div class="lm-row ma-row">${words}<input class="ma-in" type="number" ${ref} value="${esc(v == null ? "" : v)}" ${e.range ? `min="${e.range[0]}" max="${e.range[1]}"` : ""} step="${e.type === "float" ? "any" : 1}"></div>`;
  if (e.type === "secure_string") return `<div class="lm-row ma-row">${words}<input class="ma-in" type="password" ${ref} placeholder="${e.is_set ? T("Set: type to change") : T("Not set")}" autocomplete="off"></div>`;
  return `<div class="lm-row ma-row">${words}<input class="ma-in" type="text" ${ref} value="${esc(v == null ? "" : v)}" autocomplete="off"></div>`;
}
function maDraw(el, r) {
  const box = $("#ma-body", el); if (!box) return;
  el.ma = r;
  const vals = {}; r.entries.forEach(e => { vals[e.key] = e.value != null ? e.value : e.default_value; });
  const cats = []; r.entries.forEach(e => { if (cats.indexOf(e.category || "generic") < 0) cats.push(e.category || "generic"); });
  const part = (list, title) => list.length ? `${title ? `<div class="kicker lm-k2">${esc(title)}</div>` : ""}<div class="lm-list">${list.map(e => maEntry(e, r.entries.indexOf(e))).join("")}</div>` : "";
  const shown = e => maShown(e, vals);
  box.innerHTML = cats.map(c => part(r.entries.filter(e => (e.category || "generic") === c && !e.advanced && shown(e)), maCat(c))).join("")
    + (r.entries.some(e => e.advanced && shown(e)) ? `<details class="ma-adv"><summary class="kicker lm-k2">${T("Advanced")}</summary>${cats.map(c => part(r.entries.filter(e => (e.category || "generic") === c && e.advanced && shown(e)), maCat(c))).join("")}</details>` : "")
    || `<p class="dim">${T("Nothing to set here.")}</p>`;
}
VIEWS.ma = function (el, arg) {
  const kind = (arg || "").split("/")[0], id = (arg || "").slice(kind.length + 1);
  el.innerHTML = `${pageBar(T("Music Assistant"), [T("Settings"), "&nbsp;"], "", true)}<div class="lm-page" id="ma-body">${gathering("small")}</div>`;
  api("/api/ma/config/item?" + new URLSearchParams({ kind, id })).then(r => {
    if (r.error) { $("#ma-body", el).innerHTML = `<p class="dim">${esc(r.error)}</p>`; return; }
    const t = $(".mast-name", el); if (t) t.textContent = r.name;
    maDraw(el, r);
  }).catch(() => { $("#ma-body", el).innerHTML = `<p class="dim">${T("Music Assistant didn't answer.")}</p>`; });
};
// Radio with Music Assistant as the music server: the stations saved in its library, then its radio sources to browse
function maRadio(el) {
  el.innerHTML = `${pageBar(T("Radio"), [T("Internet radio"), esc(roomName(A.room))])}<div class="lm-page" id="ma-body">${gathering("small")}</div>`;
  api("/api/ma/radio").then(r => {
    const box = $("#ma-body", el); if (!box || !el.isConnected) return;
    const art = i => i.image ? `<img loading="lazy" src="${esc(pic(i.image, 160))}" alt="" onerror="this.remove()">` : `<span class="lm-noart">${icon("radio")}</span>`;
    const saved = r.saved.length ? `<div class="kicker lm-k2">${T("Your stations")}</div><div class="lm-list">${r.saved.map(i => `<button class="lm-row lm-go" data-act="maPlay" data-v="${esc(i.uri)}" data-how="play">${art(i)}<span class="lm-w"><b>${esc(i.name)}</b></span>${icon("play")}</button>`).join("")}</div>` : "";
    const sources = r.sources.length ? `<div class="kicker lm-k2">${T("Find stations")}</div><div class="lm-list">${r.sources.map(i => `<a class="lm-row lm-go" href="#/mab/${encodeURIComponent(i.path)}"><span class="lm-noart">${icon("radio")}</span><span class="lm-w"><b>${esc(i.name)}</b></span>${icon("chev")}</a>`).join("")}</div>` : "";
    box.innerHTML = saved + sources || `<p class="dim">${T("Music Assistant has no radio yet: add a radio source (TuneIn, Radio Browser, SomaFM…) in its own pages, under Settings, Music Assistant.")}</p>`;
  }).catch(() => { const box = $("#ma-body", el); if (box) box.innerHTML = `<p class="dim">${T("Music Assistant didn't answer.")}</p>`; });
}
// a level of a source's tree: folders open the next; artists and albums open Soundsquatch's own pages; songs, playlists
// and radio play, play next or join the queue
VIEWS.mab = function (el, path) {
  el.innerHTML = `${pageBar(esc(path.replace(/^[^:]+:\/\/?/, "").split("/").pop().replace(/^./, c => c.toUpperCase()) || T("Stations")), [T("Radio"), "&nbsp;"], "", true)}<div class="lm-page" id="ma-body">${gathering("small")}</div>`;
  api("/api/ma/browse?" + new URLSearchParams({ path })).then(r => {
    const box = $("#ma-body", el); if (!box) return;
    const art = i => i.image ? `<img loading="lazy" src="${esc(pic(i.image, 160))}" alt="" onerror="this.remove()">` : "";
    const words = i => `<span class="lm-w"><b>${esc(i.name)}</b>${i.sub || i.year ? `<em>${esc([i.sub, i.year || ""].filter(Boolean).join(" · "))}</em>` : ""}</span>`;
    const plays = i => `<span class="lm-acts"><button data-act="maPlay" data-v="${esc(i.uri)}" data-how="play" aria-label="${T("Spin")}">${icon("play")}</button><button data-act="maPlay" data-v="${esc(i.uri)}" data-how="next" aria-label="${T("Spin next")}">${icon("next_up")}</button><button data-act="maPlay" data-v="${esc(i.uri)}" data-how="add" aria-label="${T("End of the queue")}">${icon("queue")}</button></span>`;
    box.innerHTML = (r.items || []).length ? `<div class="lm-list">${r.items.map(i =>
      i.kind === "folder" ? `<a class="lm-row lm-go" href="#/mab/${encodeURIComponent(i.path)}">${art(i)}${words(i)}${icon("chev")}</a>`
      : i.kind === "artist" ? `<a class="lm-row lm-go" href="${artistHref(i.name)}">${art(i)}${words(i)}${icon("chev")}</a>`
      : i.kind === "album" ? `<div class="lm-row"><a class="lm-go" href="${awayHref(i.sub, i.name, i.image)}">${art(i)}${words(i)}</a>${plays(i)}</div>`
      : `<div class="lm-row"><button class="lm-go" data-act="maPlay" data-v="${esc(i.uri)}" data-how="play">${art(i)}${words(i)}</button>${plays(i)}</div>`).join("")}</div>` : `<p class="dim">${T("Nothing here.")}</p>`;
  }).catch(() => { const box = $("#ma-body", el); if (box) box.innerHTML = `<p class="dim">${T("Music Assistant didn't answer.")}</p>`; });
};
// one setting saved: the page drawn again with it (another may show or hide with it)
function maSave(el, e, value) {
  const r = el.ma; if (!r) return;
  api("/api/ma/config/save", { kind: r.kind, id: r.id, values: { [e.key]: value } }).then(o => {
    if (o.error) return toast(o.error.replace(/^\w+Error: /, ""));
    e.value = value; if (e.type === "secure_string") { e.is_set = !!value; e.value = null; }
    maDraw(el, r); toast(T("Saved"));
  }).catch(() => toast(T("Music Assistant didn't answer")));
}
const maAt = t => { const el = t.closest(".view"), r = el && el.ma; return r ? [el, r.entries[+t.dataset.i]] : [null, null]; };
document.addEventListener("change", ev => {
  const t = ev.target; if (!t.classList || !t.classList.contains("ma-in")) return;
  const got = maAt(t), e = got[1]; if (!e) return;
  let v = t.value;
  if (t.tagName === "SELECT") v = JSON.parse(v);
  else if (e.type === "integer") v = parseInt(v, 10);
  else if (e.type === "float") v = parseFloat(v);
  if (e.type === "secure_string" && !v) return;
  if ((e.type === "integer" || e.type === "float") && (isNaN(v) || (e.range && (v < e.range[0] || v > e.range[1])))) return toast(`Between ${e.range[0]} and ${e.range[1]}`);
  maSave(got[0], e, v);
});
/* ───────────────────────── Add to… and ⋯ ─────────────────────────
   An album's (or the playing song's) doings, in two sheets, so its page keeps three buttons: Spin it, Add to… (the
   library, the queue, a playlist, a station, Listen Later, Lyrion's Favorites) and ⋯ (the occasional: share, Lyrion's
   own menu, genres, the cover, removing it; other pressings are the chip by the album's facts). ctx: {k: "album", id} | {k: "away"} | {k: "np", …the song}. */
const ctxAttr = ctx => esc(JSON.stringify(ctx));
const addToBtn = (ctx, big) => `<button class="${big ? "btn ghost " : ""}add-to" data-act="addTo" data-v="${ctxAttr(ctx)}">${icon("plus")}<span>${T("Add to…")}</span></button>`;
// never play, or take it off the shelves: one quiet button, its menu what applies here
const banBtn = (ctx, big) => `<button class="${big ? "btn ghost " : ""}ban-of" data-act="banMenu" data-v="${ctxAttr(ctx)}" aria-label="${T("Squatchblock, or remove")}">${icon("ban")}</button>`;
// an album's edits (genres, cover, details), named so, not a "More" (Chad, 2026-12-20: avoid More menus unless there's a reason)
const moreOfBtn = (ctx, big) => `<button class="${big ? "btn ghost " : ""}more-of" data-act="moreOf" data-v="${ctxAttr(ctx)}" aria-label="${T("Edit…")}">${icon("edit")}<span>${T("Edit…")}</span></button>`;
function ctxOf(ctx) { // what the sheets need: artist, title, whether it's on the shelves, and its id there
  if (ctx.k === "album") { const a = A.byId.get(+ctx.id) || []; return { artist: a[2] || "", title: a[1] || "", id: +ctx.id, kept: +ctx.id > 0 }; }
  if (ctx.k === "away") { const r = (current && current.el.away) || {}; return { artist: r.artist || "", title: r.album || "", kept: !!r.kept, away: r }; }
  return Object.assign({ kept: !!ctx.lib || /^file:/.test(ctx.url || "") }, ctx, { title: ctx.album || "" });
}
const awayUrls = () => (((current && current.el.away) || {}).tracks || []).map(s => s.url).filter(Boolean); // the album off the shelves, song by song
function addToSheet(ctx) {
  const c = ctxOf(ctx), row = (what, ic, words, off) => `<button class="btn ghost" data-act="addToDo" data-v="${what}" ${off ? "disabled" : ""}>${icon(ic)} ${words}</button>`;
  const streamed = ctx.k === "away" || (ctx.k === "np" && /^\w+:\/\/\d+\./.test(ctx.url || "") && !/^file:/.test(ctx.url || ""));
  const song = isMA() && ctx.k === "np" && /:\/\/track\//.test(ctx.url || ""); // Music Assistant: the song itself, a favourite of its own
  const rows = [
    song ? row("library", "plus", T("Your songs")) : c.kept ? row("", "check", T("In your library"), true) : streamed ? row("library", "plus", T("Your library")) : "",
    ctx.k !== "np" ? row("next", "next_up", T("Spin next")) + row("queue", "queue", T("End of the queue")) : "",
    ctx.k === "np" && (+ctx.lib > 0 || (streamed && ctx.album)) && A.st && A.st.playlist_tracks ? row("wholeAlbum", "disc", T("Replace with the album")) : "", // the song playing, its whole album around it
    ctx.k === "album" || (ctx.k === "np" && (+ctx.id > 0 || ctx.url)) || (ctx.k === "away" && awayUrls().length) ? row("playlist", "list", T("A playlist…")) : "",
    on("features", "stations") && c.artist ? row("station", "radio_plus", `${T("A station")} <span class="dim">(${esc(splitArtist(c.artist))})</span>`) : "",
    (ctx.k === "album" || (ctx.k === "away" && c.away && c.away.qid && SVC() === "Qobuz")) && A.cfg && A.cfg.have && A.cfg.have.listenlater ? row("later", "clock", "Listen Later") : "",
    !isMA() && (ctx.k === "album" || (ctx.k === "np" && ctx.url)) ? row("fav", "link", "Lyrion's Favorites") : "",
    ctx.k === "album" ? `<span class="more-share"></span>` : "",
    ctx.k === "album" && !isMA() ? `<button class="btn ghost lm-more-open" data-act="lmInfo" data-v="album:${c.id}">${icon("apps")} ${T("More from Lyrion")}</button>` : ""].join("");
  openSheet(`<div data-ctx="${ctxAttr(ctx)}"><div class="kicker">${T("Add to…")}</div><h3>${esc(ctx.k === "np" ? ctx.song || c.title : c.title)}</h3><div class="acts col add-list">${rows}</div>${ctx.k === "album" && !isMA() ? `<div id="lm-sheet"></div>` : ""}</div>`);
  if (ctx.k === "album") api("/api/share?album_id=" + c.id).then(r => { const box = $("#sheet .more-share"); if (r.url && box) box.outerHTML = `<button class="btn ghost" data-act="share" data-v="${esc(JSON.stringify({ title: c.title + " by " + c.artist, url: r.url }))}">${icon("share")} ${T("Share")}</button>`; else if (box) box.remove(); }).catch(() => {});
}
function moreOfSheet(ctx) {
  const c = ctxOf(ctx), id = c.id, a = A.byId.get(id) || [], row = (act, v, ic, words, cls) => `<button class="btn ghost ${cls || ""}" data-act="${act}" data-v="${esc(String(v))}">${icon(ic)} ${words}</button>`;
  openSheet(`<div><div class="kicker">${T("Edit…")}</div><h3>${esc(c.title)}</h3><div class="dim">${esc(c.artist)}</div><div class="acts col">
    ${row("genreEdit", id, "tag", (a[8] || []).length ? T("Edit genres") : T("Add genres"))}${on("features", "write_files") ? row("artEdit", id, "edit", T("Change the cover")) : ""}
    ${on("features", "write_files") && a[9] === "local" ? row("albumEdit", id, "edit", T("Edit details…")) : ""}</div></div>`);
}
/* ───────────────────────── search ───────────────────────── */
let searchT, qobuzT, archT, mbT, lastQ = "";
VIEWS.search = function (el) {
  el.innerHTML = `${pageBar(T("Search"), [], `<input id="q" type="search" placeholder="${T("An artist, an album, a song, a show")}" autocomplete="off" autocorrect="off" autocapitalize="off" spellcheck="false" value="${esc(lastQ)}"><button class="pill" data-act="searchClear" aria-label="${T("Clear, then close")}">${icon("close")}</button>`, false, "grow search-bar")}<div id="results"></div>`;
  const q = $("#q", el);
  q.addEventListener("input", () => { clearTimeout(searchT); searchT = setTimeout(() => runSearch(el, q.value), 180); });
  q.addEventListener("keydown", e => { if (e.key === "Escape") ACT.searchClose(); });
  $("#results", el).addEventListener("click", e => { if (e.target.closest("a, [data-act]") && norm(lastQ).length >= 2) remember(lastQ); });
  setTimeout(() => q.focus(), 50);
  runSearch(el, lastQ);
};
// the last few searches, offered when the field is empty
function remember(q) { const r = store.get("sq-recent", []).filter(x => norm(x) !== norm(q)); r.unshift(q.trim()); store.set("sq-recent", r.slice(0, 6)); }
// the nearest names on the shelves to a search that found none there (a letter or two off): "Did you mean", or nothing
function nearNames(n) {
  if (n.length < 4) return ""; // two or three letters are near too much to say
  const dist = (a, b) => { // edits between two strings (two letters swapped is one), given up past three
    if (Math.abs(a.length - b.length) > 3) return 9;
    const d = []; for (let i = 0; i <= a.length; i++) { d.push([i]); for (let j = 1; j <= b.length; j++) d[i].push(i ? 0 : j); }
    for (let i = 1; i <= a.length; i++) for (let j = 1; j <= b.length; j++) {
      d[i][j] = Math.min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
      if (i > 1 && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1]) d[i][j] = Math.min(d[i][j], d[i - 2][j - 2] + 1);
    }
    return d[a.length][b.length];
  };
  const room = n.length < 8 ? 1 : 2, near = [];
  const consider = (name, href, weight) => { const v = norm(name).replace(/^the /, ""), d = Math.min(dist(n, v), dist(n.replace(/^the /, ""), v)); if (d <= room) near.push([d, name, href, weight]); };
  A.artists.forEach(a => consider(a[0], artistHref(a[0]), a[2]));
  A.albums.forEach(a => consider(a[1], albumHref(a[0]), 0));
  near.sort((x, y) => x[0] - y[0] || y[3] - x[3]); // the nearest, then the artist with more on the shelves
  const picks = near.filter((x, i) => near.findIndex(y => norm(y[1]) === norm(x[1])) === i).slice(0, 6);
  return picks.length ? `<p class="none-line">${T("Did you mean")}</p><div class="gpicks none-picks">${picks.map(x => `<a class="gpick" href="${x[2]}">${esc(x[1])}</a>`).join("")}</div>` : "";
}
// a search that found nothing anywhere: the nearest names, and what search looks at
function noResults(q, n, askedQobuz, askedArchive) {
  const quips = ["Just crickets here.", T("Dead air."), T("Not even a B-side."), T("The crate's empty."), T("Four minutes, thirty-three seconds of nothing."),
    T("The needle's in the run-out groove."), T("Nobody here but the tape hiss."), "This bin's been picked clean."];
  const quip = quips[Array.from(n).reduce((s, c) => s + c.charCodeAt(0), 0) % quips.length]; // the same line for the same search
  return `<div class="no-results"><div class="kicker">Nothing for &ldquo;${esc(q)}&rdquo;</div><h2>${quip}</h2>${nearNames(n)}
    <p class="dim">Search looks at artists, albums, songs, genres and playlists in your library${askedQobuz ? `, and at ${SVC()}` : streams() ? `; ${SVC()} is asked from three letters on` : ""}${askedArchive ? T(", and the shows in your Archive collections") : ""}. Check the spelling, or try fewer words.</p></div>`;
}
function runSearch(el, q) {
  lastQ = q; const n = norm(q), box = $("#results", el);
  clearTimeout(qobuzT); clearTimeout(archT); clearTimeout(mbT);
  if (n.length < 2) { // nothing typed yet: what is playing, and the last searches, a tap away
    const t = curTrack(), recent = store.get("sq-recent", []);
    const now = t && t.artist ? [t.artist, t.album].filter(Boolean) : [];
    box.innerHTML = (now.length ? section(T("Playing now"), "", `<div class="gpicks">${now.map(x => `<button class="gpick" data-act="searchFor" data-v="${esc(x)}">${esc(x)}</button>`).join("")}</div>`) : "") +
      (recent.length ? section(T("Lately"), "", `<div class="gpicks">${recent.map(x => `<button class="gpick" data-act="searchFor" data-v="${esc(x)}">${esc(x)}</button>`).join("")}</div>`) : "");
    if (!now.length && !recent.length) box.innerHTML = `<p class="dim center squatch-note">${T("Tracks are easier to find than squatches. Try an artist, an album, a song.")}</p>`;
    return;
  }
  // the name itself first, then a word that starts so ("Low" before "Slow Pulp"), then anywhere in it
  const words = new RegExp("(^|[^a-z0-9])" + n.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  const fit = (...names) => Math.min.apply(null, names.map(x => { const v = norm(x); return v === n ? 0 : v.indexOf(n) === 0 ? 1 : words.test(v) ? 2 : v.indexOf(n) >= 0 ? 3 : 9; }));
  const artists = A.artists.map(a => [fit(a[0]), a]).filter(x => x[0] < 9).sort((x, y) => x[0] - y[0] || y[1][2] - x[1][2]).map(x => x[1]).slice(0, 24);
  const albums = A.albums.map(a => [Math.min(fit(a[1]), fit(a[2]) + 0.5), a]).filter(x => x[0] < 9).sort((x, y) => x[0] - y[0] || x[1][5] - y[1][5]).map(x => x[1]).slice(0, 40);
  const shows = A.archive.filter(x => norm([x.artist, x.venue, x.title, x.date].join(" ")).indexOf(n) >= 0).slice(0, 24);
  const genres = A.genres.filter(g => norm(g[0]).indexOf(n) >= 0);
  const lists = (A.playlists || []).filter(p => norm(p.name).indexOf(n) >= 0);
  const parts = {
    artists: artists.length ? section(T("In your library"), T("Artists"), shelf(artists.map(a => face(a[0], a[3], a[2] + (a[2] === 1 ? " album" : " albums"))))) : "",
    albums: albums.length ? section(T("In your library"), T("Albums"), `<div class="grid">${albums.map(a => albumCard(a)).join("")}</div>`) : "",
    // the service's artists and records before any songs: whole records for what you don't own, right after your own
    // (QA 2026-12-20: Mogwai's Mr. Beast showed only as songs, under twenty of the library's)
    songs: `<div id="s-qobuz"></div><div id="s-tracks"></div><div id="s-qsongs"></div>`,
    shows: (shows.length ? section(T("From the Internet Archive"), T("Live shows"), shelf(shows.map(x => archCard(x)))) : "") + `<div id="s-archive"></div>`,
    genres: genres.length ? section(T("The bins"), T("Genres"), `<div class="gpicks">${genres.map(g => `<a class="gpick" href="#/genre/${encodeURIComponent(g[0])}">${esc(g[0])} <span class="dim">${g[1]}</span></a>`).join("")}</div>`) : "",
    lists: lists.length ? section(T("Yours"), T("Playlists"), `<div class="gpicks">${lists.map(p => `<a class="gpick" href="#/playlist/${p.id}">${esc(p.name)}</a>`).join("")}</div>`) : ""
  };
  // what the page it was opened from is about comes first
  const from = A.searchFrom || "", order = /^(albums|album|genre|genres)$/.test(from) ? ["albums", "artists", "songs", "shows", "genres", "lists"]
    : /^(playlist|playlists)$/.test(from) ? ["lists", "songs", "albums", "artists", "shows", "genres"] : /^show$/.test(from) ? ["shows", "artists", "albums", "songs", "genres", "lists"]
    : ["artists", "albums", "songs", "shows", "genres", "lists"];
  // nothing on the shelves by that name: say so while the songs (and Qobuz) are asked, and if they find nothing either,
  // offer the nearest names on the shelves instead of a blank page
  const local = artists.length + albums.length + shows.length + genres.length + lists.length, asksQobuz = n.length >= 3 && streams();
  const asksArchive = n.length >= 3 && on("features", "archive");
  const tally = { found: local, waiting: 1 + 2 * asksQobuz + asksArchive, qobuz: 0 }, libSongs = new Set();
  const settle = (found, fromQobuz) => {
    if (lastQ !== q) return;
    tally.found += found; tally.waiting--; if (fromQobuz) tally.qobuz += found;
    const b = $("#s-none", el); if (!b) return;
    if (tally.found > tally.qobuz) return b.remove(); // songs on the shelves after all
    if (tally.qobuz) b.innerHTML = `<p class="none-line">Nothing in your library for &ldquo;${esc(q)}&rdquo;.</p>${nearNames(n)}`;
    else if (!tally.waiting) b.innerHTML = noResults(q, n, asksQobuz, asksArchive);
  };
  box.innerHTML = (local ? "" : `<div id="s-none"><p class="none-line">Nothing in your library by that name. Looking among the songs${asksQobuz ? `, on ${SVC()}` : ""}${asksArchive ? T(" and in the Archive") : ""}&hellip;</p></div>`)
    + order.map(k => parts[k]).join("") + `<div id="s-mb"></div>`;
  lms("", ["titles", 0, 30, "search:" + q, "tags:alJuR"]).then(r => {
    // each song once: an album with several versions in the library lists them all, and the one it plays (its own, not one
    // of its other versions) is the one shown
    const other = x => { const a = A.byId && A.byId.get(+x.album_id); return a && a[12] ? 1 : 0; }, said = new Set();
    const t = (r.titles_loop || []).slice().sort((x, y) => other(x) - other(y)).filter(x => { const k = norm(x.title) + "|" + norm(x.artist) + "|" + plain(bare(x.album || "")); return !said.has(k) && said.add(k); });
    t.forEach(x => libSongs.add(songKey(x.title, x.artist)));
    const b = $("#s-tracks", el);
    settle(lastQ === q ? t.length : 0);
    if (!b || lastQ !== q || !t.length) return;
    const songRow = x => `<div class="song" role="button" tabindex="0" data-act="playSong" data-v="${x.id}">${trackArt(x, 100) ? `<img loading="lazy" src="${esc(trackArt(x, 100))}" alt="">` : `<span class="noimg"></span>`}<span><b>${esc(x.title)}</b><em>${esc(x.artist)} &middot; ${esc(x.album)}</em></span>${trStars(x.id, x.rating)}</div>`;
    const FEW = 6; // a few, the rest a tap away: the records above and below aren't pushed off the page
    b.innerHTML = section(T("In your library"), T("Songs"), `<div class="songs">${t.slice(0, FEW).map(songRow).join("")}</div>${t.length > FEW ? `<div class="songs" hidden>${t.slice(FEW).map(songRow).join("")}</div><button class="more-story" data-act="unfold">${T("All {n} songs", { n: t.length })}</button>` : ""}`);
  }).catch(() => settle(0));
  if (asksQobuz) qobuzT = setTimeout(() => {
    const b = $("#s-qobuz", el); if (!b) return;
    b.innerHTML = section(T("Beyond your library"), `On ${SVC()}`, `<p class="dim">Asking ${SVC()}&hellip;</p>`);
    api("/api/qobuz", { action: "search", term: q, player: A.room }).then(r => {
      if (lastQ !== q) return;
      // a record of a title this search found in the library (the same title, by anyone: a stranger's single that borrowed
      // it, or the service's copy of the house's own) is not what was looked for
      const ours = new Set(albums.map(a => plain(bare(a[1])))), rel = (r.releases || []).filter(x => !ours.has(plain(bare(x.album))) && !isBanned(x.artist));
      const people = (r.artists || []).filter(x => !onShelves(x.name) && !isBanned(x.name)); // artists not in the library (those in it are above), none banned
      settle(people.length + rel.length, true);
      b.innerHTML = (people.length ? section(T("Beyond your library"), `Artists on ${SVC()}`, shelf(people.map(x => face(x.name, x.image, `on ${SVC()}`)))) : "")
        + (rel.length ? section(people.length ? "" : T("Beyond your library"), `Records on ${SVC()}`, shelf(rel.map(x => qCard({ artist: x.artist, album: x.album, cover: x.cover, i: x.i, term: q })))) : "");
    }).catch(() => { b.innerHTML = ""; settle(0, true); });
    // songs by that name on the service: the same rows and menu as an artist's best-known songs; one already in the
    // library's songs above, or banned, left out
    const sb = $("#s-qsongs", el);
    if (sb) api("/api/qobuz", { action: "songs", term: q, player: A.room }).then(r => {
      if (lastQ !== q) return;
      const k = "?" + n, songs = (r.songs || []).filter(x => !libSongs.has(songKey(x.title, x.artist)) && !isBanned(x.artist)).slice(0, 12);
      topKept.set(k, songs); settle(songs.length, true);
      sb.innerHTML = songs.length ? section(T("Beyond your library"), `Songs on ${SVC()}`, `<div class="top-songs found-songs" data-k="${esc(k)}" data-name="">${topRows(k, songs)}</div>`) : "";
    }).catch(() => { sb.innerHTML = ""; settle(0, true); });
  }, 700);
  // people and labels by name (a producer, a drummer, a label): MusicBrainz, a little after the typing stops
  // MusicBrainz busy (it often is): what it did find, and Look again
  const askMb = () => {
    const b = $("#s-mb", el); if (!b) return;
    b.innerHTML = section(T("Beyond your library"), T("People and labels"), gathering("small", T("The squatch is asking around")));
    const busy = `<p class="dim hidden-from">${T("MusicBrainz is swamped and turned the squatch away.")} <button class="look-again" data-act="mbSearchAgain">${T("Look again")}</button></p>`;
    api("/api/mb-search?q=" + encodeURIComponent(q)).then(r => {
      if (lastQ !== q || !b.isConnected) return;
      const rows = (r.people || []).map(p => { const info = A.artistInfo && A.artistInfo.get(ak(p.name)), img = p.photo || (info && info[3]) || ""; // their portrait, when the house has one; else their letter
        return `<a class="rel-name who" href="${personHref(p)}">${img ? `<img loading="lazy" src="${esc(pic(img, 160))}" alt="">` : `<i class="mono">${esc(p.name.slice(0, 1))}</i>`}<b>${esc(p.name)}${p.what ? ` <span>${esc(p.what)}</span>` : ""}</b></a>`; })
        .concat((r.labels || []).map(l => `<a class="rel-name" href="${labelHref(l.name)}">${esc(l.name)} <span>label${l.what ? " &middot; " + esc(l.what) : ""}</span></a>`));
      b.innerHTML = rows.length || r.error ? section(T("Beyond your library"), T("People and labels"), (rows.length ? `<div class="assoc">${rows.join("")}</div>` : "") + (r.error ? busy : "")) : "";
    }).catch(() => { if (b.isConnected) b.innerHTML = section(T("Beyond your library"), T("People and labels"), busy); });
  };
  A.mbAgain = askMb;
  if (mbx() && q.trim().length >= 4) mbT = setTimeout(askMb, 900);
  // the Archive collections' shows by anyone (the plugin's search: artists and venues; "Spoon 2003" narrows to a year)
  if (asksArchive) archT = setTimeout(() => {
    const b = $("#s-archive", el); if (!b) return;
    api("/api/archive/search?q=" + encodeURIComponent(q)).then(r => {
      if (lastQ !== q) return;
      const mine = new Set(shows.map(x => x.id)), more = (r.shows || []).filter(x => !mine.has(x.id)).slice(0, 40);
      settle(more.length, true);
      b.innerHTML = more.length ? section(shows.length ? "" : T("From the Internet Archive"), `${T("Live on the Archive")} <span class="count-inline">${more.length}</span>`, shelf(more.map(x => archCard(x)))) : "";
    }).catch(() => settle(0, true));
  }, 700);
}

/* ───────────────────────── playing ───────────────────────── */
function curTrack() { const st = A.st; if (!st) return null; return asTurntable((st.playlist_loop || [])[0] || st.remoteMeta || null); }
// a room playing the turntable's live stream: shown as the record it is (its cover, the song, the record), marked as vinyl
function asTurntable(t) {
  if (!t || !(/\/turntable\.(flac|mp3)/.test(t.url || "") || t.title === "The turntable")) return t;
  const tt = A.tt || {}, r = tt.record || {}, song = tt.song || {};
  return Object.assign({}, t, { title: song.title || (r.title ? T("On the turntable") : T("The turntable")), artist: r.artist || song.artist || "", album: r.title || "",
    year: r.year || "", artwork_url: r.image || "", turntable: true, href: r.href || "", pos: song.pos || "" });
}
function trackArt(t, s) { if (!t) return ""; if (t.artwork_url) return pic(t.artwork_url); return t.coverid && String(t.coverid).charAt(0) !== "-" ? cover(t.coverid, s) : t.artwork_track_id ? cover(t.artwork_track_id, s) : ""; }
function send(cmd, words) {
  return lms(A.room, cmd).then(r => { if (words) toast(words); setTimeout(poll, 250); return r; }).catch(noAnswer);
}
// music sent next (queue_mgr.add_next): an album after the album playing, a song after the song playing, each after
// what was sent next before; said as where it went
function nextWords(title, r) { return r && r.after ? T("{title} plays after “{after}”", { title: title, after: r.after }) : T("{title} plays next", { title: title }); }
function queueNext(body, title) {
  return inOrder().then(() => api("/api/queue-next", Object.assign({ player: A.room }, body))).then(r => { if (r.error) return toast(r.error); toast(nextWords(title, r)); setTimeout(poll, 250); return r; }).catch(noAnswer);
}
// music sent to the end of the queue: the end of what you chose, before the radio's picks yet to play (queue_mgr.add_next "end")
function queueEnd(body, title) {
  return api("/api/queue-next", Object.assign({ player: A.room, unit: "end" }, body)).then(r => { if (r.error) return toast(r.error); toast(`${title} is queued`); setTimeout(poll, 250); return r; }).catch(noAnswer);
}
function inOrder() { return A.st && +A.st["playlist shuffle"] ? lms(A.room, ["playlist", "shuffle", 0]) : Promise.resolve(); }
// a song's own rows in a queue menu (a station of its artist, Squatchblock, less or more often): in the same sheet as
// moving it, not behind a More that opened a second one (Chad, 2026-12-20: "why the extra click?")
// the queue's menus: the artist and album as links in the header, the queue's own moves in one row, and How often as
// one grid (a song, its album, its artist: less, more, Squatchblock), what's set already lit (Chad, 2026-12-22)
function qMenuHead(title, artist, album, albumId, tail) {
  const who = splitArtist(artist || ""), link = (href, words) => `<a class="q-link" href="${href}" data-act="closeSheet">${esc(words)}</a>`;
  return `<h3>${esc(title || "")}</h3><div class="dim">${[artist ? link(artistHref(who), artist) : "", album ? link(+albumId > 0 ? albumHref(albumId) : awayHref(who, album), album) : ""].concat(tail || []).filter(Boolean).join(" &middot; ")}</div>`; // an album not in the library: its page from the service
}
const qTopRow = btns => (btns = btns.filter(Boolean)).length ? `<div class="q-top">${btns.join("")}</div>` : "";
const qTopBtn = (act, val, ic, words) => `<button class="btn ghost" data-act="${act}" data-v="${esc(String(val))}">${icon(ic)}<span>${words}</span></button>`;
const qStation = artist => on("features", "stations") && splitArtist(artist || "") ? `<button class="btn ghost" data-act="seedSheet" data-v="${esc(splitArtist(artist))}">${icon("radio_plus")} ${T("A station")} <span class="dim">(${esc(splitArtist(artist))})</span></button>` : "";
function tasteGrid(artist, title, album) {
  const first = splitArtist(artist || ""); if (!first) return "";
  const cols = [["track", title, T("Song")], ["album", album, T("Album")], ["artist", "", T("Artist")]].filter(c => c[0] === "artist" || c[1]);
  const rows = (apOn() ? [["less", "down", T("Less")], ["more", "up", T("More")]] : []).concat([["block", "ban", "Squatchblock"]]);
  const cell = (c, r) => `<button data-act="taste" data-v="${r[0]}" data-kind="${c[0]}" data-artist="${esc(c[0] === "artist" ? first : artist)}" data-title="${esc(c[1])}" aria-label="${esc(r[2] + ": " + c[2])}">${icon(r[1])}</button>`;
  return `${apOn() ? `<div class="q-k">${T("How often")}</div>` : ""}<div class="q-taste" data-taste="${esc(JSON.stringify([artist || "", title || "", album || ""]))}" style="grid-template-columns:auto repeat(${cols.length},1fr)">
    <span></span>${cols.map(c => `<span class="h">${c[2]}</span>`).join("")}${rows.map(r => `<span class="l">${r[2]}</span>${cols.map(c => cell(c, r)).join("")}`).join("")}</div>
    <p class="q-note">${T("Squatchblocked music leaves the queue, and nothing plays it again. Undo in Settings.")}</p>`;
}
// what's set already, lit (a lit one taps back to as before)
function tasteFill() {
  const g = $("#sheet [data-taste]"); if (!g) return;
  const [artist, title, album] = JSON.parse(g.dataset.taste);
  api(`/api/taste?artist=${encodeURIComponent(artist)}&title=${encodeURIComponent(title)}&album=${encodeURIComponent(album)}`).then(r => {
    if (!g.isConnected) return;
    Object.keys(r).forEach(kd => { const x = r[kd]; g.querySelectorAll(`[data-kind="${kd}"]`).forEach(b => { b.dataset.key = x.key; b.classList.toggle("on", (b.dataset.v === "block" && x.ban) || b.dataset.v === x.lean); }); });
  }).catch(() => {});
}
// an empty queue: a sasquatch's footprints walking across, one after another, left and right (Chad, 2026-12-20)
const FOOT = `<svg class="sq-foot" viewBox="0 0 24 44" aria-hidden="true"><path d="M12.5 15c5.6 0 7.8 7.4 7 15.2-.7 7.6-3.9 12.3-8.3 12.3-4.5 0-6.6-5-6.4-11.4.2-8.2 2.2-16.1 7.7-16.1z"/><circle cx="4.6" cy="11.6" r="2.1"/><circle cx="8.4" cy="7.9" r="2.4"/><circle cx="13" cy="6.6" r="2.7"/><circle cx="17.6" cy="8.2" r="2.3"/><circle cx="20.8" cy="11.8" r="1.9"/></svg>`;
function squatchTrail() { return `<div class="sq-trail" aria-hidden="true">${[0, 1, 2, 3, 4, 5].map(i => `<span class="sq-step ${i % 2 ? "r" : "l"}" style="animation-delay:${(i * 0.45).toFixed(2)}s">${FOOT}</span>`).join("")}</div>`; }
const MORE_TABS = ["vinyl", "record", "genres", "genre", "playlists", "playlist", "stations", "archive", "show", "spoken", "podcast", "history", "radio", "settings"]; // on a phone, behind More
const ACT = {
  albumRgPick: v => {
    const a = A.byId.get(+v); if (!a) return;
    profile(a[2]).then(p => {
      const rgs = (p.rgs || []).slice().sort((x, y) => String(x.date || "9").localeCompare(String(y.date || "9"))), now = rgOf(a[1], p.rgs, a[3]), picked = p.rg_picks && p.rg_picks[plain(a[1])] != null;
      const what = r => [String(r.date || "").slice(0, 4), [r.type].concat(r.extra || []).filter(Boolean).join(", ")].filter(Boolean).map(esc).join(" &middot; ");
      openSheet(`<div class="kicker">${T("Which record is it on MusicBrainz?")}</div><h3>${esc(a[1])}</h3><div class="dim">${T("Its release year, type and credits come from the one you choose.")}</div>
        <div class="pick-list">${rgs.map(r => `<button class="pick-row ${now && now.id === r.id ? "on" : ""}" data-act="albumRg" data-v="${a[0]}" data-what="rg" data-rg="${esc(r.id)}"><span><b>${esc(r.title)}</b><em>${what(r)}</em></span></button>`).join("") || `<p class="dim">${T("MusicBrainz lists no records of theirs yet.")}</p>`}</div>
        <div class="acts col"><button class="btn ghost" data-act="albumRg" data-v="${a[0]}" data-what="none">${T("MusicBrainz doesn't have it")}</button>${picked ? `<button class="btn ghost" data-act="albumRg" data-v="${a[0]}" data-what="forget">${T("Let it match again")}</button>` : ""}</div>`);
    }).catch(() => toast(T("The server didn't answer")));
  },
  albumRg: (v, t) => {
    closeSheet();
    const a = A.byId.get(+v);
    api("/api/album-rg", { album: +v, what: t.dataset.what, rg: t.dataset.rg || "" }).then(r => {
      if (r.error) return toast(r.error);
      if (a) A.profiles.delete(norm(a[2])); creditCache.delete(String(v));
      return loadLibrary().then(() => { // the album's page, and every page with its year or kind, drawn again
        Array.from(A.views.keys()).forEach(h => { const view = A.views.get(h); if (view !== current) { view.el.remove(); A.views.delete(h); } });
        if (current && current.kind === "album") ((magOn() && MAG.album) || VIEWS.album)(current.el, v);
        toast({ rg: T("That record it is"), none: T("Not on MusicBrainz, then"), forget: T("Matched automatically again") }[t.dataset.what]);
      });
    }).catch(() => toast(T("The server didn't answer")));
  },
  vinylPick: v => {
    const r = (A.physical || []).find(x => String(x[0]) === String(v)); if (!r) return;
    const list = albumsBy(r[2]);
    openSheet(`<div class="kicker">${T("The digital album is…")}</div><h3>${esc(r[1])}</h3><div class="dim">${esc(r[2])}</div>
      <div class="pick-list">${list.map(a => `<button class="pick-row ${a[0] === r[8] ? "on" : ""}" data-act="vinylLink" data-v="${r[0]}" data-what="album" data-album="${a[0]}">${a[4] ? `<img src="${cover(a[4], 120)}" alt="">` : `<span class="noart sq">${icon("squatch")}</span>`}<span><b>${esc(a[1])}</b><em>${[a[3] || "", cap(sourceWords(a[9]))].filter(Boolean).map(esc).join(" &middot; ")}</em></span></button>`).join("")}</div>
      <div class="acts col"><button class="btn ghost" data-act="vinylLink" data-v="${r[0]}" data-what="none">${T("No digital copy")}</button></div>`);
  },
  vinylLink: (v, t) => {
    closeSheet();
    api("/api/vinyl-link", { record: v, what: t.dataset.what, album: +t.dataset.album || 0 }).then(r => {
      if (r.error) return toast(r.error);
      return loadPhysical().then(() => { // the record page, and every page that shows the pair, drawn again
        Array.from(A.views.keys()).forEach(h => { const view = A.views.get(h); if (view !== current) { view.el.remove(); A.views.delete(h); } });
        if (current && current.kind === "record") VIEWS.record(current.el, v);
        toast({ album: T("Linked"), none: T("No digital copy, then"), forget: T("Matched automatically again") }[t.dataset.what]);
      });
    }).catch(() => toast(T("The server didn't answer")));
  },
  spokenPlay: v => {
    if (!A.room) return toast(T("Choose a room first"));
    api("/api/spoken-play", { uri: v, player: A.room }).then(r => { if (r.error) return toast(r.error); toast(T("Spinning it in {room}", { room: roomName(A.room) })); setTimeout(poll, 800); })
      .catch(noAnswer);
  },
  spokenMore: (v, t) => spokenEpisodes(t.closest(".view")),
  spokenMark: (v, t) => {
    const played = t.dataset.played === "1";
    api("/api/spoken-mark", { uri: v, played }).then(r => {
      if (r.error) return toast(r.error);
      const row = t.closest(".sp-ep"); if (row) row.classList.toggle("done", played);
      t.dataset.played = played ? "0" : "1"; t.setAttribute("aria-label", played ? T("Mark as not heard") : T("Mark as heard"));
      toast(played ? T("Marked as heard") : T("Marked as not heard"));
    }).catch(noAnswer);
  },
  back: () => back(),
  playAlbum: v => { const a = A.byId.get(+v); if (+v < 0) return a && ACT.awayChip(JSON.stringify([a[2], a[1], a[4] || ""])); inOrder().then(() => send(["playlistcontrol", "cmd:load", "album_id:" + v], `Spinning ${a ? a[1] : T("the album")} in ${roomName(A.room)}`)); },
  nextAlbum: v => { const a = A.byId.get(+v); queueNext({ cmd: ["playlistcontrol", "cmd:add", "album_id:" + v], unit: "album" }, a ? a[1] : T("The album")); },
  queueAlbum: v => { const a = A.byId.get(+v); if (+v < 0) return toast(T("Still joining your library: a moment")); queueEnd({ cmd: ["playlistcontrol", "cmd:add", "album_id:" + v] }, a ? a[1] : T("The album")); },
  playTrack: v => { const p = v.split(":"); inOrder().then(() => send(["playlistcontrol", "cmd:load", "album_id:" + p[0], "play_index:" + p[1]])); },
  playSong: v => send(["playlistcontrol", "cmd:load", "track_id:" + v], T("Playing")),
  // a connection's songs, in order: each found on its album by title (by its number when the title differs; a
  // producer's record from its first song)
  playConnection: v => Promise.all(JSON.parse(v).map(x => lms("", ["titles", 0, 200, "album_id:" + x[0], "tags:t"]).then(r => {
    const t = r.titles_loop || [];
    const hit = t.filter(s => x[2] && norm(s.title) === norm(x[2]))[0] || t.filter(s => +s.tracknum === (x[1] || 1))[0] || t[0];
    return hit && hit.id;
  }).catch(() => null))).then(ids => { ids = ids.filter(Boolean); if (ids.length) inOrder().then(() => send(["playlistcontrol", "cmd:load", "track_id:" + ids.join(",")], `Playing ${ids.length > 1 ? T("the connection") : "it"} in ${roomName(A.room)}`)); else toast(T("Those songs aren't in your library anymore")); }),
  shuffleArtist: v => {
    const info = A.artistInfo.get(ak(v)); if (!info) return;
    send(["playlistcontrol", "cmd:load", "artist_id:" + info[1]]).then(() => send(["playlist", "shuffle", 1], `Shuffling ${info[0]} in ${roomName(A.room)}`));
  },
  spinRandom: () => { const list = A.albums.filter(a => a[0] > 0 && a[4]); if (list.length) ACT.playAlbum(String(list[Math.floor(Math.random() * list.length)][0])); },
  spinRecordOf: v => { const list = albumsBy(v).filter(a => a[0] > 0); if (list.length) ACT.playAlbum(String(list[Math.floor(Math.random() * list.length)][0])); },
  shuffleGenre: v => { const fam = GENRE_FAMILIES.some(f => f[0] === v) ? familyOf(v) : [v], list = A.albums.filter(a => (a[8] || []).some(x => fam.indexOf(x) >= 0)); if (list.length) ACT.playAlbum(list[Math.floor(Math.random() * list.length)][0]); },
  pickArtist: () => { // a lead story about someone on the shelves, drawn at random; nothing is played
    const withPhoto = A.artists.filter(a => a[3] && norm(a[0]) !== norm(A.heroPick || nowArtist())), pool = withPhoto.length ? withPhoto : A.artists;
    A.heroPick = pool[Math.floor(Math.random() * pool.length)][0]; A.heroAlbum = null;
    if (current && current.kind === "discover") { drawDiscover(current.el); main().scrollTop = 0; }
  },
  coverGo: v => { A.coverHold = Date.now() + 20000; coverGo(v); },
  heroBack: () => { A.heroPick = null; A.heroAlbum = null; if (current && current.kind === "discover") drawDiscover(current.el); },
  surprise: () => { // a record drawn at random leads Discover (another a tap away); opening or playing it is up to you
    const list = A.albums.filter(a => a[4] && a[0] !== A.heroAlbum);
    A.heroAlbum = list[Math.floor(Math.random() * list.length)][0]; A.heroPick = null;
    if (current && current.kind === "discover") { drawDiscover(current.el); main().scrollTop = 0; } else location.hash = "#/";
  },
  sortAlbums: v => { store.set("sq-sort", v); VIEWS.albums(current.el); },
  albPage: v => { A.albPage = +v; A.albPageTop = true; VIEWS.albums(current.el); }, // the wall's pages of Albums
  albLetter: v => { // the wall's letter rail: the page where that letter starts, at its heading
    const list = A.digShown || [], i = list.findIndex(a => azLetter(a[2]) === v); if (i < 0) return;
    A.albPage = Math.floor(i / WALL_PAGE); VIEWS.albums(current.el); main().scrollTop = 0;
  },

  letter: v => {
    const h = current && current.el.querySelector(`.az-h[data-l="${v}"]`);
    if (h) { const g = h.nextElementSibling, more = g && g.nextElementSibling; if (more && more.classList.contains("lz-more") && g.children.length === 0) lazyFill(more); h.scrollIntoView({ block: "start" }); return; } // its shelf built first; clear of the page's bar (its scroll-margin, app.css)
    const t = document.getElementById("L-" + v); if (t) main().scrollTop = t.offsetTop - 20;
  },
  azPick: () => { // on a phone, where the letters don't stand beside the page: the letters to choose from
    const ls = current ? Array.from(current.el.querySelectorAll(".az-h")).map(h => h.dataset.l) : [];
    openSheet(`<div class="kicker">${T("Jump to a letter")}</div><div class="az-pick">${ls.map(L => `<button data-act="azGo" data-v="${L}">${L}</button>`).join("")}</div>`);
  },
  azGo: v => { closeSheet(); setTimeout(() => ACT.letter(v), 60); },
  story: (v, t) => {
    const box = t.nextElementSibling; t.disabled = true; t.textContent = T("Fetching the story…");
    api("/api/story?name=" + encodeURIComponent(v)).then(r => { t.remove(); box.innerHTML = storyFull(r, v); })
      .catch(() => { t.remove(); box.innerHTML = missingNote("failed", "story", v); });
  },
  lookAgain: (v, t) => { // past what was kept: a failed or empty lookup asked again now
    const at = v.indexOf(":"), kind = v.slice(0, at), what = v.slice(at + 1), box = t.closest(".piece-gone"), page = t.closest(".view") || (current && current.el);
    t.disabled = true; t.textContent = "Looking\u2026";
    const done = r => {
      if (kind === "story") { const full = box.parentNode; full.innerHTML = storyFull(r, what); }
      else if (page && page.paintReview) page.paintReview(r);
      if (!(r.review || r.story)) toast(r.why === "failed" ? T("Still couldn't reach it") : T("Still nothing"));
    };
    api(kind === "review" ? "/api/review?again=1&id=" + encodeURIComponent(what) : "/api/story?again=1&name=" + encodeURIComponent(what))
      .then(done).catch(() => done({ why: "failed" }));
  },
  radioAnswer: v => { closeSheet(); api("/api/settings", { radio_answer: v }).then(r => { A.cfg = r; A.radio = {}; readRadio(A.room).then(paintRadio).catch(() => {});
    toast(v === "off" ? T("The music stops at the end of the queue") : v === "albums" ? T("Squatchmix albums in every room") : T("Squatchmix in every room")); }).catch(noAnswer); },
  rpMore: (v, t) => { const box = t.nextElementSibling, open = box.hidden; box.hidden = !open; t.setAttribute("aria-expanded", open ? "true" : "false"); t.lastElementChild.outerHTML = icon(open ? "up" : "down"); }, // folds back the way it opened
  unfold: (v, t) => { t.previousElementSibling.hidden = false; t.remove(); },
  unfoldAbout: (v, t) => { const head = t.parentNode.querySelector(".fp-about-head"), rest = t.previousElementSibling; if (head && rest.firstElementChild && rest.firstElementChild.textContent.indexOf(head.textContent.replace(/…$/, "").slice(0, 40)) === 0) head.remove(); rest.hidden = false; t.remove(); }, // the cut paragraph whole in its place
  qobuzSheet: v => openQobuz(JSON.parse(v)),
  qobuz: (v, t) => {
    const r = JSON.parse(t.closest("[data-r]").dataset.r), action = v;
    closeSheet();
    const body = Object.assign(r.term ? { action, term: r.term, index: r.i, player: A.room } : { action: "a" + action, term: r.page || r.artist, index: r.i, album: r.album, player: A.room }, { cover: r.cover || "", year: r.year || 0 },
      action === "keep" && !(current && current.kind === "search") ? foundVia(A.sheetShelf || "") : {});
    toast({ play: T("Starting it…"), queue: T("Queueing it…"), keep: T("Adding it to the library…") }[action]);
    api("/api/qobuz", body).then(o => {
      if (o.error) return toast(o.error);
      toast({ playing: `Spinning ${o.album} in ${roomName(A.room)}`, queued: `${o.album} is queued`, added: `${o.album} is in your library`, already: `${o.album} is in the library already` }[o.result] || T("Done"));
      if (o.result === "added") freshShelves();
      setTimeout(poll, 400);
    }).catch(() => toast(`${SVC()} didn't answer`));
  },
  sheetX: () => A.ask ? ACT.askCancel() : closeSheet(), // every sheet's ✕ (an ask's is its Cancel)
  closeSheet: (v, t) => { closeSheet(); const h = t && t.getAttribute("href"); if (h && h.charAt(0) === "#") location.hash = h; }, // a link in a sheet still goes where it says
  heart: (v, t) => { const m = markAt(t); setMark(m[0], m[1], { heart: !markOf(m[0], m[1])[0] }); },
  rate: (v, t) => { const m = markAt(t), was = markOf(m[0], m[1])[1]; const now = +v === was ? 0 : +v; setMark(m[0], m[1], { rating: now }); if (now) squatchHop(m[0] + "|" + m[1], now); }, // the same star again clears it
  // your own labels for an album (#roadtrip, #sunday), to find them again on the Albums page; the genres are the pencil's
  addTag: (v, t) => {
    const m = markAt(t), have = markOf(m[0], m[1])[2], a = A.albums.find(x => albumKey(x) === m[1]);
    const used = {}; Object.keys(A.marks.album).forEach(k => A.marks.album[k][2].forEach(g => { used[g] = (used[g] || 0) + 1; }));
    const offer = Object.keys(used).filter(g => have.indexOf(g) < 0).sort((x, y) => used[y] - used[x]).slice(0, 24);
    A.tagFor = m;
    openSheet(`<div class="kicker">${T("Your tags")}</div><h3>${esc(a ? a[1] : T("This album"))}</h3>
      <p class="plan-note">${T("A tag is your own label (#roadtrip, #sunday morning). Tap one on an album to see every album with it. Tags stay in Soundsquatch. To change genres, use the pencil beside them.")}</p>
      <div class="seed-add"><input id="tag-new" type="text" maxlength="40" placeholder="${T("New tag")}" autocomplete="off" autocorrect="off" autocapitalize="off" spellcheck="false"><button class="btn ghost" data-act="tagAdd">${T("Add")}</button></div>
      ${offer.length ? `<div class="gpicks">${offer.map(g => `<button class="gpick" data-act="tagAdd" data-v="${esc(g)}">#${esc(g)}</button>`).join("")}</div>` : ""}
      <div class="acts col"><button class="btn ghost" data-act="closeSheet">${T("Done")}</button></div>`);
    const box = $("#tag-new"); box.addEventListener("keydown", e => { if (e.key === "Enter") ACT.tagAdd(); }); setTimeout(() => box.focus(), 250);
  },
  tagAdd: v => {
    const m = A.tagFor, name = String(v || $("#tag-new").value).trim().replace(/^#/, ""); if (!m || !name) return;
    const have = markOf(m[0], m[1])[2];
    if (have.indexOf(name) < 0) setMark(m[0], m[1], { tags: have.concat([name]) });
    closeSheet(); toast(`Tagged #${name}`);
  },
  untag: (v, t) => { const m = markAt(t); setMark(m[0], m[1], { tags: markOf(m[0], m[1])[2].filter(x => x !== v) }); },
  tagFilter: v => { // Discover's "All of them": the Albums page dug to that
    const map = { "@top": ["marks", "top"], "@rated": ["marks", "rated"], "@archive": ["source", "archive"], "@vinyl": ["source", "shelf"], "@versions": ["copies", "versions"] };
    digSet("albums", map[v] ? { [map[v][0]]: [map[v][1]] } : {}); closeSheet();
    const view = A.views.get("#/albums"); if (view) { A.views.delete("#/albums"); view.el.remove(); if (current === view) current = null; }
    if (location.hash === "#/albums") route(); else location.hash = "#/albums";
  },
  volEach: () => volEachSheet(),
  histDays: v => { store.set("sq-hist-days", +v); VIEWS.history(current.el); },
  plugPlay: v => { const x = JSON.parse(v); inOrder().then(() => send([x.tag, "playlist", "play", "item_id:" + x.id], `Spinning ${x.name} in ${roomName(A.room)}`)); },
  listenLater: v => {
    const a = A.byId.get(+v);
    if (!a) return;
    lms("", ["listenlater", "add", "source:library", "albumid:" + a[0], "artist:" + a[2], "album:" + a[1]].concat(a[3] ? ["year:" + a[3]] : []))
      .then(() => { plugRefresh("listenlater"); toast(T("{album} saved to Listen later", { album: a[1] })); }).catch(() => toast(T("Listen Later didn't answer")));
  },
  awayAct: (v, t) => {
    const r = current && current.el.away; if (!r || !(r.term || r.qid)) return;
    if (!r.term && (v === "next" || v === "keep")) return toast(v === "keep" ? T("Spin it, then add it to the library from Now Playing") : `${SVC()} only lets this edition be spun or queued`);
    const words = { play: `Spinning ${r.album} in ${roomName(A.room)}`, next: `${r.album} plays next`, queue: `${r.album} is queued`, keep: T("Adding it to the library…") }[v];
    const call = v === "next" ? api("/api/away-play", { term: r.term, index: r.i, qid: r.qid || "", how: "next", player: A.room }) : api("/api/qobuz", { action: v, term: r.term || "", index: r.i, qid: r.qid || "", album: r.album, artist: r.artist, player: A.room, cover: r.cover || "", via: v === "keep" ? foundVia().via : "", place: v === "keep" ? foundVia().place : "", year: r.year || 0 });
    toast(words);
    inOrder().then(() => call).then(o => {
      if (o.error) return toast(o.error);
      if (v === "next") toast(nextWords(r.album, o));
      if (v === "keep") { r.kept = true; toast(o.result === "already" ? `${r.album} is in the library already` : `${r.album} is in your library`); freshShelves(); }
      setTimeout(poll, 800);
    }).catch(() => toast(T("The server didn't answer")));
  },
  awayTrack: v => { const r = current && current.el.away; if (!r) return; inOrder().then(() => api("/api/away-play", { term: r.term, index: r.i, qid: r.qid || "", track: +v, how: "play", player: A.room })).then(() => { toast(`Playing in ${roomName(A.room)}`); setTimeout(poll, 800); }).catch(() => toast(T("The server didn't answer"))); },
  // a song off the shelves: what a song on them can do (by its address, which the service gives with the album's songs)
  awayTrackMenu: v => {
    const r = current && current.el.away, s = r && r.tracks[+v]; if (!s) return;
    const b = (act, val, ic, words, ghost) => `<button class="btn${ghost ? " ghost" : ""}" data-act="${act}" data-v="${val}">${icon(ic)} ${words}</button>`;
    openSheet(`<div data-away-track="${+v}"><div class="kicker">${esc(r.artist)}</div><h3>${esc(s.title)}</h3><div class="dim">${esc(r.album)}</div>
      <div class="acts col">${b("awayTrackDo", "play", "play", T("Spin from here"))}${s.url ? b("awayTrackDo", "next", "next_up", T("Spin next"), 1) + b("awayTrackDo", "queue", "queue", T("End of the queue"), 1) + b("awayTrackDo", "playlist", "list", T("Add to a playlist"), 1) : ""}
      <button class="btn ghost" data-act="banDo" data-v="track" data-artist="${esc(r.artist)}" data-title="${esc(s.title)}">${icon("ban")} ${T("Squatchblock this track")}</button></div></div>`);
  },
  awayTrackDo: (v, t) => {
    const r = current && current.el.away, s = r && r.tracks[+t.closest("[data-away-track]").dataset.awayTrack]; if (!s) return;
    if (v === "playlist") { A.plUrls = [s.url]; return openPlaylistPicker("urls"); }
    closeSheet();
    if (v === "play") return ACT.awayTrack(String(s.k));
    inOrder().then(() => api("/api/away-queue", { urls: [s.url], how: v, player: A.room })).then(o => {
      if (o.error) return toast(o.error);
      toast(v === "next" ? nextWords(s.title, o) : `${s.title} is queued`); setTimeout(poll, 800);
    }).catch(() => toast(T("The server didn't answer")));
  },
  // an artist's best-known song, spun now: a taste of someone new without opening their page
  albumEdit: v => albumEditSheet(v),
  fixSpell: (v, t) => {
    const x = JSON.parse(v);
    if (x.ids.length) fixNow(t, x.ids.map(id => ({ id, fields: { artist: x.name } })), T("Spelled “{name}”", { name: x.name }));
    else { const row = t.closest(".hrow"); if (row) row.remove(); }
    (x.streamed || []).forEach(n => api("/api/name-overlay", { name: n, as: x.name }).then(r => { if (r.error) toast(r.error); }).catch(() => toast(T("The server didn't take it"))));
  },
  storyPick: (v, t) => { // the house's one of the name: the others gone at once, the choice kept behind it
    const box = t.closest(".story-box"), name = box.dataset.name, r = storyKept.get(norm(name));
    if (!r) return;
    r.pick = +v; box.innerHTML = storyHTML(r, name);
    api("/api/story-pick", { name, part: r.parts[+v] }).then(x => { if (x.error) toast(x.error); }).catch(() => toast(T("The server didn't take it")));
  },
  storyAgain: () => { // from the who sheet: every artist of the name's story shown again, to choose from
    const name = A.whoFor, r = storyKept.get(norm(name)), box = document.querySelector(`.story-box[data-name="${CSS.escape(name)}"]`) || $(".view:not([hidden]) .story-box");
    closeSheet();
    if (!r) return;
    r.pick = null; if (box) box.innerHTML = storyHTML(r, box.dataset.name);
    api("/api/story-pick", { name: box ? box.dataset.name : name, undo: true }).catch(() => toast(T("The server didn't take it")));
  },
  overlayUndo: (v, t) => { const row = t.closest(".hrow"); if (row) row.remove(); api("/api/name-overlay", { undo: v }).catch(() => toast(T("The server didn't take it"))); },
  fixPieces: (v, t) => {
    const p = JSON.parse(v), total = Math.max(p.discs.length, ...p.discs.map(d => d.disc));
    ask({ kicker: T("Make it one album"), title: esc(p.artist), fields: [{ label: T("Title"), value: p.title, max: 200 }], ok: T("Next") })
      .then(v2 => { if (v2) fixNow(t, p.discs.map(d => ({ id: d.id, fields: { album: v2[0], disc: `${d.disc}/${total}` } })), `${p.artist} — ${v2[0]}`); });
  },
  fixFileTitles: (v, t) => {
    const row = t.closest(".fn-album"), edits = Array.from(row.querySelectorAll("input[data-id]")).map(i => ({ id: +i.dataset.id, title: i.value.trim() })).filter(e => e.title);
    if (!edits.length) return;
    t.disabled = true;
    api("/api/track-titles", { edits }).then(r => {
      if (r.error) { t.disabled = false; return toast(r.error); }
      if (!r.done) { t.disabled = false; return toast((r.problems || [])[0] || T("Couldn't do that")); }
      row.remove(); toast(T("{n} titles written: Lyrion is looking again", { n: r.done }));
    }).catch(() => { t.disabled = false; toast(T("The server didn't take it")); });
  },
  fixYear: (v, t) => { const x = JSON.parse(v), a = A.byId.get(x.id); fixNow(t, [{ id: x.id, fields: { year: String(x.year) } }], `${a ? a[2] + " — " + a[1] : ""}: ${x.year}`); },
  fixYears: (v, t) => {
    const x = JSON.parse(v);
    if (x.ids.length) fixNow(t, x.ids.map(id => ({ id, fields: { year: String(x.year) } })), T("The year {year}", { year: x.year }));
    else { const row = t.closest(".hrow"); if (row) row.remove(); }
    if (x.keys.length) api("/api/year-overlay", { keys: x.keys, year: x.year }).then(r => { if (r.error) toast(r.error); }).catch(() => toast(T("The server didn't take it")));
  },
  fixYearsMb: (v, t) => { // every album MusicBrainz dates: its year in the files, their rows gone at once, one edit to put back
    const xs = JSON.parse(v), sec = t.closest(".sec");
    xs.forEach(([id]) => { const row = sec && sec.querySelector(`.hrow[data-id="${id}"]`); if (row) row.remove(); });
    t.remove();
    if (sec && !sec.querySelector(".hrow")) sec.remove();
    api("/api/album-edit", { edits: xs.map(([id, y]) => ({ id, fields: { year: String(y) } })), label: T("MusicBrainz's dates: {n} albums", { n: xs.length }), background: true })
      .then(r => { if (r.error) toast(r.error); }).catch(() => toast(T("The server didn't take it")));
  },
  yearOverlayUndo: (v, t) => { const row = t.closest(".hrow"); if (row) row.remove(); api("/api/year-overlay", { undo: v }).catch(() => toast(T("The server didn't take it"))); },
  fixUndo: (v, t) => { const row = t && t.closest(".hrow"); if (row) row.remove(); api("/api/album-edit", { undo: +v }).then(r => { if (r.error) return toast(r.error); toast(T("Put back: Lyrion is looking again")); }).catch(() => toast(T("The server didn't take it"))); },
  regenre: v => api("/api/regenre", { what: v }).then(r => {
    if (r.error) return toast(r.error);
    if (v === "use") toast(T("{n} albums' genres changed", { n: r.used }));
    const el = current && current.kind === "fixes" ? current.el : null, box = el && $(".regenre", el);
    if (box) api("/api/regenre", { what: "list", n: 0 }).then(x => { box.innerHTML = regenreHtml(x.state || {}); if ((x.state || {}).busy) regenrePoll(el); });
  }),
  regenreList: () => api("/api/regenre", { what: "list" }).then(r => {
    const box = $(".regenre-list"); if (!box) return;
    box.innerHTML = `<div class="hist">${(r.diffs || []).map(d => `<div class="hrow fix"><span class="hw"><b>${esc(d[2])}</b><em>${esc(d[1])}</em></span><span class="ho">${esc(d[3].join(", ") || "—")} &rarr; ${esc(d[4].join(", "))}</span></div>`).join("")}</div>`;
  }),
  notForMe: v => { // gone from every Beyond shelf showing, at once; Squatchmix plays them less (undone in Settings)
    api("/api/lean", { kind: "artist", artist: v, way: "less" }).then(r => {
      if (r.error) return toast(r.error);
      document.querySelectorAll(".face-no").forEach(b => { if (b.dataset.v === v) { const f = b.closest(".face"); if (f) f.remove(); } });
      if (A.home && A.home.beyond) A.home.beyond = A.home.beyond.filter(b => b.name !== v);
      toast(T("No more {name} in suggestions, and less in Squatchmix: undo it in Settings", { name: v }));
    }).catch(() => toast(T("The server didn't take it")));
  },
  spinBest: (v, t, e) => {
    if (e && e.preventDefault) { e.preventDefault(); e.stopPropagation(); }
    toast(T("Finding {name}'s best-known song…", { name: v }));
    api("/api/top-songs?" + new URLSearchParams({ name: v, player: A.room || "" })).then(r => {
      const s = (r.songs || [])[0]; if (!s) return toast(`${SVC()} has no songs of theirs to spin`);
      topKept.set(norm(v), r.songs);
      return inOrder().then(() => api("/api/away-queue", { urls: [s.url], how: "play", player: A.room })).then(o => { if (o.error) return toast(o.error); toast(T("Spinning {title} by {name} in {room}", { title: s.title, name: v, room: roomName(A.room) })); setTimeout(poll, 800); });
    }).catch(() => toast(T("The server didn't answer")));
  },
  // a person's trail: the best-known songs of every band they were in, in turn
  playTrail: v => {
    const p = JSON.parse(v); toast(`Following ${p.name}'s trail…`);
    api("/api/trail?" + new URLSearchParams({ mbid: p.mbid, name: p.name, player: A.room || "" })).then(r => {
      if (!(r.songs || []).length) return toast(`${SVC()} has none of their bands' songs`);
      return inOrder().then(() => api("/api/away-queue", { urls: r.songs.map(s => s.url), how: "play", player: A.room })).then(o => { if (o.error) return toast(o.error); toast(`${nn(r.songs.length, "song")} from ${r.bands.join(", ")}`); setTimeout(poll, 800); });
    }).catch(() => toast(T("The server didn't answer")));
  },
  trailStation: v => {
    const p = JSON.parse(v), seeds = p.bands.filter(Boolean); if (!seeds.length) return;
    api("/api/station-edit", { what: "new", name: `${p.name}'s trail`.slice(0, 60), blurb: T("Every band they were in") }).then(r => {
      if (r.error) return toast(r.error);
      return seeds.reduce((go, b) => go.then(() => api("/api/station-edit", { what: "add", key: r.key, artist: b })), Promise.resolve()).then(() => { loadStations().then(() => { redrawDiscover(); redrawStations(); }).catch(() => {}); toast(`“${p.name}'s trail” is a station`); });
    }).catch(() => toast(T("The server didn't answer")));
  },
  topPlay: v => { const s = topSong(v)[0]; if (s) ACT.topDo("play", null, v); },
  topMenu: v => {
    const s = topSong(v)[0], box = document.querySelector(`.top-songs[data-k="${CSS.escape(topSong(v)[1])}"]`), who = s && s.artist || (box ? box.dataset.name : ""); if (!s) return;
    const b = (val, ic, words, ghost) => `<button class="btn${ghost ? " ghost" : ""}" data-act="topDo" data-v="${val}">${icon(ic)} ${words}</button>`;
    openSheet(`<div data-top="${esc(v)}"><div class="kicker">${esc(who)}</div><h3>${esc(s.title)}</h3><div class="dim">${esc(s.album)}${s.mine ? T(" &middot; in your library") : ""}</div>
      <div class="acts col">${b("play", "play", T("Spin it"))}${b("next", "next_up", T("Spin next"), 1)}${b("queue", "queue", T("End of the queue"), 1)}${b("playlist", "list", T("Add to a playlist"), 1)}${s.album ? b("album", "disc", T("Go to the album"), 1) : ""}
      <button class="btn ghost" data-act="banDo" data-v="track" data-artist="${esc(who)}" data-title="${esc(s.title)}">${icon("ban")} ${T("Squatchblock this track")}</button></div></div>`);
  },
  topDo: (v, t, at) => {
    const ref = typeof at === "string" ? at : t.closest("[data-top]").dataset.top, got = topSong(ref), s = got[0]; if (!s) return;
    const box = document.querySelector(`.top-songs[data-k="${CSS.escape(got[1])}"]`), who = s.artist || (box ? box.dataset.name : "");
    if (v === "playlist") { A.plUrls = [s.url]; return openPlaylistPicker("urls"); }
    closeSheet();
    if (v === "album") { location.hash = s.mine && A.byId.has(s.album_id) ? albumHref(s.album_id) : awayHref(who, s.album, s.cover); return; }
    inOrder().then(() => api("/api/away-queue", { urls: [s.url], how: v, player: A.room })).then(o => {
      if (o.error) return toast(o.error);
      toast(v === "play" ? `Spinning ${s.title} in ${roomName(A.room)}` : v === "next" ? nextWords(s.title, o) : `${s.title} is queued`); setTimeout(poll, 800);
    }).catch(() => toast(T("The server didn't answer")));
  },
  awayChip: (v, t, e) => { if (e) { e.preventDefault(); e.stopPropagation(); } const x = JSON.parse(v); toast(T("Starting it…"));
    api("/api/away?" + new URLSearchParams({ artist: x[0], album: x[1], cover: x[2] || "", player: A.room || "" })).then(r => r.album_id ? ACT.playAlbum(String(r.album_id)) : r.term || r.qid ? inOrder().then(() => api("/api/qobuz", { action: "play", term: r.term || "", index: r.i, qid: r.qid || "", album: r.album, artist: r.artist, player: A.room })).then(() => { toast(`Spinning ${r.album} in ${roomName(A.room)}`); setTimeout(poll, 800); }) : toast(`${SVC()} doesn't have this one`)).catch(() => toast(T("The server didn't answer"))); },
  // a record off the shelves from its cover: next or at the end of the queue (found first, as Spin it finds it), or kept
  awayAddTo: (v, t, e) => { if (e) { e.preventDefault(); e.stopPropagation(); } const x = JSON.parse(v);
    openSheet(`<div data-away-card="${esc(v)}"><div class="kicker">${T("Add to…")}</div><h3>${esc(x[1])}</h3><div class="dim">${esc(x[0])}</div><div class="acts col">
      <button class="btn ghost" data-act="awayAddDo" data-v="next">${icon("next_up")} ${T("Spin next")}</button><button class="btn ghost" data-act="awayAddDo" data-v="end">${icon("queue")} ${T("End of the queue")}</button>
      <button class="btn ghost" data-act="awayAddDo" data-v="keep">${icon("plus")} ${T("Your library")}</button></div></div>`); },
  awayAddDo: (v, t) => {
    const x = JSON.parse(t.closest("[data-away-card]").dataset.awayCard); closeSheet(); toast(v === "keep" ? T("Adding it to the library…") : T("Queueing it…"));
    api("/api/away?" + new URLSearchParams({ artist: x[0], album: x[1], cover: x[2] || "", player: A.room || "" })).then(r => {
      if (r.album_id) return v === "next" ? ACT.nextAlbum(String(r.album_id)) : v === "end" ? ACT.queueAlbum(String(r.album_id)) : toast(`${r.album || x[1]} is in the library already`);
      if (!(r.term || r.qid)) return toast(`${SVC()} doesn't have this one`);
      if (v === "next") return inOrder().then(() => api("/api/away-play", { term: r.term || "", index: r.i, qid: r.qid || "", how: "next", player: A.room })).then(o => { if (o.error) return toast(o.error); toast(nextWords(r.album || x[1], o)); setTimeout(poll, 800); });
      return api("/api/qobuz", { action: v === "keep" ? "keep" : "queue", term: r.term || "", index: r.i, qid: r.qid || "", album: r.album, artist: r.artist, player: A.room, cover: r.cover || x[2] || "", year: r.year || 0 })
        .then(o => { if (o.error) return toast(o.error); toast(v === "keep" ? (o.result === "already" ? `${r.album} is in the library already` : `${r.album} is in your library`) : `${r.album} is queued`); if (v === "keep") freshShelves(); setTimeout(poll, 800); });
    }).catch(() => toast(T("The server didn't answer")));
  },
  newRelease: v => { const r = JSON.parse(v); if (r.qobuz) openQobuz({ artist: r.qobuz.artist, album: r.qobuz.album, cover: r.cover, i: r.qobuz.i, page: r.artist }); else location.hash = artistHref(r.artist); },
  trackMenu: v => openTrackMenu(v),
  // an album's genres, chosen from the house's list: kept here, and written into its files when it has some
  genreEdit: v => {
    api("/api/album-genres?id=" + v).then(r => {
      if (r.error) return toast(r.error);
      const a = A.byId.get(+v) || [];
      openSheet(`<div class="kicker">${T("Genres")}</div><h3>${esc(a[1] || "")}</h3><div class="dim">${esc(a[2] || "")}</div>
        <div class="gpicks">${r.choices.concat(r.genres.filter(g => r.choices.indexOf(g) < 0)).map(g => `<button class="gpick ${r.genres.indexOf(g) >= 0 ? "on" : ""}" data-act="gpick" data-v="${esc(g)}">${esc(g)}</button>`).join("")}</div>
        <div class="seed-add"><input id="g-new" type="text" maxlength="40" placeholder="${T("Add a genre")}" autocomplete="off" autocorrect="off" spellcheck="false"><button class="btn ghost" data-act="genreNew">${T("Add")}</button></div>
        <p class="plan-note">Up to four. A genre you add is offered for every album from then on. ${isMA() ? T("They're kept in Soundsquatch, for every device in the house.") : T("For your own files, the genres are also written into the files and Lyrion rescans them; streamed albums keep them in Soundsquatch.")}${r.edited ? T(" Put back undoes it: the files' original tags return and the genres are looked up again.") : ""}</p>
        <div class="acts col"><button class="btn" data-act="genreSave" data-v="${v}">${T("Save")}</button>${r.edited ? `<button class="btn ghost" data-act="genreUndo" data-v="${v}">${T("Put back")}</button>` : ""}<button class="btn ghost" data-act="closeSheet">${T("Not now")}</button></div>`);
      $("#g-new").addEventListener("keydown", e => { if (e.key === "Enter") ACT.genreNew(); });
    }).catch(() => toast(T("The server didn't answer")));
  },
  genreNew: () => {
    const box = $("#g-new"), name = box.value.replace(/\s+/g, " ").trim(); if (!name) return;
    const picks = $("#sheet .gpicks"), had = Array.from(picks.querySelectorAll(".gpick")).find(b => b.dataset.v.toLowerCase() === name.toLowerCase());
    if (picks.querySelectorAll(".gpick.on").length >= 4 && !(had && had.classList.contains("on"))) return toast(T("You can pick up to four"));
    if (had) had.classList.add("on");
    else { const b = document.createElement("button"); b.className = "gpick on"; b.dataset.act = "gpick"; b.dataset.v = name; b.textContent = name; picks.appendChild(b); b.scrollIntoView({ block: "nearest" }); }
    box.value = "";
  },
  // a track's title put right in its files (the source had it wrong), with the old one kept to put back
  // a room's own name in the app, and whether its volume is set on the device (no slider)
  settlingWhy: () => {
    const s = A.settling; if (!s) return;
    openSheet(`<div class="kicker">${T("Welcome to Soundsquatch")}</div><h3>${T("The squatch is curious")}</h3>
      <p class="plan-note">${T("But he moves cautiously, to avoid being seen. He'll take")} <b>${timeLeft(s.minutes)}</b> to explore your ${nn(s.albums, "album")} (a library of about 1,700 takes four or five hours). They're all here to play now.</p>
      <p class="plan-note">As he goes, he gathers each artist's story, photographs, members and kindred spirits, and each album's genres, credits and review. He asks MusicBrainz, Wikipedia${!isMA() && has("mai") ? T(" and Lyrion's Music &amp; Artist Information") : ""}, and MusicBrainz only answers one question a second, hence the tiptoeing.</p>
      <p class="plan-note"> Pages fill in as he goes, and Discover gets richer through the day.${on("features", "stations") ? T(" Your stations are made from your own library, one for each of its biggest genres, once most of the genres are known.") : ""} Nothing needs doing: he keeps going with every device closed.</p>
      <div class="settling settling-in"><span class="settling-t"><b>${s.profiled.toLocaleString()} of ${nn(s.artists, "artist")}</b><span>genres for ${(s.albums - s.genres_left).toLocaleString()} of ${nn(s.albums, "album")}, credits for ${(s.albums - s.credits_left).toLocaleString()}</span></span></div>
      ${!isMA() && PLUGINS.some(x => !x[3] && !has(x[0]) && !(x[0] === "qobuz" && A.cfg && A.cfg.service)) ? `<p class="plan-note">${T("Lyrion doesn't have {plugins}, so their features are hidden. Settings lists what each plugin does.", { plugins: PLUGINS.filter(x => !x[3] && !has(x[0]) && !(x[0] === "qobuz" && A.cfg && A.cfg.service)).map(x => esc(x[1])).join(", ") })}</p>` : ""}
      <div class="acts col"><button class="btn" data-act="closeSheet">${T("Have a look around")}</button>${PLUGINS.some(x => !x[3] && !has(x[0]) && !(x[0] === "qobuz" && A.cfg && A.cfg.service)) ? `<a class="btn ghost" href="#/settings/house" data-act="closeSheet">${T("The plugins, in Settings")}</a>` : ""}</div>`);
  },
  // the diagnostics a tester pastes: shown to read, copied (the clipboard needs https, so a selection otherwise), and
  // the forum thread opened beside it in the same tap (a link, so no browser stops the new tab)
  // how much this house asks of MusicBrainz: each day's requests, what asked, how they went (for talking to MetaBrainz)
  mbStats: () => {
    openSheet(`<div class="kicker">${T("MusicBrainz use")}</div><h3>${T("Requests by day")}</h3>${gathering("small", T("The squatch is counting on its fingers"))}`);
    api("/api/mb-stats?days=30").then(r => {
      const sheet = $("#sheet .sheet-card"); if (!sheet) return;
      const rows = r.days.slice().reverse();
      const text = [`Soundsquatch ${r.version} · ${r.agent}`, `Library: ${nn(r.library.albums, "album")}, ${nn(r.library.artists, "artist")}`].concat(r.summary)
        .concat(rows.map(d => `${d.day}: ${d.sent} sent (${d.ok} ok, ${d.refused} turned away, ${d.failed} failed${d.rested ? ", " + d.rested + " held back" : ""}), avg ${d.sent ? Math.round(d.ms / d.sent) : 0} ms; ` + Object.keys(d.why).map(w => `${w} ${d.why[w]}`).join(", "))).join("\n");
      sheet.innerHTML = `<div class="kicker">${T("MusicBrainz use")}</div><h3>${T("Requests by day (UTC)")}</h3>
        ${rows.length ? `<table class="mb-days"><tr><th>${T("Day")}</th><th>${T("Sent")}</th><th>${T("Turned away")}</th><th>${T("Mostly for")}</th></tr>${rows.map(d => `<tr><td>${esc(d.day.slice(5))}</td><td>${d.sent.toLocaleString()}</td><td>${d.refused ? d.refused.toLocaleString() : ""}</td><td>${esc(Object.keys(d.why).slice(0, 2).join(", "))}</td></tr>`).join("")}</table>` : `<p class="dim">${T("Nothing counted yet: counting began with this version.")}</p>`}
        <textarea class="diag" readonly rows="8">${esc(text)}</textarea><div class="acts col"><button class="btn" data-act="copyMbStats">${T("Copy it")}</button></div>`;
    }).catch(() => toast(T("The server didn't answer")));
  },
  copyMbStats: () => { const t = $("#sheet textarea.diag"); if (!t) return; t.select(); try { navigator.clipboard.writeText(t.value).then(() => toast(T("Copied"))).catch(() => { document.execCommand("copy"); toast(T("Copied")); }); } catch (e) { document.execCommand("copy"); toast(T("Copied")); } },
  diagnostics: () => {
    api("/api/diagnostics").then(r => {
      const text = r.text + `\nBrowser: ${navigator.userAgent}\nScreen: ${innerWidth}×${innerHeight}, ${magOn() ? "magazine" : "classic"} look`;
      openSheet(`<div class="kicker">${T("Diagnostics")}</div><h3>${T("Paste this in the Soundsquatch thread")}</h3><textarea class="diag" readonly rows="12">${esc(text)}</textarea>
        <p class="dim">${T("Say what you did and what you expected, then paste this below it.")}</p>
        <div class="acts col"><a class="btn" id="diag-post" href="${FORUM}" target="_blank" rel="noopener">${T("Copy it and open the thread")}</a><button class="btn ghost" id="diag-copy">${T("Just copy it")}</button><button class="btn ghost" data-act="closeSheet">${T("Done")}</button></div>`);
      const copy = then => {
        const box = $("#sheet .diag"), done = () => toast(then || T("Copied"));
        if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(text).then(done).catch(() => {});
        box.focus(); box.select(); box.setSelectionRange(0, text.length);
        try { if (document.execCommand("copy")) done(); else toast(T("Selected: copy it from there")); } catch (e) { toast(T("Selected: copy it from there")); }
      };
      $("#diag-copy").addEventListener("click", () => copy());
      $("#diag-post").addEventListener("click", () => copy(T("Copied: paste it in a reply")));
    }).catch(() => toast(T("The server didn't answer")));
  },
  roomEdit: v => {
    const p = A.rooms.find(x => x.playerid === v) || {}, r = (A.cfg.rooms || {})[v] || {};
    openSheet(`<div class="kicker">${T("A room")}</div><h3>${esc(roomName(v))}</h3><div class="dim">${esc(p.name || "")} in ${SERVER()}</div>
      <div class="seed-add"><input id="room-name" type="text" maxlength="40" value="${esc(r.name || "")}" placeholder="${esc(p.name || "")}" autocomplete="off"></div>
      ${toggle("roomFixed", v, !!r.fixed, T("Volume set on the device"), T("a player kept at full volume (a WiiM, an amplifier's input): no volume slider here"))}
      <div class="acts col"><button class="btn" data-act="roomSave" data-v="${v}">${T("Save")}</button><button class="btn ghost" data-act="closeSheet">${T("Not now")}</button></div>`);
  },
  roomFixed: (v, t) => t.classList.toggle("on"),
  roomSave: v => { const rooms = {}; rooms[v] = { name: $("#room-name").value.trim(), fixed: $("#sheet .toggle").classList.contains("on") }; closeSheet(); saveSettings({ rooms: rooms }, T("Saved")); },
  pinEdit: () => {
    openSheet(`<div class="kicker">${T("The house's PIN")}</div><h3>${A.cfg.pin ? T("A new PIN") : T("Set a PIN")}</h3>
      <div class="seed-add"><input id="pin-new" type="password" inputmode="numeric" maxlength="20" autocomplete="off" placeholder="${T("four digits or more")}"><button class="btn" data-act="pinSave">${T("Save")}</button></div>
      <p class="plan-note">${T("Needed to change settings or write to music files. Each device asks for it once.")}</p>
      <div class="acts col">${A.cfg.pin ? `<button class="btn ghost" data-act="pinClear">${T("No PIN")}</button>` : ""}<button class="btn ghost" data-act="closeSheet">${T("Not now")}</button></div>`);
    $("#pin-new").focus();
  },
  pinSave: () => { const p = $("#pin-new").value.trim(); if (p.length < 4) return toast(T("Four characters at least")); closeSheet(); saveSettings({ new_pin: p }, T("PIN set")).then(() => store.set("sq-pin", p)); },
  pinClear: () => { closeSheet(); saveSettings({ new_pin: "" }, T("No PIN now")); },
  titleEdit: (v, t) => {
    const album = t.dataset.album;
    api("/api/track-title?id=" + v).then(r => {
      if (r.error) return toast(r.error);
      if (!r.local) return toast(T("A streamed track's title comes from its service"));
      openSheet(`<div class="kicker">${T("Fix the title")}</div><h3>${esc(r.title)}</h3>
        <div class="seed-add"><input id="title-new" type="text" maxlength="200" value="${esc(r.title)}" autocomplete="off" spellcheck="true"><button class="btn" data-act="titleSave" data-v="${v}" data-album="${esc(album)}">${T("Save")}</button></div>
        <p class="plan-note">Written into the file (and any other copy of it), and Lyrion looks again. The track keeps its rating.${r.original ? ` It was “${esc(r.original)}” before; Put back returns that.` : ""}</p>
        <div class="acts col">${r.original ? `<button class="btn ghost" data-act="titleUndo" data-v="${v}" data-album="${esc(album)}">Put back “${esc(r.original)}”</button>` : ""}<button class="btn ghost" data-act="closeSheet">${T("Not now")}</button></div>`);
      $("#title-new").addEventListener("keydown", e => { if (e.key === "Enter") ACT.titleSave(v, $("#sheet [data-act=titleSave]")); });
    }).catch(() => toast(T("The server didn't answer")));
  },
  titleSave: (v, t) => titleDone(t.dataset.album, { id: +v, title: $("#title-new").value }),
  titleUndo: (v, t) => titleDone(t.dataset.album, { id: +v, undo: true }),
  // a new cover: one found for it (the Cover Art Archive, Apple, Deezer) or a picture from this device
  artEdit: v => {
    const a = A.byId.get(+v) || [];
    A.artFor = +v; A.artPick = null;
    openSheet(`<div class="kicker">${T("The cover")}</div><h3>${esc(a[1] || "")}</h3><div class="dim">${esc(a[2] || "")}</div>
      <div class="art-picks"><p class="dim">${T("Looking for covers…")}</p></div>
      <div class="acts col"><button class="btn" data-act="artSave" disabled>${T("Use this cover")}</button>
      <label class="btn ghost art-own">${icon("grid")} ${T("A picture of your own")}<input id="art-file" type="file" accept="image/*" hidden></label>
      <span id="art-undo"></span><button class="btn ghost" data-act="closeSheet">${T("Not now")}</button></div>
      <p class="plan-note">${T("Written into the album's files, where Lyrion finds it; the old picture is kept so it can be put back. The new cover takes a minute or two to appear, while Lyrion looks through the files again.")}</p>`);
    $("#art-file").addEventListener("change", e => artOwn(e.target.files && e.target.files[0]));
    api("/api/art-choices?id=" + v).then(r => {
      const box = $("#sheet .art-picks"); if (!box || A.artFor !== +v) return;
      if (r.error) { box.innerHTML = `<p class="dim">${esc(r.error)}</p>`; return; }
      if (!r.local) { box.innerHTML = `<p class="dim">This album streams from ${SVC()}, which keeps its own cover.</p>`; $("#sheet [data-act=artSave]").remove(); $("#sheet .art-own").remove(); return; }
      box.innerHTML = r.choices.length ? r.choices.map(c => `<button class="art-pick" data-act="artPick" data-v="${esc(c.full)}" title="${esc(c.source + ": " + c.label)}"><img src="${esc(pic(c.thumb, 300))}" alt="" onerror="this.parentNode.remove()"><span>${esc(c.source)}</span></button>`).join("")
        : `<p class="dim">${T("No covers found for it; a picture of your own will do.")}</p>`;
      if (r.edited) $("#art-undo").innerHTML = `<button class="btn ghost" data-act="artUndo">${T("Put back the old cover")}</button>`;
    }).catch(() => { const box = $("#sheet .art-picks"); if (box) box.innerHTML = `<p class="dim">${T("The server didn't answer.")}</p>`; });
  },
  artPick: (v, t) => {
    Array.from($("#sheet").querySelectorAll(".art-pick.on")).forEach(b => b.classList.remove("on"));
    t.classList.add("on"); A.artPick = { url: v }; $("#sheet [data-act=artSave]").disabled = false;
  },
  artSave: () => { if (A.artPick) artDone(Object.assign({ id: A.artFor }, A.artPick)); },
  artUndo: () => artDone({ id: A.artFor, undo: true }),
  // an artist's picture: one of those Soundsquatch has of them, or one from this device (kept here, not in the files)
  // who an artist name is: MusicBrainz's artists of that name, each previewed, the one chosen kept for good
  artistWho: () => {
    const t = pageArtist(); if (!t) return;
    const name = t.name; A.whoFor = name; A.whoPick = null; A.whoStory = "";
    openSheet(`<div class="kicker">${T("Who this is")}</div><h3>${esc(name)}</h3>
      <p class="plan-note">${T("Several artists can share a name. Choose the one your records are by: their page is made from them, and stays that way until you choose again.")}</p>
      <div class="who-list"><p class="dim">${T("The squatch is asking around for everyone who goes by this name&hellip;")}</p></div>
      <div class="who-preview" hidden></div>
      ${(() => { const r = storyKept.get(norm(name)); return r && r.parts && r.parts.length && r.pick != null ? `<p class="plan-note">${T("Their story is the one you chose of the {n} by this name.", { n: r.parts.length })} <button class="who-edit" data-act="storyAgain">${T("Choose again")}</button></p>` : ""; })()}
      <div class="acts col"><button class="btn" data-act="whoSave" disabled>${T("This is them")}</button><span id="who-reset"></span><button class="btn ghost" data-act="closeSheet">${T("Not now")}</button></div>`);
    api("/api/artist-who?name=" + encodeURIComponent(name)).then(r => {
      const box = $("#sheet .who-list"); if (!box || A.whoFor !== name) return;
      box.innerHTML = (r.candidates || []).length ? r.candidates.map(c => `<button class="who-c ${c.now ? "now" : ""}" data-act="whoPick" data-v="${esc(c.mbid)}">
          <b>${esc(c.what || c.type || T("No description on MusicBrainz"))}</b><span>${[c.area, c.years, (c.genres || []).join(", ")].filter(Boolean).map(esc).join(" &middot; ")}</span>${c.now ? `<em>${T("On their page now")}</em>` : ""}</button>`).join("")
        : `<p class="dim">${T("MusicBrainz knows nobody by this name, so there's no one else to choose.")}</p>`;
      if (r.locked) $("#who-reset").innerHTML = `<button class="btn ghost" data-act="whoReset">${T("Let Soundsquatch choose again")}</button>`;
    }).catch(() => { const box = $("#sheet .who-list"); if (box) box.innerHTML = `<p class="dim">${T("MusicBrainz didn't answer. The squatch knocked twice.")}</p>`; });
  },
  whoPick: (v, t) => {
    Array.from($("#sheet").querySelectorAll(".who-c.on")).forEach(b => b.classList.remove("on"));
    t.classList.add("on"); A.whoPick = v; $("#sheet [data-act=whoSave]").disabled = true;
    const box = $("#sheet .who-preview"); box.hidden = false; box.innerHTML = `<p class="dim">${T("Reading up on them&hellip;")}</p>`;
    api("/api/artist-who?name=" + encodeURIComponent(A.whoFor) + "&mbid=" + encodeURIComponent(v)).then(p => {
      if (A.whoPick !== v || !box.isConnected) return;
      if (p.error) { box.innerHTML = `<p class="dim">${esc(p.error)}</p>`; return; }
      const now = t.classList.contains("now"), first = x => esc(standfirst(x, 320));
      A.whoStory = p.wiki && !(now && p.qobuz) ? "wiki" : p.qobuz ? "qobuz" : "wiki";
      const facts = [p.what, p.area, [p.begin, p.end].filter(Boolean).join("–"), (p.genres || []).join(", ")].filter(Boolean).map(esc).join(" &middot; ");
      const opt = (k, label, text) => `<button class="who-s ${A.whoStory === k ? "on" : ""}" data-act="whoStorySet" data-v="${k}"><b>${label}</b><p>${first(text)}</p></button>`;
      box.innerHTML = `<div class="kicker">${T("What their page would say")}</div>${facts ? `<p class="who-facts">${facts}</p>` : ""}
        ${(p.members || []).length ? `<p class="who-line"><b>${T("Members")}</b> ${p.members.map(esc).join(", ")}</p>` : ""}
        ${(p.records || []).length ? `<p class="who-line"><b>${T("Records")}</b> ${p.records.map(esc).join(", ")}</p>` : ""}
        ${p.wiki || p.qobuz ? `<div class="who-line"><b>${T("Their story, from")}</b></div><div class="who-stories">${p.wiki ? opt("wiki", `Wikipedia${p.wiki_title ? ": " + esc(p.wiki_title) : ""}`, p.wiki) : ""}${p.qobuz ? opt("qobuz", `${esc(SVC())}'s biography`, p.qobuz) : ""}</div>` : `<p class="dim">${T("No story written about them yet.")}</p>`}`;
      $("#sheet [data-act=whoSave]").disabled = false;
    }).catch(() => { if (box.isConnected) box.innerHTML = `<p class="dim">${T("MusicBrainz didn't answer. The squatch knocked twice.")}</p>`; });
  },
  whoStorySet: (v, t) => { A.whoStory = v; Array.from($("#sheet").querySelectorAll(".who-s")).forEach(b => b.classList.toggle("on", b === t)); },
  whoSave: () => { if (A.whoPick) whoDone({ artist: A.whoFor, mbid: A.whoPick, story: A.whoStory }); },
  whoReset: () => whoDone({ artist: A.whoFor, reset: true }),
  artistPic: () => {
    const t = pageArtist(); if (!t) return;
    const name = t.name; A.picFor = name; A.picPick = null;
    openSheet(`<div class="kicker">${T("Their picture")}</div><h3>${esc(name)}</h3>
      <div class="art-picks"><p class="dim">${T("Gathering their pictures…")}</p></div>
      <div class="acts col"><button class="btn" data-act="picSave" disabled>${T("Use this picture")}</button>
      <label class="btn ghost art-own">${icon("person")} ${T("A picture of your own")}<input id="pic-file" type="file" accept="image/*" hidden></label>
      <span id="pic-reset"></span><button class="btn ghost" data-act="closeSheet">${T("Not now")}</button></div>
      <p class="plan-note">${T("Shown wherever they appear in Soundsquatch. Kept here; nothing in your files changes.")}</p>`);
    $("#pic-file").addEventListener("change", e => shrinkPicture(e.target.files && e.target.files[0], data => picDone({ artist: name, data })));
    api("/api/artist-photos?name=" + encodeURIComponent(name)).then(r => {
      const box = $("#sheet .art-picks"); if (!box || A.picFor !== name) return;
      box.innerHTML = r.choices.length ? r.choices.map(u => `<button class="art-pick ${u === r.now ? "on" : ""}" data-act="picPick" data-v="${esc(u)}"><img src="${esc(pic(u, 320))}" alt="" onerror="this.parentNode.remove()"></button>`).join("")
        : `<p class="dim">${T("No pictures of them found; one of your own will do.")}</p>`;
      if (r.chosen) $("#pic-reset").innerHTML = `<button class="btn ghost" data-act="picReset">${T("Let Soundsquatch choose again")}</button>`;
    }).catch(() => { const box = $("#sheet .art-picks"); if (box) box.innerHTML = `<p class="dim">${T("The server didn't answer.")}</p>`; });
  },
  picPick: (v, t) => {
    Array.from($("#sheet").querySelectorAll(".art-pick.on")).forEach(b => b.classList.remove("on"));
    t.classList.add("on"); A.picPick = v; $("#sheet [data-act=picSave]").disabled = false;
  },
  picSave: () => { if (A.picPick) picDone({ artist: A.picFor, url: A.picPick }); },
  picReset: () => picDone({ artist: A.picFor, reset: true }),
  gpick: (v, t) => {
    if (!t.classList.contains("on") && $("#sheet").querySelectorAll(".gpick.on").length >= 4) return toast(T("You can pick up to four"));
    t.classList.toggle("on");
  },
  genreSave: v => genresDone(v, { id: +v, genres: Array.from($("#sheet").querySelectorAll(".gpick.on")).map(b => b.dataset.v) }),
  genreUndo: v => genresDone(v, { id: +v, undo: true }),
  // an artist's tags (MusicBrainz's), each shown or hidden on their page; nothing of theirs is in the files
  artistTags: () => {
    const t = pageArtist(); if (!t) return;
    openSheet(`<div class="kicker">${T("Their tags")}</div><h3>${esc(t.name)}</h3>
      <div class="gpicks">${t.all.map(g => `<button class="gpick ${t.hidden.indexOf(g) < 0 ? "on" : ""}" data-act="tagPick" data-v="${esc(g)}">${esc(g)}</button>`).join("")}</div>
      <p class="plan-note">${T("The ones lit show on their page (the first five). These come from MusicBrainz; hiding one changes nothing in your files.")}</p>
      <div class="acts col"><button class="btn" data-act="artistTagsSave">${T("Save")}</button><button class="btn ghost" data-act="closeSheet">${T("Not now")}</button></div>`);
  },
  tagPick: (v, t) => t.classList.toggle("on"),
  artistTagsSave: () => {
    const t = pageArtist(), hidden = Array.from($("#sheet").querySelectorAll(".gpick:not(.on)")).map(b => b.dataset.v);
    closeSheet();
    api("/api/artist-tags", { artist: t.name, hidden }).then(r => { if (r.error) return toast(r.error); redraw(); toast(T("Saved")); }).catch(() => toast(T("The server didn't answer")));
  },
  banMenu: v => {
    const ctx = JSON.parse(v);
    if (ctx.k === "artist") return ACT.artistBan(ctx.artist); // an artist: only they can be kept out
    const c = ctxOf(ctx), who = splitArtist(c.artist || ""), shelf = ctx.k === "album" ? (+ctx.id > 0 ? +ctx.id : 0) : ctx.k === "np" ? +ctx.lib || 0 : 0;
    const row = (act, val, ic, words, extra) => `<button class="btn ghost ${extra && extra.cls || ""}" data-act="${act}" data-v="${esc(String(val))}"${extra && extra.attrs || ""}${extra && extra.off ? " disabled" : ""}>${icon(ic)} ${words}</button>`;
    openSheet(`<div><div class="kicker">${T("Squatchblock, or remove")}</div><h3>${esc(ctx.k === "np" ? ctx.song || c.title : c.title)}</h3><div class="dim">${esc(c.artist || "")}</div>
      <div class="acts col">
      ${row("removeAsk", shelf, "trash", shelf ? T("Remove from the library") : `${T("Remove from the library")} <span class="dim">${T("(not in your library)")}</span>`, { cls: shelf ? "danger" : "", off: !shelf })}
      ${who ? row("artistBan", who, "ban", `Squatchblock ${esc(who)}`) : ""}
      ${ctx.k === "np" && ctx.song ? row("banDo", "track", "ban", T("Squatchblock this track"), { attrs: ` data-artist="${esc(c.artist || "")}" data-title="${esc(ctx.song)}"` }) : ""}
      ${(ctx.k === "np" ? ctx.album : c.title) ? row("banDo", "album", "ban", T("Squatchblock this album"), { attrs: ` data-artist="${esc(c.artist || "")}" data-title="${esc(ctx.k === "np" ? ctx.album : c.title)}"` }) : ""}
      ${ctx.k === "np" && ctx.song ? leanRows(c.artist || "", ctx.song, ctx.album || "") : c.title ? leanRows(c.artist || "", "", c.title, true) : ""}</div>
      <p class="plan-note">${T("{Mix} and stations will skip it in every room. Music you play yourself still plays in full. Unblock it in Settings, Squatchblock.", { mix: MIX(), Mix: MIX(1) })}</p></div>`);
  },
  banDo: (v, t) => {
    closeSheet();
    api("/api/ban", { kind: v, artist: t.dataset.artist, title: t.dataset.title || "", player: A.room }).then(r => { loadBans(); // no longer suggested, at once
      if (r.error) return toast(r.error);
      toast(v === "artist" ? `The squatch will steer well clear of ${t.dataset.artist}` : `The squatch will steer well clear of "${t.dataset.title}"`); setTimeout(poll, 600);
    }).catch(() => toast(T("The server didn't answer")));
  },
  banLift: (v, t) => { api("/api/ban", { kind: t.dataset.kind, lift: v }).then(() => { loadBans(); t.closest(".ban").remove(); toast(T("Unblocked")); }); },
  setQHist: v => saveSettings({ queue_history: +v }),
  setRadioDefault: v => saveSettings({ radio_default: v }),
  setFeat: v => { const f = {}; f[v] = !A.cfg.features[v];
    if (v === "write_files" && f[v] && !A.askedFiles) return ask({ kicker: T("Settings"), title: T("Let Soundsquatch change your music files?"), note: T("Genres, titles and covers are written into them (what they had before is kept, to put back), and Remove from the library moves an album's files to music-removed. Nothing is ever deleted."), ok: T("Let it") })
      .then(ok => { if (ok) { A.askedFiles = true; ACT.setFeat(v); A.askedFiles = false; } });
    saveSettings({ features: f }, `${v === "home_assistant" ? "Home Assistant" : FEATS.find(x => x[0] === v)[1]} ${f[v] ? "on" : "off"} for the house`)
    .then(() => { if (v === "home_assistant" || v === "stations") loadStations().catch(() => {}); if (v === "home_assistant") setTimeout(() => loadLibrary().catch(() => {}), 4000);
      if (v === "prefer_captured") [5, 15].forEach(t => setTimeout(() => loadLibrary().catch(() => {}), t * 1000)); }); }, // the shelves sorted again, each album under its other copy
  setDisc: v => { const f = {}; f[v] = !A.cfg.discover[v]; saveSettings({ discover: f }, `${DISC.find(x => x[0] === v)[1]} ${f[v] ? "shown" : "hidden"} on Discover`); },
  connEdit: (v, t) => { t.closest(".conn").classList.add("open"); t.closest(".settings").classList.add("editing"); const i = t.closest(".conn").querySelector("[data-conn]"); if (i) i.focus(); },
  vinylSort: v => { store.set("sq-vsort", v); VIEWS.vinyl(current.el); },
  vinylAgain: () => { A.vAgain = !A.vAgain; VIEWS.vinyl(current.el); },
  genreSort: v => { store.set("sq-gsort", v); const y = main().scrollTop; VIEWS.genre(current.el, current.arg); main().scrollTop = y; },
  arTab: (v, t) => { store.set("sq-art-tab", v); const pg = t.closest(".view") || document; pg.querySelectorAll(".ar-tabs button").forEach(b => b.classList.toggle("on", b.dataset.v === v)); pg.querySelectorAll(".ar-pane").forEach(p => { p.hidden = p.dataset.tab !== v; }); if (typeof hsSweep === "function") hsSweep(); },
  recTab: v => { store.set("sq-rec-tab", v); document.querySelectorAll(".rec-tabs button").forEach(b => b.classList.toggle("on", b.dataset.v === v)); document.querySelectorAll(".rec-pane").forEach(p => { p.hidden = p.dataset.tab !== v; }); },
  vinylPull: () => { const box = $(".vpull", current.el); if (box) box.outerHTML = vinylPull(); },
  ttSave: () => { const lid = $("[data-tt-lid]"), room = $("[data-tt-room]"); saveSettings({ turntable_lid: lid ? lid.value.trim() : "", turntable_room: room ? room.value : "" }, T("Saved")); },
  discogsSave: () => {
    const i = $("[data-discogs]"); if (i && !i.value.trim() && !(A.cfg && A.cfg.discogs && A.cfg.discogs.set)) return toast(T("Paste the token first"));
    toast(T("Reading the collection…"));
    saveSettings({ discogs_token: i ? i.value.trim() : "" }, T("Saved")).then(() => setTimeout(() => loadLibrary().then(() => { if (current && current.kind === "vinyl") VIEWS.vinyl(current.el); }), 1500));
  },
  scrobbleSave: () => {
    const u = $("[data-scrobble-url]"), t = $("[data-scrobble-token]"), url = u ? u.value.trim() : "";
    if (url && !/^https?:\/\//.test(url)) return toast(T("The address starts with http:// or https://"));
    if (url && !(t && t.value.trim()) && !(A.cfg && A.cfg.scrobble && A.cfg.scrobble.set)) return toast(T("Paste its token too"));
    saveSettings({ scrobble_url: url, scrobble_token: t ? t.value.trim() : "" }, url ? T("Saved: sending") : T("Disconnected"))
      .then(() => setTimeout(() => api("/api/settings").then(r => { A.cfg = r; if (current && current.kind === "settings") drawSettings(current.el); }).catch(() => {}), 4000));
  },
  saveConn: () => {
    const conn = {}; document.querySelectorAll("[data-conn]").forEach(i => { conn[i.dataset.conn] = i.value.trim(); });
    const tok = $("[data-ma-token]"), body = { connections: conn }, was = isMA();
    if (tok && tok.value.trim()) body.ma_token = tok.value.trim();
    saveSettings(body, T("Saved; checks below")).then(() => { if (!!conn.ma_url !== was) setTimeout(() => location.reload(), 1500); }); // the other music server: the app starts again on it
  },
  setZoom: v => { device.set("zoom", +v); applyDevice(); if (current && current.kind === "settings") drawSettings(current.el); },
  setDev: v => { device.set(v, !device.get(v, false)); applyDevice(); if (current && current.kind === "settings") drawSettings(current.el); },
  keepLog: (v, t) => {
    const k = t.dataset.k, row = t.closest(".hist") || document;
    t.disabled = true;
    api("/api/keep", { url: v, player: A.room, cover: t.dataset.cover || "", via: "log" }).then(r => {
      if (r.error) { t.disabled = false; return toast(T("Couldn't add it: {why}", { why: r.error })); }
      toast(r.result === "already" ? `${r.album || "It"} is in the library already` : `${r.album || T("The album")} is in your library`); freshShelves();
      row.querySelectorAll('.keep-log[data-k="' + k.replace(/"/g, '\\"') + '"]').forEach(b => { b.outerHTML = `<span class="kept">${icon("check")}<span class="pl">${T("In the library")}</span></span>`; });
    }).catch(() => { t.disabled = false; toast(T("{server} didn't answer", { server: SERVER() })); });
  },
  share: v => shareIt(JSON.parse(v)),
  copyLink: () => { // a readonly field selected and copied: works on a plain http page, where the clipboard API does not
    const f = $("#sheet .share-url"); f.removeAttribute("readonly"); f.focus(); f.setSelectionRange(0, f.value.length);
    let ok = false; try { ok = document.execCommand("copy"); } catch (e) {}
    f.setAttribute("readonly", ""); f.blur(); toast(ok ? T("Link copied") : T("Select the link above and copy it"));
  },
  archShow: v => openArchive(JSON.parse(v)),
  archDo: (v, t) => {
    const holder = t.closest("[data-show]") || (current && $("[data-show]", current.el)) || $("#sheet [data-show]");
    const x = JSON.parse(holder.dataset.show), body = { ctx: x.ctx, what: v, player: A.room };
    if (!x.ctx) return toast(T("Still finding the show in the plugin…"));
    if (v === "track") body.index = +t.dataset.i;
    if (v !== "fav" && v !== "unfav") closeSheet();
    toast({ play: T("Starting the show…"), queue: T("Queueing the show…"), track: T("Starting the show there…"), fav: T("Adding it to your library…"), unfav: T("Removing it from your library…") }[v]);
    api("/api/archive/do", body).then(r => {
      if (r.error) return toast(r.error);
      if (v === "fav" || v === "unfav") {
        loadArchive().then(() => { Array.from(A.views.keys()).forEach(h => { const view = A.views.get(h); if (view !== current) { view.el.remove(); A.views.delete(h); } }); });
        const b = (holder.closest(".view") || document).querySelector(".arch-fav") || $("#sheet .arch-fav");
        if (b) { b.dataset.v = v === "fav" ? "unfav" : "fav"; b.innerHTML = b.closest("#sheet") ? `${icon(v === "fav" ? "check" : "plus")} ${v === "fav" ? T("In your library") : T("Add to your library")}` : icon(v === "fav" ? "check" : "plus"); b.setAttribute("aria-label", v === "fav" ? T("In your library") : T("Add to your library")); }
        toast(v === "fav" ? (isMA() ? T("In your library") : T("In your library (the plugin's favorites)")) : T("Not in your library"));
      } else { toast(v === "queue" ? T("Queued") : `Playing in ${roomName(A.room)}`); setTimeout(poll, 800); }
    }).catch(() => toast(T("The Archive didn't answer")));
  },
  stationSheet: v => openStation(v),
  ideaSheet: v => openIdea(v),
  soundSheet: v => soundSheet(v),
  ideaTake: v => {
    const x = (A.stations && A.stations.ideas || []).find(i => i.id === v); if (!x) return;
    stationEdit({ what: "new", name: ideaName(x), blurb: ideaBlurb(x), seeds: x.seeds }, T("{name} is a station now", { name: ideaName(x) })).then(r => { if (r && r.key) openStation(r.key); });
  },
  ideaNo: v => {
    closeSheet();
    if (A.stations && A.stations.ideas) A.stations.ideas = A.stations.ideas.filter(i => i.id !== v);
    redrawStations();
    api("/api/station-edit", { what: "noidea", id: v }).catch(() => toast(T("The server didn't take it")));
  },
  seedAdd: () => {
    const input = $("#seed-in"), k = $("#sheet [data-station]").dataset.station, name = (input.value || "").trim(); if (!name) return;
    const known = A.artists.find(a => norm(a[0]) === norm(name));
    stationEdit({ what: "add", key: k, artist: known ? known[0] : name }, known ? T("{who} added", { who: known[0] }) : `${name} isn't in your library: the station will skip it until it is`)
      .then(() => { openStation(k); const i = $("#seed-in"); if (i) i.focus(); });  // the next one can be typed straight away
  },
  // never play an artist, from their page (or lift it): asked first, as it reaches every room
  artistBan: v => {
    api("/api/bans").then(r => {
      const on = (r.bans || []).find(b => b.kind === "artist" && norm(b.label) === norm(v));
      openSheet(`<div class="kicker">${apOn() ? T("Squatchblock, less often, more often") : T("Squatchblock")}</div><h3>${esc(v)}</h3>
        <p class="plan-note">${on ? T("They're on Squatchblock: {mix} and the stations skip them.", { mix: MIX(), Mix: MIX(1) }) : T("{Mix} and the stations will skip them in every room from now on, and anything of theirs {mix} has queued goes. If they're playing in this room now, it skips ahead. Albums of theirs you put on yourself later still play.", { mix: MIX(), Mix: MIX(1) })}</p>
        <div class="acts col">${on ? `<button class="btn" data-act="banLiftArtist" data-v="${esc(on.key)}">${T("Take them off the list")}</button>` : `<button class="btn" data-act="banDo" data-v="artist" data-artist="${esc(v)}">${icon("ban")} ${T("Squatchblock")} ${esc(v)}</button>${leanRows(v)}`}
        <button class="btn ghost" data-act="closeSheet">${T("Not now")}</button></div>`);
    }).catch(() => toast(T("The server didn't answer")));
  },
  banLiftArtist: v => { closeSheet(); api("/api/ban", { kind: "artist", lift: v }).then(() => { loadBans(); toast(T("Unblocked")); }).catch(() => toast(T("The server didn't answer"))); },
  trRate: (v, t) => {
    const box = t.closest(".tr-rate"), was = +box.dataset.r || 0, n = +v * 20 === was ? 0 : +v;
    api("/api/rate-track", { id: +box.dataset.tid || 0, artist: box.dataset.artist || "", title: box.dataset.title || "", stars: n }).then(r => {
      if (r.error) return toast(r.error);
      if (!(+box.dataset.tid > 0)) box.dataset.tid = r.id;
      trPaint(r.id, r.rating); if (A.trRatings) A.trRatings[r.id] = r.rating;
      const lr = document.querySelector(".view:not([hidden]) .lr-stars"); if (lr) lrFill(lr.closest(".view"), lr.dataset.album); // the album's average follows
      toast(n ? T("Rated {n} of 5", { n: n }) : T("Rating cleared"));
    }).catch(() => toast(T("The server didn't answer")));
  },
  lrRate: (v, t) => { // a star on an album rated through Ratings Light: every track gets it, once the house says so
    const box = t.closest(".lr-stars"), r = box.lr || { tracks: 0, rated: 0, stars: 0 }, id = box.dataset.album, n = +v === r.stars && r.rated === r.tracks ? 0 : +v;
    const word = n ? `${nn(n, "star")}` : T("no stars");
    openSheet(`<div class="kicker">${T("Ratings Light")}</div><h3>${n ? `Rate every track ${"\u2605".repeat(n)}?` : T("Clear every track's rating?")}</h3>
      <div class="dim">${r.tracks ? `All ${nn(r.tracks, "track")}` : T("Every track")} of this album get ${word} in Lyrion${r.rated ? `, in place of the ${r.rated === 1 ? "rating" : r.rated + " ratings"} already there` : ""}.</div>
      <div class="acts col"><button class="btn" data-act="lrRateDo" data-v="${id}:${n}">${n ? (r.tracks ? `Rate all ${nn(r.tracks, "track")}` : T("Rate them")) : T("Clear them")}</button><button class="btn ghost" data-act="closeSheet">${T("Leave them")}</button></div>`);
  },
  lrRateDo: v => {
    const id = v.split(":")[0], n = +v.split(":")[1];
    closeSheet();
    api("/api/rate-album", { album_id: +id, stars: n }).then(r => {
      if (r.error) return toast(r.error);
      document.querySelectorAll(`.lr-stars[data-album="${id}"]`).forEach(b => { lrPaint(b, r); if (n) hopIn(b, n); });
      if (!r.scanning) { (A.rated = A.rated || {})[id] = r.stars; dropOtherViews(); } // the five-squatch shelf and filters follow at once
      toast(r.scanning ? "Lyrion is scanning: try again once it's done" : n ? `${nn(r.count, "track")} rated` : `${nn(r.count, "track")} cleared`);
    }).catch(noAnswer);
  },
  histOpen: (v, t) => { const list = t.parentNode.querySelector(".hg-list"); list.hidden = !list.hidden; t.classList.toggle("on", !list.hidden); },
  ttDismiss: v => { closeSheet(); A.ttShowing = ""; api("/api/turntable/dismiss", { id: v }).then(r => { if (A.tt) A.tt.alert = r.alert; ttBadge(); }).catch(() => toast(T("The server didn't answer"))); },
  ttLater: v => { store.set("sq-tt-later", v); A.ttShowing = ""; closeSheet(); }, // not again on this device for this alert (a new one still says so); the dot stays
  kexpOpen: v => {
    const x = A.kx = JSON.parse(v);
    openSheet(`<div class="kx-sheet">${x.image ? `<img src="${esc(pic(x.image, 640))}" alt="">` : ""}<div><div class="kicker">${T("Live on KEXP")}</div><h3>${esc(x.artist)}</h3>
      <div class="dim">${esc(x.date)}${x.mins ? ` &middot; ${x.mins} minutes` : ""}</div>
      ${(x.setlist || []).length ? `<ol class="kx-set">${x.setlist.map(t => `<li>${esc(t)}</li>`).join("")}</ol>` : ""}
      <div class="acts"><button class="btn" data-act="kexpPlay" data-v="play">${icon("play")} ${T("Spin")}</button><button class="btn ghost" data-act="kexpPlay" data-v="insert">${icon("next_up")} ${T("Spin next")}</button>
      ${onShelves(x.artist) ? `<a class="btn ghost" href="${artistHref(x.artist)}" data-act="closeSheet">${icon("person")} ${T("Their page")}</a>` : ""}</div></div></div>`);
  },
  kexpPlay: v => {
    const x = A.kx; if (!x) return;
    closeSheet();
    inOrder().then(() => api("/api/kexp-play", { url: x.url, title: x.title, how: v, player: A.room }))
      .then(r => { toast(r.error || (v === "insert" ? nextWords(T("{artist} on KEXP", { artist: x.artist }), r) : `Playing in ${roomName(A.room)}`)); setTimeout(poll, 600); }).catch(() => toast(T("The server didn't answer")));
  },
  lmGo: v => {
    const got = lmItem(v), x = got[0]; if (!x) return;
    lmAdds(x);
    const a = lmAction(x, got[1], "go"); if (!a) return;
    if (lmRuns(x, a)) return lmRun(v, "go", String(x.text || "").split("\n")[0]);
    closeSheet();
    location.hash = lmHref(a.cmd, a.params, String(x.text || x.name || "").split("\n")[0]);
  },
  maSwitch: (v, t) => { const got = maAt(t), e = got[1]; if (!e) return; const now = !(e.value != null ? e.value : e.default_value); t.classList.toggle("on", now); maSave(got[0], e, now); },
  maMulti: (v, t) => { const got = maAt(t), e = got[1]; if (!e) return; const o = JSON.parse(t.dataset.o), cur = (e.value != null ? e.value : e.default_value || []).slice(), at = cur.indexOf(o); if (at >= 0) cur.splice(at, 1); else cur.push(o); maSave(got[0], e, cur); },
  maAction: (v, t) => {
    const got = maAt(t), e = got[1], r = got[0] && got[0].ma; if (!e) return;
    t.disabled = true; toast(`${e.action_label || T("Running")}…`);
    api("/api/ma/config/action", { kind: r.kind, id: r.id, action: e.action }).then(o => { t.disabled = false; toast(o.error ? o.error.replace(/^\w+Error: /, "") : T("Done")); }).catch(() => { t.disabled = false; toast(T("Music Assistant didn't answer")); });
  },
  repairFind: v => {
    const x = (A.missing || []).find(m => m.k === v); if (!x) return;
    openSheet(`<div data-k="${esc(v)}"><div class="kicker">Gone from ${esc(SVC())}</div><h3>${esc(x.title)}</h3><div class="dim">${esc(x.artist)}</div><div class="repair-list">${gathering("small")}</div>
      <div class="acts col"><button class="btn" data-act="closeSheet">${T("Keep it listed")}</button><button class="btn ghost" data-act="repairSearch" data-v="${esc(v)}">${icon("search")} ${T("Search for it")}</button><button class="btn ghost" data-act="repairDrop" data-v="${esc(v)}">${T("Dismiss")}</button></div></div>`);
    api("/api/repair-options", { k: v, player: A.room }).then(r => {
      const box = $("#sheet .repair-list"); if (!box) return;
      box.innerHTML = r.options && r.options.length ? `<p class="plan-note">${esc(SVC())} has it in ${r.options.length === 1 ? T("this edition") : T("these editions")}:</p>` + r.options.map(o =>
        `<div class="hrow"><img src="${esc(pic(o.cover, 160))}" alt=""><span class="hw"><b>${esc(o.album)}</b><em>${esc(o.artist)}</em></span><button class="pill" data-act="repairDo" data-v="${esc(JSON.stringify(o))}">${icon("plus")} ${T("Put back")}</button></div>`).join("")
        : `<p class="plan-note">${T("{svc} doesn't have it in any edition now. Keep it listed in case it comes back, search for it under another name, or dismiss it.", { svc: esc(SVC()) })}</p>`;
    }).catch(() => { const box = $("#sheet .repair-list"); if (box) box.innerHTML = `<p class="dim">${esc(SVC())} didn't answer.</p>`; });
  },
  repairDo: (v, t) => {
    const o = JSON.parse(v), k = t.closest("[data-k]").dataset.k;
    closeSheet(); toast(T("Putting it back…"));
    api("/api/repair", Object.assign({ k, player: A.room }, o)).then(r => {
      if (r.error) return toast(r.error);
      A.missing = (A.missing || []).filter(m => m.k !== k); freshShelves();
      toast(`${r.album || o.album} is back in your library`);
      if (current && current.kind === "missing") VIEWS.missing(current.el);
    }).catch(() => toast(T("The server didn't answer")));
  },
  repairSearch: v => { // a hunt by hand: the search opened on its artist and title (another edition, another spelling)
    const x = (A.missing || []).find(m => m.k === v); closeSheet(); if (!x) return;
    ACT.searchOpen();
    setTimeout(() => { const q = $("#q"); if (q) { q.value = `${x.artist} ${x.title}`; q.dispatchEvent(new Event("input", { bubbles: true })); } }, 300);
  },
  repairDrop: v => {
    closeSheet();
    document.querySelectorAll(`.v-missing [data-act="repairDrop"]`).forEach(b => { if (b.dataset.v === v) { const row = b.closest(".hrow"); if (row) row.remove(); } }); // that row only, at once
    api("/api/repair", { k: v, dismiss: true }).then(() => { A.missing = (A.missing || []).filter(m => m.k !== v); document.querySelectorAll(".gone-link").forEach(b => { b.innerHTML = goneLink(); }); toast(T("Dismissed")); }).catch(() => toast(T("The server didn't answer")));
  },
  maPlay: (v, t) => {
    const how = t.dataset.how || "play";
    inOrder().then(() => api("/api/ma/play", { uri: v, how, player: A.room })).then(r => { toast(r.error || { play: `Playing in ${roomName(A.room)}`, next: T("Up next"), add: T("Added to the queue") }[how]); setTimeout(poll, 600); }).catch(() => toast(T("Music Assistant didn't answer")));
  },
  addTo: v => addToSheet(JSON.parse(v)),
  moreOf: v => moreOfSheet(JSON.parse(v)),
  addToDo: (v, t) => {
    if (v === "wholeAlbum") { closeSheet(); return qDo("to_album", { index: +((A.st || {}).playlist_cur_index || 0), album_id: +JSON.parse(t.closest("[data-ctx]").dataset.ctx).lib || 0 }); } // Now Playing's song: its album around it, playing on
    const holder = t.closest("[data-ctx]"), ctx = JSON.parse(holder.dataset.ctx), c = ctxOf(ctx);
    if (v === "station") return ACT.seedSheet(splitArtist(c.artist));
    if (v === "playlist" && (ctx.k === "away" || (ctx.k === "np" && !(+ctx.id > 0)))) { A.plUrls = ctx.k === "away" ? awayUrls() : [ctx.url]; return openPlaylistPicker("urls"); }
    if (v === "playlist") return openPlaylistPicker((ctx.k === "album" ? "album:" : "track:") + (ctx.k === "album" ? c.id : ctx.id));
    closeSheet();
    if (ctx.k === "away" && v === "later") { // Listen Later keeps it by Qobuz's id, and plays it from there
      const r = c.away;
      return lms("", ["listenlater", "add", "source:qobuz", "svc:qobuz", "albumid:" + r.qid, "artist:" + r.artist, "album:" + r.album].concat(r.year ? ["year:" + r.year] : []).concat(r.cover ? ["artwork:" + r.cover] : []))
        .then(() => { plugRefresh("listenlater"); toast(T("{album} saved to Listen later", { album: r.album })); }).catch(() => toast(T("Listen Later didn't answer")));
    }
    if (ctx.k === "away") return ACT.awayAct(v === "library" ? "keep" : v, t);
    if (ctx.k === "album") {
      if (v === "next") return ACT.nextAlbum(String(c.id));
      if (v === "queue") return ACT.queueAlbum(String(c.id));
      if (v === "later") return ACT.listenLater(String(c.id));
      if (v === "fav") return lms("", ["favorites", "add", "url:db:album.title=" + encodeURIComponent(c.title) + "&contributor.name=" + encodeURIComponent(c.artist), "title:" + c.title]).then(() => toast(`${c.title} is in Lyrion's Favorites`)).catch(noAnswer);
    }
    if (ctx.k === "np") {
      if (v === "library") return api("/api/keep", { url: ctx.url, player: A.room, cover: ctx.cover || "", via: "playing" }).then(r => { toast(r.error ? T("Couldn't add it: {why}", { why: r.error }) : r.song ? (r.result === "already" ? T("{song} is in your songs already", { song: r.song }) : T("{song} is in your songs", { song: r.song })) : r.result === "already" ? `${r.album || "It"} is in the library already` : `${r.album || T("The album")} is in your library`); if (!r.error && r.song) forgetPlaylists(); else if (!r.error) freshShelves(); }).catch(noAnswer);
      if (v === "fav") return lms("", ["favorites", "add", "url:" + ctx.url, "title:" + (ctx.song || "")]).then(() => toast(`${ctx.song || "It"} is in Lyrion's Favorites`)).catch(noAnswer);
    }
  },
  lmPlay: v => lmRun(v, "play", `Playing in ${roomName(A.room)}`),
  lmNext: v => lmRun(v, "add-hold", T("Up next")),
  lmAdd: v => lmRun(v, "add", T("Added to the queue")),
  lmDo: v => lmRun(v, "do", ""),
  lmCheck: (v, t) => {
    const got = lmItem(v), x = got[0]; if (!x) return;
    const on = !+x.checkbox, a = (x.actions || {})[on ? "on" : "off"]; if (!a) return;
    x.checkbox = on ? 1 : 0; t.classList.toggle("on", on);
    lms(A.room || "", lmArgs(a.cmd, a.params)).catch(noAnswer);
  },
  // Lyrion's own menu for a track or an album (what every plugin adds there: ratings, lyrics, favourites, its biography…)
  lmInfo: v => {
    const k = v.split(":")[0], id = v.slice(k.length + 1), inSheet = $("#lm-sheet");
    if (!inSheet) openSheet(`<div class="kicker">${T("From Lyrion")}</div><h3>${k === "album" ? esc((A.byId.get(+id) || [])[1] || T("The album")) : k === "queue" ? esc((((A.st || {}).playlist_loop || []).find(x => +x["playlist index"] === +id) || {}).title || T("The song")) : T("The track")}</h3><div id="lm-sheet">${gathering("small")}</div>`);
    else { inSheet.innerHTML = gathering("small"); const b = $(".lm-more-open"); if (b) b.remove(); }
    lmItems(k === "album" ? ["albuminfo", "items"] : ["trackinfo", "items"], k === "album" ? { album_id: id } : k === "queue" ? { playlist_index: id } : { track_id: id }, 0, 100)
      .then(r => { const box = $("#lm-sheet"); if (box) lmDraw(box, "sheet", r, "", true); }).catch(() => { const box = $("#lm-sheet"); if (box) box.innerHTML = `<p class="dim">${SERVER()} didn't answer.</p>`; });
  },
  roomPower: (v, t) => { const on = t.classList.contains("on"); lms(v, ["power", on ? 0 : 1]).then(() => { t.classList.toggle("on", !on); toast(`${roomName(v)} ${on ? "off" : "on"}`); if (v === A.room) setTimeout(poll, 400); }).catch(noAnswer); },
  sleepSheet: () => {
    const left = +(A.st || {}).will_sleep_in || 0;
    openSheet(`<div class="kicker">${T("Sleep")}</div><h3>${esc(roomName(A.room))}</h3>${left ? `<div class="dim">${T("Stops in {m} min.", { m: Math.ceil(left / 60) })}</div>` : ""}
      <div class="acts col">${[15, 30, 45, 60, 90].map(m => `<button class="btn ghost" data-act="sleepSet" data-v="${m * 60}">${T("{m} min", { m })}</button>`).join("")}
      <button class="btn ghost" data-act="sleepSet" data-v="end">${T("At the end of this song")}</button>${left ? `<button class="btn" data-act="sleepSet" data-v="0">${T("Cancel the timer")}</button>` : ""}</div>`);
  },
  sleepSet: v => {
    closeSheet();
    const st = A.st || {}, secs = v === "end" ? Math.max(1, Math.round((+st.duration || 0) - (+st.time || 0))) : +v;
    lms(A.room, ["sleep", secs]).then(() => { toast(secs ? T("Stops in {m} min.", { m: Math.ceil(secs / 60) }) : T("Timer off")); setTimeout(poll, 400); }).catch(noAnswer);
  },
  shuffleSet: v => send(["playlist", "shuffle", v]),
  queueClear: () => openSheet(`<div class="kicker">${T("The queue")}</div><h3>${T("Clear it?")}</h3><div class="dim">Everything in ${esc(roomName(A.room))}'s queue goes, the song playing too.</div>
    <div class="acts col"><button class="btn danger-solid" data-act="queueClearDo">${icon("trash")} ${T("Clear the queue")}</button><button class="btn ghost" data-act="closeSheet">${T("Keep it")}</button></div>`),
  queueClearDo: () => { closeSheet(); qDo("clear"); },

  lmChoice: v => {
    const p = v.split(":"), j = +p.pop(), got = lmItem(p.join(":")), x = got[0]; if (!x) return;
    const c = x.actions.do.choices[j]; if (!c) return;
    lms(A.room || "", lmArgs(c.cmd, c.params || {})).then(() => { x.selectedIndex = j + 1; lmRefresh(); toast(x.choiceStrings[j]); }).catch(noAnswer);
  },
  lmMore: v => {
    const got = lmItem(v), x = got[0]; if (!x) return;
    const a = lmAction(x, got[1], "more"); if (!a) return;
    openSheet(`<div class="kicker">${T("More")}</div><h3>${esc(String(x.text || "").split("\n")[0])}</h3><div id="lm-sheet">${gathering("small")}</div>`);
    lmItems(a.cmd, a.params, 0, 100)
      .then(r => { const box = $("#lm-sheet"); if (box) lmDraw(box, "sheet", r, "", /^(trackinfo|albuminfo|artistinfo|genreinfo|yearinfo)$/.test(a.cmd[0])); }).catch(() => { const box = $("#lm-sheet"); if (box) box.innerHTML = `<p class="dim">${SERVER()} didn't answer.</p>`; });
  },
  trackWho: (v, t) => { // a track's credits, opened under it (and closed again)
    const row = t.closest(".trk"), open = row.nextElementSibling;
    if (open && open.classList.contains("trk-credits")) { open.remove(); t.classList.remove("on"); return; }
    const by = []; JSON.parse(v).forEach(x => { const had = by.find(b => b[1] ? b[1] === x[1] : norm(b[0]) === norm(x[0])); if (had) had[2].push(x[2]); else by.push([x[0], x[1], [x[2]]]); });
    row.insertAdjacentHTML("afterend", `<div class="trk-credits">${by.map(b => `<div class="tc"><span>${esc(b[2].join(", "))}</span>${b[1] ? personLink({ name: b[0], mbid: b[1] }) : tagLink({ name: b[0] })}</div>`).join("")}</div>`);
    t.classList.add("on");
  },
  discFilter: v => { // the discography's filter, on every page drawn (this device remembers it)
    device.set("disc", v);
    document.querySelectorAll(".disc").forEach(d => { d.dataset.f = v; });
    document.querySelectorAll(".disc-bar button").forEach(b => b.classList.toggle("on", b.dataset.v === v));
  },
  magTab: (v, t) => {
    const art = t.closest(".mag"); store.set(t.dataset.store || "sq-mag-tab", v); const view = t.closest(".view"); if (view) view.magTab = v;
    art.querySelectorAll(".mag-tabs button").forEach(b => b.classList.toggle("on", b === t));
    art.querySelectorAll(".mag-page").forEach(p => { p.hidden = p.dataset.tab !== v; });
  },
  recentAll: () => { store.set("sq-sort", "added"); digSet("albums", {}); const v = A.views.get("#/albums"); if (v) { v.el.remove(); A.views.delete("#/albums"); } location.hash = "#/albums"; },
  versions: v => {
    const a = A.byId.get(+v); if (!a) return;
    openSheet(`<div class="kicker">${T("Versions")}</div><h3>${esc(a[1])}</h3><div class="dim">${esc(a[2])}</div>
      <div class="rooms">${versionsOf(a).map((x, i) => versionRow(x, i, +v)).join("")}</div>
      <p class="plan-note">${T("The best-sounding version is shown; you can spin the others from here.")}</p>`);
  },
  focusOpen: () => { (A.heard ? Promise.resolve() : loadHeard()).then(openFocus); },
  recMine: v => { // which of the artist's albums on the shelves this record is
    const x = JSON.parse(v), mine = albumsBy(x[0]).filter(a => !a.archive && !a.vinyl);
    openSheet(`<div class="kicker">${T("It's one of mine…")}</div><h3>${esc(x[1])}</h3><p class="plan-note">${T("Which of your albums is it? From now on it's treated as that album, whatever either is called.")}</p>
      <div class="rooms">${mine.map(a => `<button class="room-go" data-act="recSame" data-v="${esc(JSON.stringify([x[0], x[1], albumKey(a), a[1]]))}"><img src="${cover(a[4], 150)}" alt=""><span><b>${esc(a[1])}</b><em>${a[3] || ""}</em></span></button>`).join("")}</div>`);
  },
  recSame: v => { const x = JSON.parse(v); recLink({ what: "same", who: norm(x[0]), svc: recordKey(x[1], x[0]), album: x[2], title: x[1] }, T("The same as your {album}", { album: x[3] })).then(() => { closeSheet(); history.back(); }); },
  recApart: v => { const x = JSON.parse(v); recLink({ what: x[3] ? "forget" : "apart", who: norm(x[0]), svc: recordKey(x[1], x[0]), album: x[2], title: x[1] }, x[3] ? T("Undone") : T("Listed separately")); },
  digOpen: v => { A.digOpen = A.digOpen === v ? "" : v; (A.heard ? Promise.resolve() : loadHeard()).then(() => digRedraw(v)); },
  digPick: v => {
    const a = v.indexOf("|"), b = v.indexOf("|", a + 1), page = v.slice(0, a), f = v.slice(a + 1, b), val = v.slice(b + 1);
    const st = JSON.parse(JSON.stringify(digState(page))), l = st[f] = st[f] || [], i = l.map(String).indexOf(val);
    if (i >= 0) l.splice(i, 1); else l.push(val);
    if (!l.length) delete st[f];
    if (f === "genre") delete st.sub; // its genres were the family's
    digSet(page, st);
    (f === "heard" && !A.heard ? loadHeard() : Promise.resolve()).then(() => digRedraw(page));
  },
  digClear: v => { digSet(v, {}); digRedraw(v); },
  digStation: v => { // the dig as a station: it stays on the shelves to begin with (Beyond your library, on its sheet)
    const box = current && current.el.querySelector(".dig-name"), name = box ? box.value.trim() : "";
    if (!name) { toast(T("Name it first")); return box && box.focus(); }
    const st = JSON.parse(JSON.stringify(digState(v)));
    api("/api/station-edit", { what: "new", name, blurb: digWords(v, st), dig: { page: v, f: st } }).then(r => {
      if (r.error) return toast(r.error);
      loadStations().then(() => { toast(T("{name} is a station now, in Stations", { name })); redrawDiscover(); redrawStations(); openStation(r.key); });
    }).catch(() => toast(T("The server didn't take it")));
  },
  digKeep: v => {
    const box = current && current.el.querySelector(".dig-name"), name = box ? box.value.trim() : ""; if (!name) return box && box.focus();
    const saved = focusSaved().filter(f => !(norm(f.name) === norm(name) && (f.page || "albums") === v)); saved.push({ name, f: JSON.parse(JSON.stringify(digState(v))), page: v });
    keepFocuses(saved); toast(T("Dig kept as {name}, on every device", { name })); digRedraw(v);
  },
  digUse: v => { const i = v.indexOf("|"), f = focusSaved()[+v.slice(i + 1)]; if (f) { digSet(v.slice(0, i), JSON.parse(JSON.stringify(f.f))); digRedraw(v.slice(0, i)); } },
  digForget: v => { const i = v.indexOf("|"), saved = focusSaved().slice(); saved.splice(+v.slice(i + 1), 1); keepFocuses(saved).then(() => digRedraw(v.slice(0, i))); },
  digPlay: v => {
    const ids = v === "vinyl" ? A.vinylShown.filter(r => r[8]).map(r => r[8]) : (A.digShown || []).filter(a => !a.archive && !a.vinyl).map(a => a[0]), room = A.room;
    if (!ids.length) return toast(T("Nothing in the dig to spin"));
    toast(T("Making a mix…"));
    inOrder().then(() => (A.radio[room] ? null : setRadio(true))).then(() => api("/api/play-albums", { ids, player: room }))
      .then(r => { toast(r.error || T("A mix from {n} in {room}, then {mix}", { mix: MIX(), n: nn(ids.length, "album"), room: roomName(room) })); setTimeout(poll, 500); }).catch(() => toast(T("The server didn't answer")));
  },
  focusPick: (v, t) => {
    const f = t.dataset.f, list = A.focus[f] = A.focus[f] || [], i = list.indexOf(v);
    if (i >= 0) list.splice(i, 1); else list.push(v);
    focusChanged(); openFocus();
  },
  focusShow: () => { closeSheet(); if (location.hash !== "#/albums") location.hash = "#/albums"; main().scrollTop = 0; },
  focusClear: () => { A.focus = {}; focusChanged(); openFocus(); },
  focusPlay: () => {
    const ids = focusList().filter(a => !a.archive).map(a => a[0]), room = A.room; closeSheet();
    if (!ids.length) return toast(T("Nothing in the dig to spin"));
    toast(T("Making a mix…"));
    inOrder().then(() => (A.radio[room] ? null : setRadio(true))).then(() => api("/api/play-albums", { ids, player: room }))
      .then(r => { toast(r.error || T("A mix from {n} in {room}, then {mix}", { mix: MIX(), n: nn(ids.length, "album"), room: roomName(room) })); setTimeout(poll, 500); }).catch(() => toast(T("The server didn't answer")));
  },
  focusSave: () => {
    const name = ($("#focus-name").value || "").trim(); if (!name) return;
    const saved = focusSaved().filter(f => norm(f.name) !== norm(name)); saved.push({ name, f: JSON.parse(JSON.stringify(A.focus)) });
    keepFocuses(saved); toast(`Dig kept as ${name}, on every device`); focusChanged(); openFocus();
  },
  focusUse: v => { const f = focusSaved()[+v]; if (!f) return; A.focus = JSON.parse(JSON.stringify(f.f)); closeSheet(); focusChanged(); if (location.hash !== "#/albums") location.hash = "#/albums"; },
  focusForget: v => { const saved = focusSaved().slice(); saved.splice(+v, 1); keepFocuses(saved); focusChanged(); openFocus(); },
  focusMix: v => { const f = focusSaved()[+v]; if (!f) return; const was = A.focus; A.focus = JSON.parse(JSON.stringify(f.f)); (A.focus.heard && !A.heard ? loadHeard() : Promise.resolve()).then(() => { ACT.focusPlay(); A.focus = was; }); },
  signalPath: () => openSignalPath(),
  levelSet: (v, t) => {
    const room = A.room;
    lms(room, ["playerpref", "replayGainMode", v]).then(() => {
      t.parentNode.querySelectorAll("button").forEach(b => b.classList.toggle("on", b === t));
      toast(`Volume leveling ${v === "0" ? "off" : "by " + LEVELS[+v][1].toLowerCase()} in ${roomName(room)}`);
    }).catch(noAnswer);
  },
  discReset: () => saveSettings({ discover_order: [] }, T("Each look has its own order again")),
  lyrionBack: (v, t) => { const f = t.closest(".lyrion-frame").querySelector("iframe"); f.src = R("/lyrion-web/plugins/Extensions/settings/basic.html"); },
  lyrionSave: (v, t) => { const f = t.closest(".lyrion-frame").querySelector("iframe"); try { f.contentDocument.getElementById("saveSettings").click(); toast(T("Saved")); } catch (e) { toast(T("The server didn't take it")); } },
  setTab: (v, t) => { device.set("settab", v); const box = t.closest(".settings"); box.setAttribute("data-on", v);
    if (v === "lyrion") lyrionFrame($("#set-lyrion-frame", box), "/plugins/Extensions/settings/basic.html");
    if (v === "ma") maSettings($("#ma-body", box));
    Array.from(box.querySelectorAll(".set-tabs button")).forEach(b => b.classList.toggle("on", b.dataset.v === v)); main().scrollTop = 0; },
  seedSheet: v => { if (!v) return; (A.stations ? Promise.resolve() : loadStations()).then(() => seedSheet(v)); },
  seedToggle: (v, t) => { t.classList.toggle("on"); seedLabel(); },
  seedGo: v => {
    const title = (($("#st-new") || {}).value || "").replace(/\s+/g, " ").trim(), picks = Array.from(document.querySelectorAll("#sheet .gpick"));
    const edits = picks.filter(b => b.classList.contains("on") !== !!b.dataset.was).map(b => ({ what: b.classList.contains("on") ? "add" : "remove", key: b.dataset.v, artist: v, name: b.textContent }));
    const have = title && ((A.stations && A.stations.stations) || []).find(st => norm(st.name) === norm(title));
    const made = !title ? Promise.resolve(null) : have ? Promise.resolve({ key: have.key }) : api("/api/station-edit", { what: "new", name: title });
    made.then(r => {
      if (r && r.error) return toast(r.error);
      if (r && r.key && !edits.some(e => e.key === r.key)) edits.push({ what: "add", key: r.key, artist: v, name: title });
      if (!edits.length) return closeSheet();
      closeSheet();
      return edits.reduce((go, e) => go.then(() => api("/api/station-edit", { what: e.what, key: e.key, artist: e.artist })), Promise.resolve()).then(() => loadStations()).then(() => {
        redrawDiscover(); redrawStations();
        Array.from(document.querySelectorAll(".seed-btn")).forEach(b => b.classList.toggle("on", isSeed(b.dataset.v)));
        const adds = edits.filter(e => e.what === "add").map(e => e.name), offs = edits.filter(e => e.what === "remove").map(e => e.name);
        toast(adds.length ? `${v} seeds ${adds.join(", ")}` : `${v} is off ${offs.join(", ")}`);
      });
    }).catch(() => toast(T("The server didn't answer")));
  },
  seedRemove: v => { const k = $("#sheet [data-station]").dataset.station; stationEdit({ what: "remove", key: k, artist: v }).then(() => openStation(k)); },
  stationRename: () => {
    const k = $("#sheet [data-station]").dataset.station, st = A.stations.stations.find(x => x.key === k);
    ask({ kicker: T("Station"), title: T("Rename"), fields: [{ label: T("Its name"), value: st.name, max: 60 }, { label: T("A line about it (optional)"), value: st.blurb || "", max: 120 }], ok: T("Save"), back: () => openStation(k) })
      .then(v => { if (v) stationEdit({ what: "rename", key: k, name: v[0], blurb: v[1] }).then(() => openStation(k)); });
  },
  stationDelete: () => {
    const k = $("#sheet [data-station]").dataset.station, st = A.stations.stations.find(x => x.key === k);
    ask({ kicker: T("Station"), title: T("Delete {name}?", { name: esc(st.name) }), note: T("Its seed artists go with it."), ok: T("Delete"), danger: true, back: () => openStation(k) })
      .then(ok => { if (ok) stationEdit({ what: "delete", key: k }, `${st.name} is gone`); });
  },
  apSet: v => { const i = v.indexOf(":"), ch = {}; ch[v.slice(0, i)] = +v.slice(i + 1); saveSettings({ autoplay: ch }); },
  apXmas: v => saveSettings({ autoplay: { xmas: v } }),
  apRoom: v => { const again = () => current && current.kind === "settings" && drawApRooms(current.el, true);
    setRadio(!isSq(A.radio[v]), v).catch(again); again(); },
  apToggle: v => { const ch = {}; ch[v] = !A.cfg.autoplay[v]; saveSettings({ autoplay: ch }); },
  apTry: (v, t) => { const box = t.closest("[data-preview]"), i = v.indexOf(":"), over = Object.assign({}, box.apOver || {}); over[v.slice(0, i)] = +v.slice(i + 1); stationPreview(box.dataset.preview, over); },
  apAgain: (v, t) => { const box = t.closest("[data-preview]"); stationPreview(v, box && box.apOver); },
  stationPreview: v => stationPreview(v),
  // a song in a station's preview: Less often, or ban it or its artist; the preview is asked again without it, in place
  apSongOpen: (v, t) => { const a = t.closest(".ap-song").querySelector(".ap-song-acts"); a.hidden = !a.hidden; },
  apSongDo: (v, t) => {
    const d = t.dataset, box = $("#sheet [data-preview]"), k = box && box.dataset.preview, over = box && box.apOver;
    (v === "less" ? api("/api/lean", { kind: "track", artist: d.artist, title: d.title, way: "less" }) : api("/api/ban", { kind: v, artist: d.artist, title: v === "track" ? d.title : "", player: A.room }).then(r => { loadBans(); return r; }))
      .then(r => {
        if (r && r.error) return toast(r.error);
        toast(v === "less" ? T("Less often: {what}", { what: d.title }) : v === "track" ? `The squatch will steer well clear of "${d.title}"` : `The squatch will steer well clear of ${d.artist}`);
        t.closest(".ap-song").classList.add("ap-gone");
        if (k) stationPreview(k, over, 1);
      }).catch(() => toast(T("The server didn't answer")));
  },
  leanDo: (v, t) => {
    const d = t.dataset; closeSheet();
    api("/api/lean", { kind: d.kind, artist: d.artist, title: d.title || "", way: v }).then(r => {
      if (r.error) return toast(r.error);
      toast(v === "less" ? T("Less often: {what}", { what: d.title || d.artist }) : T("More often: {what}", { what: d.title || d.artist }));
      if (current && current.kind === "settings") drawLeans(current.el);
    }).catch(() => toast(T("The server didn't answer")));
  },
  leanUndo: (v, t) => api("/api/lean", { kind: t.dataset.kind, key: v, way: "none" })
    .then(() => { toast(T("As before")); if (current && current.kind === "settings") drawLeans(current.el); }).catch(() => toast(T("The server didn't answer"))),
  askCancel: () => { const a = A.ask; A.ask = null; if (a && a.back) a.back(); else closeSheet(); if (a) a.done(null); },
  stationNew: () => {
    ask({ kicker: T("New station"), title: T("Name it"), note: T("Then add a few artists who set its mood."), fields: [{ placeholder: T("Late night, Sunday morning…"), max: 60 }], ok: T("Make it") })
      .then(v => { if (v) stationEdit({ what: "new", name: v[0] }).then(r => { if (r && r.key) openStation(r.key); }); });
  },
  stationDeep: v => {
    const st = A.stations.stations.find(x => x.key === v); if (!st) return;
    api("/api/station-edit", { what: "deep", key: v, on: !st.deep }).then(r => { if (r.error) return toast(r.error); st.deep = !st.deep; openStation(v); })
      .catch(() => toast(T("The server didn't take it")));
  },
  stationBeyond: v => {
    const st = A.stations.stations.find(x => x.key === v); if (!st) return;
    api("/api/station-edit", { what: "beyond", key: v, on: !st.beyond }).then(r => { if (r.error) return toast(r.error); st.beyond = !st.beyond; openStation(v); })
      .catch(() => toast(T("The server didn't take it")));
  },
  stationGo: v => {
    const st = A.stations.stations.find(x => x.key === v); closeSheet(); toast(`Starting ${st.name} in ${roomName(A.room)}…`);
    api("/api/station", { key: v, player: A.room, ids: st.dig ? digAlbums(st.dig) : undefined }).then(r => {
      if (r.error || !r.ok) return toast(r.error || T("The station didn't start"));
      toast(T("{name} is on in {room}", { name: st.name, room: roomName(A.room) }) + (r.seeds && r.seeds.length ? ": " + r.seeds.join(", ") + (r.beyond ? T(", then {mix}", { mix: MIX(), Mix: MIX(1) }) : "") : ""));
      setTimeout(poll, 600);
    }).catch(() => toast(T("Home Assistant didn't answer")));
  },
  restore: (v, t) => {
    t.disabled = true; t.textContent = T("Putting back…");
    api("/api/restore", { id: +v, player: A.room }).then(r => {
      if (r.error) { toast(T("Couldn't put it back")); t.disabled = false; t.textContent = T("Put back"); return; }
      toast(`${r.album} is going back into your library` + (r.kept ? ` (${r.kept} ${r.kept === 1 ? "file was" : "files were"} already there again, left as they are)` : "") + "; " + T("{server} shows it in a minute or two", { server: SERVER() }));
      VIEWS.removed(current.el);
      freshShelves(); dropOtherViews(); // the server follows Lyrion as it takes the album back: so does the app
    }).catch(() => { toast(T("The server didn't answer")); t.disabled = false; t.textContent = T("Put back"); });
  },
  // taking an album off the shelves: the first tap says exactly what will happen, the second does it
  removeAsk: v => {
    openSheet(`<div class="kicker">${T("Remove from the library")}</div><h3>${T("Looking&hellip;")}</h3>`);
    api("/api/removal?id=" + v).then(r => {
      if (r.error) { closeSheet(); return toast(`Couldn't find that album in ${SERVER()}`); }
      const what = [];
      if (r.ma) what.push(r.local ? T("Takes it out of Music Assistant's library. Its files stay where they are, so Music Assistant may bring it back when it next scans them.") : `Takes it out of Music Assistant's library (and your ${SVC()} favorites, when Music Assistant syncs back to it).`);
      if (r.qobuz && !r.ma) what.push(`Takes it out of your ${SVC()} favorites.`);
      if (r.files) what.push(`Moves its ${nn(r.files, "file")}${r.copies > 1 ? ` (${r.copies} copies)` : ""} to <b>${esc(r.to)}</b>, out of Lyrion's sight. Nothing is deleted: they can be put back.`);
      if (!what.length) what.push(`${SERVER()} holds nothing for it that this can remove.`);
      openSheet(`<div class="kicker">${T("Remove from the library")}</div><h3>${esc(r.album)}</h3><div class="dim">${esc(r.artist)}</div>
        <ul class="plan">${what.map(w => `<li>${w}</li>`).join("")}${r.versions_left ? `<li>Only this version goes: ${r.versions_left === 1 ? T("the other version stays") : `the other ${r.versions_left} versions stay`} in your library.</li>` : ""}<li>${T("Its rating is kept.")}</li></ul>
        <div class="acts col">${r.ma || r.qobuz || r.files ? `<button class="btn danger-solid" data-act="removeDo" data-v="${v}">${icon("trash")} ${T("Remove it")}</button>` : ""}<button class="btn ghost" data-act="closeSheet">${T("Keep it")}</button></div>`);
    }).catch(() => { closeSheet(); toast(T("{server} didn't answer", { server: SERVER() })); });
  },
  removeDo: v => {
    const a = A.byId.get(+v); closeSheet(); toast(`Removing ${a ? a[1] : T("the album")}…`);
    api("/api/remove", { id: +v, player: A.room }).then(r => {
      if (r.error) return toast(T("{server} wouldn't remove it", { server: SERVER() }));
      // the shelves as the server now has them (another version, if any, standing in), every page drawn again when next opened
      loadLibrary().then(() => { Array.from(A.views.keys()).forEach(h => { const view = A.views.get(h); if (view !== current) { view.el.remove(); A.views.delete(h); } }); back(); });
      toast(`${r.album} is out of your library` + (r.qobuz ? ` and out of your ${SVC()} favorites` : "") + (r.moved ? `; ${nn(r.moved, "file")} moved to the back of the cave (music-removed). Nothing's thrown away` : "") + (r.problems.length ? ` (${r.problems[0]})` : ""));
    }).catch(noAnswer);
  },
  setLook: v => {
    device.set("look", v); applyDevice();
    Array.from(A.views.keys()).forEach(h => { const view = A.views.get(h); if (view !== current) { view.el.remove(); A.views.delete(h); } }); // every page drawn again in its new look
    if (current && current.kind === "settings") drawSettings(current.el);
    toast(v === "magazine" ? T("This device reads like a magazine now") : T("This device is back to the classic look"));
  },
  setOsk: () => { device.set("osk", !oskOn()); if (!oskOn()) oskHide(); if (current && current.kind === "settings") drawSettings(current.el); },
  // a phone's More: the pages that don't fit its six tabs, those this house shows (QA 2026-12-20: eight tabs 43px wide,
  // and no Search or Queue among them)
  railMore: (v, t, e) => {
    if (e) e.preventDefault();
    const links = Array.from(document.querySelectorAll("#rail a[data-tab]")).filter(a => MORE_TABS.indexOf(a.dataset.tab) >= 0 && !a.hidden && !a.classList.contains("phone-pick"));
    openSheet(`<div class="kicker">${T("More")}</div><div class="acts col more-list">${links.map(a => `<a class="btn ghost ${a.classList.contains("badged") ? "badged" : ""}" href="${a.getAttribute("href")}" data-act="closeSheet">${a.querySelector("i, svg") ? a.querySelector("i, svg").outerHTML : ""} ${esc(a.querySelector("span").textContent)}</a>`).join("")}</div>`);
  },
  searchOpen: () => {
    if (current && current.kind === "search") { const q = $("#q"); if (q) q.focus(); return; }
    A.searchFrom = $("#np").hidden ? (current ? current.kind : "") : "np";
    if (!$("#np").hidden) closeNp();
    const s = A.views.get("#/search"); if (s) { s.el.remove(); A.views.delete("#/search"); } // drawn afresh: the order follows where it was opened
    if (!A.playlists) playlistsList().catch(() => {});
    // iPad Safari brings up the cursor and keyboard only for a field focused during the tap itself, and the search
    // field is drawn a moment later: a stand-in takes the focus now, and the field takes it over from there
    if (!oskOn()) { const stand = document.createElement("input"); stand.setAttribute("aria-hidden", "true"); stand.style.cssText = "position:fixed;top:0;left:0;width:1px;height:1px;opacity:0;font-size:16px;border:0;padding:0"; document.body.appendChild(stand); stand.focus(); setTimeout(() => stand.remove(), 1500); }
    location.hash = "#/search";
  },
  searchClear: () => {
    const q = $("#q");
    if (q && q.value) { q.value = ""; runSearch(current.el, ""); q.focus(); } else ACT.searchClose();
  },
  searchClose: () => { if (history.length > 1 && A.searchFrom !== undefined) history.back(); else location.hash = "#/"; },
  searchFor: v => { const q = $("#q"); if (q) { q.value = v; runSearch(current.el, v); } },
  // an artist's page come back empty: the server lets go of what it didn't find and asks again; the page drawn afresh
  mbSearchAgain: () => { if (A.mbAgain) A.mbAgain(); },
  lookAgainHere: () => { const h = location.hash, cur = A.views.get(h); if (cur) { cur.el.parentNode.removeChild(cur.el); A.views.delete(h); } route(); },
  lookAgainArtist: v => {
    document.querySelectorAll(".look-again").forEach(b => { b.disabled = true; b.textContent = "Looking\u2026"; });
    api("/api/artist?again=1&name=" + encodeURIComponent(v)).catch(() => {}).then(() => {
      A.profiles.delete(norm(v));
      const h = location.hash, cur = A.views.get(h);
      if (cur) { cur.el.parentNode.removeChild(cur.el); A.views.delete(h); }
      route();
    });
  },
  findWork: v => { lastQ = v; const s = A.views.get("#/search"); if (s) { s.el.remove(); A.views.delete("#/search"); } location.hash = "#/search"; },
  addToPlaylist: v => openPlaylistPicker(v),
  plPick: (v, t) => {
    const what = t.closest("[data-what]").dataset.what.split(":"), body = { playlist_id: v ? plId(v) : null };
    if (!v) return ask({ kicker: T("New playlist"), title: T("Name it"), fields: [{ max: 80 }], ok: T("Make it") }).then(n => { if (n) ACT.plPickNamed(what, body, n[0]); });
    ACT.plPickNamed(what, body, "");
  },
  plPickNamed: (what, body, name) => {
    if (name) body.name = name;
    if (what[0] === "urls") body.urls = A.plUrls || []; // songs off the shelves, by their addresses
    else body[what[0] === "album" ? "album_id" : "track_id"] = +what[1];
    closeSheet();
    api("/api/playlist-add", body).then(r => { if (r.error) return toast(T("{server} wouldn't add it", { server: SERVER() })); toast(body.name ? T("Added {n} to {name}", { n: nn(r.added, "track"), name: body.name }) : T("Added {n}", { n: nn(r.added, "track") })); forgetPlaylists(); })
      .catch(noAnswer);
  },
  playPlaylist: v => { const p = v.split(":"); inOrder().then(() => send(["playlistcontrol", "cmd:load", "playlist_id:" + p[0], "play_index:" + p[1]], T("Spinning the playlist"))); },
  plRemove: v => { const p = v.split(":"); api("/api/playlist-do", { what: "remove", playlist_id: plId(p[0]), index: +p[1] }).then(r => {
    forgetPlaylists();
    const now = String(r.playlist_id || p[0]);
    if (now !== p[0]) return playlistsList().then(() => location.replace("#/playlist/" + now)); // a service's, brought into Music Assistant's library by the change
    VIEWS.playlist(current.el, p[0]);
  }); },
  playlistMenu: v => { const p = (A.playlists || []).find(x => String(x.id) === v) || {}, can = p.can || [];
    openSheet(`<div data-pl="${v}"><div class="kicker">${T("Playlist")}</div><h3>${esc(p.name || "")}</h3>
    <div class="acts col">${can.indexOf("rename") >= 0 ? `<button class="btn ghost" data-act="plRename" data-v="${v}">${T("Rename")}</button>` : ""}${can.indexOf("delete") >= 0 ? `<button class="btn ghost danger" data-act="plDelete" data-v="${v}">${T("Delete the playlist")}</button>` : ""}</div></div>`); },
  plRename: v => {
    const p = (A.playlists || []).find(x => String(x.id) === v) || {};
    ask({ kicker: T("Playlist"), title: T("Rename"), fields: [{ value: p.name || "", max: 80 }], ok: T("Save"), back: () => ACT.playlistMenu(v) }).then(n => { if (!n) return; const name = n[0];
    api("/api/playlist-do", { what: "rename", playlist_id: +v, name: name }).then(() => { forgetPlaylists(); (A.playlists || []).forEach(p => { if (String(p.id) === v) p.name = name; }); VIEWS.playlist(current.el, v); }); });
  },
  plDelete: v => {
    const p = (A.playlists || []).find(x => String(x.id) === v) || {};
    ask({ kicker: T("Playlist"), title: T("Delete {name}?", { name: esc(p.name || T("this playlist")) }), note: T("Its tracks stay in the library."), ok: T("Delete"), danger: true, back: () => ACT.playlistMenu(v) })
      .then(ok => { if (ok) api("/api/playlist-do", { what: "delete", playlist_id: +v }).then(() => { forgetPlaylists(); toast(T("Playlist deleted")); location.hash = "#/playlists"; }); });
  },
  plNew: () => {
    ask({ kicker: T("New playlist"), title: T("Name it"), fields: [{ max: 80 }], ok: T("Make it") }).then(n => { if (!n) return; const name = n[0];
    api("/api/playlist-do", { what: "new", name: name }).then(r => {
      if (r.error && !r.playlist_id) return toast(T("{server} wouldn't make it", { server: SERVER() }));
      if (r.error) toast(T("There's one by that name already: here it is"));
      forgetPlaylists(); playlistsList().then(() => { location.hash = "#/playlist/" + r.playlist_id; });
    }).catch(noAnswer); });
  },
  saveQueue: () => {
    ask({ kicker: T("Save the queue"), title: T("As a playlist called"), fields: [{ max: 80 }], ok: T("Save") }).then(n => { if (!n) return; const name = n[0];
    api("/api/playlist-do", { what: "save", name: name, player: A.room }).then(r => { if (r.error) return toast(T("Couldn't save the queue: {why}", { why: r.error })); forgetPlaylists(); toast(`Saved as ${name}`); }).catch(noAnswer); });
  },
  trackDo: (v, t) => {
    const p = t.closest("[data-track]").dataset.track.split(":");
    albumData(p[0]).then(d => {
      const tr = d.tracks[+p[1]]; closeSheet();
      if (v === "play") ACT.playTrack(p.join(":"));
      else if (v === "next") queueNext({ cmd: ["playlistcontrol", "cmd:add", "track_id:" + tr.id], unit: "song" }, tr.title);
      else if (v === "queue") queueEnd({ cmd: ["playlistcontrol", "cmd:add", "track_id:" + tr.id] }, tr.title);
      else if (v === "radio") startRadio(tr.id, `Radio from ${tr.title}`);
    });
  },
  // a station of one: the server queues their best songs with a few by artists like them, and the radio carries on from there
  artistRadio: v => {
    const room = A.room, name = (A.artistInfo.get(ak(v)) || [v])[0];
    toast(`Tuning in ${name} radio…`);
    inOrder().then(() => (A.radio[room] ? null : setRadio(true))).then(() => api("/api/artist-radio", { artist: name, player: room })).then(r => {
      if (r.error) return toast(r.error);
      toast(`${name} radio in ${roomName(room)}${r.kin.length ? `, with ${r.kin.slice(0, 3).join(", ")}${r.kin.length > 3 ? " and more" : ""}` : ""}`);
      setTimeout(poll, 500);
    }).catch(() => toast(T("The server didn't answer")));
  },
  radioToggle: () => setRadio(!A.radio[A.room]).catch(() => {}),
  radioSheet: () => radioSheet(),
  radioPick: v => radioPick(v),
  repeat: () => { const r = +(A.st && A.st["playlist repeat"]) || 0; send(["playlist", "repeat", r === 0 ? 2 : r === 2 ? 1 : 0], ["Repeat the one track", T("Repeat off"), "Repeat the queue"][r === 0 ? 2 : r === 2 ? 0 : 1]); },
  npTab: v => { A.npTab = v; drawNpSide(); },
  seekTo: v => send(["time", Math.max(0, +v - 0.3)]),
  syncJoin: v => lms(A.room, ["sync", v]).then(() => { toast(`${roomName(v)} joins ${roomName(A.room)}`); setTimeout(openRooms, 500); }).catch(noAnswer),
  syncLeave: v => lms(v, ["sync", "-"]).then(() => { toast(`${roomName(v)} plays on its own again`); setTimeout(openRooms, 500); }).catch(noAnswer),
  moveTo: v => {
    toast(`Moving the music to ${roomName(v)}…`);
    api("/api/move", { from: A.room, to: v }).then(r => {
      if (r.error) return toast(r.error === "nothing to move" ? "Nothing is playing here" : T("{server} wouldn't move it", { server: SERVER() }));
      ACT.room(v); toast(`Now playing in ${roomName(v)}`);
    }).catch(noAnswer);
  },
  room: (v, t) => { A.room = v; store.set("sq-room", v); if (!(t && t.closest && t.closest(".sheet-rooms"))) closeSheet(); A.st = null; A.curKey = "\u0000"; poll(); loadView().then(() => { if (current && /^(albums|artists)$/.test(current.kind)) redraw(); });
    if (current && current.kind === "settings") { A.lmMenu = null; drawSettings(current.el); } }, // Player settings: the room now playing
  rooms: () => openRooms(),
  sheetRooms: (v, t) => {
    const card = t.closest(".sheet-card"), open = card.querySelector(".sheet-rooms");
    if (open) { open.remove(); t.setAttribute("aria-expanded", "false"); return; }
    const show = () => { (t.closest(".st-top") || t).insertAdjacentHTML("afterend", sheetRoomsHtml()); t.setAttribute("aria-expanded", "true"); };
    if ((A.rooms || []).length) show(); else lms("", ["players", 0, 50]).then(r => { A.rooms = (r.players_loop || []).filter(p => p.connected); show(); }).catch(noAnswer);
  },
  sheetRoomPick: (v, t) => {
    const card = t.closest(".sheet-card"), btn = card.querySelector(".sheet-room");
    ACT.room(v, t);
    const list = card.querySelector(".sheet-rooms"); if (list) list.remove();
    if (btn) { $("span", btn).textContent = roomName(v); btn.setAttribute("aria-expanded", "false"); }
  },
  listenHere: () => { if (hereOn() || A.hereAudio) hereStop(); else hereStart(); },
  toggle: () => { if (A.st) { A.st.mode = A.st.mode === "play" ? "pause" : "play"; A.st.time = position(); A.stAt = Date.now(); paintPlayer(); } if (hereOn()) { if (A.st && A.st.mode === "pause") A.hereAudio.pause(); else A.hereAudio.play().catch(() => {}); } send(["pause"]); },
  next: () => send(["playlist", "index", "+1"]),
  prev: () => send(A.st && A.st.time > 6 ? ["time", 0] : ["playlist", "index", "-1"]),
  jump: v => send(["playlist", "index", v]),
  drop: v => qDo("remove", { indexes: [+v] }),
  // a song in the queue, as the playing one has: ban it or its artist (and out of the queue), a station, next, Lyrion's menu
  // a song in History: spin it again, a station, ban it or its artist (Less often / More often where autoplay is)
  histSong: (v, t) => {
    const x = { artist: t.dataset.artist, title: t.dataset.title, src: t.dataset.src }, who = splitArtist(x.artist || "");
    const row = (act, val, ic, words, attrs) => `<button class="btn ghost" data-act="${act}" data-v="${esc(String(val))}"${attrs || ""}>${icon(ic)} ${words}</button>`;
    const src = ` data-src="${esc(x.src)}" data-title="${esc(x.title)}"`;
    openSheet(`<div><div class="kicker">${T("From History")}</div><h3>${esc(x.title)}</h3><div class="dim">${esc(x.artist)}</div>${trRow(0, 0, { artist: x.artist, title: x.title })}
      <div class="acts col">
      ${x.src && !isMA() ? row("histSpin", "next", "next_up", T("Spin next"), src) + row("histSpin", "queue", "queue", T("End of the queue"), src) : ""}
      ${on("features", "stations") && who ? row("seedSheet", who, "radio_plus", `${T("A station")} <span class="dim">(${esc(who)})</span>`) : ""}
      ${who ? row("banDo", "artist", "ban", `Squatchblock ${esc(who)}`, ` data-artist="${esc(who)}"`) : ""}
      ${row("banDo", "track", "ban", T("Squatchblock this track"), ` data-artist="${esc(x.artist)}" data-title="${esc(x.title)}"`)}
      ${songLeans(x)}</div>
      <p class="plan-note">${T("{Mix} and stations will skip it in every room. Music you play yourself still plays in full. Unblock it in Settings, Squatchblock.", { mix: MIX(), Mix: MIX(1) })}</p></div>`);
  },
  histSpin: (v, t) => { closeSheet(); if (v === "next") return queueNext({ urls: [t.dataset.src], unit: "song" }, t.dataset.title); queueEnd({ urls: [t.dataset.src] }, t.dataset.title); },
  // a How often cell: less or more often, or Squatchblock (out of the queue at once); a lit one, back to as before
  storyMore: (v, t) => { // the rest of a long story, in place; then the plugin's full story, if there is one
    const body = t.closest(".mag-body"); if (!body) return;
    const rest = $(".story-rest", body); if (rest) rest.hidden = false;
    const mai = body.querySelector('.more-story[data-act="story"]'); if (mai) mai.hidden = false;
    t.remove();
  },
  taste: (v, t) => {
    const d = t.dataset, lit = t.classList.contains("on"), box = $("#sheet [data-queue]"), at = box ? +box.dataset.queue : -1, what = d.kind === "artist" ? d.artist : d.title;
    closeSheet();
    const fail = () => toast(T("The server didn't answer"));
    if (v !== "block") return api("/api/lean", lit ? { kind: d.kind, key: d.key, way: "none" } : { kind: d.kind, artist: d.artist, title: d.title, way: v })
      .then(r => { if (r.error) return toast(r.error); toast(lit ? T("As before") : v === "less" ? T("Less often: {what}", { what: what }) : T("More often: {what}", { what: what })); }).catch(fail);
    if (lit) return api("/api/ban", { kind: d.kind, lift: d.key }).then(() => { loadBans(); toast(T("Unblocked")); }).catch(fail);
    api("/api/ban", { kind: d.kind, artist: d.artist, title: d.title, player: A.room }).then(r => { loadBans();
      if (r.error) return toast(r.error);
      const cur = A.qSt ? A.qSt.cur : 0, rows = A.qSt ? [].concat.apply([], A.qSt.blocks.map(b => b.rows)) : [];
      const gone = d.kind === "track" ? [at] : rows.filter(x => qIdx(x) > cur && (d.kind === "album" ? x.album === d.title && x.artist === d.artist : splitArtist(x.artist || "") === d.artist)).map(qIdx);
      if (gone.length && gone[0] >= 0) qDo("remove", { indexes: gone });
      toast(`The squatch will steer well clear of ${what}`);
    }).catch(fail);
  },
  shuffleMode: () => send(["playlist", "shuffle", A.st && +A.st["playlist shuffle"] ? 0 : 1]),
  openNp: () => openNp(),
  closeNp: () => closeNp(),
  fullCredits: v => { location.hash = v; }, // an artist's credits page, from the Magazine artist page's buttons
  // a story off the front page for a while (the server keeps it, for every device); the page drawn again without it
  frontHide: v => {
    api("/api/front-hide", { key: v }).then(() => {
      if (current && current.kind === "discover") MAG.discover(current.el);
      toastAct(T("Off the front page for a while"), T("Put back"), () => api("/api/front-hide", { key: v, undo: true }).then(() => { if (current && current.kind === "discover") MAG.discover(current.el); }));
    }).catch(() => toast(T("The server didn't save it")));
  }
};
// what plays, and so needs a room to play in
const PLAYS = /^(histSpin|playAlbum|nextAlbum|queueAlbum|playTrack|playSong|shuffleArtist|shuffleGenre|stationGo|focusPlay|focusMix|playPlaylist|artistRadio|radioToggle|toggle|next|prev|jump|shuffleMode|repeat|seekTo|trackDo|levelSet|saveQueue)$/;
const playsHere = (act, v) => PLAYS.test(act) || act === "plugPlay" || act === "awayTrack" || act === "awayChip" || (act === "awayAct" && v !== "keep") || (act === "qobuz" && v !== "keep") || (act === "archDo" && /^(play|queue|next)$/.test(v || ""));
document.addEventListener("click", e => {
  const t = e.target.closest("[data-act]");
  if (!t || !ACT[t.dataset.act]) return;
  e.preventDefault(); e.stopPropagation();
  const act = t.dataset.act, v = t.dataset.v;
  if (!A.room && playsHere(act, v)) return withRoom(() => ACT[act](v, t, e));
  ACT[act](v, t, e);
});
// no room yet (no player was on when this screen opened): Lyrion asked again, and the first player on taken; none, said so
function withRoom(go) {
  lms("", ["players", 0, 50]).then(r => {
    A.rooms = (r.players_loop || []).filter(p => p.connected);
    const p = A.rooms.find(x => x.modelname !== "Group") || A.rooms[0];
    if (!p) return toast(`The squatch can't find a single speaker. Turn on one ${SERVER()} knows, then try again`);
    A.room = p.playerid; A.curKey = "\u0000"; poll(); go();
  }).catch(() => toast(T("{server} isn't answering", { server: SERVER() })));
}
// an artist's page asked for as the finger lands, so it is often there by the time the tap ends
document.addEventListener("touchstart", e => {
  const a = e.target.closest && e.target.closest('a[href^="#/"]');
  if (!a) return;
  const h = a.getAttribute("href");
  if (h.indexOf("#/artist/") === 0) profile(decodeURIComponent(h.slice(9))).catch(() => {});
  else if (h.indexOf("#/album/") === 0) albumData(h.slice(8)).catch(() => {});
}, { passive: true });

/* Radio: when a room's queue runs out it keeps going with more like it. With Squatchmix, on is Squatchmix in that room
   (and Lyrion's Don't Stop the Music off there); a room with Lyrion's own radio on shows on too, and off turns that off.
   Without, it is Lyrion's: off is provider 0, on the provider the room had before, else LastMix. */
const DSTM = "plugin.dontstopthemusic:provider";
A.radio = {};
// Squatchmix in a room: "sq" song by song, "sqa" a whole record at a time
const isSq = v => v === "sq" || v === "sqa";
function readRadio(room) {
  if (apOn()) return api("/api/room-radio", { player: room }).then(r => (r.on ? (A.radio[room] = r.mode === "albums" ? "sqa" : "sq") : lmsRadio(room)));
  return lmsRadio(room);
}
function lmsRadio(room) { return lms(room, ["playerpref", DSTM, "?"]).then(r => { const v = r._p2; A.radio[room] = v && v !== "0" ? v : ""; if (v && v !== "0") store.set("sq-dstm-" + room, v); return A.radio[room]; }); }
function setRadio(on, room) {
  room = room || A.room; const v = on ? store.get("sq-dstm-" + room, "PLUGIN_LASTMIX_DSTM_ITEM") : 0;
  const was = A.radio[room]; A.radio[room] = on ? (apOn() ? "sq" : v) : ""; paintRadio();
  if (apOn() && (on || isSq(was))) return api("/api/room-radio", { player: room, on: !!on }).then(() => toast(on ? `Radio on in ${roomName(room)}: when the queue ends, more like it follows` : `Radio off in ${roomName(room)}`),
    e => { A.radio[room] = was; paintRadio(); noAnswer(e); throw e; });
  return lms(room, ["playerpref", DSTM, v]).then(() => toast(on ? `Radio on in ${roomName(room)}: when the queue ends, more like it follows` : `Radio off in ${roomName(room)}`),
    e => { A.radio[room] = was; paintRadio(); noAnswer(e); throw e; });
}
// what the room's radio is, by name: Squatchmix, one of Lyrion's mixers (its own names, read once), or nothing
A.dstm = null;
const LASTMIX = /^PLUGIN_LASTMIX/; // Last.fm's API went paid-only (Dec 2026): LastMix adds nothing, so it isn't offered
function dstmList(room) {
  if (A.dstm) return Promise.resolve(A.dstm);
  return lms(room, ["dontstopthemusicsetting"]).then(r => (A.dstm = (r.item_loop || []).map(x => ({ v: String((((x.actions || {}).do || {}).cmd || [])[2] || "0"), name: x.text || "" }))
    .filter(x => x.v !== "0" && !LASTMIX.test(x.v))));
}
// Lyrion's mixers by family: "Ratings Light - rated tracks (similar genres)" is Ratings Light, as "Rated tracks, similar
// genres"; "Random Album (keep genre selection)" is Random Album, as "Keep genre selection" (the plain one "Any")
function dstmSplit(name) {
  const m = name.match(/^(.*?)(?: - (.*)| \((.*)\))?$/), rest = (m[2] || m[3] || "").trim();
  return { base: m[1].trim(), label: rest.replace(/ \(/g, ", ").replace(/[()]/g, "").replace(/^./, c => c.toUpperCase()) };
}
function dstmFamilies(list) {
  const fam = new Map();
  list.forEach(x => { const d = dstmSplit(x.name); if (!fam.has(d.base)) fam.set(d.base, []); fam.get(d.base).push({ v: x.v, label: d.label }); });
  return [...fam].map(([name, vs]) => ({ name, vs }));
}
function radioName(room) {
  const v = A.radio[room];
  if (!v) return T("Radio");
  if (v === "sq") return "Squatchmix";
  if (v === "sqa") return T("Squatchmix albums");
  const m = (A.dstm || []).find(x => x.v === v);
  return m ? dstmSplit(m.name).base : T("Radio");
}
function paintRadio() {
  const on = !!A.radio[A.room], name = radioName(A.room);
  document.querySelectorAll(".radio-btn").forEach(b => { b.classList.toggle("on", on); const n = $(".radio-name", b); if (n) n.textContent = name; });
  if (A.radio[A.room] && A.radio[A.room] !== "sq" && !A.dstm) dstmList(A.room).then(paintRadio).catch(() => {});
}
// the radio button: what plays when the room's queue runs out, chosen: Squatchmix, one of Lyrion's mixers, or nothing
function radioSheet() {
  if (A.radio[A.room] === undefined) return readRadio(A.room).then(radioSheet, radioSheet);  // not read yet: what's ticked must be true
  const room = A.room, cur = A.radio[room] || "";
  const row = (v, name, note) => `<button class="rp-row ${cur === v ? "on" : ""}" data-act="radioPick" data-v="${esc(v)}"><span><b>${esc(name)}</b>${note ? `<em>${note}</em>` : ""}</span>${cur === v ? icon("check") : ""}</button>`;
  // a family with versions: its name, and each version a small button under it (the one in use lit)
  const fam = f => f.vs.length === 1 ? row(f.vs[0].v, f.name, esc(f.vs[0].label)) : `<div class="rp-row rp-fam ${f.vs.some(x => x.v === cur) ? "on" : ""}"><span><b>${esc(f.name)}</b>
    <span class="rp-vars">${f.vs.map(x => `<button class="pill ${x.v === cur ? "on" : ""}" data-act="radioPick" data-v="${esc(x.v)}">${esc(x.label || T("Any"))}</button>`).join("")}</span></span></div>`;
  const draw = list => `<div class="kicker">${T("When the queue runs out")}</div><h3>${esc(roomName(room))}</h3><div class="rp-list">
    ${apOn() ? row("sq", "Squatchmix", T("Songs, selected by the squatch. Inspired by what's playing now.")) + row("sqa", T("Squatchmix albums"), T("Whole albums, selected by the squatch. Inspired by what's playing now.")) : ""}
    ${row("", T("Nothing"), T("the music stops at the end of the queue"))}
    ${list.length ? lyrionMixers(list) : ""}</div>`;
  // Lyrion's own mixers, folded into one row while the room isn't using one: twenty-odd Ratings Light variants had
  // buried the two choices most rooms want (QA 2026-12-20)
  const lyrionMixers = list => {
    const fams = dstmFamilies(list), open = !apOn() || list.some(x => x.v === cur);
    const body = `<div class="kicker ban-h">${T("Lyrion's Don't Stop the Music")}</div>${fams.map(fam).join("")}`;
    return open ? body : `<button class="rp-row" data-act="rpMore" aria-expanded="false"><span><b>${T("Lyrion's Don't Stop the Music")}</b><em>${T("{n} of Lyrion's own mixers", { n: list.length })}</em></span>${icon("down")}</button><div class="rp-fold" hidden>${body.replace(`<div class="kicker ban-h">${T("Lyrion's Don't Stop the Music")}</div>`, "")}</div>`;
  };
  openSheet(draw(A.dstm || []));
  if (!A.dstm) dstmList(room).then(list => { if (A.room === room && $("#sheet .rp-list")) openSheet(draw(list)); }).catch(() => {});
}
// one radio per room: Squatchmix's switch, or Lyrion's provider (Squatchmix turned off there first when it was on)
function radioPick(v) {
  const room = A.room, was = A.radio[room] || "", name = v === "sq" ? "Squatchmix" : v === "sqa" ? T("Squatchmix albums") : dstmSplit(((A.dstm || []).find(x => x.v === v) || {}).name || "").base;
  closeSheet();
  if (v === was) return;
  A.radio[room] = v; paintRadio();
  const said = () => toast(v ? T("{name} in {room} when the queue runs out", { name, room: roomName(room) }) : T("Radio off in {room}", { room: roomName(room) }));
  const back = e => { A.radio[room] = was; paintRadio(); noAnswer(e); };
  const offSq = isSq(was) ? api("/api/room-radio", { player: room, on: false }) : Promise.resolve();
  if (isSq(v)) return api("/api/room-radio", { player: room, on: true, mode: v === "sqa" ? "albums" : "songs" }).then(said, back);
  return offSq.then(() => lms(room, ["playerpref", DSTM, v || 0])).then(() => { if (v) store.set("sq-dstm-" + room, v); said(); }, back);
}
// a radio from one track: it plays, and radio is turned on so more like it follows
function startRadio(trackId, words) {
  const go = () => send(["playlistcontrol", "cmd:load", "track_id:" + trackId], words);
  inOrder().then(() => (A.radio[A.room] ? go() : setRadio(true).then(go)));
}
function openTrackMenu(v) {
  const p = v.split(":");
  albumData(p[0]).then(d => {
    const t = d.tracks[+p[1]];
    openSheet(`<div data-track="${esc(v)}"><div class="kicker">${esc(t.artist || d.artist)}</div><h3>${esc(t.title)}</h3><div class="dim">${esc(d.album)}</div>${trRow(t.id, (A.trRatings || {})[t.id] || 0)}
      <div class="acts col"><button class="btn" data-act="trackDo" data-v="play">${icon("play")} ${T("Spin from here")}</button><button class="btn ghost" data-act="trackDo" data-v="next">${icon("next_up")} ${T("Spin next")}</button>
      <button class="btn ghost" data-act="trackDo" data-v="queue">${icon("queue")} ${T("End of the queue")}</button><button class="btn ghost" data-act="addToPlaylist" data-v="track:${t.id}">${icon("list")} ${T("Add to a playlist")}</button>
      ${on("features", "stations") ? `<button class="btn ghost" data-act="seedSheet" data-v="${esc(splitArtist(t.artist || d.artist))}">${icon("radio_plus")} ${T("A station")} <span class="dim">(${esc(splitArtist(t.artist || d.artist))})</span></button>` : ""}<button class="btn ghost" data-act="banDo" data-v="track" data-artist="${esc(t.artist || d.artist)}" data-title="${esc(t.title)}">${icon("ban")} ${T("Squatchblock this track")}</button>${songLeans({ artist: t.artist || d.artist, title: t.title, album: d.album })}<button class="btn ghost" data-act="trackDo" data-v="radio">${icon("radio")} ${T("Start a radio from it")}</button>${on("features", "write_files") ? `<button class="btn ghost" data-act="titleEdit" data-v="${t.id}" data-album="${esc(p[0])}">${icon("edit")} ${T("Fix the title")}</button>` : ""}</div>
      ${isMA() ? "" : `<button class="lm-more-open" data-act="lmInfo" data-v="track:${t.id}">${icon("more")} ${T("More from Lyrion")}</button>`}<div id="lm-sheet"></div></div>`);
  });
}
// a sheet that plays or queues something says the room it goes to, and changes it in a tap (Chad, 2026-12-21: "how do I
// know WHICH ROOM I am adding it to")
const QUEUES = /^(addToDo|awayAddDo|awayTrackDo|topDo|qbDo|qsDo|kexpPlay|stationGo|histSpin|trackDo|awayAct|qobuz|spokenPlay)$/;
function sheetRoom(card) {
  if (!A.room || card.querySelector(".sheet-room")) return;
  const plays = Array.from(card.querySelectorAll("[data-act]")).some(b => QUEUES.test(b.dataset.act) && !(b.dataset.act === "addToDo" && !/^(next|queue|wholeAlbum)$/.test(b.dataset.v || "")) && b.dataset.v !== "keep" || playsHere(b.dataset.act, b.dataset.v));
  // the queue's own menus act on this room's queue: its name, not a chooser
  const fixed = card.querySelector("[data-qb], [data-qs], [data-act=qTool], [data-act=qSortSheet]");
  const row = card.querySelector(".st-top > .pill"); // a sheet with its own Done up there (a station's): the room beside it, not over it
  if (plays && row) row.insertAdjacentHTML("beforebegin", `<button class="sheet-room in-row" data-act="sheetRooms" aria-label="${T("Change the room")}" aria-expanded="false">${icon("speaker")} <span>${esc(groupLabel())}</span>${icon("down")}</button>`);
  else if (plays) card.insertAdjacentHTML("afterbegin", fixed ? `<span class="sheet-room fixed">${icon("speaker")} <span>${esc(groupLabel())}</span></span>`
    : `<button class="sheet-room" data-act="sheetRooms" aria-label="${T("Change the room")}" aria-expanded="false">${icon("speaker")} <span>${esc(groupLabel())}</span>${icon("down")}</button>`);
}
// the rooms, opened inside the sheet: one chosen, the sheet stays as it was, its music going there
function sheetRoomsHtml() {
  const rooms = (A.rooms || []).filter(p => !isGroup(p)).concat((A.rooms || []).filter(isGroup));
  return `<div class="sheet-rooms">${rooms.map(p => `<button class="gpick ${p.playerid === A.room ? "on" : ""}" data-act="sheetRoomPick" data-v="${esc(p.playerid)}">${esc(roomName(p.playerid))}</button>`).join("")}</div>`;
}
function openSheet(html, cls) { const s = $("#sheet"); clearTimeout(s.closing); s.innerHTML = `<div class="sheet-bg" data-act="closeSheet"></div><div class="sheet-card${cls ? " " + cls : ""}"><button class="sheet-x" data-act="sheetX" aria-label="${T("Close")}">${icon("close")}</button>${html}</div>`; sheetRoom($(".sheet-card", s)); s.hidden = false; requestAnimationFrame(() => s.classList.add("on")); }
// the page drawn afresh (after an edit to what it shows)
function redraw() {
  const h = location.hash || "#/", view = A.views.get(h);
  if (view) { A.views.delete(h); view.el.remove(); if (current === view) current = null; }
  route();
}
function titleDone(album, body) {
  closeSheet(); toast(body.undo ? T("Putting it back…") : "Saving…");
  api("/api/track-title", body).then(r => {
    if (r.error) return toast(r.error);
    // the page shows it at once; Lyrion's own list catches up when its scan is done
    albumData(album).then(d => d.tracks.forEach(x => { if (x.id === body.id) x.title = r.title; })).catch(() => {}).then(loadMarks).then(() => { dropOtherViews(); redraw(); });
    toast(r.problems.length ? `Not every copy took it: ${r.problems[0]}` : `“${r.title}”, written into ${nn(r.written, "file")}; Lyrion is looking again`);
  }).catch(() => toast(T("The server didn't answer")));
}
// a picture from the device, made no larger than it needs to be before it is sent
function artOwn(file) { shrinkPicture(file, data => artDone({ id: A.artFor, data })); }
function shrinkPicture(file, done) {
  if (!file) return;
  const img = new Image(), url = URL.createObjectURL(file);
  img.onload = () => {
    const k = Math.min(1, 1600 / Math.max(img.width, img.height)), c = document.createElement("canvas");
    c.width = Math.round(img.width * k); c.height = Math.round(img.height * k);
    c.getContext("2d").drawImage(img, 0, 0, c.width, c.height); URL.revokeObjectURL(url);
    done(c.toDataURL("image/jpeg", 0.9));
  };
  img.onerror = () => toast(T("That picture couldn't be read"));
  img.src = url;
}
function whoDone(body) {
  closeSheet(); toast(body.reset ? T("Letting Soundsquatch choose again…") : T("Making their page again…"));
  api("/api/artist-who", body).then(r => {
    if (r.error) return toast(r.error);
    A.profiles.delete(norm(body.artist)); dropOtherViews(); redraw();
    toast(body.reset ? T("Soundsquatch chooses who they are again") : T("Their page now uses this artist, and stays that way"));
  }).catch(() => toast(T("The server didn't answer")));
}
function picDone(body) {
  closeSheet(); toast(body.reset ? T("Letting Soundsquatch choose…") : T("Saving their picture…"));
  api("/api/artist-photo", body).then(r => {
    if (r.error) return toast(r.error);
    A.profiles.delete(norm(body.artist)); dropOtherViews(); redraw(); loadLibrary().catch(() => {});
    toast(body.reset ? T("Soundsquatch chooses their picture again") : T("Their picture is saved"));
  }).catch(() => toast(T("The server didn't answer")));
}
function artDone(body) {
  const id = body.id;
  closeSheet(); toast(body.undo ? T("Putting the old cover back…") : T("Writing the new cover…"));
  api("/api/art", body).then(r => {
    if (r.error) return toast(r.error);
    toast(r.problems.length ? `${r.written} of ${r.files} files took it; ${r.problems[0]}` : `${body.undo ? T("Old cover put back") : T("New cover saved")}; it appears in a minute or two, once Lyrion has looked`);
    [35, 95, 245].forEach(s => setTimeout(() => loadLibrary().then(() => { if (current && current.kind === "album" && location.hash === "#/album/" + id) redraw(); }).catch(() => {}), s * 1000));
  }).catch(() => toast(T("The server didn't answer")));
}
function genresDone(v, body) {
  closeSheet(); toast(body.undo ? T("Putting them back…") : "Saving…");
  api("/api/album-genres", body).then(r => {
    if (r.error) return toast(r.error);
    const a = A.byId.get(+v); if (a) a[8] = r.genres;
    dropOtherViews(); redraw();
    toast(r.problems.length ? `Saved, but ${nn(r.problems.length, "file")} wouldn't take it: ${r.problems[0]}`
      : r.written ? `${body.undo ? T("Put back") : T("Saved")}, and written into ${nn(r.written, "file")}; Lyrion is looking again`
      : body.undo ? T("Put back") : T("Saved"));
    setTimeout(() => loadLibrary().catch(() => {}), 1500);
  }).catch(() => toast(T("The server didn't answer")));
}
function closeSheet() { const s = $("#sheet"); s.classList.remove("on"); clearTimeout(s.closing); s.closing = setTimeout(() => { s.hidden = true; s.innerHTML = ""; }, 220); }
/* the app's own question, in a sheet, in place of the browser's prompt() and confirm() (a white box, not ours).
   o: { kicker, title, note, fields: [{ label, value, placeholder, max }], ok, danger, back }. Resolves the fields' values
   (or true, with none), or null on Cancel; Cancel goes back to the sheet it came from (o.back) or closes. */
function ask(o) {
  return new Promise(done => {
    const fields = o.fields || [];
    A.ask = { done, back: o.back };
    openSheet(`<form class="ask" data-ask>${o.kicker ? `<div class="kicker">${o.kicker}</div>` : ""}<h3>${o.title}</h3>${o.note ? `<p class="dim ask-note">${o.note}</p>` : ""}
      ${fields.map((f, i) => `<label class="ask-f">${f.label ? `<span>${f.label}</span>` : ""}<input class="ask-in" data-i="${i}" type="text" maxlength="${f.max || 80}" value="${esc(f.value || "")}" placeholder="${esc(f.placeholder || "")}" autocomplete="off" autocorrect="off" spellcheck="false"></label>`).join("")}
      <div class="acts ask-acts"><button type="button" class="btn ghost" data-act="askCancel">${T("Cancel")}</button><button type="submit" class="btn ${o.danger ? "danger-solid" : ""}">${o.ok || T("OK")}</button></div></form>`);
    const form = $("#sheet [data-ask]");
    form.addEventListener("submit", e => {
      e.preventDefault();
      const vals = Array.from(form.querySelectorAll(".ask-in")).map(x => x.value.trim());
      if (fields.length && !vals[0]) { form.querySelector(".ask-in").focus(); return; } // the first is the one that's needed
      A.ask = null; closeSheet(); done(fields.length ? vals : true);
    });
    const first = form.querySelector(".ask-in"); if (first) setTimeout(() => { first.focus(); first.select(); }, 60);
  });
}
function openQobuz(r) {
  A.sheetShelf = tapShelf;
  openSheet(`<div class="qs" data-r="${esc(JSON.stringify(r))}">${r.cover ? `<img src="${esc(pic(r.cover, 640))}" alt="">` : ""}<div><div class="kicker">On ${SVC()}</div><h3>${esc(r.album)}</h3><div class="dim">${esc(r.artist)}</div>
    <div class="acts col"><button class="btn" data-act="qobuz" data-v="play">${icon("play")} ${T("Spin it in {room}", { room: esc(roomName(A.room)) })}</button><button class="btn ghost" data-act="qobuz" data-v="queue">${icon("queue")} ${T("Queue it")}</button>
    <button class="btn ghost" data-act="qobuz" data-v="keep">${icon("plus")} ${T("Add to the library")}</button>${shareBtn(r.album + " by " + r.artist, qobuzLink(r.cover), "wide")}</div></div></div>`);
}
/* Rooms that may play together: only players that tell Lyrion exactly where they are in a song, so it can keep them in
   step. The bridges (CastBridge for Chromecasts, UPnPBridge, AirPlay's RaopBridge) can't (their speakers buffer on their
   own clocks and report no accurate position), and a group with one drifts audibly apart: they can't join or be joined.
   A group player (Lyrion's Groups plugin) is a room of its own, its members set in Lyrion: played, never joined. */
const isGroup = p => !!p && (p.modelname === "Group" || p.model === "group");
const inStep = p => !!p && !/bridge/i.test(p.modelname || "") && !isGroup(p);
function openRooms() {
  lms("", ["players", 0, 50]).then(r0 => {
    A.rooms = (r0.players_loop || []).filter(p => p.connected);
    const listed = A.rooms.filter(p => !isGroup(p)).concat(A.rooms.filter(isGroup)); // the groups after the rooms
    // each room's own state and what it has on, asked of every room at once
    return Promise.all([Promise.resolve(r0), Promise.all(listed.map(p => lms(p.playerid, ["status", "-", 1, "tags:a"]).catch(() => ({})))), readRadio(A.room).catch(() => "")]).then(r => [r0, r[1], listed]);
  }).then(r => {
    const states = {}; r[2].forEach((p, i) => { states[p.playerid] = r[1][i] || {}; });
    const st = states[A.room] || {}, group = [st.sync_master].concat(String(st.sync_slaves || "").split(",")).filter(Boolean), playing = +st.playlist_tracks > 0;
    const here = r[2].filter(p => p.playerid === A.room), others = r[2].filter(p => p.playerid !== A.room);
    openSheet(`<div class="kicker">${T("Spin in")}</div><h3>${T("Rooms")}</h3><div class="rooms">${here.concat(others).map(p => {
      const me = p.playerid === A.room, joined = group.indexOf(p.playerid) >= 0, s2 = states[p.playerid] || {};
      const t = (s2.playlist_loop || [])[0] || s2.remoteMeta || {}, on = +s2.power !== 0 && p.power;
      const vinylHere = ttOn() && A.tt.room === p.playerid && s2.mode !== "play"; // the record player in this room, the room's own player quiet
      const mode = vinylHere ? "the turntable" : s2.mode === "play" ? "playing" : s2.mode === "pause" && +s2.playlist_tracks ? "paused" : !on ? "off" : +s2.playlist_tracks ? "stopped" : "idle";
      const what = vinylHere ? (A.tt.record ? ` &middot; ${esc(A.tt.record.title)} &mdash; ${esc(A.tt.record.artist)}` : "") : (mode === "playing" || mode === "paused") && t.title ? ` &middot; ${esc(t.title)}${t.artist ? " &mdash; " + esc(t.artist) : ""}` : "";
      const label = (me ? "this room, " : joined ? "with this room, " : "") + mode;
      // every room in a group, said plainly when one is switched off or not connected (it was left out before, as if not in it)
      const every = r[0].players_loop || [], nameOf = m => { const x = every.find(y => y.playerid === m); return x ? houseRoom(m).name || x.name || "a room" : ""; };
      const members = isGroup(p) ? String(s2.members || "").split(",").filter(Boolean).map(m => {
        const x = every.find(y => y.playerid === m); if (!x) return "";
        return nameOf(m) + (!x.connected ? " (not connected)" : !x.power ? " (off)" : "");
      }).filter(Boolean) : [];
      const kind = isGroup(p) ? `<span class="room-group">${members.length ? esc(members.join(" + ")) : T("a group")}</span> ` : "";
      return `<div class="room ${me ? "on" : ""} st-${vinylHere ? "playing" : mode}"><button class="room-go" data-act="room" data-v="${p.playerid}">${mode === "playing" || vinylHere ? `<span class="eq"><i></i><i></i><i></i></span>` : icon("speaker")}<span><b>${esc(roomName(p.playerid))}</b><em>${kind}<span class="state">${label}</span>${what}</em></span></button>
        <button class="room-power ${on ? "on" : ""}" data-act="roomPower" data-v="${p.playerid}" aria-label="${on ? T("Switch off") : T("Switch on")}">${icon("power")}</button>
        ${me ? "" : `<span class="room-acts">${joined ? `<button data-act="syncLeave" data-v="${p.playerid}" aria-label="${T("Leave")}">${icon("close")}<span class="lb">${T("Leave")}</span></button>` : inStep(p) && inStep(here[0]) ? `<button data-act="syncJoin" data-v="${p.playerid}" aria-label="${T("Join")}">${icon("link")}<span class="lb">${T("Join")}</span></button>` : ""}
          ${playing && !joined ? `<button data-act="moveTo" data-v="${p.playerid}" aria-label="${T("Move music here")}">${icon("move")}<span class="lb">${T("Move music here")}</span></button>` : ""}</span>`}</div>`;
    }).join("")}</div>
    ${hereRow()}
    ${isGroup(here[0]) ? `<p class="plan-note">${esc(roomName(A.room))} is a group: the rooms in it play together, and which rooms they are is set in ${isMA() ? T("Music Assistant's own Settings (its sync groups)") : T("Lyrion's Groups plugin")}.</p>`
      : here[0] && !inStep(here[0]) ? `<p class="plan-note">${esc(roomName(A.room))} plays through a bridge (a Chromecast or the like), which can't keep in step with other rooms, so it can't be grouped.</p>`
      : r[2].some(p => p.playerid !== A.room && !inStep(p) && !isGroup(p)) ? `<p class="plan-note">${T("Rooms without Join play through a bridge (a Chromecast or the like) and can't keep in step with others.")}</p>` : ""}
    ${has("radio") ? `<button class="radio-row radio-btn ${A.radio[A.room] ? "on" : ""}" data-act="radioSheet">${icon("radio")}<span><b>${T("When the queue runs out")}</b><em class="radio-name">${esc(A.radio[A.room] ? radioName(A.room) : T("Nothing: the music stops"))}</em></span>${icon("chev")}</button>` : ""}`);
  });
}

/* ── Listen on this device (Lyrion): the page itself a player, for headphones or the device's own speaker. Lyrion's web
   stream (MP3) makes a player of the device by an id it keeps (one per device); the server passes the stream through,
   paced to the music, and it's a room like any other: Spin, the queue, autoplay. The position is the browser's own (what
   it has played), a song starting where its buffer ended when Lyrion moved on; pause acts on the audio at once; the
   device's volume is the one that counts; the lock screen and headphone buttons play, pause and skip. ── */
function hereId() {
  let id = device.get("here-id", "");
  if (!/^02:5[0-9a-f](:[0-9a-f]{2}){4}$/.test(id)) {
    const h = () => ("0" + Math.floor(Math.random() * 256).toString(16)).slice(-2);
    id = "02:5d:" + [h(), h(), h(), h()].join(":"); device.set("here-id", id);
  }
  return id;
}
const hereOn = () => !!A.hereAudio && A.room === device.get("here-id", "");
function hereName() {
  const u = navigator.userAgent || "";
  const what = /iPhone/.test(u) ? "iPhone" : /iPad/.test(u) || (/Macintosh/.test(u) && navigator.maxTouchPoints > 1) ? "iPad" : /Android/.test(u) ? "Android" : /Mac/.test(u) ? "Mac" : /Windows/.test(u) ? "PC" : T("this device");
  return T("Soundsquatch on {device}", { device: what });
}
function hereRow() {
  if (isMA()) return "";
  const on = !!A.hereAudio; // playing here, whichever room is on screen
  return `<button class="radio-row here-btn ${on ? "on" : ""}" data-act="listenHere">${icon("headphones")}<span><b>${T("Listen on this device")}</b><em>${on ? T("Playing here: headphones or this device's own speaker") : T("Headphones or this device's own speaker, as a room of its own (MP3)")}</em></span><i class="sw"></i></button>`;
}
// where in the browser's audio each song starts: the first at its beginning; the next where the last one's length ends;
// after a skip, a jump, a new album or a seek sent from here, where the buffer ended when it was sent (that much plays
// out first); a change made elsewhere, where the buffer ends when it's seen (a few seconds out at most)
const hereEnd = () => { const a = A.hereAudio, b = a.buffered; return b.length ? b.end(b.length - 1) : a.currentTime; };
// a skip, a song chosen, an album started or a jump in the song: given to the server with a fresh stream, which gives it
// to Lyrion and lets go of what was queued; the old buffer goes with the old stream. The new song starts after the
// half second of silence every stream opens with (at the jump's point, for a jump)
const HERE_QUIET = 0.5;
function hereSkip(cmd) {
  const c = cmd.map(String), a = A.hereAudio;
  const go = c[0] === "time" || c[0] === "playlistcontrol" && /cmd:load/.test(c.join(" ")) || c[0] === "playlist" && /^(index|play|jump)$/.test(c[1] || "");
  if (!go || !a) return false;
  A.hereMeasure = { at: HERE_QUIET, t: Date.now(), what: c.slice(0, 2).join(" ") + " (fresh)", waits: 0 };
  a.src = R("/here.mp3?" + new URLSearchParams({ player: device.get("here-id", ""), then: JSON.stringify(c), n: Date.now() + "" }));
  a.play().catch(() => {});
  if (c[0] === "time") { A.hereAt = HERE_QUIET - (+c[1] || 0); A.hereCut = null; } // the same song, from the jump's point
  else { A.hereCut = HERE_QUIET; A.herePrevDur = 0; }
  setTimeout(poll, 700);
  return true;
}
function hereCutAt(cmd) {
  const c = cmd.map(String);
  if (/^(playlistcontrol|playlist|time|pause|play)$/.test(c[0])) A.hereMeasure = { at: hereEnd(), t: Date.now(), what: c.slice(0, 2).join(" "), waits: 0 }; // how long until it's heard
  if (c[0] === "time") A.hereCut = hereEnd() - (+c[1] || 0);
  else if (c[0] === "playlistcontrol" && /cmd:load/.test(c.join(" ")) || c[0] === "playlist" && /^(index|play|jump|clear)$/.test(c[1] || "")) A.hereCut = hereEnd();
}
function hereTrack() {
  const st = A.st || {}, t = (st.playlist_loop || [])[0] || {};
  if (!t.title) return; // nothing on yet
  const k = (st.playlist_cur_index || 0) + "|" + (t.id || t.title);
  if (k === A.hereKey) return;
  A.hereAt = A.hereCut != null ? A.hereCut : !A.hereKey ? 0 : A.herePrevDur ? A.hereAt + A.herePrevDur : hereEnd();
  A.hereCut = null; A.hereKey = k; A.herePrevDur = +st.duration || 0;
  hereMedia(t);
}
// where the song is, heard here: Lyrion's own position (it counts what it has sent) less what this device holds but
// hasn't played yet. Not from the device's clock: a stream that starts over resets that clock, and it stuck at 0:00
// while the song played (Chad's iPhone, 2026-12-23)
function hereElapsed() {
  const st = A.st || {}, a = A.hereAudio;
  const sent = (+st.time || 0) + (st.mode === "play" ? (Date.now() - (A.stAt || Date.now())) / 1000 : 0);
  const ahead = a && !a.paused ? Math.max(0, hereEnd() - a.currentTime) : 0;
  return Math.max(0, Math.min(+st.duration || 1e9, sent - ahead));
}
// the lock screen and the headphones' own buttons
function hereMedia(t) {
  const ms = navigator.mediaSession; if (!ms || !window.MediaMetadata) return;
  try {
    ms.metadata = new MediaMetadata({ title: t.title || "", artist: t.artist || "", album: t.album || "", artwork: t.artwork_url ? [{ src: R(pic(t.artwork_url, 600)), sizes: "600x600" }] : [] });
    if (!A.hereKeys) { A.hereKeys = true; [["play", () => ACT.toggle()], ["pause", () => ACT.toggle()], ["nexttrack", () => ACT.next()], ["previoustrack", () => ACT.prev()]].forEach(x => { try { ms.setActionHandler(x[0], () => { if (hereOn()) x[1](); }); } catch (e) {} }); }
  } catch (e) {}
}
function hereStart() {
  const id = hereId(), a = A.hereAudio || new Audio();
  a.preload = "none"; a.src = R("/here.mp3?player=" + encodeURIComponent(id));
  if (!a.hereWatched) { // a failure said, not silence
    a.hereWatched = true;
    a.addEventListener("error", () => { if (A.hereAudio === a) toast(T("This device couldn't play the stream ({code})", { code: (a.error && a.error.code) || "?" })); });
    a.addEventListener("stalled", () => { if (A.hereAudio === a && !a.paused) toast(T("Waiting for the stream…")); });
    a.addEventListener("waiting", () => { if (A.hereMeasure) A.hereMeasure.waits++; });
    a.addEventListener("timeupdate", () => { // the delay from a tap to the music, sent to the server's log (to find where it goes)
      const m = A.hereMeasure; if (A.hereAudio !== a || !m || a.currentTime < m.at + 0.2) return;
      A.hereMeasure = null;
      api("/api/here-timing", { ms: Date.now() - m.t, what: m.what, waits: m.waits, ahead: Math.round((m.at - a.currentTime) * 10) / 10 }).catch(() => {});
    });
  }
  a.play().catch(() => {}); // in the tap itself: a phone plays sound only for a tap
  A.hereAudio = a; A.hereFrom = A.room !== id ? A.room : A.hereFrom; A.hereKey = ""; A.hereCut = null; A.herePrevDur = 0;
  toast(T("Making this device a room…"));
  let n = 0;
  const look = () => lms("", ["players", 0, 50]).then(r => {
    if (!A.hereAudio) return;
    if ((r.players_loop || []).some(p => p.playerid === id)) {
      lms(id, ["name", hereName()]).catch(() => {});
      A.rooms = (r.players_loop || []).filter(p => p.connected || p.playerid === id); // the room list has it now, not on the next refresh ("A room" on Now Playing)
      ACT.room(id); toast(T("Listening on this device")); return;
    }
    if (++n < 30) setTimeout(look, 500); else { hereStop(); toast(T("Lyrion didn't take this device as a player")); }
  }).catch(() => { if (++n < 30) setTimeout(look, 500); });
  setTimeout(look, 400);
}
function hereStop() {
  const a = A.hereAudio; A.hereAudio = null;
  if (a) { a.pause(); a.removeAttribute("src"); try { a.load(); } catch (e) {} }
  if (A.room === device.get("here-id", "") && A.hereFrom) ACT.room(A.hereFrom); else closeSheet();
}

/* ───────────────────────── the player: the bar along the bottom, and Now Playing over everything ───────────────────────── */
let pollT;
// one loop only: each poll has its number, and only the newest one's answer is used or schedules the next. Each is
// given 6 seconds; a phone's request that never comes back used to stop Now Playing for good
function poll() {
  clearTimeout(pollT);
  if (document.hidden) return;
  const room = A.room, seq = A.pollSeq = (A.pollSeq || 0) + 1; A.pollAt = Date.now();
  // no room (no player on): Lyrion hangs up on a player's status asked of no player, so it's asked how the server is instead
  lms(room, room ? ["status", "-", 12, "tags:aAlKcdjJNtyeuoIrTsqR"] : ["serverstatus", 0, 0], 6000).then(st => {
    if (seq !== A.pollSeq || room !== A.room) return;
    A.st = room ? st : {}; A.stAt = Date.now(); if (hereOn()) hereTrack(); paintPlayer(); albumMarkNow();
    if (A.stIs) { A.stIs(); A.stIs = null; }
    if (A.viewFor !== room) { A.viewFor = room; const had = !!A.view; loadView().then(() => { if ((had || A.view) && current && /^(albums|artists)$/.test(current.kind)) redraw(); }); } // the room's library view, once the room is known
    if (/[?&]np\b/.test(location.search) && !A.npOnce) { A.npOnce = true; openNp(); } // ?np opens straight onto Now Playing
    if (/[?&]rooms\b/.test(location.search) && !A.roomsOnce) { A.roomsOnce = true; openRooms(); } // ?rooms, onto the rooms
    A.misses = 0; offline(false);
  }).catch(e => { if (seq !== A.pollSeq) return; if (++A.misses >= 3) offline(e && e.lyrion ? (e.refused && e.said ? `${SERVER()}: ${e.said}` : SERVER() + " isn't answering") : T("Soundsquatch isn't answering")); })
    .then(() => { if (seq === A.pollSeq) pollT = setTimeout(poll, A.misses >= 3 ? 4000 : $("#np").hidden ? 1500 : 1000); });
}
A.misses = 0;
// a watchdog: the page showing and no poll begun for 10 seconds means the loop has stalled, so it's started again
setInterval(() => { if (!document.hidden && Date.now() - (A.pollAt || 0) > 10000) poll(); }, 5000);
// back on the network, or back in front: asked straight away rather than at the next tick
window.addEventListener("online", () => poll());
window.addEventListener("focus", () => poll());
function offline(what) {
  let b = $("#offline");
  if (!what) { if (b) b.remove(); return; }
  if (!b) { b = document.createElement("div"); b.id = "offline"; document.body.appendChild(b); }
  b.textContent = what + ". Trying again…"; // a restart, an update, the power: it comes back by itself
}
document.addEventListener("visibilitychange", () => { if (!document.hidden) { poll(); ttPoll(); settleScreen(); if (unreachable.t) { clearTimeout(unreachable.t); unreachable.t = 0; loadAll(); } } });
// an iPhone's or iPad's home-screen app sometimes opens with the screen measured short (a black band at the foot, taps
// landing off their buttons) until something makes it measure again: so measure again on opening, coming back and turning
document.addEventListener("keydown", e => {
  if (e.key === "/" && !/^(INPUT|TEXTAREA|SELECT)$/.test((e.target || {}).tagName || "")) { e.preventDefault(); ACT.searchOpen(); }
});
function settleScreen() {
  if (!/iPhone|iPad|iPod/.test(navigator.userAgent) && !(navigator.maxTouchPoints > 1 && /Mac/.test(navigator.platform))) return;
  const vp = document.querySelector('meta[name="viewport"]'); if (!vp) return;
  const c = vp.getAttribute("content");
  vp.setAttribute("content", c + ", maximum-scale=1");
  requestAnimationFrame(() => { vp.setAttribute("content", c); window.scrollTo(0, 0); fitFoot(); });
}
// a home-screen app is given the screen less the status bar's height (797 of an iPhone's 844), the rest left empty below
// the tabs: the foot of the page is let down into it by that much
function fitFoot() {
  const root = document.documentElement, portrait = window.innerHeight > window.innerWidth;
  const full = portrait ? Math.max(screen.height, screen.width) : Math.min(screen.height, screen.width), gap = full - window.innerHeight;
  const probe = document.createElement("div"); // drawn under the status bar (a top inset) is when iOS keeps that strip below
  probe.style.cssText = "position:fixed;top:0;left:0;width:1px;visibility:hidden;padding-top:env(safe-area-inset-top,0px)";
  document.body.appendChild(probe); const under = parseFloat(getComputedStyle(probe).paddingTop) > 0; probe.remove();
  const short = !!navigator.standalone && under && gap > 0 && gap < 90;
  root.classList.toggle("vp-short", short);
  root.style.setProperty("--vp-gap", (short ? gap : 0) + "px");
}
window.addEventListener("resize", fitFoot);
// shown inside another page (the wall's paper), touches here never reach it: it is told of them, now and then, so it
// doesn't think the screen is untouched and turn away to its front page or its screensaver
if (window.parent !== window) {
  let toldAt = 0;
  const tell = () => { if (Date.now() - toldAt < 5000) return; toldAt = Date.now(); try { window.parent.postMessage({ soundsquatch: "touch" }, "*"); } catch (e) {} };
  ["pointerdown", "touchstart", "wheel", "keydown"].forEach(t => addEventListener(t, tell, { capture: true, passive: true }));
}
window.addEventListener("pageshow", () => { settleScreen(); setTimeout(settleScreen, 400); });

window.addEventListener("orientationchange", () => setTimeout(settleScreen, 300));
function position() { if (hereOn()) return hereElapsed(); const st = A.st || {}; return Math.min(+st.duration || 0, (+st.time || 0) + (st.mode === "play" ? (Date.now() - A.stAt) / 1000 : 0)); }
// the rooms playing together: this one first, then those joined to it (Lyrion's sync group, from the room's status)
function groupRooms(st) {
  st = st || A.st || {};
  const ids = [st.sync_master].concat(String(st.sync_slaves || "").split(",")).filter(Boolean);
  return ids.length > 1 ? [A.room].concat(ids.filter(id => id !== A.room)) : [A.room];
}
function groupLabel(st) {
  if (!A.room) return T("No players");
  const names = groupRooms(st).map(roomName);
  return names.length < 3 ? names.join(" + ") : names[0] + " + " + (names.length - 1) + " rooms";
}
function paintPlayer() {
  if (ttLeads()) return paintTt(); // the record player, while the room has nothing on
  const st = A.st || {}, t = curTrack(), bar = $("#bar"), playing = st.mode === "play";
  const k = t ? (t.id || "") + "|" + (t.title || "") + "|" + (t.artist || "") : "";
  if (k !== A.curKey) {
    const changedArtist = !A.curKey || (A.curKey.split("|")[2] !== (t && t.artist));
    A.curKey = k;
    // three parts, the transport always in the middle: what is playing; the buttons; its quality, the room and the volume
    const right = `<div class="bar-right"><button class="bar-room" data-act="rooms">${icon("speaker")}<span class="room-label">${esc(groupLabel())}</span></button>${t && !fixedVolume(A.room) ? `<input class="vol" type="range" min="0" max="100" aria-label="${T("Volume")}">` : ""}${volEachBtn()}</div>`;
    bar.innerHTML = t ? `<div class="bar-prog"><i></i></div><div class="bar-left"><button class="bar-art" data-act="openNp">${trackArt(t, 150) ? `<img src="${esc(trackArt(t, 150))}" alt="">` : ""}</button>
      <button class="bar-what" data-act="openNp"><b>${esc(t.title)}</b><em>${esc(t.artist || "")}${t.album ? " &middot; " + esc(t.album) : ""}</em></button><span class="bar-q" data-act="signalPath">${quality(t)}</span></div>
      <div class="bar-ctl"><button data-act="prev" aria-label="${T("Previous")}">${icon("prev")}</button><button class="pp" data-act="toggle" aria-label="${T("Spin or pause")}"></button><button data-act="next" aria-label="${T("Next")}">${icon("next")}</button></div>${right}`
      : `<div class="bar-left"><button class="bar-what idle" data-act="openNp"><b>${T("Nothing playing")}</b><em>${A.room ? "in " + esc(roomName(A.room)) : T("the squatch can't find a speaker")}</em></button></div><div class="bar-ctl"></div>${right}`; // Now Playing opens from here too: the room, the radio, Earlier queues to put back
    const vol = $(".vol", bar); if (vol) bindVolume(vol);
    const img = $(".bar-art img", bar); if (img) tint(img, document.body);
    if (!$("#np").hidden) drawNp(); // (draws the side too: up next, or the new song's words)
    if (changedArtist && current && current.kind === "discover" && A.home) drawDiscover(current.el);
  }
  const pp = $(".pp", bar); if (pp) pp.innerHTML = icon(playing ? "pause" : "play");
  const label = groupLabel(), together = groupRooms().length > 1;
  document.querySelectorAll(".room-label").forEach(el => { if (el.textContent !== label) el.textContent = label; });
  document.querySelectorAll(".bar-room, .np-room").forEach(el => el.classList.toggle("grouped", together));
  const each = volRooms().length > 1; document.querySelectorAll(".vol-each").forEach(b => { if (b.hidden === each) b.hidden = !each; });
  const vol = $(".vol", bar); if (vol && !vol.dragging) vol.value = Math.abs(+st["mixer volume"] || 0);
  const prog = $(".bar-prog i", bar); if (prog) prog.style.width = (st.duration ? position() / st.duration * 100 : 0) + "%";
  if (!$("#np").hidden) paintNp();
}
/* Each room's own volume in a group, as Material has it: a group player's members (Lyrion's Groups plugin), else the
   rooms joined to this one. The group's slider moves them all; these set one room against the others. */
function volRooms(st) {
  st = st || A.st || {};
  const members = String(st.members || "").split(",").filter(Boolean);
  return members.length > 1 ? members : groupRooms(st).length > 1 ? groupRooms(st) : [];
}
const volEachBtn = () => `<button class="vol-each" data-act="volEach" aria-label="${T("Each room's volume")}"${volRooms().length > 1 ? "" : " hidden"}>${icon("mixer")}</button>`;
function volEachSheet() {
  const ids = volRooms(); if (ids.length < 2) return;
  const row = id => `<div class="vol-room"><b>${esc(roomName(id))}</b>${fixedVolume(id) ? `<em>${T("Set on the device")}</em>` : `<input class="vol" type="range" min="0" max="100" data-room="${esc(id)}" aria-label="${esc(roomName(id))}'s volume">`}<span class="vol-n"></span></div>`;
  openSheet(`<div class="kicker">${T("Each room's volume")}</div><h3>${esc(groupLabel())}</h3><div class="vol-rooms">${ids.map(row).join("")}</div>`);
  const box = $("#sheet .vol-rooms");
  box.querySelectorAll(".vol").forEach(input => {
    let t; const n = input.nextElementSibling;
    const setv = () => { n.textContent = input.value; clearTimeout(t); t = setTimeout(() => lms(input.dataset.room, ["mixer", "volume", input.value]).catch(() => toast(`${roomName(input.dataset.room)} didn't answer`)), 120); };
    input.addEventListener("input", () => { input.dragging = true; setv(); });
    input.addEventListener("change", () => { input.dragging = false; setv(); });
  });
  // kept current while it's open: the group's own slider, or another screen, moves them too
  const read = () => {
    if (!box.isConnected || $("#sheet").hidden) return;
    box.querySelectorAll(".vol").forEach(input => lms(input.dataset.room, ["status", "-", 0]).then(st => {
      if (input.dragging) return;
      input.value = Math.abs(+st["mixer volume"] || 0); input.nextElementSibling.textContent = input.value;
    }).catch(() => {}));
    setTimeout(read, 2000);
  };
  read();
}
function bindVolume(input) {
  let t;
  const setv = () => { clearTimeout(t); t = setTimeout(() => lms(A.room, ["mixer", "volume", input.value]), 120); };
  input.addEventListener("input", () => { input.dragging = true; setv(); });
  input.addEventListener("change", () => { input.dragging = false; setv(); });
}
/* ───────────────────────── the turntable, as a source of its own ─────────────────────────
   While the record player plays (the listener on the Pi hears it and the lid is up), Soundsquatch names each song and
   finds the record among the collection. It leads the bar and Now Playing when the room has nothing on: the cover, the
   song, the side, the songs heard so far, what to play next, the levels as they come, and a way to hear it in another
   room. A song nothing could name is asked of the house: the record, then the song. */
A.tt = null;
function ttPoll() {
  clearTimeout(A.ttT);
  if (document.hidden) return; // asked again when the page shows (the room's own poll does the same)
  // the level changes every poll; what's shown changes only with the rest
  const key = t => JSON.stringify(Object.assign({}, t, { level: 0 }));
  api("/api/turntable").then(t => {
    const was = key(A.tt);
    A.tt = t;
    ttBadge();
    if (liveHere() && !$("#np").hidden) ttVisual();
    if (key(t) !== was) {
      paintPlayer();
      const ct = curTrack(); if (ct && ct.turntable && !$("#np").hidden) drawNp();
      if (current && current.kind === "vinyl") { const box = $(".tt-panel", current.el); if (box || ttOn()) VIEWS.vinyl(current.el); }
      ttMarkRecord();
    }
  }).catch(() => {}).then(() => { A.ttT = setTimeout(ttPoll, A.tt && A.tt.listener ? 3000 : 60000); }); // a house with no listener on: once a minute, to notice one
}
// something the signal check raised and no one has seen to: a dot on the Vinyl tab (on More, on a phone), and said on the Vinyl page
function ttBadge() {
  const tab = $('#rail a[data-tab="vinyl"]'), more = $("#rail a.rail-more"), on = !!(A.tt && A.tt.alert);
  if (tab) tab.classList.toggle("badged", on);
  if (more) more.classList.toggle("badged", on);
  if (on && current && current.kind === "vinyl") ttAlertSheet();
}
function ttAlertSheet() {
  const a = A.tt && A.tt.alert;
  if (!a || store.get("sq-tt-later", "") === a.id || A.ttShowing === a.id || !$("#sheet") || !$("#sheet").hidden) return;
  A.ttShowing = a.id;
  openSheet(`<div class="kicker">${icon("disc")} ${T("The signal check")}</div><h3>${esc(a.title)}</h3><p class="tt-alert-text">${esc(a.text)}</p>
    <div class="dim">${new Date(a.at * 1000).toLocaleDateString(LOCALE, { month: "long", day: "numeric" })}</div>
    <div class="acts col"><button class="btn" data-act="ttDismiss" data-v="${esc(a.id)}">${T("Got it")}</button><button class="btn ghost" data-act="ttLater" data-v="${esc(a.id)}">${T("Later")}</button></div>`);
}
const ttOn = () => !!(A.tt && A.tt.state !== "idle" && (A.tt.record || A.tt.unnamed));
const ttLeads = () => ttOn() && !(A.st && A.st.mode === "play");
const ttArt = (t, w) => t.record && t.record.image ? pic(t.record.image, w) : "";
function ttWhere(t) { return [t.record && t.record.title, t.song && t.song.pos ? "Side " + t.song.side + ", " + t.song.pos : t.side ? "Side " + t.side : ""].filter(Boolean).join(" · "); }
function paintTt() {
  const t = A.tt, bar = $("#bar"), song = t.song, k = "tt|" + (song ? song.title : "") + "|" + t.state + "|" + !!t.unnamed;
  if (k === A.curKey) return;
  A.curKey = k;
  bar.innerHTML = `<div class="bar-left"><button class="bar-art" data-act="openNp">${ttArt(t, 150) ? `<img src="${esc(ttArt(t, 150))}" alt="">` : icon("disc")}</button>
    <button class="bar-what" data-act="openNp"><b>${esc(song ? song.title : t.unnamed ? "A song not yet named" : t.state === "side over" ? "The side is over" : t.state === "record over" ? T("That's the record") : T("On the turntable"))}</b><em>${esc((t.record ? t.record.artist : "") + (ttWhere(t) ? " · " + ttWhere(t) : ""))}</em></button><span class="bar-q tt-q">Vinyl</span></div>
    <div class="bar-ctl"><canvas class="tt-vis mini" width="180" height="36"></canvas></div><div class="bar-right"><button class="bar-room" data-act="ttRooms">${icon("speaker")}<span>${T("Hear it in a room")}</span></button></div>`;
  ttVisual();
  if (!$("#np").hidden) drawNp();
}
// the listener hears whatever its room plays (the amplifier's record-out), not only records: streamed music playing in
// that room (or a group with it) gets the bars too. Nothing to set: they show only while the listener hears the music
const liveHere = () => {
  const t = A.tt, st = A.st || {};
  if (!t || !t.listener || !t.room || ttOn() || st.mode !== "play") return false;
  return A.room === t.room || [st.sync_master].concat(String(st.sync_slaves || "").split(",")).indexOf(t.room) >= 0;
};
// the levels, as the listener hears them: bars on each visualiser canvas while one is showing
function ttVisual() {
  const any = () => document.querySelector("canvas.tt-vis");
  if (!any() || !window.EventSource) return;
  if (A.ttEs) return;
  A.ttEs = new EventSource("/api/turntable/live");
  A.ttEs.onmessage = e => {
    if (!any() || !(ttOn() || liveHere())) { A.ttEs.close(); A.ttEs = null; document.querySelectorAll("canvas.np-live").forEach(c => { c.hidden = true; }); return; }
    const f = JSON.parse(e.data), now = Date.now();
    document.querySelectorAll("canvas.np-live").forEach(c => { // a stream's bars: shown while the listener hears it, gone after three quiet seconds
      if (f.db > -50) { c.liveAt = now; c.hidden = false; } else if (!c.liveAt || now - c.liveAt > 3000) c.hidden = true;
    });
    document.querySelectorAll("canvas.tt-vis").forEach(c => {
      const g = c.getContext("2d"), n = f.b.length, w = c.width / n;
      g.clearRect(0, 0, c.width, c.height);
      g.fillStyle = getComputedStyle(c).color;
      f.b.forEach((v, i) => { const h = Math.max(1, v * c.height); g.fillRect(i * w + 1, c.height - h, w - 2, h); });
    });
  };
  A.ttEs.onerror = () => { if (A.ttEs) A.ttEs.close(); A.ttEs = null; };
}
function drawTtNp() {
  const t = A.tt, np = $("#np"), song = t.song, art = ttArt(t, 800), r = t.record || {};
  np.innerHTML = `<div class="np-bg">${art ? `<img src="${esc(art)}" alt="">` : ""}</div><button class="np-close" data-act="closeNp" aria-label="${T("Close")}">${icon("down")}</button>
    <div class="np-main"><div class="np-left"><div class="np-art sq">${art ? `<img src="${esc(art)}" alt="">` : ""}</div><div class="np-transport"><canvas class="tt-vis" width="600" height="120"></canvas></div></div>
      <div class="np-right"><div class="np-info"><div class="kicker">${icon("disc")} ${T("On the turntable")}</div><h1>${esc(song ? song.title : t.unnamed ? "Not named yet" : t.state === "side over" ? "The side is over" : t.state === "record over" ? T("That's the record") : "Listening…")}</h1>
        <div class="byline">${r.artist ? `<a class="by" href="${artistHref(r.artist)}" data-close="1">${esc(r.artist)}</a>` : ""}</div>
        ${r.title ? `<a class="alb" href="${r.href || "#/vinyl"}" data-close="1">${esc(r.title)}${r.year ? " &middot; " + r.year : ""}</a>` : ""}
        <div class="np-q tt-q">Vinyl${song && song.pos ? " &middot; " + T("side {side}, {pos}", { side: esc(song.side), pos: esc(song.pos) }) : ""}${r.plays ? ` &middot; played ${nn(r.plays, "time")}` : ""}</div>
        <div class="np-extra"><button class="pill" data-act="ttRooms">${icon("speaker")} ${T("Hear it in a room")}</button><button class="pill" data-act="ttNew">${icon("disc")} ${T("New record")}</button>${ttSetupPill(t)}${ttKeepPill(t)}</div></div>
        ${ttAsk(t)}
        <div class="np-next">${ttTracklist(t) || (t.songs.length ? `<div class="tt-heard"><div class="kicker">${T("Heard so far")}</div><ol>${t.songs.map(s => `<li><span>${esc(s[1] || "")}</span>${esc(s[0])}</li>`).join("")}</ol></div>` : "")}${ttSuggest(t)}</div></div></div>`;
  const img = $(".np-art img", np); if (img) tint(img, np);
  ttVisual();
}
/* the record's tracklist from Discogs, by side: the song playing marked, those heard ticked; with oneSide, only the side
   playing. Read once a record (the server keeps it a month); drawn again when it comes */
A.ttTracks = {};
// the song the turntable is playing, when it's this record (by Discogs's id): its position ("A2"), else ""
const ttNowPos = id => A.tt && A.tt.record && String(A.tt.record.id) === String(id) && A.tt.song ? A.tt.song.pos || "" : "";
const EQ = `<span class="eq"><i></i><i></i><i></i></span>`;
// an album page open on the album playing in the room: its song marked where it is (the bars while it plays, its number
// while paused), as the song changes; nothing when the room is stopped
function albumMarkNow() {
  if (!current || !current.el) return;
  const st = A.st || {}, t = (st.playlist_loop || [])[0] || {}, id = st.mode && st.mode !== "stop" && t.id != null ? String(t.id) : "";
  current.el.querySelectorAll(".trk[data-act=playTrack]").forEach(row => {
    const r = row.querySelector(".trk-rate[data-tid]"), n = row.querySelector(".n");
    if (!r || !n) return;
    const on = !!id && r.dataset.tid === id, eq = on && st.mode === "play";
    if (row.classList.contains("now") === on && !!n.querySelector(".eq") === eq) return;
    if (n.dataset.n == null) n.dataset.n = n.textContent;
    row.classList.toggle("now", on);
    n.innerHTML = eq ? EQ : esc(n.dataset.n);
  });
}
// the record page open on the record playing: its song marked where it is, as the song changes
function ttMarkRecord() {
  if (!current || current.kind !== "record") return;
  const pos = ttNowPos(current.arg);
  current.el.querySelectorAll(".rec-tracks .trk[data-pos]").forEach(row => {
    const on = !!pos && row.dataset.pos === pos, n = row.querySelector(".n");
    if (row.classList.contains("now") === on) return;
    row.classList.toggle("now", on);
    if (n) n.innerHTML = on ? EQ : esc(row.dataset.pos);
  });
}
// the magazine front's strip under the masthead: what each room is playing now (the turntable too, while a record is
// on), a tap to go to that room; nothing when nothing plays. Asked again every 20 seconds while the front shows
function houseStrip(el) {
  const box = $(".fp-house", el); if (!box) return;
  clearTimeout(el.houseT);
  lms("", ["players", 0, 50]).then(r0 => {
    const rooms = (r0.players_loop || []).filter(p => p.connected && !isGroup(p));
    return Promise.all(rooms.map(p => lms(p.playerid, ["status", "-", 1, "tags:a"]).catch(() => ({})))).then(sts => rooms.map((p, i) => [p, sts[i] || {}]));
  }).then(list => {
    if (!box.isConnected) return;
    const seen = new Set(), items = [];
    if (ttOn() && A.tt.record) items.push(`<button class="fp-room tt" data-act="openNp">${icon("disc")}<b>${T("Turntable")}</b><span>${esc(A.tt.record.title || "")}${A.tt.record.artist ? " &middot; " + esc(A.tt.record.artist) : ""}</span></button>`);
    list.forEach(([p, st]) => {
      if (st.mode !== "play") return;
      const lead = st.sync_master || p.playerid; if (seen.has(lead)) return; seen.add(lead); // rooms playing together: once
      const t = (st.playlist_loop || [])[0] || {}, also = String(st.sync_slaves || "").split(",").filter(Boolean).length;
      items.push(`<button class="fp-room ${p.playerid === A.room ? "here" : ""}" data-act="room" data-v="${esc(p.playerid)}">${icon("speaker")}<b>${esc(roomName(p.playerid))}${also ? ` +${also}` : ""}</b><span>${esc(t.title || "")}${t.artist ? " &middot; " + esc(t.artist) : ""}</span></button>`);
    });
    box.innerHTML = items.join("");
    box.hidden = !items.length;
  }).catch(() => {}).then(() => { if (el.isConnected) el.houseT = setTimeout(() => houseStrip(el), 20000); });
}
function ttTracklist(t, oneSide) {
  const r = t.record || {}; if (!r.id) return "";
  const tracks = A.ttTracks[r.id];
  if (!tracks) {
    if (tracks === undefined) {
      A.ttTracks[r.id] = null;
      api("/api/record?id=" + r.id).then(d => { A.ttTracks[r.id] = (d.tracks || []).filter(x => x.type === "track"); A.curKey = "\u0000"; paintPlayer(); if (current && current.kind === "vinyl") VIEWS.vinyl(current.el); }).catch(() => { delete A.ttTracks[r.id]; });
    }
    return "";
  }
  if (!tracks.length) return "";
  const now = (t.song || {}).pos || "", heard = {}; (t.songs || []).forEach(x => { if (x[1]) heard[x[1]] = 1; });
  const sideOf = x => ((/^[A-Za-z]+/.exec(x.pos) || [""])[0]).toUpperCase(), playing = now ? sideOf({ pos: now }) : t.side || "";
  let side = null;
  const rows = tracks.filter(x => !oneSide || !playing || sideOf(x) === playing).map(x => {
    const sd = sideOf(x), head = sd && sd !== side && !(oneSide && playing) ? `<div class="disc">Side ${esc(sd)}</div>` : ""; side = sd || side;
    return `${head}<div class="tl-row ${x.pos === now ? "now" : heard[x.pos] ? "heard" : ""}"><span class="n">${x.pos === now ? `<span class="eq"><i></i><i></i><i></i></span>` : heard[x.pos] ? icon("check") : esc(x.pos)}</span><span class="tt">${esc(x.title)}</span><span class="d">${esc(x.dur || "")}</span></div>`;
  }).join("");
  return `<div class="tt-tl"><div class="kicker">${oneSide && playing ? "Side " + esc(playing) : T("The record")}</div>${rows}</div>`;
}
function ttSuggest(t) {
  return (t.suggest || []).length ? `<div class="tt-next"><div class="kicker">${t.state === "record over" ? T("Spin next") : T("Up next")}</div>${t.suggest.map(s =>
    `<a class="tt-sug" href="${s.href || "#/vinyl"}" data-close="1">${s.image ? `<img src="${esc(pic(s.image, 300))}" alt="">` : `<span class="noart">${esc((s.title || "?").slice(0, 1))}</span>`}
      <span><em>${esc(s.why)}</em><b>${esc(s.title)}</b><i>${esc([s.artist, s.year, s.where].filter(Boolean).join(" · "))}</i></span></a>`).join("")}</div>` : "";
}
// a song nothing could name: a short card wherever the turntable shows (the guess, if there is one, a tap away); the
// rest is asked in a sheet as wide as the phone: the record's songs as rows, or another record found by name
function ttAsk(t) {
  const r0 = t.record || {};
  if (!t.unnamed) return t.song ? `<div class="tt-wrong">${r0.new ? `<span>${r0.label ? T("Not in your Discogs collection yet; this pressing ({label}) is added once it has played.", { label: esc(r0.label) }) : T("Not in your Discogs collection yet; this pressing is added once it has played.")}</span>` : r0.master ? `<span>${r0.label ? T("Added to your Discogs collection: {label}.", { label: esc(r0.label) }) : T("Added to your Discogs collection.")}</span>` : ""}${r0.master ? `<button class="pill" data-act="ttPressings" data-v="${r0.master}|swap">${T("Change pressing")}</button>` : ""}<button class="pill" data-act="ttAskSheet" data-v="${r0.id || ""}">${T("Not this song?")}</button></div>` : "";
  const g = t.unnamed.guess, r = t.record || {};
  return `<div class="tt-ask"><div class="kicker">${T("What's this song?")}</div><p>The squatch heard it, but can't place it${g ? `. Is it ${esc(g.pos)}, &ldquo;${esc(g.title)}&rdquo;?` : r.title ? ` &mdash; which song from ${esc(r.title)} is it?` : ` &mdash; which record is on?`}</p>
    <div class="acts">${g ? `<button class="btn" data-act="ttName" data-v="${r.id}|${esc(g.pos)}">Yes, ${esc(g.title)}</button><button class="btn ghost" data-act="ttAskSheet" data-v="${r.id}">${T("Something else")}</button>`
      : `<button class="btn" data-act="ttAskSheet" data-v="${r.id || ""}">${r.id ? T("Choose the song") : T("Choose the record")}</button>`}</div></div>`;
}
function ttRecordList(q) {
  const n = norm(q || "");
  const rs = (A.physical || []).filter(r => !n || norm(r[1]).indexOf(n) >= 0 || norm(r[2]).indexOf(n) >= 0).slice(0, 40);
  return rs.length ? rs.map(r => `<button class="tt-rec" data-act="ttAskSheet" data-v="${r[0]}">${r[4] ? `<img src="${esc(pic(r[4], 150))}" alt="">` : `<span class="noart"></span>`}<span><b>${esc(r[1].trim())}</b><i>${esc(r[2])}</i></span></button>`).join("") : `<p class="dim">${T("No record by that name.")}</p>`;
}
Object.assign(ACT, {
  misfiledOk: (v, t) => api("/api/misfiled-ok", { id: +v }).then(r => {
    if (r.error) return toast(r.error);
    const row = t.closest(".mis-row"); if (row) row.remove(); // gone at once: it's theirs, and played as theirs
    toast(T("Kept as theirs"));
  }).catch(() => toast(T("Couldn't save that"))),
});
Object.assign(ACT, {
  // the rooms as the room picker shows them (each with what it's doing now); a tap sends the turntable there
  ttRooms: () => lms("", ["players", 0, 50]).then(r0 => {
    A.rooms = (r0.players_loop || []).filter(p => p.connected);
    const listed = A.rooms.filter(p => p.modelname !== "Group");
    return Promise.all(listed.map(p => lms(p.playerid, ["status", "-", 1, "tags:a"]).catch(() => ({})))).then(sts => [listed, sts]);
  }).then(r => openSheet(`<div class="kicker">${icon("disc")} ${T("The turntable")}</div><h3>${T("Hear it in")}</h3><div class="rooms">${r[0].map((p, i) => {
    const s2 = r[1][i] || {}, t = (s2.playlist_loop || [])[0] || s2.remoteMeta || {}, on = +s2.power !== 0 && p.power;
    const vinyl = /turntable\.(flac|mp3)/.test(t.url || "") || t.title === "The turntable", home = A.tt && A.tt.room === p.playerid;
    const mode = home && s2.mode !== "play" ? "the turntable is here" : vinyl && s2.mode === "play" ? "playing the turntable" : s2.mode === "play" ? "playing" : s2.mode === "pause" && +s2.playlist_tracks ? "paused" : !on ? "off" : "idle";
    const what = mode === "playing" || mode === "paused" ? (t.title ? ` &middot; ${esc(t.title)}${t.artist ? " &mdash; " + esc(t.artist) : ""}` : "") : "";
    return `<div class="room st-${/turntable/.test(mode) ? "playing" : mode} ${vinyl || (home && s2.mode !== "play") ? "on" : ""}"><button class="room-go" data-act="ttPlay" data-v="${esc(p.playerid)}">${mode.indexOf("playing") === 0 || /is here/.test(mode) ? `<span class="eq"><i></i><i></i><i></i></span>` : icon("speaker")}<span><b>${esc(roomName(p.playerid))}</b><em><span class="state">${mode}</span>${what}</em></span></button></div>`;
  }).join("")}</div><p class="plan-note">${T("The record keeps playing in its own room. A room chosen here hears it a few seconds late, so pick one out of earshot of the turntable.")}</p>`)),
  // the turntable sent to a room, and the app follows it there, so Now Playing shows that room playing the record
  ttPlay: v => api("/api/turntable/play", { player: v }).then(r => {
    closeSheet(); toast(r.ok ? `The turntable is playing in ${roomName(v)}` : r.error);
    if (r.ok) { A.room = v; store.set("sq-room", v); A.st = null; A.curKey = "\u0000"; poll(); }
  }),
  ttName: v => { const p = v.split("|"); closeSheet(); api("/api/turntable/name", { record: +p[0], pos: p[1] || "" }).then(r => { toast(r.ok ? "Thanks" : r.error); ttPoll(); }); },
  // the sheet: a record's songs, by side, the side playing first; or, with no record, the shelves to find it on
  ttAskSheet: v => {
    if (!v) return ACT.ttPickRecord();
    const t = A.tt || {}, same = t.record && +t.record.id === +v, r = same ? t.record : (A.physical || []).find(x => +x[0] === +v), f = A.ttChosen && +A.ttChosen.id === +v ? A.ttChosen : null;
    const title = same ? r.title : r ? r[1].trim() : f ? f.title : "", artist = same ? r.artist : r ? r[2] : f ? f.artist : "";
    openSheet(`<div class="tt-sheet"><div class="kicker">${icon("disc")} ${T("What's this song?")}</div><h3>${esc(title || T("The record"))}</h3>${artist ? `<div class="dim">${esc(artist)}</div>` : ""}
      <div class="tt-songs"><p class="dim">${T("Reading its songs&hellip;")}</p></div><button class="btn ghost wide" data-act="ttPickRecord">${T("That's a different record")}</button></div>`);
    api("/api/record?id=" + v).then(d => {
      const box = $("#sheet .tt-songs"); if (!box) return;
      const ts = (d.tracks || []).filter(x => x.type === "track"), playing = same && t.side ? t.side.toUpperCase() : "", heard = {};
      if (same) (t.songs || []).forEach(x => { if (x[1]) heard[x[1]] = 1; });
      const sideOf = x => ((/^[A-Za-z]+/.exec(x.pos) || [""])[0]).toUpperCase();
      const order = ts.filter(x => sideOf(x) === playing).concat(ts.filter(x => sideOf(x) !== playing));
      let side = null;
      box.innerHTML = order.length ? order.map(x => { const sd = sideOf(x), head = sd && sd !== side ? `<div class="disc">Side ${esc(sd)}${sd === playing ? T(" &middot; playing") : ""}</div>` : ""; side = sd || side;
        return `${head}<button class="tt-song ${heard[x.pos] ? "heard" : ""}" data-act="ttName" data-v="${v}|${esc(x.pos)}"><span class="n">${esc(x.pos)}</span><span>${esc(x.title)}</span>${heard[x.pos] ? icon("check") : `<span class="d">${esc(x.dur || "")}</span>`}</button>`; }).join("")
        : `<button class="btn wide" data-act="ttName" data-v="${v}|">${T("It's this record")}</button>`;
    }).catch(() => { const box = $("#sheet .tt-songs"); if (box) box.innerHTML = `<button class="btn wide" data-act="ttName" data-v="${v}|">${T("It's this record")}</button>`; });
  },
  // a new record on: the last one closed, then which it is
  ttNew: () => api("/api/turntable/new", {}).then(() => { A.curKey = "\u0000"; ttPoll(); ACT.ttPickRecord(); }),
  // which record: the collection's first, then (once a name is typed) Discogs's, for one bought and not yet added there
  ttPickRecord: () => {
    openSheet(`<div class="tt-sheet"><div class="kicker">${icon("disc")} ${T("Which record is on?")}</div><input class="tt-find" type="search" placeholder="${T("The record or the artist")}" autocomplete="off"><div class="tt-recs">${ttRecordList("")}</div><div class="tt-found"></div></div>`);
    const i = $("#sheet .tt-find"); let timer = 0, asked = "";
    i.addEventListener("input", () => {
      $("#sheet .tt-recs").innerHTML = ttRecordList(i.value);
      clearTimeout(timer);
      const q = i.value.trim(), box = $("#sheet .tt-found");
      if (q.length < 3) { box.innerHTML = ""; return; }
      timer = setTimeout(() => {
        asked = q; box.innerHTML = `<div class="disc">${T("On Discogs")}</div><p class="dim">${T("The squatch is flipping through the crates&hellip;")}</p>`;
        api("/api/turntable/find?q=" + encodeURIComponent(q)).then(d => {
          if (asked !== q || !$("#sheet .tt-found")) return;
          A.ttFound = d.records || [];
          box.innerHTML = d.discogs === false ? "" : `<div class="disc">${T("On Discogs")}</div>` + (A.ttFound.length ? A.ttFound.map((r, n) =>
            `<button class="tt-rec" data-act="ttFoundPick" data-v="${n}">${r.image ? `<img src="${esc(pic(r.image, 150))}" alt="">` : `<span class="noart"></span>`}<span><b>${esc(r.title)}</b><i>${esc([r.artist, r.year || ""].filter(Boolean).join(" · "))}</i></span></button>`).join("")
            : `<p class="dim">${esc(d.error || T("Nothing on Discogs by that name either."))}</p>`);
        }).catch(() => { if (asked === q && $("#sheet .tt-found")) box.innerHTML = `<p class="dim">${T("Discogs didn't answer.")}</p>`; });
      }, 600);
    });
  },
  // a record found on Discogs: which pressing (one pressing only: straight to its songs)
  ttFoundPick: v => {
    const r = (A.ttFound || [])[+v]; if (!r) return;
    A.ttChosen = { id: r.id, title: r.title, artist: r.artist };
    if (r.master) ACT.ttPressings(r.master + "|name"); else ACT.ttAskSheet(String(r.id));
  },
  // a record's vinyl pressings, the most owned first, found by the catalogue number on the spine; "swap" changes the
  // pressing of the record playing, "name" names the record now
  ttPressings: v => {
    const p = v.split("|"), master = p[0], mode = p[1] || "name";
    openSheet(`<div class="tt-sheet"><div class="kicker">${icon("disc")} ${T("Which pressing?")}</div><p class="dim">${T("The catalog number is on the spine and the label. Not sure? The first is the one most people own.")}</p>
      <input class="tt-find" type="search" placeholder="${T("Catalog number, label, country or year")}" autocomplete="off"><div class="tt-press"><p class="dim">${T("Pulling the pressings&hellip;")}</p></div></div>`);
    api("/api/turntable/pressings?master=" + master).then(d => {
      const all = d.pressings || [], i = $("#sheet .tt-find"), box = $("#sheet .tt-press"); if (!box) return;
      const draw = () => { const n = norm(i.value || "").replace(/[^a-z0-9]/g, ""), cur = A.tt && A.tt.record ? +A.tt.record.id : 0;
        const rs = all.filter(x => !n || norm([x.catno, x.label, x.country, x.year, x.format].join(" ")).replace(/[^a-z0-9]/g, "").indexOf(n) >= 0).slice(0, 60);
        box.innerHTML = rs.length ? rs.map(x => `<button class="tt-rec ${mode === "swap" && x.id === cur ? "on" : ""}" data-act="ttPressingPick" data-v="${x.id}|${mode}">${x.image ? `<img src="${esc(pic(x.image, 150))}" alt="">` : `<span class="noart"></span>`}<span><b>${esc([x.label, x.catno].filter(y => y && y !== "none").join(" · ") || T("Unlabelled"))}</b><i>${esc([x.country, x.year, x.format].filter(Boolean).join(" · "))}${x === all[0] ? " &middot; most owned" : x.have ? ` &middot; ${x.have} have it` : ""}</i></span></button>`).join("")
          : `<p class="dim">${all.length ? "No pressing with that on it." : esc(d.error || T("Discogs lists no vinyl pressings of it."))}</p>`; };
      i.addEventListener("input", draw); draw();
    }).catch(() => { const box = $("#sheet .tt-press"); if (box) box.innerHTML = `<p class="dim">${T("Discogs didn't answer.")}</p>`; });
  },
  ttPressingPick: v => {
    const p = v.split("|");
    if (p[1] === "swap") { closeSheet(); return api("/api/turntable/pressing", { record: +p[0] }).then(r => { toast(r.ok ? "That pressing it is" : r.error); ttPoll(); }); }
    if (A.ttChosen) A.ttChosen.id = +p[0];
    ACT.ttAskSheet(p[0]);
  }
});
// Now Playing always opens on the queue (Up next), whichever tab was last looked at
function openNp() { const np = $("#np"); np.hidden = false; A.npTab = "next"; drawNp(); requestAnimationFrame(() => np.classList.add("on")); poll(); }
function closeNp() { const np = $("#np"); np.classList.remove("on"); setTimeout(() => { np.hidden = true; }, 300); }
// Now Playing with nothing on: ways to get music going from right here (Chad, 2026-12-21: "there's nothing the user can
// actually do on that screen to get more music going"): the last queue back, a record at random, a station, a search
function npStarters() {
  const last = A.qSt && A.qSt.player === A.room && (A.qSt.undo || [])[0], st = (A.stations && A.stations.stations || []).slice(0, 6);
  return `<div class="np-start"><div class="acts">${last ? `<button class="btn" data-act="qUndo" data-v="${esc(last.id)}">${icon("clock")} ${T("Pick up where you left off")}</button>` : ""}
    ${A.albums.length ? `<button class="btn ${last ? "ghost" : ""}" data-act="spinRandom">${icon("dice")} ${T("Spin a record at random")}</button>` : ""}
    <a class="btn ghost" href="#/search" data-close="1">${icon("search")} ${T("Find something")}</a></div>
    ${st.length && on("features", "stations") ? `<div class="kicker np-start-h">${T("Stations")}</div><div class="gpicks">${st.map(x => `<button class="gpick" data-act="stationGo" data-v="${esc(x.key)}">${icon("radio")} ${esc(x.name)}</button>`).join("")}</div>` : ""}</div>`;
}
function drawNp() {
  if (ttLeads()) return drawTtNp();
  const t = curTrack(), np = $("#np");
  if (!t) { // nothing on: still the room, what happens when a queue runs out, and Up next (Earlier queues, to put one back)
    np.innerHTML = `<button class="np-close" data-act="closeNp" aria-label="${T("Close")}">${icon("down")}</button>
      <div class="np-main np-silent"><div class="np-left"><div class="np-art np-art-empty">${icon("squatch")}</div></div>
      <div class="np-right"><div class="np-info"><div class="kicker">${T("Nothing playing in {room}", { room: `<span class="room-label">${esc(groupLabel())}</span>` })}</div><h1>${T("Silence")}</h1>
        <p class="np-silent-note">${T("Even the squatch is holding his breath.")}</p>
        ${npStarters()}
        <div class="np-extra">${has("radio") ? `<button class="pill radio-btn ${A.radio[A.room] ? "on" : ""}" data-act="radioSheet">${icon("radio")} <span class="radio-name">${esc(radioName(A.room))}</span></button>` : ""}<button class="pill np-room" data-act="rooms">${icon("speaker")} <span class="room-label">${esc(groupLabel())}</span></button><span class="np-break"></span><button class="pill np-manage" data-act="qOpen">${icon("queue")} ${T("Manage queue")}</button></div></div>
      <div class="np-tabs"><button data-act="npTab" data-v="next">${T("Up next")}</button><button class="np-save" hidden></button></div>
      <div class="np-next"></div></div></div>`;
    A.npTab = "next"; drawNpSide(); readRadio(A.room).then(paintRadio).catch(() => {});
    if (!A.stations && on("features", "stations")) loadStations().then(() => { if (!curTrack() && !np.hidden) drawNp(); }).catch(() => {}); // its stations, once known
    return;
  }
  const art = trackArt(t, 800), artist = splitArtist(t.artist || ""), libAlbum = A.albums.find(a => norm(a[1]) === norm(t.album) && norm(a[2]) === norm(t.artist));
  // the album's title always leads to it: the copy on the shelves (by the song's own album, or by title and the album's
  // artist where that isn't the song's: a guest, a compilation), or else its page on the streaming service
  const titled = A.albums.filter(a => norm(a[1]) === norm(t.album) && (norm(a[2]) === norm(artist) || /^various/i.test(a[2])));
  const albHref = t.href || (libAlbum ? albumHref(libAlbum[0]) : +t.album_id > 0 && A.byId && A.byId.get(+t.album_id) ? albumHref(t.album_id)
    : titled.length === 1 ? albumHref(titled[0][0]) : streams() && t.album ? awayHref(artist || t.artist, t.album, t.artwork_url || "") : "");
  // one screen, nothing to scroll: the cover with the time and the buttons under it; beside it the song, then tabs (up
  // next, the words, who made it, about the artist) filling the rest. The phone keeps its one long page.
  np.innerHTML = `<div class="np-bg">${art ? `<img src="${esc(art)}" alt="">` : ""}</div><button class="np-close" data-act="closeNp" aria-label="${T("Close")}">${icon("down")}</button>
    <div class="np-main"><div class="np-left"><div class="np-art">${art ? `<img src="${esc(art)}" alt="">` : ""}${!t.turntable && isCapture(t) ? capSticker({ 9: "vinyl" }) : ""}</div>
      <div class="np-transport"><canvas class="tt-vis np-live" width="600" height="96" hidden></canvas><div class="np-prog"><div class="track"><i></i></div><div class="times"><span class="at"></span><span class="left"></span></div></div>
        <div class="np-ctl"><button class="sm shuf" data-act="shuffleMode" aria-label="${T("Shuffle")}">${icon("shuffle")}</button><button data-act="prev">${icon("prev")}</button><button class="pp big" data-act="toggle"></button><button data-act="next">${icon("next")}</button><button class="sm rep" data-act="repeat" aria-label="${T("Repeat")}">${icon("repeat")}<i></i></button></div>
        ${fixedVolume(A.room) ? (volRooms().length > 1 ? `<div class="np-vol">${volEachBtn()}</div>` : "") : `<div class="np-vol">${icon("vol")}<input class="vol" type="range" min="0" max="100" aria-label="${T("Volume")}">${volEachBtn()}</div>`}</div></div>
      <div class="np-right"><div class="np-info"><div class="kicker">${t.turntable ? `${icon("disc")} ${T("The turntable, in {room}", { room: `<span class="room-label">${esc(groupLabel())}</span>` })}` : T("Now playing in {room}", { room: `<span class="room-label">${esc(groupLabel())}</span>` })}</div><h1>${hearted(t.title, mk("track", trackKey(t), "heart"))}</h1>
        ${!t.turntable ? trStars(t.id, t.rating, true) : ""}<div class="byline">${artist ? hearted(t.artist || artist, mk("artist", norm(artist), "heart"), `<a class="by" href="${artistHref(artist)}" data-close="1">`, "</a>") : ""}</div>${t.album ? (albHref ? `<a class="alb" href="${albHref}" data-close="1">${esc(t.album)}${t.year && +t.year ? " &middot; " + t.year : ""}</a>` : `<div class="alb">${esc(t.album)}${t.year && +t.year ? " &middot; " + t.year : ""}</div>`) : ""}
        <button class="np-q" data-act="signalPath" aria-label="${T("Playing through")}">${t.turntable ? "" : trackSource(t)}${quality(t)}</button>${t.turntable && A.tt ? ttAsk(A.tt) : ""}${t.turntable && A.tt ? `<div class="np-extra">${ttSetupPill(A.tt)}${ttKeepPill(A.tt)}</div>` : ""}
        <div class="np-extra">${banBtn({ k: "np", artist: t.artist || artist || "", album: t.album || "", song: t.title || "", url: t.url || "", id: +t.id || 0, lib: libAlbum ? libAlbum[0] : 0 }).replace('class="ban-of"', 'class="pill ban-of"')}${addToBtn({ k: "np", artist: t.artist || artist || "", album: t.album || "", song: t.title || "", url: t.url || "", id: +t.id || 0, lib: libAlbum ? libAlbum[0] : 0, cover: /^https?:/.test(t.artwork_url || "") ? t.artwork_url : "" }).replace('class="add-to"', 'class="pill add-to" aria-label="Add to…"')}${has("radio") ? `<button class="pill radio-btn ${A.radio[A.room] ? "on" : ""}" data-act="radioSheet">${icon("radio")} <span class="radio-name">${esc(radioName(A.room))}</span></button>` : ""}<button class="pill np-room" data-act="rooms">${icon("speaker")} <span class="room-label">${esc(groupLabel())}</span></button><button class="pill ${+(A.st || {}).sleep ? "on" : ""}" data-act="sleepSheet" aria-label="${T("Sleep")}">${icon("moon")}${+(A.st || {}).sleep ? " " + T("{m} min", { m: Math.ceil(+(A.st || {}).will_sleep_in / 60 || +(A.st || {}).sleep / 60) }) : ""}</button>${qobuzLink(t.artwork_url) ? `<button class="pill" data-act="share" data-v="${esc(JSON.stringify({ title: (t.album || t.title) + " by " + (t.artist || ""), url: qobuzLink(t.artwork_url) }))}">${icon("share")} ${T("Share")}</button>` : ""}<span class="np-break"></span><button class="pill np-manage" data-act="qOpen">${icon("queue")} ${T("Manage queue")}</button></div></div>
      <div class="np-tabs"><button data-act="npTab" data-v="next">${T("Up next")}</button>${on("features", "lyrics") ? `<button data-act="npTab" data-v="lyrics">${T("Lyrics")}</button>` : ""}${on("features", "credits") ? `<button data-act="npTab" data-v="credits">${T("Credits")}</button>` : ""}<button data-act="npTab" data-v="about">${T("The artist")}</button><button class="np-save" data-act="saveQueue">${T("Save queue")}</button></div>
      <div class="np-next"></div></div></div>`;
  drawNpSide(); if (liveHere()) ttVisual();
  readRadio(A.room).then(paintRadio).catch(() => {});
  if ($(".vol", np)) bindVolume($(".vol", np));
  const img = $(".np-art img", np); if (img) tint(img, np);
  $(".np-prog .track", np).addEventListener("click", e => { const r = e.currentTarget.getBoundingClientRect(), st = A.st || {}; if (st.duration) send(["time", Math.round((e.clientX - r.left) / r.width * st.duration)]); });

  paintNp();
}
// who a track's artist is: the whole name when anyone knows it ("Good Night & Good Morning"), else the first named
// ("A & B" → A); a name never asked of takes a few seconds to look up, waited for
const known = p => !!((p.qobuz && p.qobuz.name) || (p.wiki && p.wiki.extract) || (p.mb && p.mb.mbid));
function whoIs(full) {
  const first = splitArtist(full);
  if (first === full) return profile(full).then(p => [full, p]);
  const ask = n => profile(full).then(p => known(p) || !p.partial || n > 8 ? p : new Promise(r => setTimeout(r, 1500)).then(() => ask(n + 1)));
  return ask(0).then(p => known(p) ? [full, p] : profile(first).then(q => [first, q]));
}
// a song in the queue: jump to it, drag it, take it out, or Lyrion's own menu for it
const songLeans = x => leanRows(x.artist || "", x.title || "", x.album || ""); // Less often / More often for a song (where autoplay is on)
// Now Playing's Up next: the queue itself (the same component as the queue page), asked for again every few seconds
// while it shows, the page's own room line beneath the tabs
function npQueue() {
  qNpTick();
  return qShell(`<div class="qm-np-head"><div class="qm-np-line"></div></div>`);
}
function qNpTick() {
  if (A.qNpBusy || !A.room) return;
  if (A.qSt && A.qSt.player === A.room && Date.now() - A.qAt < 4000) return;
  A.qNpBusy = true;
  api("/api/queue?player=" + encodeURIComponent(A.room)).then(st => { if (!st.error && !A.dragging && (qSig(st) !== A.qSig || !A.qSt || A.qSt.player !== st.player)) qApply(st); else if (!st.error) A.qAt = Date.now(); })
    .catch(() => {}).then(() => { A.qNpBusy = false; });
}
/* ───────────────────────── the queue, as albums ─────────────────────────
   #/queue: a room's queue in album blocks (the server's queue_mgr.py makes them): each with its cover, its songs, when it
   starts; drag an album to a new place, take it out whole, move it next or to the end, keep it, swap it for the better copy,
   sort the albums, gather scattered songs, remove duplicates, drop what the radio added, search, select songs for any of
   that, and put back what was taken out. Up next (Now Playing) shows the same album headers and opens this page. */
ICONS.pin = '<path d="M9 4h6l-1 6 3 3H7l3-3-1-6zM12 13v7"/>';
A.qSel = new Set(); A.qSelect = false; A.qFind = ""; A.qOpen = null; A.qSig = ""; A.qSt = null; A.qAt = 0; A.qEl = null;
const qBid = b => b.key + "|" + (b.rows[0].url || b.rows[0]["playlist index"]);
const qIdx = r => +r["playlist index"];
const qBlockOf = bid => (A.qSt ? A.qSt.blocks : []).find(b => qBid(b) === bid);
const qRowAt = i => { const bs = A.qSt ? A.qSt.blocks : []; for (let k = 0; k < bs.length; k++) { const r = bs[k].rows.find(x => qIdx(x) === i); if (r) return [r, bs[k]]; } return null; };
function qClock(ms) { try { return new Date(ms).toLocaleTimeString(LOCALE, { hour: "numeric", minute: "2-digit" }); } catch (e) { return ""; } }
function qSpan(s) { s = Math.round(s || 0); const h = Math.floor(s / 3600), m = Math.round((s % 3600) / 60); return h ? T("{h} h {m} min", { h: h, m: m }) : T("{m} min", { m: Math.max(1, m) }); }
function qAgo(at) { const m = Math.round((Date.now() / 1000 - at) / 60); return m < 1 ? T("just now") : m < 60 ? T("{m} min ago", { m: m }) : T("{h} h ago", { h: Math.round(m / 60) }); }
// when each song still to come starts, and when it all ends: from what is left of the song playing, each song's length
function qTimes(st) {
  const playing = st.mode === "play", spent = playing ? (Date.now() - A.qAt) / 1000 : 0, map = {};
  let t = Date.now() + Math.max(0, st.dur - st.time - spent) * 1000;
  st.blocks.forEach(b => b.rows.forEach(r => { if (qIdx(r) > st.cur) { map[qIdx(r)] = t; t += (+r.duration || 0) * 1000; } }));
  return { map: map, end: t, playing: playing };
}
const qWhen = (tm, ms) => tm.playing ? qClock(ms) : T("in {m} min", { m: Math.max(1, Math.round((ms - Date.now()) / 60000)) });
const qMatch = (r, b, q) => ((r.title || "") + " " + (r.artist || "") + " " + (b.album || "")).toLowerCase().indexOf(q) >= 0;

function qRow(r, b, tm, st) {
  const i = qIdx(r), played = i < st.cur, now = i === st.cur, sel = A.qSel.has(i), same = (r.artist || "") === (b.artist || "");
  const ck = A.qSelect && !played ? `<button class="qs-ck ${sel ? "on" : ""}" data-act="qPick" data-v="${i}" aria-label="${T("Select")}">${icon("check")}</button>` : "";
  const why = r._why ? `<i class="nx-why">${esc(r._why)}</i>` : r._src === "radio" ? `<i class="nx-why">${T("Added by the radio")}</i>` : "";
  return `<div class="qs ${played ? "played" : ""} ${now ? "now" : ""} ${sel ? "sel" : ""}" data-i="${i}">${ck}<button class="qs-go" data-act="jump" data-v="${i}"><span class="qs-n">${now ? icon("play") : (+r.tracknum || "")}</span><span class="qs-w"><b>${esc(r.title || "")}</b>${same ? "" : `<em>${esc(r.artist || "")}</em>`}${why}</span></button>
    ${r._keep ? `<span class="qs-keep" title="${T("Pinned")}">${icon("pin")}</span>` : ""}${trStars(r.id, r.rating)}<span class="qs-d">${mmss(r.duration)}</span>
    <button class="nx-x" data-act="qsMore" data-v="${i}" aria-label="${T("More")}">${icon("more")}</button></div>`;
}
// a song on its own (a radio queue is all of them): one row, not an album card with a lone song under it
function qSingle(b, st, tm) {
  const r = b.rows[0], i = qIdx(r), bid = qBid(b), q = (A.qFind || "").trim().toLowerCase(), art = trackArt(b.art, 100), up = i > st.cur;
  const first = up ? tm.map[i] : 0, sub = [esc(r.artist || b.artist), esc(b.album || "")].filter(Boolean).join(" &middot; ");
  const why = r._why ? `<i class="nx-why">${esc(r._why)}</i>` : r._src === "radio" ? `<i class="nx-why">${T("Added by the radio")}</i>` : "";
  const ck = A.qSelect && up ? `<button class="qs-ck ${A.qSel.has(i) ? "on" : ""}" data-act="qPick" data-v="${i}" aria-label="${T("Select")}">${icon("check")}</button>` : "";
  const grip = b.state === "next" ? `<span class="qb-grip" aria-label="${T("Drag to reorder")}">${icon("grip")}</span>` : A.qSelect ? "" : `<span class="qb-grip ph"></span>`;
  return `<div class="qb single ${b.state} ${r._keep ? "kept" : ""}" data-b="${esc(bid)}" data-start="${b.start}" data-end="${b.end}">
    <div class="qb-h">${ck}${grip}<button class="qb-t" data-act="jump" data-v="${i}">${art ? `<img class="qb-art" loading="lazy" src="${esc(art)}" alt="">` : `<span class="qb-art noimg"></span>`}<span class="qb-w"><b>${esc(r.title || "")}</b><em>${sub}</em>${why}</span></button>
      ${b.better && up ? `<button class="qb-better" data-act="qbSwap" data-v="${esc(bid)}">${swapWords(b.better)}${b.better.source && b.better.source !== "local" ? ` <em>${esc(SVC_NAME(b.better.source))}</em>` : ""}</button>` : ""}${trStars(r.id, r.rating)}${r._keep ? `<span class="qs-keep" title="${T("Pinned")}">${icon("pin")}</span>` : ""}<span class="qs-d">${mmss(r.duration)}</span>
      <button class="nx-x" data-act="qbMore" data-v="${esc(bid)}" aria-label="${T("More")}">${icon("more")}</button></div></div>`;
}
// an album on more than one disc, its discs as the queue holds them: each run of songs from one disc, its subtitle
// ("Noel", "Hark!"), and its own cover where the discs' covers differ (mikes, 2026-12: Songs for Christmas, five EPs in a box)
function qDiscs(b) {
  if (b.n < 2) return [];
  const runs = [];
  b.rows.forEach(r => {
    const d = +r.disc || 1, last = runs[runs.length - 1];
    if (last && last.disc === d) { last.rows.push(r); if (!last.sub) last.sub = r.discsubtitle || ""; } else runs.push({ disc: d, sub: r.discsubtitle || "", rows: [r] });
  });
  if (new Set(runs.map(x => x.disc)).size < 2) return [];
  const arts = new Set(runs.map(x => trackArt(x.rows[0], 80)));
  runs.forEach(x => { x.art = arts.size > 1 ? trackArt(x.rows[0], 80) : ""; });
  return runs;
}
// a disc's line above its songs: its cover, Disc 2 and its subtitle, its songs and minutes; a disc still to come has a menu
function qDiscHead(b, d, k, st) {
  const bid = esc(qBid(b)), ix = d.rows.map(qIdx), up = ix.every(i => i > st.cur), dur = d.rows.reduce((t, r) => t + (+r.duration || 0), 0);
  const ck = A.qSelect && up ? `<button class="qs-ck ${ix.every(i => A.qSel.has(i)) ? "on" : ""}" data-act="qPickDisc" data-v="${bid}" data-k="${k}" aria-label="${T("Select the disc")}">${icon("check")}</button>` : "";
  const grip = A.qSelect ? "" : up ? `<span class="qd-grip" aria-label="${T("Drag to reorder")}">${icon("grip")}</span>` : `<span class="qd-grip ph"></span>`; // the disc playing keeps its place in line with the others
  return `<div class="qd">${ck}${grip}${d.art ? `<img class="qd-art" loading="lazy" src="${esc(d.art)}" alt="">` : ""}<span class="qd-w"><b>${T("Disc {n}", { n: d.disc })}${d.sub ? `<span class="disc-sub">${esc(d.sub)}</span>` : ""}</b><em>${nn(d.rows.length, "song")} &middot; ${qSpan(dur)}</em></span>
    ${up ? `<button class="nx-x" data-act="qdMore" data-v="${bid}" data-k="${k}" aria-label="${T("More")}">${icon("more")}</button>` : ""}</div>`;
}
const qDiscAt = (bid, k) => { const b = qBlockOf(bid); return b ? qDiscs(b)[+k] : null; };
function qBlock(b, st, tm, open) {
  if (b.n === 1) return qSingle(b, st, tm);
  const bid = qBid(b), q = (A.qFind || "").trim().toLowerCase(), first = b.rows.find(r => qIdx(r) > st.cur), when = first ? tm.map[qIdx(first)] : 0;
  const rows = q ? b.rows.filter(r => qMatch(r, b, q)) : b.rows; // folded is folded, the album playing too: all of it (Chad, 2026-12-21)
  // one disc of a set on its own (sent to the end, or queued by itself): which one, by its number and name
  const d0 = +b.rows[0].disc || 1, dsub = (b.rows.find(r => r.discsubtitle) || {}).discsubtitle || "";
  const lone = b.rows.every(r => (+r.disc || 1) === d0) && (d0 > 1 || dsub) ? T("Disc {n}", { n: d0 }) + (dsub ? ": " + esc(dsub) : "") : "";
  const discs = qDiscs(b), nDiscs = new Set(discs.map(x => x.disc)).size, songs = () => discs.length && !q ? discs.map((d, k) => `<div class="qdisc" data-start="${qIdx(d.rows[0])}" data-end="${qIdx(d.rows[d.rows.length - 1])}">${qDiscHead(b, d, k, st)}${d.rows.map(r => qRow(r, b, tm, st)).join("")}</div>`).join("") : rows.map(r => qRow(r, b, tm, st)).join("");
    const nowAt = b.state === "now" && !open && !q ? b.rows.findIndex(r => qIdx(r) === st.cur) : -1;
  // every album header three lines: the album, its artist, its songs and minutes; the album playing, folded, says there
  // which song and how far along instead (Chad, 2026-12-21)
  const sub = esc(b.artist) + `</em><em class="qb-meta${nowAt >= 0 ? " qb-now" : ""}">` + (nowAt >= 0 ? [esc(b.rows[nowAt].title || ""), T("{n} of {total}", { n: nowAt + 1, total: b.n }), T("{done} of {all} min", { done: Math.floor((b.rows.slice(0, nowAt).reduce((t2, r) => t2 + (+r.duration || 0), 0) + (+st.time || 0)) / 60), all: Math.round(b.dur / 60) })].join(" &middot; ")
    : [discs.length ? nn(nDiscs, "disc") : lone, nn(b.n, "song"), qSpan(b.dur)].filter(Boolean).join(" &middot; "));
  const art = trackArt(b.art, 120), up = b.rows.filter(r => qIdx(r) > st.cur);
  const ck = A.qSelect && up.length ? `<button class="qs-ck ${up.every(r => A.qSel.has(qIdx(r))) ? "on" : ""}" data-act="qPickBlock" data-v="${esc(bid)}" aria-label="${T("Select the album")}">${icon("check")}</button>` : "";
  const grip = b.state === "next" ? `<span class="qb-grip" aria-label="${T("Drag to reorder")}">${icon("grip")}</span>` : A.qSelect ? "" : `<span class="qb-grip ph"></span>`;
  return `<div class="qb ${b.state} ${b.keep ? "kept" : ""} ${open ? "open" : ""}" data-b="${esc(bid)}" data-start="${b.start}" data-end="${b.end}">
    <div class="qb-h">${ck}${grip}<button class="qb-t" data-act="qbToggle" data-v="${esc(bid)}"><span class="qb-sleeve">${art ? `<img class="qb-art" loading="lazy" src="${esc(art)}" alt="">` : `<span class="qb-art noimg"></span>`}</span><span class="qb-w"><b><span class="qb-kind">${icon("disc")}</span>${esc(b.album || b.rows[0].title || "")}</b><em>${sub}</em></span></button>
      ${b.better && up.length ? `<button class="qb-better" data-act="qbSwap" data-v="${esc(bid)}">${swapWords(b.better)}${b.better.source && b.better.source !== "local" ? ` <em>${esc(SVC_NAME(b.better.source))}</em>` : ""}</button>` : ""}${b.keep ? `<span class="qs-keep" title="${T("Pinned")}">${icon("pin")}</span>` : ""}${when && b.state === "next" ? `<span class="qs-t">${qWhen(tm, when)}</span>` : ""}
      <button class="nx-x" data-act="qbMore" data-v="${esc(bid)}" aria-label="${T("More")}">${icon("more")}</button><button class="nx-x qb-chev" data-act="qbToggle" data-v="${esc(bid)}" aria-label="${T("Show the songs")}">${icon("down")}</button></div>
    <div class="qb-songs" ${open || q ? "" : "hidden"}>${open || q ? songs() : ""}</div></div>`;
}
// what a change touched, by name: "XO", "Spangle and 2 more" (falling back on a count where it kept no names)
const qNames = (r, w) => { const n = r.names || []; return !n.length ? w : n.length === 1 ? `“${n[0]}”` : T("“{first}” and {n} more", { first: n[0], n: n.length - 1 }); };
const qUndoWords = u => {
  const w = qNames(u, u.albums > 1 ? nn(u.albums, "album") : nn(u.n, "song"));
  return ({ remove: () => T("Removed {what}", { what: w }), remove_artist: () => T("Removed {what}", { what: nn(u.n, "song") }), clear: () => T("Cleared the queue ({what})", { what: nn(u.count, "song") }),
    move: () => T("Moved {what}", { what: w }), sort: () => T("Albums sorted"), gather: () => T("Albums gathered and in track order"), dedupe: () => T("Removed {what} that were doubled", { what: nn(u.n, "song") }),
    drop_radio: () => T("Dropped {what} the radio added", { what: nn(u.n, "song") }), swap: () => T("Swapped to the better copy"), copy_to: () => T("Sent to another room"),
    swap_with: () => T("Swapped with another room"), from_room: () => T("Replaced by another room's queue"), replace: () => T("Replaced {what}", { what: qNames(u, nn(u.count, "song")) }), to_album: () => T("{what} made the whole album", { what: qNames(u, T("A song")) }) }[u.kind] || (() => T("A change")))();
};
function qSaid(what, r) {
  const n = r.n || 0, al = r.albums || 0, w = qNames(r, al > 1 ? nn(al, "album") : nn(n, "song"));
  return ({ remove: () => T("Removed {what}", { what: w }), remove_artist: () => T("Removed {what}", { what: nn(n, "song") }), clear: () => T("Queue cleared"), move: () => T("Moved {what}", { what: w }),
    sort: () => r.same ? T("Already in that order") : T("Albums sorted"), gather: () => r.same ? T("Already in order") : T("Albums gathered and in track order"),
    dedupe: () => n ? T("Removed {what} that were doubled", { what: nn(n, "song") }) : T("No duplicates"), drop_radio: () => n ? T("Dropped {what} the radio added", { what: nn(n, "song") }) : T("The radio added nothing here"),
    swap: () => n ? T("Swapped {what} to the better copy", { what: nn(n, "song") }) : T("Nothing to swap"), to_album: () => T("{album}, the whole album", { album: qNames(r, T("The album")) }), loose: () => r.on ? T("Split into songs: each keeps its place") : T("Together again as the album"), to_playlist: () => T("Added {what} to the playlist", { what: nn(n, "song") }),
    copy_to: () => T("Sent to the other room"), swap_with: () => T("Swapped with the other room"), undo: () => T("Put back") }[what] || (() => ""))();
}
// what a queued album's better copy in the library is, as its button says it: "Swap to CD quality", "Swap to 24/96",
// "Swap to FLAC 1411" (Chad, 2026-12-21: the badge "Better copy" said nothing of what or how)
const swapWords = better => T("Swap to {quality}", { quality: better.words === "CD" ? T("CD quality") : esc(better.words || T("the better copy")) });
const SVC_NAME = k => ({ qobuz: "Qobuz", tidal: "TIDAL" })[k] || k;
// the queue, wherever it's mounted: the queue page and Now Playing's Up next are one interface, drawn by one function
// Now playing, a tap away whenever the song playing is out of sight (scrolled into the history, or far down the queue)
function qJumpWatch(el, box) {
  let jump = $(".qm-jump", el);
  if (!jump) { el.insertAdjacentHTML("beforeend", `<button class="qm-jump" data-act="qJump" hidden>${icon("play")} ${T("Now playing")}</button>`); jump = $(".qm-jump", el); }
  if (el._io) el._io.disconnect();
  const nowEl = $(".qs.now", box) || $(".qb.now", box), side = el.closest(".np-next");
  if (!nowEl || !window.IntersectionObserver) { jump.hidden = true; return; }
  const root = side && side.scrollHeight > side.clientHeight + 4 && /(auto|scroll)/.test(getComputedStyle(side).overflowY) ? side : null;
  el._io = new IntersectionObserver(es => { jump.hidden = es[es.length - 1].isIntersecting; }, { root: root });
  el._io.observe(nowEl);
}
// what played sits above the queue's own line and tools (qm-past), so opened at what's playing, the tools are in sight
// and scrolling up goes back through the history (Chad, 2026-12-21: Manage queue had ended up above it all)
const qShell = (head) => `<div class="qm" data-q><div class="qm-past"></div>${head || ""}<div class="qm-tools"><input class="qm-find" type="search" placeholder="${T("Search the queue")}" aria-label="${T("Search the queue")}" autocomplete="off"><span class="qm-modes"></span><span class="qm-acts"></span></div><div class="qm-body">${gathering("small")}</div></div>`;
function qBodyDraw() {
  const st = A.qSt; if (!st) return;
  document.querySelectorAll(".qm[data-q]").forEach(c => qDrawInto(c, st));
}
function qDrawInto(el, st) {
  const box = $(".qm-body", el); if (!box) return;
  if (!A.qOpen) A.qOpen = new Set(st.blocks.filter(b => b.state !== "played").slice(0, 3).map(qBid));
  const tm = qTimes(st), q = (A.qFind || "").trim().toLowerCase(), hit = b => !q || b.rows.some(r => qMatch(r, b, q));
  const open = b => q ? true : A.qOpen.has(qBid(b));
  const played = st.blocks.filter(b => b.state === "played"), now = st.blocks.filter(b => b.state === "now"), next = st.blocks.filter(b => b.state === "next" && hit(b));
  const sel = A.qSelect ? `<div class="qm-selbar"><span>${nn(A.qSel.size, "song")}</span>${[["next", T("Spin next")], ["end", T("End of the queue")], ["keep", A.qSel.size && Array.from(A.qSel).every(i => (qRowAt(i) || [{}])[0]._keep) ? T("Unpin") : T("Pin")], ["playlist", T("Add to…")], ["remove", T("Remove")]].map(x => `<button class="pill" data-act="qSelAct" data-v="${x[0]}" ${A.qSel.size ? "" : "disabled"}>${x[1]}</button>`).join("")}<button class="pill on" data-act="qSelect">${T("Done")}</button></div>` : "";
  // everything played stays above what's playing, as in Material: scroll back as far as it goes, tap a song to play it
  // again and on from there (a tester walked out and missed three songs, 2026-12-21; three was his example, not a limit)
  // folded or not as this device last left it (open to begin with)
  // what played, counted in songs (the album-as-one rule is Queue retention's alone, said in Settings: Chad, 2026-12-21)
  const histOpen = device.get("qhist", true), playedWords = nn(played.reduce((n, b) => n + b.n, 0), "song");
  const playedHTML = played.length && !q ? `<div class="qm-played"><button class="qm-sec qm-hist" data-act="qHistToggle" aria-expanded="${histOpen}">${icon(histOpen ? "down" : "chev")} ${T("Played")} <span>${playedWords}</span></button>${histOpen ? played.map(b => qBlock(b, st, tm, open(b))).join("") : ""}</div>` : "";
  const here = played.length && !q && now.length ? `<div class="qm-here"><span>${icon("play")} ${T("You are here")}</span></div>` : "";
  const shownUndo = A.qUndoAll ? st.undo : st.undo.slice(0, 3);
  const undo = st.undo.length ? `<div class="qm-undo"><div class="kicker">${T("Earlier queues")}</div>${shownUndo.map(u => `<div class="qm-u"><span><b>${esc(qUndoWords(u))}</b><em>${qAgo(u.at)}</em></span><button class="pill" data-act="qUndo" data-v="${esc(u.id)}">${T("Put back")}</button></div>`).join("")}${st.undo.length > 3 ? `<button class="qm-sec" data-act="qUndoMore">${icon(A.qUndoAll ? "up" : "down")} ${A.qUndoAll ? T("Fewer") : T("Show all {n}", { n: st.undo.length })}</button>` : ""}</div>` : "";
  const past = $(".qm-past", el); if (past) past.innerHTML = st.total ? playedHTML : "";
  box.innerHTML = st.total ? `${past ? "" : playedHTML}${here}${now.map(b => qBlock(b, st, tm, open(b))).join("")}${next.length ? `<div class="qm-list">${next.map(b => qBlock(b, st, tm, open(b))).join("")}</div>` : q ? `<p class="dim">${T("Nothing in the queue matches.")}</p>` : ""}${sel}${undo}`
    : `<div class="qm-empty">${squatchTrail()}<p>${T("Pick up the trail…")}</p></div>${undo}`;
  qJumpWatch(el, box);
  if (st.total && el.dataset.atNow !== String(st.player)) { // first drawn for this room: opened at the song playing, what played above it
    const top = $(".qm-np-head", el) || $(".qm-tools", el), side = el.closest(".np-next");
    // in Now Playing only where Up next scrolls by itself (beside the song, an iPad's): on a phone it's one long page, and
    // jumping there would carry the song out of sight
    const ownScroll = side && side.scrollHeight > side.clientHeight + 4 && /(auto|scroll)/.test(getComputedStyle(side).overflowY);
    if (top && played.length && histOpen && !q && (!side || ownScroll)) { el.dataset.atNow = String(st.player); requestAnimationFrame(() => { if (side) side.scrollTop = top.offsetTop - side.offsetTop; else top.scrollIntoView({ block: "start" }); }); }
  }
  const left = Math.max(0, st.total - st.cur - 1), lines = [`<button class="lnk" data-act="rooms">${icon("speaker")} ${esc(roomName(st.player))}</button>`];
  // what's in it as people would say it: a Squatchmix of single songs is songs, not "6 albums"
  const ahead = now.concat(next), albs = ahead.filter(b => b.n > 1).length, singles = ahead.filter(b => b.n === 1).length;
  const what = [albs ? nn(albs, "album") : "", singles ? nn(singles, "song") : ""].filter(Boolean).join(", ");
  if (st.total) lines.push(`${what} &middot; ${left ? T("{n} to come", { n: left }) : T("The last song")}`);
  if (st.total && tm.end > Date.now() + 1000) lines.push(tm.playing ? `${qSpan((tm.end - Date.now()) / 1000)} &middot; ${T("ends {time}", { time: qClock(tm.end) })}` : T("{span} left", { span: qSpan((tm.end - Date.now()) / 1000) }));
  const page = el.closest(".view"), ml = page && $(".mast-line", page); if (ml) ml.innerHTML = lines.map(l => `<span>${l}</span>`).join("");
  const np = $(".qm-np-line", el.parentNode); if (np) np.innerHTML = lines.slice(1).map(l => `<span>${l}</span>`).join(" &middot; ");
  // as every page's bar: an icon with its word, the word left out where the bar is narrow (an iPad in split view)
  const ma = $(".qm-acts", el); if (ma) ma.innerHTML = st.total ? `<button class="pill ${A.qSelect ? "on" : ""}" data-act="qSelect" aria-label="${A.qSelect ? T("Done") : T("Select")}">${icon("check")}<span class="pl">${A.qSelect ? T("Done") : T("Select")}</span></button><button class="pill" data-act="qTools" aria-label="${T("Tools")}">${icon("apps")}<span class="pl">${T("Tools")}</span></button>` : "";
  const modes = $(".qm-modes", el); if (modes) modes.innerHTML = st.total ? `<span class="qm-shuf">${icon("shuffle")}</span><span class="seg">${[T("Off"), T("Song"), T("Album")].map((w, i) => `<button class="${st.shuffle === i ? "on" : ""}" data-act="shuffleSet" data-v="${i}"><span class="w-long">${i ? "Shuffle " + w.toLowerCase() + "s" : T("In order")}</span><span class="w-short">${i ? w + "s" : T("In order")}</span></button>`).join("")}</span>` : "";
}
function qApply(st) {
  if (A.qSt && A.qSt.player !== st.player) { A.qSel.clear(); A.qOpen = null; }
  A.qSt = st; A.qAt = Date.now(); A.qSig = qSig(st);
  qBodyDraw();
}
// what makes a redraw worth it: the queue itself, the song playing, play or pause (a paused queue's "in 12 min" moves by the minute)
const qSig = st => JSON.stringify([st.player, st.cur, st.mode, st.shuffle, st.total, st.mode === "play" ? 0 : Math.floor(Date.now() / 60000), st.undo.length, st.blocks.map(b => b.key + b.n + (b.keep ? "k" : "") + b.radio)]);
function qLoad(el) {
  const room = A.room;
  if (!room) { clearTimeout(A.qT); A.qT = setTimeout(() => { if (current && current.el === el) qLoad(el); }, 700); return; } // the room isn't known yet on a first open
  api("/api/queue?player=" + encodeURIComponent(room)).then(st => {
    if (st.error) { if (!A.qSt) $(".qm-body", el).innerHTML = `<p class="dim">${T("The server isn't answering.")}</p>`; return; }
    if (!A.dragging && qSig(st) !== A.qSig) qApply(st);
  }).catch(() => {}).then(() => { clearTimeout(A.qT); if (current && current.el === el) A.qT = setTimeout(() => qLoad(el), 4000); });
}
VIEWS.queue = function (el) {
  A.qEl = el; A.qSt = null; A.qSig = ""; A.qSel.clear(); A.qSelect = false; A.qFind = ""; A.qOpen = null;
  el.innerHTML = `${pageBar(T("The queue"), [], "", true)}${qShell()}`;
  if (A.qSt && A.qSt.player === A.room) qBodyDraw(); // what Up next already has, at once
  qLoad(el);
};
document.addEventListener("input", e => { const t = e.target; if (t && t.classList && t.classList.contains("qm-find")) { A.qFind = t.value; qBodyDraw(); } });

// one change, asked of the server (which keeps what was before for Put back); the page is drawn from its answer
function qDo(what, extra) {
  const room = A.room;
  return api("/api/queue-do", Object.assign({ player: room, what: what }, extra || {})).then(r => {
    if (r.error) { toast(r.error === "gone" ? T("That earlier queue has gone") : T("Couldn't do that")); return r; }
    A.qSel.clear();
    if (r.state) qApply(r.state);
    const said = qSaid(what, r);
    if (r.undo && what !== "undo") toastAct(said, T("Put back"), () => qDo("undo", { id: r.undo })); else if (said) toast(said);
    setTimeout(poll, 300);
    return r;
  }).catch(noAnswer);
}
// a queue replaced (Spin it, a song tapped, a card's play button, a station…): the server kept it first and says so
// (X-Queue-Undo); whatever the app says next about it carries Put back for a few seconds (QA 2026-12-20)
function putBackSeen(r) {
  const id = r && r.headers && r.headers.get("X-Queue-Undo"); if (!id) return;
  const room = A.room, t = $("#toast");
  A.putBack = { until: Date.now() + 4000, fn: () => { A.putBack = null; api("/api/queue-do", { player: room, what: "undo", id: id }).then(x => { toast(x.error ? T("That earlier queue has gone") : T("The queue is back")); if (x.state && A.qSt && A.qSt.player === room) qApply(x.state); setTimeout(poll, 300); }).catch(noAnswer); } };
  if (t && !t.hidden && t.classList.contains("on") && !t.querySelector(".toast-act")) toastAct(t.textContent, T("Put back"), A.putBack.fn);
  else if (!t || t.hidden) toastAct(T("A new queue: the one before is kept"), T("Put back"), A.putBack.fn);
}
function toastAct(msg, label, fn) {
  const t = $("#toast"); t.innerHTML = `<span>${esc(msg)}</span><button class="toast-act" data-act="toastDo">${esc(label)}</button>`;
  t.hidden = false; t.classList.add("on"); clearTimeout(toastT); A.toastFn = fn;
  toastT = setTimeout(() => { t.classList.remove("on"); setTimeout(() => { t.hidden = true; }, 300); A.toastFn = null; }, 9000);
}
const qUp = b => b.rows.filter(r => qIdx(r) > A.qSt.cur).map(qIdx);
const qRowBtn = (act, val, ic, words, cls) => `<button class="btn ghost ${cls || ""}" data-act="${act}" data-v="${esc(String(val))}">${icon(ic)} ${words}</button>`;
Object.assign(ACT, {
  toastDo: () => { const f = A.toastFn; A.toastFn = null; $("#toast").classList.remove("on"); if (f) f(); },
  qOpen: () => { closeNp(); location.hash = "#/queue"; },
  qSelect: () => { A.qSelect = !A.qSelect; A.qSel.clear(); qBodyDraw(); },
  qPick: v => { const i = +v; if (A.qSel.has(i)) A.qSel.delete(i); else A.qSel.add(i); qBodyDraw(); },
  qPickBlock: v => { const b = qBlockOf(v); if (!b) return; const ix = qUp(b), all = ix.every(i => A.qSel.has(i)); ix.forEach(i => (all ? A.qSel.delete(i) : A.qSel.add(i))); qBodyDraw(); },
  qbToggle: v => { if (A.qOpen.has(v)) A.qOpen.delete(v); else A.qOpen.add(v); qBodyDraw(); },
  qUndoMore: () => { A.qUndoAll = !A.qUndoAll; qBodyDraw(); },
  qUndo: v => qDo("undo", { id: v }),
  qbSwap: v => { const b = qBlockOf(v); if (b) qDo("swap", { indexes: qUp(b) }); }, // the album's songs to come, for the better copy's, in place
  qHistToggle: () => { device.set("qhist", !device.get("qhist", true)); qBodyDraw(); },
  qJump: (v, t) => { const qm = t.closest(".qm"), n = qm && ($(".qs.now", qm) || $(".qb.now", qm)); if (n) n.scrollIntoView({ block: "center", behavior: "smooth" }); },
  qSelAct: v => {
    const ix = Array.from(A.qSel).sort((a, b) => a - b); if (!ix.length) return;
    if (v === "next" || v === "end") return qDo("move", { indexes: ix, to: v });
    if (v === "keep") { const pin = !ix.every(i => (qRowAt(i) || [{}])[0]._keep); return qDo("keep", { indexes: ix, on: pin }).then(() => toast(pin ? T("Pinned: the queue's tools leave them where they are") : T("Unpinned"))); }
    if (v === "remove") return qDo("remove", { indexes: ix });
    if (v === "playlist") { A.plUrls = ix.map(i => (qRowAt(i) || [{}])[0].url).filter(Boolean); A.qSel.clear(); return openPlaylistPicker("urls"); }
  },
  // an album's menu (a song on its own: the song's whole menu, in one sheet)
  qbMore: v => {
    const b = qBlockOf(v); if (!b) return; const ix = qUp(b), st = A.qSt, who = b.artist;
    const same = st.blocks.reduce((n, x) => n + (x.state !== "played" && x.artist === who ? qUp(x).length : 0), 0);
    const one = b.n === 1 ? b.rows[0] : null; // a song on its own: its menu is the song's, by its own title
    const albumId = one ? one.album_id : b.lib;
    openSheet(`<div data-qb="${esc(v)}" data-queue="${b.start}"><div class="kicker">${T("In the queue")}</div>
      ${one ? qMenuHead(one.title, one.artist || who, b.album, albumId, [mmss(one.duration)]) : qMenuHead(b.album || b.rows[0].title, who, "", 0, [nn(b.n, "song"), qSpan(b.dur)]).replace("<h3>", b.album ? `<h3><a class="q-link" href="${+albumId > 0 ? albumHref(albumId) : awayHref(splitArtist(who), b.album)}" data-act="closeSheet">` : "<h3>").replace("</h3>", b.album ? "</a></h3>" : "</h3>")}
      ${one ? trRow(one.id, one.rating) : ""}
      ${qTopRow([ix.length && b.state === "next" && b.start > st.cur + 1 ? qTopBtn("qbDo", "next", "next_up", T("Spin next")) : "", ix.length && b.state === "next" ? qTopBtn("qbDo", "end", "move", T("End of the queue")) : "", ix.length && b.keep ? qTopBtn("qbDo", "unkeep", "pin", T("Unpin")) : ""])}
      <div class="acts col">${b.better && ix.length ? qRowBtn("qbDo", "swap", "up", swapWords(b.better)) : ""}
      ${one && qHasAlbum(one) && !b.loose ? qRowBtn("qbDo", "album", "disc", T("Replace with the album")) : ""}${b.loose ? qRowBtn("qbDo", "join", "disc", T("Back into its album")) : ""}${b.n > 1 ? qRowBtn("qbDo", "split", "list", T("Split into songs")) : ""}${qRowBtn("qbDo", "playlist", "plus", T("Add to a playlist"))}
      ${qStation(one ? one.artist || who : who)}</div>
      ${tasteGrid(one ? one.artist || who : who, one ? one.title || "" : "", b.album || "")}
      <div class="acts col">${same > ix.length ? qRowBtn("qbDo", "artist", "close", T("Everything by {name} (not Squatchblocked)", { name: esc(who) })) : ""}
      ${ix.length ? qRowBtn("qbDo", "remove", "trash", b.state === "now" ? T("Take the rest out") : T("Take it out of the queue"), "danger") : ""}${b.state === "now" ? qRowBtn("qbDo", "remove_now", "trash", one ? T("Take it out of the queue") : T("Take the whole album out"), "danger") : ""}</div></div>`);
    tasteFill();
  },
  qbDo: (v, t) => {
    const b = qBlockOf(t.closest("[data-qb]").dataset.qb); if (!b) return; closeSheet(); const ix = qUp(b);
    if (v === "next" || v === "end") return qDo("move", { indexes: ix, to: v });
    if (v === "keep" || v === "unkeep") return qDo("keep", { indexes: ix, on: v === "keep" }).then(() => toast(v === "keep" ? T("Pinned: the queue's tools leave it where it is") : T("Unpinned")));
    if (v === "swap") return qDo("swap", { indexes: ix });
    if (v === "remove") return qDo("remove", { indexes: ix });
    if (v === "remove_now") return qDo("remove", { indexes: b.rows.map(r => +r["playlist index"]) }); // the album (or song) playing, all of it, this song too: the queue moves on, or ends
    if (v === "artist") return qDo("remove_artist", { artist: b.artist });
    if (v === "album") return qDo("to_album", { index: b.start });
    if (v === "split") return qDo("loose", { indexes: b.rows.map(r => +r["playlist index"]), on: true });
    if (v === "join") return qDo("loose", { indexes: [b.start], on: false });
    if (v === "playlist") { A.plUrls = b.rows.map(r => r.url).filter(Boolean); return openPlaylistPicker("urls"); }
  },
  // a disc of an album in the queue (mikes): selected, or its menu: next, last, before or after the disc beside it, out
  qPickDisc: (v, t) => { const d = qDiscAt(v, t.dataset.k); if (!d) return; const ix = d.rows.map(qIdx), all = ix.every(i => A.qSel.has(i)); ix.forEach(i => (all ? A.qSel.delete(i) : A.qSel.add(i))); qBodyDraw(); },
  qdMore: (v, t) => {
    const b = qBlockOf(v), k = +t.dataset.k, discs = b ? qDiscs(b) : [], d = discs[k]; if (!d) return;
    const cur = A.qSt.cur, prev = discs[k - 1], next = discs[k + 1], dur = d.rows.reduce((s, r) => s + (+r.duration || 0), 0);
    const name = T("Disc {n}", { n: d.disc }) + (d.sub ? ": " + d.sub : "");
    openSheet(`<div data-qd="${esc(v)}" data-k="${k}" data-queue="${qIdx(d.rows[0])}"><div class="kicker">${T("In the queue")}</div>${qMenuHead(name, b.artist, b.album, b.lib, [nn(d.rows.length, "song"), qSpan(dur)])}
      ${qTopRow([qIdx(d.rows[0]) > cur + 1 ? qTopBtn("qdDo", "next", "next_up", T("Spin next")) : "", qTopBtn("qdDo", "end", "move", T("End of the queue"))])}
      <div class="acts col">${prev && qIdx(prev.rows[0]) > cur ? qRowBtn("qdDo", "before", "up", T("Before disc {n}", { n: prev.disc })) : ""}${next ? qRowBtn("qdDo", "after", "down", T("After disc {n}", { n: next.disc })) : ""}${qRowBtn("qdDo", "playlist", "plus", T("Add to a playlist"))}</div>
      <div class="acts col">${qRowBtn("qdDo", "remove", "trash", T("Take the disc out"), "danger")}</div></div>`);
  },
  qdDo: (v, t) => {
    const box = t.closest("[data-qd]"), b = qBlockOf(box.dataset.qd), k = +box.dataset.k, discs = b ? qDiscs(b) : [], d = discs[k]; closeSheet(); if (!d) return;
    const ix = d.rows.map(qIdx);
    if (v === "next" || v === "end") return qDo("move", { indexes: ix, to: v });
    if (v === "before") return qDo("move", { indexes: ix, to: { before: qIdx(discs[k - 1].rows[0]) } });
    if (v === "after") { const after = discs[k + 2]; return qDo("move", { indexes: ix, to: { before: after ? qIdx(after.rows[0]) : qIdx(discs[k + 1].rows[discs[k + 1].rows.length - 1]) + 1 } }); } // past the disc after it: before the one after that, or just past the album's last song
    if (v === "remove") return qDo("remove", { indexes: ix });
    if (v === "playlist") { A.plUrls = d.rows.map(r => r.url).filter(Boolean); return openPlaylistPicker("urls"); }
  },
  // a song's menu in the page
  qsMore: v => {
    const i = +v, got = qRowAt(i); if (!got) return; const r = got[0], cur = A.qSt.cur, up = i > cur;
    openSheet(`<div data-qs="${i}" data-queue="${i}"><div class="kicker">${T("In the queue")}</div>${qMenuHead(r.title, r.artist, r.album, r.album_id, [mmss(r.duration)])}${trRow(r.id, r.rating)}
      ${qTopRow([i < cur ? qTopBtn("qsDo", "from", "play", T("Spin from here")) : "", up && i > cur + 1 ? qTopBtn("qsDo", "next", "next_up", T("Spin next")) : "", up ? qTopBtn("qsDo", "end", "move", T("End of the queue")) : "", up && r._keep ? qTopBtn("qsDo", "unkeep", "pin", T("Unpin")) : ""])}
      <div class="acts col">${qHasAlbum(r) ? qRowBtn("qsDo", "album", "disc", T("Replace with the album")) : ""}${qStation(r.artist)}</div>
      ${tasteGrid(r.artist || "", r.title || "", r.album || "")}
      <div class="acts col">${qRowBtn("qsDo", "remove", "trash", T("Take it out of the queue"), "danger")}</div></div>`);
    tasteFill();
  },
  qsDo: (v, t) => {
    const i = +t.closest("[data-qs]").dataset.qs; closeSheet();
    if (v === "from") return send(["playlist", "index", i]); // a song played: again, and on from there
    if (v === "next" || v === "end") return qDo("move", { indexes: [i], to: v });
    if (v === "keep" || v === "unkeep") return qDo("keep", { indexes: [i], on: v === "keep" });
    if (v === "remove") return qDo("remove", { indexes: [i] });
    if (v === "album") return qDo("to_album", { index: i });
  },
  // the whole queue's tools
  qTools: () => {
    const st = A.qSt || {}, radio = (st.blocks || []).some(b => b.radio && b.state !== "played");
    openSheet(`<div class="kicker">${T("The queue")}</div><h3>${esc(roomName(A.room))}</h3><div class="acts col">
      ${qRowBtn("qSortSheet", "", "list", T("Sort the albums…"))}${qRowBtn("qTool", "gather", "queue", T("Gather and order the albums"))}${qRowBtn("qTool", "dedupe", "close", T("Remove duplicates"))}
      ${radio ? qRowBtn("qTool", "drop_radio", "radio", T("Drop what the radio added")) : ""}${(A.rooms || []).length > 1 ? qRowBtn("qRoomSheet", "", "speaker", T("Send it to another room…")) : ""}
      ${qRowBtn("saveQueue", "", "plus", T("Save the queue as a playlist"))}${qRowBtn("queueClear", "", "trash", T("Clear the queue"), "danger")}</div>
      <p class="plan-note">${T("Everything here can be put back from Earlier queues, at the foot of the page.")}</p>`);
  },
  qTool: v => { closeSheet(); qDo(v); },
  qSortSheet: () => openSheet(`<div class="kicker">${T("The queue")}</div><h3>${T("Sort the albums")}</h3><div class="dim">${T("Each album keeps its songs together. The album playing stays first, and kept ones hold their places.")}</div><div class="acts col">
    ${[["artist", T("By artist")], ["year", T("By year")], ["title", T("By title")], ["length", T("By length")], ["random", T("In a new random order")], ["reverse", T("Backwards")]].map(x => `<button class="btn ghost" data-act="qSort" data-v="${x[0]}">${x[1]}</button>`).join("")}</div>`),
  qSort: v => { closeSheet(); qDo("sort", { by: v }); },
  qRoomSheet: () => {
    const others = (A.rooms || []).filter(p => p.playerid !== A.room);
    openSheet(`<div class="kicker">${T("The queue")}</div><h3>${T("To another room")}</h3><div class="dim">${T("Send copies it there, at the same song and place; Swap trades the two rooms' queues.")}</div>
      ${others.map(p => `<div class="qm-room"><b>${esc(roomName(p.playerid))}</b><span><button class="pill" data-act="qRoom" data-v="copy_to:${esc(p.playerid)}">${T("Send")}</button><button class="pill" data-act="qRoom" data-v="swap_with:${esc(p.playerid)}">${T("Swap")}</button></span></div>`).join("")}`);
  },
  qRoom: v => { const k = v.indexOf(":"); closeSheet(); qDo(v.slice(0, k), { to: v.slice(k + 1) }); }
});
// an album dragged by its grip to a new place among the albums to come (a song's own drag is Up next's)
document.addEventListener("pointerdown", e => {
  const g = e.target.closest && e.target.closest(".qb-grip"); if (!g) return;
  e.preventDefault();
  const blk = g.closest(".qb"), list = blk.parentNode, blks = Array.prototype.slice.call(list.children).filter(x => x.classList.contains("qb"));
  const from = blks.indexOf(blk), top = blks.map(b => b.offsetTop), hh = blks.map(b => b.offsetHeight), H = hh[from], y0 = e.clientY;
  let to = from; A.dragging = true; blk.classList.add("dragging");
  // what goes: this row (an album: all its songs), or, when it's among those selected, the whole selection, shown as a
  // stack with its count, the other selected rows faded where they stand
  const rowsOf = x => { const out = []; for (let i = +x.dataset.start; i <= +x.dataset.end; i++) out.push(i); return out; };
  let ix = rowsOf(blk);
  if (A.qSelect && ix.some(i => A.qSel.has(i))) {
    ix = Array.from(new Set(Array.from(A.qSel).concat(ix))).sort((a, b) => a - b);
    if (ix.length > rowsOf(blk).length) {
      blk.dataset.count = nn(ix.length, "song"); blk.classList.add("carrying");
      blks.forEach(x => { if (x !== blk && rowsOf(x).some(i => A.qSel.has(i))) x.classList.add("carried"); });
    }
  }
  const move = ev => {
    const dy = ev.clientY - y0, c = top[from] + H / 2 + dy; blk.style.transform = "translateY(" + dy + "px)"; to = from;
    for (let i = 0; i < from; i++) { if (c < top[i] + hh[i] / 2) { to = i; break; } }
    if (to === from) for (let i = blks.length - 1; i > from; i--) { if (c > top[i] + hh[i] / 2) { to = i; break; } }
    blks.forEach((b, i) => { if (b !== blk) b.style.transform = from < to && i > from && i <= to ? "translateY(" + (-H) + "px)" : from > to && i < from && i >= to ? "translateY(" + H + "px)" : ""; });
  };
  const up = () => {
    document.removeEventListener("pointermove", move); document.removeEventListener("pointerup", up); document.removeEventListener("pointercancel", up);
    blks.forEach(b => { b.style.transform = ""; b.classList.remove("carried"); }); blk.classList.remove("dragging", "carrying"); A.dragging = false;
    if (to === from) return;
    const tgt = to > from ? blks[to + 1] : blks[to];
    list.insertBefore(blk, tgt || null); // at once; the server's answer redraws it
    qDo("move", { indexes: ix, to: tgt ? { before: +tgt.dataset.start } : "end" });
  };
  document.addEventListener("pointermove", move); document.addEventListener("pointerup", up); document.addEventListener("pointercancel", up);
});
// a disc dragged by its grip to a new place: among its album's discs still to come, or between any albums still to come
// (mikes: reorder a box set by its discs; Chad: out of the album too). A line shows where it lands.
document.addEventListener("pointerdown", e => {
  const g = e.target.closest && e.target.closest(".qd-grip"); if (!g || g.classList.contains("ph") || !A.qSt) return;
  e.preventDefault();
  const item = g.closest(".qdisc"), own = item.closest(".qb"), qm = item.closest(".qm"), cur = A.qSt.cur, y0 = e.clientY;
  const s0 = +item.dataset.start, e0 = +item.dataset.end;
  // where it can go: before each of its album's other discs to come, before each other album to come, or after the last
  const spots = Array.prototype.slice.call(own.querySelectorAll(".qdisc")).filter(x => x !== item && +x.dataset.start > cur)
    .concat(Array.prototype.slice.call(qm.querySelectorAll(".qm-body .qb")).filter(x => x !== own && +x.dataset.start > cur));
  if (!spots.length) return;
  const line = document.createElement("div"); line.className = "q-drop"; document.body.appendChild(line);
  let before = null; A.dragging = true; item.classList.add("dragging");
  const move = ev => {
    item.style.transform = "translateY(" + (ev.clientY - y0) + "px)";
    const rs = spots.map(x => [x, x.getBoundingClientRect()]).sort((a, b) => a[1].top - b[1].top);
    const hit = rs.find(r => ev.clientY < r[1].top + r[1].height / 2), last = rs[rs.length - 1];
    const at = hit ? hit[1].top : last[1].bottom, box = (hit || last)[1];
    before = hit ? +hit[0].dataset.start : +last[0].dataset.end + 1;
    const same = before === s0 || before === e0 + 1; // where it is already
    line.hidden = same; line.style.top = (at - 1) + "px"; line.style.left = box.left + "px"; line.style.width = box.width + "px";
    if (same) before = null;
  };
  const up = () => {
    document.removeEventListener("pointermove", move); document.removeEventListener("pointerup", up); document.removeEventListener("pointercancel", up);
    line.remove(); item.style.transform = ""; item.classList.remove("dragging"); A.dragging = false;
    if (before === null) return;
    const ix = []; for (let i = s0; i <= e0; i++) ix.push(i);
    item.style.opacity = ".4"; // until the server's answer redraws the queue
    qDo("move", { indexes: ix, to: { before: before } }); // past the queue's last song: the end
  };
  document.addEventListener("pointermove", move); document.addEventListener("pointerup", up); document.addEventListener("pointercancel", up);
});
/* Rows that scroll sideways (shelves, an artist's photos, genre chips) swipe on a touch screen; with a mouse there was
   no way along them (a tester on a desktop, issue #8). Each gets a round arrow at an end with more beyond it: shown
   only where a mouse is (CSS), kept right as the row scrolls and as pages draw (one watcher on the page). */
const HS = ".shelf, .photos, .chips";
function hsState(sc) {
  const w = sc.parentNode; if (!w || !w.classList || !w.classList.contains("hs-wrap")) return;
  w.classList.toggle("can-l", sc.scrollLeft > 4);
  w.classList.toggle("can-r", sc.scrollLeft + sc.clientWidth < sc.scrollWidth - 4);
}
function hsSweep() {
  A.hsT = 0;
  document.querySelectorAll("#main " + HS.split(", ").join(", #main ")).forEach(sc => {
    if (!sc.parentNode.classList.contains("hs-wrap")) {
      const w = document.createElement("div"); w.className = "hs-wrap";
      sc.parentNode.insertBefore(w, sc); w.appendChild(sc);
      w.insertAdjacentHTML("beforeend", `<button class="hs-go l" data-act="hsGo" data-v="-1" aria-label="${T("Back")}">${icon("chev")}</button><button class="hs-go r" data-act="hsGo" data-v="1" aria-label="${T("More")}">${icon("chev")}</button>`);
    }
    hsState(sc);
  });
}
if (window.matchMedia && matchMedia("(hover: hover) and (pointer: fine)").matches) {
  new MutationObserver(() => { if (!A.hsT) A.hsT = requestAnimationFrame(hsSweep); }).observe($("#main"), { childList: true, subtree: true });
  document.addEventListener("scroll", e => { const t = e.target; if (t && t.matches && t.matches(HS)) hsState(t); }, true);
  window.addEventListener("resize", () => { if (!A.hsT) A.hsT = requestAnimationFrame(hsSweep); });
}
// the signal check, in a sheet from the top of the Vinyl page (not at the foot of 300 records)
// several sides off the signal check at once: tick their boxes, then Remove in the bar pinned to the sheet's foot
ACT.ttPick = v => { A.ttPick = A.ttPick || new Set(); const at = +v; if (A.ttPick.has(at)) A.ttPick.delete(at); else A.ttPick.add(at); ttRedraw(); };
ACT.ttPickDone = () => { A.ttPick = null; ttRedraw(); };
ACT.ttPickRemove = (v, t) => {
  const n = (A.ttPick || new Set()).size; if (!n) return;
  t.closest(".tt-pickbar").innerHTML = `<span class="tt-ask"><b>${n === 1 ? T("Remove this side?") : T("Remove these {n} sides?", { n: n })}</b> <span class="dim">${n === 1 ? T("It leaves the signal check. The songs it captured and its recording are kept.") : T("They leave the signal check. The songs they captured and their recordings are kept.")}</span></span><span class="tt-ask-acts"><button class="btn ghost" data-act="ttPickDone">${T("Cancel")}</button><button class="btn danger-solid" data-act="ttPickGone">${T("Remove")}</button></span>`;
};
ACT.ttPickGone = () => api("/api/turntable/side", { remove: true, ats: Array.from(A.ttPick || []) }).then(x => { if (x.error) return toast(x.error); A.ttPick = null; signalCheck(document); }).catch(() => toast(T("The server didn't save it")));
const ttPickBar = () => { const n = (A.ttPick || new Set()).size; return n ? `<div class="tt-pickbar"><span>${n === 1 ? T("1 side chosen") : T("{n} sides chosen", { n: n })}</span><span class="sp"></span><button class="linkish" data-act="ttPickDone">${T("Clear")}</button><button class="btn danger-solid" data-act="ttPickRemove">${T("Remove")}</button></div>` : ""; };
function ttRedraw() { // the table again from what's loaded (picking is quick: no fetch)
  const box = document.querySelector("#tt-signal .tt-tablewrap"); if (!box) return signalCheck(document);
  const v = (x, unit, dp) => x == null ? "&mdash;" : (x > 0 && unit === " dB" && dp == null ? "+" : "") + (+x).toFixed(dp == null ? 1 : dp) + unit;
  box.innerHTML = ttSideGroups(A.ttSides || [], v, t => new Date(t * 1000).toLocaleDateString(LOCALE, { month: "short", day: "numeric" }));
  const bar = document.querySelector("#tt-signal .tt-pickwrap"); if (bar) bar.innerHTML = ttPickBar();
}
ACT.ttAlertDone = (v, t) => { const box = t.closest(".tt-alert"); if (box) box.remove(); api("/api/turntable/dismiss", { id: v }).catch(() => toast(T("The server didn't save it"))); };
/* Compare setups: the sides played on both, measure by measure, and their tone against the copy drawn over each other */
const TT_MEASURES = [ // [label, value of a play, unit, better: "low" | "abs" (nearer 0) | "" (just different)]
  [T("Output against the copy"), x => (x.measures || {}).level, " dB", ""],
  [T("Tone against the copy"), x => (x.measures || {}).tone, " dB", "low", "±"],
  [T("Left and right alike"), x => (x.measures || {}).match, " dB", "low", "±"],
  [T("Stereo width against the copy"), x => (x.measures || {}).width, " dB", "abs"],
  [T("Balance"), x => x.dropout ? null : x.balance, " dB", "abs"],
  [T("Surface noise"), x => x.noise, " dB", "low"],
  [T("Clicks"), x => x.clicks, "/min", "low"],
  [T("Hum"), x => x.hum, " dB", "low"],
  [T("Speed"), x => x.speed ? (x.speed - 1) * 100 : null, "%", "abs"]];
function ttCompareHtml(a, b) {
  const used = ttSetupsUsed(), groups = new Map();
  (A.ttSides || []).slice().reverse().forEach(x => { if (x.setup !== a && x.setup !== b) return; const k = (x.id || x.title) + "|" + (x.side || ""); if (!groups.has(k)) groups.set(k, { a: [], b: [] }); groups.get(k)[x.setup === a ? "a" : "b"].push(x); });
  const pick = list => list.find(x => !x.dropout) || list[0]; // a setup's play of a side: its latest clean one
  const shared = Array.from(groups.values()).filter(g => g.a.length && g.b.length).map(g => ({ a: pick(g.a), b: pick(g.b) }));
  const sel = (k, val) => `<select data-cmp="${k}">${used.map(n => `<option ${n === val ? "selected" : ""}>${esc(n)}</option>`).join("")}</select>`;
  const fmt = (m, val) => val == null ? "&mdash;" : (m[4] || (val > 0 && m[3] !== "low" ? "+" : "")) + (+val).toFixed(m[2] === "%" ? 2 : m[2] === "/min" ? 0 : 1) + m[2];
  const won = (m, x, y) => x == null || y == null || !m[3] ? 0 : m[3] === "low" ? Math.sign(x - y) : Math.sign(Math.abs(x) - Math.abs(y)); // 1: b is better
  const table = pairs => `<div class="cmp-t"><div class="cmp-r h"><span></span><span>${esc(a)}</span><span>${esc(b)}</span></div>${TT_MEASURES.map(m => {
      const xs = pairs.map(p => m[1](p.a)).filter(v => v != null), ys = pairs.map(p => m[1](p.b)).filter(v => v != null);
      if (!xs.length && !ys.length) return "";
      const avg = l => l.length ? l.reduce((s, v) => s + v, 0) / l.length : null, x = avg(xs), y = avg(ys), w = won(m, x, y);
      return `<div class="cmp-r"><span>${m[0]}</span><span class="${w < 0 ? "win" : ""}">${fmt(m, x)}</span><span class="${w > 0 ? "win" : ""}">${fmt(m, y)}</span></div>`; }).join("")}</div>`;
  return `<div class="cmp"><div class="kicker">${T("The signal check")}</div><h3>${T("Compare setups")}</h3>
    <div class="cmp-pick">${sel("a", a)}<span class="dim">${T("against")}</span>${sel("b", b)}</div>
    ${shared.length ? `<div class="sqw-panel"><h4>${shared.length === 1 ? esc(shared[0].a.title || T("A side")) + (shared[0].a.side ? " &middot; " + T("side {s}", { s: esc(shared[0].a.side) }) : "") : T("Across {n} sides played on both", { n: shared.length })}</h4><p>${T("Each side's latest clean play on each setup. The better figure is lit; output is just different.")}</p>${table(shared)}</div>
      ${shared.map(p => `<div class="sqw-panel cmp-side">${shared.length > 1 ? `<h4>${esc(p.a.title || T("A side"))}${p.a.side ? " &middot; " + T("side {s}", { s: esc(p.a.side) }) : ""}</h4>${table([p])}` : ""}<div class="cmp-tone" data-a="${p.a.at}" data-b="${p.b.at}"></div></div>`).join("")}`
      : `<p class="dim">${T("No side has been played on both of these yet. Play the same side on each and it shows up here.")}</p>`}
    <div class="sqw-key"><span><i style="background:${SQW.ink}"></i>${esc(a)}</span><span><i style="background:${SQW.acc}"></i>${esc(b)}</span></div></div>`;
}
function ttCompareTone(card) { // each shared side's tone against the copy, both setups on one chart
  card.querySelectorAll(".cmp-tone").forEach(box => Promise.all([box.dataset.a, box.dataset.b].map(at => api("/api/turntable/wave?at=" + at).catch(() => ({})))).then(([wa, wb]) => {
    if (!(wa.response && wb.response)) { box.innerHTML = `<p class="dim">${T("No digital copy to draw the tone against.")}</p>`; return; }
    const mid = r => r.left.map((v, i) => v == null || r.right[i] == null ? null : (v + r.right[i]) / 2);
    const both = { bands: wa.response.bands, left: mid(wa.response), right: mid(wb.response).slice(0, wa.response.bands.length) };
    box.innerHTML = `<p>${T("Tone against the digital copy: flat is faithful, the band is ±3 dB.")}</p>${sqwResponse({ response: both })}`;
  }));
}
ACT.ttCompare = () => {
  const used = ttSetupsUsed(); if (used.length < 2) return;
  openSheet(ttCompareHtml(used[1], used[0]), "sqw-card sqw");
  const wire = card => {
    ttCompareTone(card);
    card.addEventListener("change", e => {
      if (!e.target.matches("[data-cmp]")) return;
      const sel = k => (card.querySelector(`[data-cmp="${k}"]`) || {}).value;
      card.outerHTML = ttCompareHtml(sel("a"), sel("b"));
      wire(document.querySelector("#sheet .cmp"));
    });
  };
  wire(document.querySelector("#sheet .cmp"));
};
ACT.archYear = (v, t) => { store.set("sq-arch-year", t.dataset.y); const box = t.closest(".arch-shelf"); box.dataset.arg = v; box.querySelectorAll(".arch-years .gpick").forEach(b => b.classList.toggle("on", b === t)); $(".arch-body", box).innerHTML = gathering("small", T("Asking the Archive")); archFill(box); };
ACT.takesOpen = () => { openSheet(takesSheet(), "sqw-card"); api("/api/turntable/takes").then(q => { A.takes = q.sides || []; const c = document.querySelector("#sheet .takes"); if (c) c.outerHTML = takesSheet(); }).catch(() => {}); };
ACT.takesKeep = v => {
  const [rec, side, keep] = v.split("|");
  api("/api/turntable/takes", { rec: +rec, side: side, keep: keep }).then(x => {
    if (x.error) return toast(x.error);
    toast(keep === "library" ? T("Kept the library's; the new take is set aside") : T("The new take is in the library; the old one is set aside"));
    A.takes = (A.takes || []).filter(t => !(String(t.rec) === rec && t.side === side));
    const c = document.querySelector("#sheet .takes"); if (c) c.outerHTML = takesSheet();
    if (current && current.kind === "vinyl") VIEWS.vinyl(current.el);
  }).catch(() => toast(T("The server didn't save it")));
};
// Now Playing's Keep this play: this play's takes kept for choosing, or not (until the next record)
const ttKeepPill = t => t && t.record && t.record.id && A.cfg && A.cfg.features && A.cfg.features.turntable_capture ? `<button class="pill${t.keep ? " on" : ""}" data-act="ttKeep" data-v="${t.keep ? "" : "1"}">${icon(t.keep ? "check" : "close")} ${t.keep ? T("Keeping this play") : T("Not keeping this play")}</button>` : "";
ACT.ttKeep = v => api("/api/turntable/keep", { on: !!v }).then(x => { if (x.error) return toast(x.error); if (A.tt) A.tt.keep = x.keep; if (!$("#np").hidden) drawNp(); }).catch(() => toast(T("The server didn't save it")));
ACT.signalOpen = () => { openSheet(`<section class="tt-signal" id="tt-signal">${gathering()}</section>`, "sqw-card"); signalCheck(document); };
ACT.wave = (v, t, e) => {
  if (e && e.target && e.target.closest("a")) return; // the record's own link
  openSheet(`<div class="sqw"><div class="kicker">Squatchwave</div>${gathering()}</div>`, "sqw-card");
  api("/api/turntable/wave?at=" + encodeURIComponent(v)).then(w => { const card = document.querySelector("#sheet .sqw"); if (!card) return; if (w.error) { card.innerHTML = `<p class="dim">${esc(w.error)}</p>`; return; } card.outerHTML = sqwSheet(w); })
    .catch(() => { const card = document.querySelector("#sheet .sqw"); if (card) card.innerHTML = `<p class="dim">${T("The server didn't answer")}</p>`; });
};
ACT.sqwSave = (v, t) => {
  const box = t.closest(".sqw"), get = k => (box.querySelector(`[data-sqw="${k}"]`) || {}).value || "";
  api("/api/turntable/side", { at: +box.dataset.at, notes: get("notes"), setup: get("setup") }).then(x => { if (x.error) return toast(x.error); toast(T("Saved")); }).catch(() => toast(T("The server didn't save it")));
};
const ttSetupList = () => `<datalist id="tt-setups">${(A.ttSetups || []).map(n => `<option value="${esc(n)}">`).join("")}</datalist>`;
ACT.ttSetup = () => { // every setup: use one, edit one (the words change everywhere), or write a new one
  const box = $("#tt-setup"); if (!box) return;
  const all = A.ttSetups || [];
  box.innerHTML = `<div class="tt-setups">${all.map(n => `<div class="tt-setup-r" data-name="${esc(n)}"><span>${esc(n)}${n === A.ttSetup ? ` <span class="dim">&middot; ${T("now")}</span>` : ""}</span>
      ${n === A.ttSetup ? "" : `<button class="linkish" data-act="ttSetupUse" data-v="${esc(n)}">${T("Use")}</button>`}<button class="linkish" data-act="ttSetupEdit" data-v="${esc(n)}">${T("Edit")}</button></div>`).join("")}
    <div class="tt-setup-r"><input data-tt-setup placeholder="${T("A new setup: cartridge, headshell, tracking force")}"><button class="btn" data-act="ttSetupSave">${T("Use")}</button><button class="linkish" data-act="ttSetupDone">${T("Done")}</button></div></div>`;
};
// the setup on Now Playing while a record plays: which cartridge this side is captured with, changed in a sheet
const ttSetupPill = t => `<button class="pill tt-setup-pill" data-act="ttSetupSheet">${icon("mixer")} <span>${esc((t && t.setup) || T("Turntable setup"))}</span></button>`;
ACT.ttSetupSheet = () => {
  openSheet(`<div><div class="kicker">${T("Turntable setup")}</div><h3>${T("What's this side played with?")}</h3><div class="tt-setup" id="tt-setup" data-from="np">${gathering()}</div></div>`);
  api("/api/turntable/signal").then(d => { A.ttSetup = (d.setup || {}).text || ""; A.ttSetups = d.setups || []; if ($("#tt-setup")) ACT.ttSetup(); }).catch(() => {});
};
ACT.ttSetupDone = () => { const box = $("#tt-setup"); if (box && box.dataset.from === "np") return closeSheet(); if (box) box.innerHTML = ttSetupLine(); };
ACT.ttSetupUse = v => ttSetupSend({ text: v });
ACT.ttSetupEdit = (v, t) => {
  const row = t.closest(".tt-setup-r"); if (!row) return;
  row.innerHTML = `<input data-tt-rename value="${esc(v)}"><button class="btn" data-act="ttSetupRename" data-v="${esc(v)}">${T("Save")}</button><button class="linkish" data-act="ttSetup">${T("Cancel")}</button>`;
  const i = $("input", row); i.focus(); i.setSelectionRange(i.value.length, i.value.length);
};
ACT.ttSetupRename = (v, t) => { const i = t.closest(".tt-setup-r").querySelector("[data-tt-rename]"); if (i && i.value.trim() && i.value.trim() !== v) ttSetupSend({ rename: v, text: i.value.trim() }, true); else ACT.ttSetup(); };
ACT.ttSetupSave = () => { const i = document.querySelector("[data-tt-setup]"); if (i && i.value.trim()) ttSetupSend({ text: i.value.trim() }); };
function ttSetupSend(body, edited) {
  api("/api/turntable/setup", body).then(x => {
    if (x.error) return toast(x.error);
    A.ttSetup = (x.setup || {}).text || ""; A.ttSetups = x.setups || A.ttSetups;
    toast(edited ? T("Changed everywhere it was used") : T("Saved"));
    if (A.tt) A.tt.setup = A.ttSetup;
    const box = $("#tt-setup");
    if (box && box.dataset.from === "np") { closeSheet(); if (!$("#np").hidden) drawNp(); return; } // chosen from Now Playing: back to the record
    if (edited) signalCheck(document); else if (box) box.innerHTML = ttSetupLine();
  }).catch(() => toast(T("The server didn't save it")));
}
ACT.camUpdate = v => api("/api/trailcam", { cam: v, update: true }).then(x => { if (x.error) return toast(x.error); toast(T("Updating… the screen restarts when it's done")); drawTrailCams(document); }).catch(() => toast(T("The server didn't save it")));
ACT.hsGo = (v, t) => { const sc = t.closest(".hs-wrap").querySelector(HS); if (sc) sc.scrollBy({ left: +v * sc.clientWidth * 0.8, behavior: "smooth" }); };
// a format in words: DSD by its rate (DSD64 is 64 × 44.1 kHz), lossless by bits and rate, the rest by bitrate
const LOSSLESS_TYPES = ["flc", "wav", "aif", "alc", "wvp", "ape", "pcm"], DSD_TYPES = ["dsf", "dff", "dsd"];
/* ───────────────────────── the sound of an album ─────────────────────────
   Tap an album's quality: its format, its dynamic range (the album's, each track's) and whether its lossless copy is
   what it says, read from the audio itself on the server (sound.py); its versions side by side. */
const DR_WORDS = dr => dr == null ? "" : dr >= 14 ? T("Wide: the peaks stand well clear of the music") : dr >= 8 ? T("Typical for its kind") : T("Squashed: mastered loud, its peaks flattened");
function soundVerdict(s) {
  const k = x => (x / 1000).toLocaleString(LOCALE, { maximumFractionDigits: 1 });
  if (!s.lossless) return [T("Compressed"), T("A lossy file: some of the sound was left out to make it smaller.")];
  return { genuine: [T("Genuine"), T("Its sound reaches as high as the format holds: the real thing.")],
    lossy: [T("Likely made from an MP3 or AAC"), T("Nothing above {k} kHz: cut off sharply, the way a lossy encoder does. It sounds like the compressed file it was made from.", { k: k(s.cutoff) })],
    upsampled: [T("Likely made from a CD-quality master"), T("Nothing above {k} kHz, though the format holds up to {top} kHz: high resolution in name only.", { k: k(s.cutoff), top: k((s.rate || 96000) / 2) })],
    unclear: [T("Can't tell"), T("Its highs fade out around {k} kHz, gently: most likely the recording itself.", { k: k(s.cutoff) })] }[s.verdict] || ["", ""];
}
function soundSheet(id) {
  const a = A.byId.get(+id); if (!a) return;
  const vers = versionsOf(a).filter(v => v[5] === "local" || v[5] === "vinyl"), me = vers.find(v => v[0] === +id) || vers[0];
  const head = `<div data-sound="${id}"><div class="kicker">${T("Sound")}</div><h3>${esc(a[1])}</h3><div class="dim">${esc(a[2])}</div>`;
  if (!document.querySelector(`#sheet [data-sound="${id}"]`)) openSheet(head + gathering("", T("Squatch is listening closely")) + `</div>`);
  Promise.all(vers.map(v => api("/api/sound?id=" + v[0]).catch(() => ({})))).then(all => {
    const box = $(`#sheet [data-sound="${id}"]`); if (!box) return;
    const s = all[vers.indexOf(me)] || {}, waiting = all.some(x => x.todo);
    const row = (label, val, note) => `<div class="set-row snd-row"><span><b>${label}</b>${note ? `<em>${note}</em>` : ""}</span><span class="snd-v">${val}</span></div>`;
    const v = soundVerdict(s), done = (s.of || 0) - (s.todo || 0);
    let body = !s.local ? `<p class="dim">${T("Streamed: nothing to read here.")}</p>` : `
      ${row(T("Format"), esc(formatWords(s.type, s.bits, s.rate, s.kbps)), s.lossless && s.kbps ? T("about {n} kbps on average", { n: s.kbps.toLocaleString(LOCALE) }) : "")}
      ${s.todo ? `<p class="plan-note">${T("Reading its audio: {done} of {of} tracks so far.", { done, of: s.of })}</p>` : `
      ${s.lossless ? row(T("Lossless check"), `<span class="snd-${s.verdict}">${esc(v[0])}</span>`, esc(v[1])) : row(T("Lossless check"), esc(v[0]), esc(v[1]))}
      ${s.dr != null ? row(T("Dynamic range"), `DR${s.dr}`, esc(DR_WORDS(s.dr))) : ""}
      <details class="snd-tracks"><summary>${T("Each track")}</summary>${s.tracks.map(t => `<div class="snd-t"><span>${esc(t.title)}</span><b>${t.dr == null ? "&mdash;" : "DR" + t.dr}</b></div>`).join("")}</details>`}`;
    if (vers.length > 1) body += `<div class="kicker ban-h">${T("Versions")}</div><div class="snd-vers">${vers.map((x, i) => { const o = all[i] || {};
      return `<button class="snd-ver${x[0] === me[0] ? " on" : ""}" data-act="soundSheet" data-v="${x[0]}"><b>${esc(x[2] || "")}</b><span>${o.todo ? T("reading…") : [o.dr != null ? "DR" + o.dr : "", o.lossless ? soundVerdict(o)[0] : ""].filter(Boolean).join(" &middot; ")}</span></button>`; }).join("")}</div>`;
    box.innerHTML = head + body + `<p class="plan-note">${T("Read from the audio itself, here in the house. DR is the dynamic range meter's score: how far the peaks stand above the loudest parts. 14 and up is wide, 8 to 13 typical, 7 and below mastered loud.")}</p><div class="acts col"><button class="btn ghost" data-act="closeSheet">${T("Done")}</button></div></div>`;
    if (waiting) setTimeout(() => { if ($(`#sheet [data-sound="${id}"]`)) soundSheet(id); }, 6000);
  });
}
function drawSuspects(el) {
  api("/api/sound-suspects").then(r => {
    const box = $("#set-suspects", el); if (!box || !r.suspects) return;
    const list = r.suspects;
    box.outerHTML = section(T("For every device in the house"), `${T("Suspect copies")} <span class="count-inline">${list.length}</span>`,
      `<p class="plan-note">${T("Lossless files that aren't what they say, found by reading their audio: made from an MP3 or AAC, or high resolution made from a CD. Worth replacing.")}</p>
      ${list.length ? `<div class="snd-sus">${list.map(x => `<a class="snd-s" href="${albumHref(x.main)}"><span><b>${esc(x.title)}</b><em>${esc(x.artist)} &middot; ${esc(x.quality || "")}</em></span><span class="snd-${x.verdict}">${esc(soundVerdict({ lossless: true, verdict: x.verdict, cutoff: x.cutoff })[0])}</span></a>`).join("")}</div>` : `<p class="dim">${T("None found so far. Every album is read in time, newest first.")}</p>`}`);
  }).catch(() => {});
}
// albums filed under an artist that look like a namesake's (the server's album_doubt): listed for a look, nothing moved
function misfiledWhy(x) {
  if (x.why === "namesake") return x.detail ? T("MusicBrainz has it by another {name}: {what}", { name: x.artist, what: x.detail }) : T("MusicBrainz has it by another {name}", { name: x.artist });
  if (x.why === "after") return T("From {year}; {name} ended in {end}", { year: x.year, name: x.artist, end: x.detail });
  return T("From {year}; {name} began in {begin}", { year: x.year, name: x.artist, begin: x.detail });
}
function drawMisfiled(el) {
  api("/api/misfiled").then(r => {
    const box = $("#set-misfiled", el); if (!box || !r.misfiled || !r.misfiled.length) return;
    box.outerHTML = section(T("For every device in the house"), `${T("Filed under the wrong artist?")} <span class="count-inline">${r.misfiled.length}</span>`,
      `<p class="plan-note">${T("Albums under a name that seem to be someone else's of that name: not in the artist's records on MusicBrainz, and by another of the name there or from years they weren't making records. Their songs aren't played as that artist's. Open one to remove it, or say it's theirs.")}</p>
      <div class="snd-sus">${r.misfiled.map(x => `<div class="mis-row"><a class="snd-s" href="${albumHref(x.id)}"><span><b>${esc(x.title)}</b><em>${esc(x.artist)}${x.year ? " &middot; " + esc(x.year) : ""}</em></span><span class="dim">${esc(misfiledWhy(x))}</span></a><button class="pill" data-act="misfiledOk" data-v="${x.id}">${T("It's theirs")}</button></div>`).join("")}</div>`);
  }).catch(() => {});
}
function formatWords(type, bits, rate, bitrate, short) {
  const k = String(type || "").toLowerCase(), r = +rate || 0;
  if (DSD_TYPES.indexOf(k) >= 0) return r >= 2822400 ? "DSD" + Math.round(r / 44100) : "DSD";
  const name = { flc: "FLAC", alc: "ALAC", wvp: "WavPack", aif: "AIFF", mp4: "AAC", aac: "AAC", pcm: "PCM", ogg: "Ogg", ops: "Opus" }[k] || k.toUpperCase();
  if (LOSSLESS_TYPES.indexOf(k) >= 0) {
    const b = +bits || 16, hz = (r || 44100) / 1000;
    return short ? (b === 16 && hz === 44.1 ? "CD quality" : `${b}-bit / ${hz} kHz`) : `${name}, ${b}-bit / ${hz} kHz`;
  }
  const kb = +String(bitrate || "").replace(/kbps.*/i, "").replace(/[^\d.]/g, "") || 0;
  return (name + (kb ? ` ${kb} kbps` : "") + (!short && r ? `, ${r / 1000} kHz` : "")).trim();
}
// what Lyrion sends the player when it isn't the file as it is (Lyrion 9.2 says, in the status's own type and rates)
function sentAs() {
  const st = A.st || {};
  return +st.is_transcoded && st.type ? formatWords(st.type, st.samplesize, st.samplerate, st.bitrate, true) : "";
}
function quality(t) {
  if (t.turntable) return `<span class="q hi tt-q">${icon("disc")} ${T("Vinyl")}${t.pos ? " &middot; " + esc(t.pos) : ""}</span>`;
  const kind = String(t.type || "").toLowerCase(), hi = LOSSLESS_TYPES.indexOf(kind) >= 0 || DSD_TYPES.indexOf(kind) >= 0;
  const words = hi || t.bitrate ? formatWords(kind, t.samplesize, t.samplerate, t.bitrate, true) : "", out = sentAs();
  return words ? `<span class="q ${hi ? "hi" : ""}">${esc(words)}${out ? ` &rarr; ${esc(out)}` : ""}</span>` : "";
}
/* ───────────────────────── the signal path ─────────────────────────
   What is playing, from where it comes to the room it plays in: the source and its format, how Lyrion sends it, the
   room's player; and the room's volume levelling (Lyrion's ReplayGain: off, by track, by album, or smart). */
const LEVELS = [["0", T("Off")], ["1", T("Track")], ["2", "Album"], ["3", T("Smart")]];
function openSignalPath() {
  const t = curTrack(), room = A.room; if (!t) return;
  Promise.all([lms("", ["players", 0, 50]), lms(room, ["playerpref", "replayGainMode", "?"])]).then(r => {
    const p = (r[0].players_loop || []).find(x => x.playerid === room) || {}, level = String(r[1]._p2 || "0"), url = t.url || "";
    const from = /^qobuz/.test(url) ? "Qobuz" : /^tidal/.test(url) ? "TIDAL" : /^spotify/.test(url) ? "Spotify" : /archive\.org/.test(url) ? "The Internet Archive" : /^(file:|filesystem)/.test(url) ? "A file on the server" : /^https?:/.test(url) ? "A stream" : SERVER() + T("'s library");
    const kind = String(t.type || "").toLowerCase(), lossless = LOSSLESS_TYPES.indexOf(kind) >= 0 || DSD_TYPES.indexOf(kind) >= 0;
    const format = formatWords(kind, t.samplesize, t.samplerate, t.bitrate), st = A.st || {};
    const told = !!st.type, out = told ? formatWords(st.type, st.samplesize, st.samplerate, st.bitrate) : "", changed = told && +st.is_transcoded;
    const bridge = /bridge/i.test(p.modelname || ""), device = bridge ? (/cast/i.test(p.modelname) ? T("a Chromecast") : T("a UPnP player")) : (p.modelname || T("the player"));
    const step = (title, what, note) => `<div class="sp-step"><i></i><div><div class="kicker">${title}</div><b>${what}</b>${note ? `<em>${note}</em>` : ""}</div></div>`;
    openSheet(`<div class="kicker">${T("Playing through")}</div><h3>${esc(t.title || "")}</h3><div class="dim">${esc(t.artist || "")}</div>
      <div class="sp">${step(T("Source"), esc(from), esc(format) + (lossless ? T(" &middot; lossless") : T(" &middot; compressed")))}
      ${isMA() ? step("Music Assistant", T("Streams it to the speaker"), T("Music Assistant talks to each kind of speaker (Chromecast, AirPlay, WiiM…) directly")) : step("Lyrion", changed ? `Converts it: sends ${esc(out)}` : told ? "Sends it as it is" : bridge ? T("Streams it to a bridge") : T("Streams it to the player"),
        [changed ? T("Lyrion is transcoding or resampling for this player (its own settings: bitrate limit, sample-rate limit, format)") : "", bridge ? `The bridge hands it on to ${device} as its plugin is set up; the bridge can change the format on the way` : changed ? "" : T("The player decodes it itself"),
         told ? "" : "Lyrion 9.2 and later say here exactly what they send"].filter(Boolean).join(". "))}
      ${step(T("Room"), esc(roomName(room)), esc(p.modelname || ""))}</div>
      ${isMA() ? `<div class="kicker sp-h">Volume leveling in ${esc(roomName(room))}</div><p class="plan-note">${T("Set in the room's own Music Assistant settings (its volume normalization):")} <a href="#/ma/player/${encodeURIComponent(room)}" data-close="1">${esc(roomName(room))}'s settings</a>.</p>` : `<div class="kicker sp-h">Volume leveling in ${esc(roomName(room))}</div>
      <div class="seg sp-seg">${LEVELS.map(l => `<button class="${l[0] === level ? "on" : ""}" data-act="levelSet" data-v="${l[0]}">${l[1]}</button>`).join("")}</div>
      <p class="plan-note">Evens out loudness from the ReplayGain tags in the music. Track: every song alike. Album: an album's own ups and downs kept. Smart: album when an album plays through, track otherwise. Music without the tags plays as it is${bridge ? T("; bridges may not apply it") : ""}.</p>`}`);
  }).catch(noAnswer);
}
function paintNp() {
  if (ttLeads()) return;
  const np = $("#np"), st = A.st || {}, pos = position();
  const pp = $(".pp", np); if (pp) pp.innerHTML = icon(st.mode === "play" ? "pause" : "play");
  const i = $(".np-prog i", np); if (i) i.style.width = (st.duration ? pos / st.duration * 100 : 0) + "%";
  const at = $(".np-prog .at", np); if (at) at.textContent = mmss(pos);
  const left = $(".np-prog .left", np); if (left) left.textContent = st.duration ? "-" + mmss(st.duration - pos) : "";
  const vol = $(".vol", np); if (vol && !vol.dragging) vol.value = Math.abs(+st["mixer volume"] || 0);
  const sh = $(".shuf", np); if (sh) sh.classList.toggle("on", !!+st["playlist shuffle"]);
  const rp = $(".rep", np), r = +st["playlist repeat"] || 0; if (rp) { rp.classList.toggle("on", r > 0); $("i", rp).textContent = r === 1 ? "1" : ""; }
  if (A.npTab === "next" && !A.dragging) { const tr = curTrack(), nx = $(".np-next", np), html = tr && tr.turntable ? ttTracklist(A.tt || {}) || npQueue() : npQueue(); if (nx && nx.dataset.h !== html) { nx.innerHTML = html; nx.dataset.h = html; if (A.qSt && A.qSt.player === A.room) qBodyDraw(); } }
}
// the side of Now Playing: what is next, or the words
function drawNpSide() {
  const np = $("#np"), box = $(".np-next", np); if (!box) return;
  if ((A.npTab === "lyrics" && !on("features", "lyrics")) || (A.npTab === "credits" && !on("features", "credits"))) A.npTab = "next";
  np.querySelectorAll(".np-tabs button").forEach(b => b.classList.toggle("on", b.dataset.v === A.npTab));
  box.dataset.h = "";
  box.classList.toggle("lyr", A.npTab === "lyrics");
  np.querySelector(".np-save").hidden = true; // saving the queue is in Up next's Tools now, as on the queue page
  if (A.npTab === "next") { paintNp(); return; }
  const t = curTrack(); if (!t) return;
  if (t.turntable && !(A.tt && A.tt.song)) { box.innerHTML = `<p class="dim">${T("Nothing on the turntable is named yet.")}</p>`; return; } // not a song called "The turntable"
  const k = A.curKey;
  if (A.npTab === "about") { // the artist: their picture, who they are, the way to their page
    box.innerHTML = `<p class="dim">${T("Finding their info&hellip;")}</p>`;
    whoIs(t.artist || "").then(found => {
      const p = found[1], who = found[0], text = (p.qobuz && p.qobuz.bio) || (p.wiki && p.wiki.extract) || "";
      if (A.curKey !== k || A.npTab !== "about") return;
      box.innerHTML = `<a class="np-artist" href="${artistHref(who)}" data-close="1">${p.thumb || p.hero ? `<img src="${esc(pic(p.thumb || p.hero, 320))}" alt="">` : ""}<div><b>${esc((p.qobuz && p.qobuz.name) || who)}</b><div class="dim">${heroMeta(p)}</div></div></a>
        ${text ? `<div class="np-bio">${prose(paras(text).slice(0, 4), who)}</div>` : ""}<a class="more" href="${artistHref(who)}" data-close="1">${T("Their page")}</a>`;
    }).catch(() => { box.innerHTML = `<p class="dim">${T("Nothing known about them.")}</p>`; });
    return;
  }
  if (A.npTab === "credits") {
    box.innerHTML = `<p class="dim">${T("Looking up who made it&hellip;")}</p>`;
    npCredits(t).then(html => { if (A.curKey === k && A.npTab === "credits") box.innerHTML = html; });
    return;
  }
  box.innerHTML = `<p class="dim">${T("Finding the words&hellip;")}</p>`;
  lyricsFor(t).then(l => {
    if (A.curKey !== k || A.npTab !== "lyrics") return;
    if (l.lines.length) box.innerHTML = l.lines.map(x => `<p data-act="seekTo" data-v="${x[0]}" data-t="${x[0]}">${esc(x[1]) || "&nbsp;"}</p>`).join("");
    else if (l.plain) box.innerHTML = paras(l.plain).map(x => `<p class="plain">${esc(x)}</p>`).join("");
    else box.innerHTML = `<p class="dim">${l.instrumental ? T("An instrumental: no words to follow.") : T("No words found for this one.")}</p>`;
  });
}
const lyricCache = {};
function lyricsFor(t) {
  const k = (t.artist || "") + "|" + (t.title || "");
  if (!lyricCache[k]) lyricCache[k] = api("/api/lyrics?" + ["artist", "title", "album", "duration"].map(f => f + "=" + encodeURIComponent(t[f] || "")).join("&")).then(r => {
    const lines = []; // "[01:23.45] words" → [83.45, "words"]
    String(r.synced || "").split("\n").forEach(line => { const m = line.match(/^\[(\d+):(\d+(?:\.\d+)?)\]\s*(.*)$/); if (m) lines.push([+m[1] * 60 + +m[2], m[3]]); });
    return { lines: lines, plain: r.plain || "", instrumental: r.instrumental };
  }).catch(() => ({ lines: [], plain: "" }));
  return lyricCache[k];
}
// the line being sung, lit and kept in view, four times a second while the words are showing
setInterval(() => {
  const np = $("#np"); if (np.hidden || A.npTab !== "lyrics") return;
  const box = $(".np-next.lyr", np); if (!box) return;
  const pos = position() + 0.25, rows = box.querySelectorAll("p[data-t]");
  let cur = null; for (let i = 0; i < rows.length; i++) { if (+rows[i].dataset.t <= pos) cur = rows[i]; else break; }
  if (cur && !cur.classList.contains("now")) {
    const was = box.querySelector("p.now"); if (was) was.classList.remove("now");
    cur.classList.add("now");
    // its place within the words' own box (offsetTop counts from further up: the tabs and the song's details above
    // were counted in, and the line sung ended up scrolled away under them, worst on a tall iPad held upright)
    box.scrollTop = cur.getBoundingClientRect().top - box.getBoundingClientRect().top + box.scrollTop - box.clientHeight / 3;
  }
}, 250);
// the queue in Now Playing reorders by dragging a row by its grip
document.addEventListener("pointerdown", e => {
  const g = e.target.closest && e.target.closest(".grip"); if (!g) return;
  e.preventDefault();
  const row = g.closest(".nx"), list = row.parentNode, rows = Array.prototype.slice.call(list.querySelectorAll(".nx"));
  const from = rows.indexOf(row), h = row.offsetHeight, y0 = e.clientY;
  let to = from;
  A.dragging = true; row.classList.add("dragging");
  const move = ev => {
    const dy = ev.clientY - y0; row.style.transform = `translateY(${dy}px)`;
    to = Math.max(0, Math.min(rows.length - 1, from + Math.round(dy / h)));
    rows.forEach((r, i) => { if (r === row) return; const shift = from < to && i > from && i <= to ? -h : from > to && i < from && i >= to ? h : 0; r.style.transform = shift ? `translateY(${shift}px)` : ""; });
  };
  const up = () => {
    document.removeEventListener("pointermove", move); document.removeEventListener("pointerup", up); document.removeEventListener("pointercancel", up);
    rows.forEach(r => { r.style.transform = ""; }); row.classList.remove("dragging"); A.dragging = false;
    if (to === from) return;
    const pl = (list.dataset.drag || "").split(":");
    if (pl[0] === "playlist") api("/api/playlist-do", { what: "move", playlist_id: +pl[1], from: +rows[from].dataset.i, to: +rows[to].dataset.i }).then(() => { forgetPlaylists(); VIEWS.playlist(current.el, pl[1]); });
    else send(["playlist", "move", rows[from].dataset.i, rows[to].dataset.i]);
  };
  document.addEventListener("pointermove", move); document.addEventListener("pointerup", up); document.addEventListener("pointercancel", up);
});
// Discover's sections in Settings move by dragging a row by its grip (as the queue does); the order is the house's
document.addEventListener("pointerdown", e => {
  const g = e.target.closest && e.target.closest(".dgrip"); if (!g) return;
  e.preventDefault();
  const row = g.closest(".dord"), rows = Array.prototype.slice.call(row.parentNode.querySelectorAll(".dord"));
  const from = rows.indexOf(row), h = row.offsetHeight, y0 = e.clientY;
  let to = from;
  row.classList.add("dragging");
  const move = ev => {
    const dy = ev.clientY - y0; row.style.transform = `translateY(${dy}px)`;
    to = Math.max(0, Math.min(rows.length - 1, from + Math.round(dy / h)));
    rows.forEach((r, i) => { if (r === row) return; const shift = from < to && i > from && i <= to ? -h : from > to && i < from && i >= to ? h : 0; r.style.transform = shift ? `translateY(${shift}px)` : ""; });
  };
  const up = () => {
    document.removeEventListener("pointermove", move); document.removeEventListener("pointerup", up); document.removeEventListener("pointercancel", up);
    rows.forEach(r => { r.style.transform = ""; }); row.classList.remove("dragging");
    if (to === from) return;
    const keys = rows.map(r => r.dataset.k); keys.splice(to, 0, keys.splice(from, 1)[0]);
    saveSettings({ discover_order: keys }, `${(DISC.find(d => d[0] === keys[to]) || [0, "It"])[1]} moved`);
  };
  document.addEventListener("pointermove", move); document.addEventListener("pointerup", up); document.addEventListener("pointercancel", up);
});
// a link inside Now Playing closes it on the way to the page
/* any link out of Now Playing to a page (a credit's name, the album, a label) closes it, so the page it opens is seen
   rather than changing unseen underneath (mikes: a credit's name seemed to do nothing); one whose tap is handled
   in place (defaultPrevented) leaves it open */
document.addEventListener("click", e => {
  const a = e.target.closest && e.target.closest("[data-close], #np a[href^='#/']"); if (!a) return;
  setTimeout(() => { if (!e.defaultPrevented && !$("#np").hidden) closeNp(); }, 0);
});

/* ───────────────────────── start ───────────────────────── */
// ?lite: a lighter way of drawing for a modest machine (the wall's Pi): no frosted glass, no large blurs, nothing that
// animates for ever (set by the page that frames it)
if (/[?&]lite\b/.test(location.search)) document.documentElement.classList.add("lite");
if (/[?&]wall\b/.test(location.search)) document.documentElement.classList.add("wall"); // the wall panel's screen: Now Playing drawn larger
// a tab's word on one line in the rail: another language's longer ones (Afspeellijsten, Einstellungen) set smaller and
// tighter until they fit, never broken
// every tab's word at one size: the smallest any of them needs to fit, so the bar reads evenly
function fitTabs() {
  const tabs = Array.from(document.querySelectorAll("#rail a span")).filter(s => s.parentNode.offsetWidth > 0); // shown ones only (the phone hides Settings)
  tabs.forEach(fitTab);
  const px = Math.min.apply(null, tabs.map(s => parseFloat(getComputedStyle(s).fontSize) || 99));
  tabs.forEach(s => { if (parseFloat(getComputedStyle(s).fontSize) > px) { s.style.fontSize = px + "px"; s.style.letterSpacing = ".02em"; } });
}
let fitT; window.addEventListener("resize", () => { clearTimeout(fitT); fitT = setTimeout(fitTabs, 200); }); // turned, or the window resized
function fitTab(s) {
  s.style.fontSize = s.style.letterSpacing = "";
  const room = s.parentNode.clientWidth - 6;
  if (room <= 0 || s.scrollWidth <= room) return; // not shown: nothing to fit
  const was = parseFloat(getComputedStyle(s).fontSize) || 10; // from the size it's set at (the phone's bar is 9.5px), never larger
  s.style.letterSpacing = ".02em";
  for (let px = Math.min(10, was); px >= 7 && s.scrollWidth > room; px -= 0.5) s.style.fontSize = px + "px";
}
function start() {
  document.querySelectorAll("#rail a span").forEach(s => { s.textContent = T(s.textContent); fitTab(s); }); // the tabs, written in the page in English
  document.querySelectorAll("[data-icon]").forEach(i => { i.outerHTML = icon(i.dataset.icon); });
  $("#main").innerHTML = `<div class="loading"><img class="load-logo" src="logo.png" alt=""><div class="mast-name"><span>Sound<em>squatch</em></span></div><p>${T("Opening your library&hellip;")}</p></div>`;
  if (device.get("room", "")) A.room = device.get("room", "");
  applyDevice();
  const house = api("/api/settings").then(c => { A.cfg = c;
    // a new release: said once on each screen, and kept at the top of Settings
    if (c.update && store.get("sq-update-told", "") !== c.update.version) { store.set("sq-update-told", c.update.version); setTimeout(() => toast(T("Soundsquatch {version} is out: see Settings", { version: c.update.version })), 4000); }
  }).catch(() => {});
  house.then(() => { if (A.cfg && A.cfg.choose) chooseServer(); else { begin(house); setTimeout(askRadio, 2500); } });
}
// a new house's first visit: one question, for every room at once, each room changed on its own after from its radio
// button (Chad, 2026-12-21: rather than an "album listener" switch). Asked until answered, once a session on this device
function askRadio() {
  if (!A.cfg || A.cfg.radio_asked !== false || !apOn() || !A.room || A.radioAskedHere || $("#sheet").hidden === false) return;
  A.radioAskedHere = true;
  const row = (v, name, note) => `<button class="rp-row" data-act="radioAnswer" data-v="${v}"><span><b>${name}</b><em>${note}</em></span></button>`;
  openSheet(`<div class="kicker">Squatchmix</div><h3>${T("How do you listen: albums or songs/playlists?")}</h3><div class="dim">${T("Don't worry, it's not cats vs. dogs.")}</div><div class="rp-list">
    ${row("songs", T("Songs"), T("Songs, selected by the squatch. Inspired by what's playing now."))}
    ${row("albums", T("Whole albums"), T("Whole albums, selected by the squatch. Inspired by what's playing now."))}
    ${row("off", T("Nothing"), T("the music stops at the end of the queue"))}</div>
    <p class="plan-note">${T("This will become your default Squatchmix setting. You can always change it later.")}</p>`);
}
function begin(house) {
  // the room this screen controls: its own choice, else the last used, else the one the house plays in most
  Promise.all([lms("", ["players", 0, 50]), house]).then(r => {
    A.rooms = (r[0].players_loop || []).filter(p => p.connected);
    const home = (A.cfg || {}).home_room;
    if (!A.rooms.some(p => p.playerid === A.room) && A.rooms.length) A.room = (A.rooms.find(p => p.playerid === home) || A.rooms.find(p => p.modelname !== "Group") || A.rooms[0]).playerid;
  }).catch(() => {}).then(() => { A.roomIs(); poll(); ttPoll(); });
  $("#main").addEventListener("scroll", watchHead, { passive: true });
  $("#main").addEventListener("scroll", letterSpy, { passive: true });
  // passive: the rail keeps the page still under a finger by its own touch-action (app.css), so no touch anywhere waits on
  // this script to scroll (a page-wide non-passive listener held every scroll for the main thread: the wall Pi stuttered)
  ["touchstart", "touchmove"].forEach(ev => document.addEventListener(ev, letterTouch, { passive: true }));
  document.addEventListener("touchend", () => { A.letterAt = ""; }, { passive: true });
  loadAll(house);
}
/* An album's headings among its tracks: each disc (or side) as it starts, when there's more than one, and each grouping
   (the GROUPING tag: a recording session, "Bonus tracks") as it starts, with its songs' count and length, as Material
   shows them. Returns (track, index) → the headings before it. */
function trackHeads(tracks, multi, discName) {
  const grouped = tracks.some(t => t.grouping);
  let disc = null, grp = null;
  return (t, i) => {
    let h = "";
    // the disc's own name, when its files give one (DISCSUBTITLE, or SETSUBTITLE: Lyrion reads both)
    if (multi && t.disc !== disc) { h += `<div class="disc">${discName(t.disc)}${t.discsub ? `<span class="disc-sub">${esc(t.discsub)}</span>` : ""}</div>`; grp = null; }
    disc = t.disc;
    if (grouped && (t.grouping || "") !== grp) {
      grp = t.grouping || "";
      let n = 0, len = 0;
      for (let j = i; j < tracks.length && (tracks[j].grouping || "") === grp && tracks[j].disc === t.disc; j++) { n++; len += tracks[j].duration; }
      if (grp) h += `<div class="grouping"><b>${esc(grp)}</b><span>${nn(n, "track")} &middot; ${mmss(len)}</span></div>`;
    }
    return h;
  };
}
// everything the first page needs; the house's settings asked again when it's a second try
function loadAll(house) {
  A.ready = Promise.all([loadLibrary(), loadPhysical(), loadMarks(), loadFocuses(), loadFound(), house || api("/api/settings").then(c => { A.cfg = c; }), loadArchive(), loadStations().catch(() => null), loadView(), loadMissing()])
    .then(() => { applyHouse(); $("#main").innerHTML = ""; route(); window.addEventListener("hashchange", route); snapFirst = false; })
    .catch(firstRun);
}
/* Soundsquatch didn't answer at all (or turned this device away): a phone opening it just off the home network, on
   mobile data while Wi-Fi comes back, or the server restarting. Said so, and tried again by itself until it answers,
   so the page fills in the moment it can instead of waiting for a reload. */
function unreachable() {
  const head = `<img class="load-logo" src="logo.png" alt=""><div class="mast-name"><span>Sound<em>squatch</em></span></div>`;
  $("#main").innerHTML = `<div class="loading">${head}<p>${T("Lost the trail. The squatch is sniffing around for the house again&hellip; (Soundsquatch answers at home.)")}</p></div>`;
  clearTimeout(unreachable.t);
  unreachable.t = setTimeout(() => { unreachable.t = 0; loadAll(); }, document.hidden ? 8000 : 2500);
}
/* A first start where Lyrion and Music Assistant both answer (the add-on beside Music Assistant's, on a house that also
   runs Lyrion): which one Soundsquatch reads is the house's to say, asked once. Settings can change it later. */
function chooseServer() {
  const c = A.cfg, head = `<img class="load-logo" src="logo.png" alt=""><div class="mast-name"><span>Sound<em>squatch</em></span></div>`;
  $("#main").innerHTML = `<div class="loading">${head}<p>${T("Two music servers answer here. Which one should Soundsquatch read?")}</p>
    <p><button class="pill" id="pick-lms">${T("Lyrion")}</button> <span class="dim">${esc(c.checks.lms_url || "")}</span></p>
    <p><button class="pill" id="pick-ma">${T("Music Assistant")}</button> <span class="dim">${/127\.0\.0\.1|localhost/.test(c.ma_guess) ? "on this Home Assistant" : esc(c.ma_guess)}</span></p>
    <div class="first-run" id="ma-fields" hidden><input id="ma-tok" type="password" placeholder="${T("a long-lived token (its Settings, Profile)")}" autocomplete="off">
      <button class="btn" id="ma-go">${T("Use it")}</button></div><p class="dim" id="pick-said">${T("You can change this later in Settings.")}</p></div>`;
  const said = t => { $("#pick-said").textContent = t; };
  $("#pick-lms").addEventListener("click", () => { said(T("One moment…")); api("/api/settings", { server: "lyrion" }).then(() => location.reload()).catch(() => said(T("Soundsquatch didn't answer. Try again."))); });
  $("#pick-ma").addEventListener("click", () => { $("#ma-fields").hidden = false; $("#ma-tok").focus(); said(T("Music Assistant asks for a token: make a long-lived one in its Settings, Profile.")); });
  const go = () => {
    const t = $("#ma-tok").value.trim(); if (!t) return;
    said(T("Asking…"));
    api("/api/settings", { connections: { ma_url: c.ma_guess }, ma_token: t, server: "ma" })
      .then(r => { if (r.checks.ma_ok) location.reload(); else said(T("Music Assistant turned that down: {url}", { url: r.checks.ma_url || "" })); }).catch(() => said(T("Soundsquatch didn't answer. Try again.")));
  };
  $("#ma-go").addEventListener("click", go);
  $("#ma-tok").addEventListener("keydown", e => { if (e.key === "Enter") go(); });
}
// the shelves didn't come: when it's because Lyrion can't be found (a first start, or it has moved), its address asked for
function firstRun() {
  const head = `<img class="load-logo" src="logo.png" alt=""><div class="mast-name"><span>Sound<em>squatch</em></span></div>`;
  const stuck = () => { $("#main").innerHTML = `<div class="loading">${head}<p>${T("The library isn't answering.")} <button class="btn" onclick="location.reload()">${T("Try again")}</button></p></div>`; };
  api("/api/settings").catch(() => null).then(c => {
    if (!c) return unreachable(); // Soundsquatch itself isn't answering this device
    if (c.checks && c.checks.lms_ok) return stuck(); // Lyrion answers: the trouble is elsewhere
    if (c.backend === "ma") { // Music Assistant is the music server and won't let Soundsquatch in (a token it no longer takes): a new one, here
      $("#main").innerHTML = `<div class="loading">${head}<p>${T("Music Assistant isn't letting Soundsquatch in. Paste a new long-lived token (its Settings, Profile).")}</p>
        <div class="first-run"><input id="ma-tok" type="password" placeholder="${T("a long-lived token (its Settings, Profile)")}" autocomplete="off">
        <button class="btn" id="ma-go">${T("Use it")}</button><p class="dim" id="ma-said">${esc(c.checks.ma_url || "")}</p></div></div>`;
      const said = t => { $("#ma-said").textContent = t; }, go = () => {
        const t = $("#ma-tok").value.trim(); if (!t) { said(T("Paste its token too")); return $("#ma-tok").focus(); }
        said(T("Asking…"));
        api("/api/settings", { ma_token: t }).then(r => { if (r.checks.ma_ok) location.reload(); else said(T("Music Assistant turned that down: {url}", { url: r.checks.ma_url || "" })); }).catch(() => said(T("Soundsquatch didn't answer. Try again.")));
      };
      $("#ma-go").addEventListener("click", go);
      $("#ma-tok").addEventListener("keydown", e => { if (e.key === "Enter") go(); });
      return $("#ma-tok").focus();
    }
    const login = c.checks.lms_auth;
    $("#main").innerHTML = `<div class="loading">${head}<p>${login ? T("Lyrion asks for a username and password.") : T("Soundsquatch can't find Lyrion on the network. Where is it?")}</p>
      <div class="seed-add first-run"><input id="lms-at" type="url" placeholder="192.168.1.20:9000" value="${esc(c.connections.lms_url || "")}" autocomplete="off" autocapitalize="off" spellcheck="false"><button class="btn" id="lms-go">${T("Look there")}</button></div>
      ${login ? `<div class="first-run">${loginFields(c)}</div>` : ""}
      <p class="dim" id="lms-said">${login ? "" : esc(c.checks.lms_url || "")}</p>
      ${login ? "" : `<p><button class="pill" id="ma-show">${T("Use Music Assistant instead")}</button></p><div class="first-run" id="ma-fields" hidden>
        <input id="ma-at" type="url" placeholder="192.168.1.8:8095" value="${esc(c.ma_guess || c.ma_url || c.connections.ma_url || "")}" autocomplete="off" autocapitalize="off" spellcheck="false"><input id="ma-tok" type="password" placeholder="${T("a long-lived token (its Settings, Profile)")}" autocomplete="off">
        <button class="btn" id="ma-go">${T("Use it")}</button><p class="dim" id="ma-said"></p></div>`}</div>`;
    const ms = $("#ma-show"); if (ms) ms.addEventListener("click", () => { $("#ma-fields").hidden = false; ms.hidden = true; $(c.ma_guess ? "#ma-tok" : "#ma-at").focus(); });
    if (ms && c.ma_guess) ms.click(); // Music Assistant beside it (its add-on): offered first, its address filled in
    const mg = $("#ma-go"); if (mg) mg.addEventListener("click", () => {
      let u = $("#ma-at").value.trim().replace(/\/+$/, ""); const t = $("#ma-tok").value.trim();
      if (!u || !t) { $("#ma-said").textContent = !u ? T("Give its address too") : T("Paste its token too"); return $(!u ? "#ma-at" : "#ma-tok").focus(); }
      if (!/^https?:\/\//.test(u)) u = "http://" + u;
      if (!/:\d+$/.test(u)) u += ":8095";
      $("#ma-said").textContent = T("Asking…");
      api("/api/settings", { connections: { ma_url: u }, ma_token: t }).then(r => { if (r.checks.ma_ok) location.reload(); else $("#ma-said").textContent = T("Not answering: {url}", { url: r.checks.ma_url || "" }); }).catch(stuck);
    });
    const go = () => {
      let u = $("#lms-at").value.trim().replace(/\/+$/, "");
      if (!/^https?:\/\//.test(u)) u = "http://" + u;
      if (!/:\d+$/.test(u)) u += ":9000";
      $("#lms-said").textContent = "Looking…";
      const conn = { lms_url: u }; document.querySelectorAll("#main [data-conn]").forEach(i => { conn[i.dataset.conn] = i.value.trim(); });
      api("/api/settings", { connections: conn }).then(r => { if (r.checks.lms_ok) location.reload(); else if (r.checks.lms_auth && !login) firstRun(); else $("#lms-said").textContent = T("Not there: {url}", { url: r.checks.lms_url }); }).catch(stuck);
    };
    $("#lms-go").addEventListener("click", go);
    $("#lms-at").addEventListener("keydown", e => { if (e.key === "Enter") go(); });
  }).catch(stuck);
}
start();

/* ───────────────────────── the on-screen keyboard ─────────────────────────
   For a screen without a keyboard of its own: the wall (shown there with ?lite) unless told otherwise, or any screen whose
   This device setting asks for it. It rises under any text field that takes the focus and types into it; Done is Enter. */
const oskOn = () => device.get("osk", /[?&]lite\b/.test(location.search));
const OSK_ROWS = ["1234567890", "qwertyuiop", "asdfghjkl'", "^zxcvbnm<", "&- .!"];
let oskTarget = null, oskShift = false;
function oskDraw() {
  const label = k => k === "^" ? "⇧" : k === "<" ? "⌫" : k === " " ? "space" : k === "!" ? "Done" : oskShift ? k.toUpperCase() : k;
  $("#osk").innerHTML = OSK_ROWS.map(r => `<div class="osk-row">${r.split("").map(k => `<button class="osk-k${k === " " ? " wide" : k === "!" ? " done" : k === "^" ? (oskShift ? " on" : "") : ""}" data-k="${esc(k)}">${label(k)}</button>`).join("")}</div>`).join("");
}
function oskShow(el) { oskTarget = el; oskShift = false; oskDraw(); $("#osk").hidden = false; document.documentElement.classList.add("osk-up"); }
function oskHide() { oskTarget = null; $("#osk").hidden = true; document.documentElement.classList.remove("osk-up"); }
function oskPress(k) {
  const el = oskTarget; if (!el) return;
  if (k === "^") { oskShift = !oskShift; return oskDraw(); }
  if (k === "!") { el.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true })); el.blur(); return oskHide(); }
  const a = el.selectionStart == null ? el.value.length : el.selectionStart, b = el.selectionEnd == null ? a : el.selectionEnd;
  if (k === "<") { const from = a === b ? Math.max(0, a - 1) : a; el.value = el.value.slice(0, from) + el.value.slice(b); el.setSelectionRange(from, from); }
  else { const ch = oskShift ? k.toUpperCase() : k; el.value = el.value.slice(0, a) + ch + el.value.slice(b); el.setSelectionRange(a + 1, a + 1); if (oskShift) { oskShift = false; oskDraw(); } }
  el.dispatchEvent(new Event("input", { bubbles: true }));
}
document.addEventListener("focusin", e => { const t = e.target; if (oskOn() && t && t.tagName === "INPUT" && /^(text|search)$/.test(t.type || "text")) oskShow(t); });
document.addEventListener("focusout", () => setTimeout(() => { const a = document.activeElement; if (!(a && a.tagName === "INPUT")) oskHide(); }, 120));
$("#osk").addEventListener("pointerdown", e => { e.preventDefault(); const b = e.target.closest("[data-k]"); if (b) oskPress(b.dataset.k); }); // the field keeps the focus
