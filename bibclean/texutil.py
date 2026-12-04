"""
texutil.py -- the text plumbing: LaTeX -> Unicode, comparison keys,
BibTeX name parsing, and the citekey rule.

Comparison never happens on raw strings. Two values are "the same" when
their norm_* keys agree; the UI still shows the raw forms, so you see what
differs cosmetically even when the vote treats them as equal.
"""

import re
import unicodedata

# ------------------------------------------------------------ LaTeX decoding

ACCENT = {  # command -> combining character
    '"': "\u0308", "'": "\u0301", "`": "\u0300", "^": "\u0302", "~": "\u0303",
    "=": "\u0304", ".": "\u0307", "u": "\u0306", "v": "\u030c", "H": "\u030b",
    "c": "\u0327", "k": "\u0328", "textcommabelow": "\u0326", "r": "\u030a", "d": "\u0323", "b": "\u0331",
}
SYMBOL = {
    "o": "ø", "O": "Ø", "ss": "ß", "ae": "æ", "AE": "Æ", "oe": "œ", "OE": "Œ",
    "aa": "å", "AA": "Å", "l": "ł", "L": "Ł", "i": "ı", "j": "ȷ", "dh": "ð",
    "DH": "Ð", "th": "þ", "TH": "Þ", "ng": "ŋ", "NG": "Ŋ",
    "ldots": "…", "textendash": "–", "textemdash": "—", "&": "&", "%": "%",
    "#": "#", "_": "_", "$": "$",
}


def latex_to_unicode(s):
    """Best-effort decoding of the escapes that occur in .bib files."""
    if not s:
        return ""
    # accent with braced argument: \"{a}  \'{\i}  \k{a}
    def acc(m):
        cmd, arg = m.group(1), m.group(2)
        arg = {"\\i": "i", "\\j": "j"}.get(arg, arg)
        return unicodedata.normalize("NFC", arg + ACCENT[cmd]) if arg else ""
    s = re.sub(r"\\(textcommabelow|[\"'`^~=.uvHckrdb])\s*\{(\\?[A-Za-z]?)\}", acc, s)
    s = re.sub(r"\\(textcommabelow)\s+([A-Za-z])", acc, s)
    # accent without braces: \"a  \'e   (letter commands need a space: \v s)
    s = re.sub(r"\\([\"'`^~=.])(\\?[A-Za-z])", acc, s)
    s = re.sub(r"\\([uvHckrdb])\s+([A-Za-z])", acc, s)
    # symbol commands: \o{}  {\o}  \ss  \&
    def sym(m):
        return SYMBOL.get(m.group(1), m.group(0))
    s = re.sub(r"\\([A-Za-z]+)(?:\{\}|\b\s?)", sym, s)
    s = re.sub(r"\\([&%#_$])", sym, s)
    s = s.replace("---", "—").replace("--", "–").replace("~", "\u00a0")
    s = s.replace("``", "“").replace("''", "”")
    return s


def strip_braces(s):
    return s.replace("{", "").replace("}", "")


def mathjax_to_tex(s):
    r"""Crossref titles carry MathJax: '\(\mbox{O}(m)\)' -> '$O(m)$'."""
    s = re.sub(r"\\mbox\{([^{}]*)\}", r"\1", s)
    s = re.sub(r"\\\((.*?)\\\)", r"$\1$", s)
    s = re.sub(r"<mml:math.*?</mml:math>", "", s, flags=re.S)
    s = re.sub(r"</?(i|b|sub|sup|scp|em|strong)>", "", s)
    return s


def fold(s):
    """Unicode -> plain ASCII letters, keeping word boundaries."""
    s = unicodedata.normalize("NFKD", s)
    return "".join(ch for ch in s if not unicodedata.combining(ch)).encode(
        "ascii", "ignore").decode()


def norm_text(s):
    """Comparison key for titles, venues, publishers."""
    s = strip_braces(latex_to_unicode(mathjax_to_tex(s or "")))
    s = s.replace("$", "").replace("&", " and ")
    s = re.sub(r"['\u2019\u2018`]", "", s)        # Yaroslavskiy's == Yaroslavskiy’s
    s = fold(s).lower()
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return s


def norm_pages(s):
    s = strip_braces(latex_to_unicode(s or ""))
    s = re.sub(r"\s*[-–—‐‑−]+\s*", "-", s)
    return s.replace(" ", "").lower()


def unescape_underscores(s):
    r"""DOIs and URLs as the styles want them: alphaurl (like plainurl, LIPIcs)
    prints them with \href / \path / \url, which take '_' verbatim and show
    '\_' with its backslash. People escape them out of habit from styles that
    print the DOI as plain text."""
    return re.sub(r"\{\\_\}|\\_|\\textunderscore(?:\{\}|\b\s*)", "_", s or "")


def underscores(s, mode):
    """s with the underscores spelled as `mode` asks: 'plain' (_) or 'escaped' (\\_)."""
    if s is None:
        return s
    u = unescape_underscores(s)
    return u.replace("_", "\\_") if mode == "escaped" else u


def underscore_counts(values):
    """How a file spells underscores in its DOIs and URLs -> dict(plain=n, escaped=m)."""
    c = dict(plain=0, escaped=0)
    for v in values:
        if re.search(r"\{\\_\}|\\_|\\textunderscore", v or ""):
            c["escaped"] += 1
        elif "_" in (v or ""):
            c["plain"] += 1
    return c


def norm_doi(s):
    s = unescape_underscores(s).strip()
    s = re.sub(r"^(https?://)?(dx\.)?doi\.org/", "", s, flags=re.I)
    s = re.sub(r"^doi:\s*", "", s, flags=re.I)
    return s.lower()


def norm_simple(s):
    return re.sub(r"\s+", " ", strip_braces(s or "")).strip().lower()


# ------------------------------------------------------------- BibTeX names

def split_top(s, sep_regex):
    """Split at separators that are not inside braces."""
    out, depth, last = [], 0, 0
    i = 0
    rx = re.compile(sep_regex, re.I)
    while i < len(s):
        ch = s[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        elif depth == 0:
            m = rx.match(s, i)
            if m and m.end() > i:
                out.append(s[last:i])
                last = i = m.end()
                continue
        i += 1
    out.append(s[last:])
    return out


def split_authors(s):
    s = re.sub(r"\s+", " ", (s or "").strip())
    if not s:
        return []
    return [p.strip() for p in split_top(s, r"\s+and\s+") if p.strip()]


def _first_letter_lower(tok):
    """BibTeX's von test: first letter at brace depth 0 is lowercase."""
    depth = 0
    for ch in tok:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        elif ch.isalpha() and depth == 0:
            return ch.islower()
        elif ch.isalpha():
            return False          # braced => treated as uppercase/non-von
    return False


def parse_name(name):
    """-> dict(first, von, last, jr), following BibTeX's three forms."""
    parts = [p.strip() for p in split_top(name, r",")]
    if len(parts) >= 3:
        vl, jr, first = parts[0], parts[1], ",".join(parts[2:])
    elif len(parts) == 2:
        vl, jr, first = parts[0], "", parts[1]
    else:
        toks = split_top(parts[0], r"\s+")
        toks = [t for t in toks if t]
        if len(toks) <= 1:
            return dict(first="", von="", last=parts[0], jr="")
        # von = first run of lowercase tokens before the last token
        vstart = next((k for k, t in enumerate(toks[:-1]) if _first_letter_lower(t)), None)
        if vstart is None:
            return dict(first=" ".join(toks[:-1]), von="", last=toks[-1], jr="")
        vend = vstart
        for k in range(vstart, len(toks) - 1):
            if _first_letter_lower(toks[k]):
                vend = k
        return dict(first=" ".join(toks[:vstart]), von=" ".join(toks[vstart:vend + 1]),
                    last=" ".join(toks[vend + 1:]), jr="")
    toks = [t for t in split_top(vl, r"\s+") if t]
    k = 0
    while k < len(toks) - 1 and _first_letter_lower(toks[k]):
        k += 1
    return dict(first=first, von=" ".join(toks[:k]), last=" ".join(toks[k:]), jr=jr)


def full_name(n):
    return " ".join(x for x in (n["first"], n["von"], n["last"], n["jr"]) if x)


def author_key(name):
    """Comparison key for one author: (last word of surname, first initial).

    Deliberately coarse: 'Boldi, P.' == 'Paolo Boldi', 'J. Munro' ==
    'J. Ian Munro', and 'Ziad Ismaili Alaoui' == 'Ismaili Alaoui, Ziad'.
    """
    if name.strip().lower() == "others":
        return ("others", "")
    n = parse_name(name)
    last = norm_text(n["last"]).split()
    first = norm_text(n["first"])
    return (last[-1] if last else "", first[:1])


def norm_authors(s):
    return tuple(author_key(a) for a in split_authors(s))


def is_abbreviated(first):
    """'P.' or 'J. I.' or 'J.-P.' -> True."""
    toks = re.split(r"[\s\-~]+", strip_braces(latex_to_unicode(first)).strip())
    toks = [t for t in toks if t]
    return bool(toks) and all(re.fullmatch(r"[A-Za-z]\.?", t) for t in toks)


# ------------------------------------------------------------------ citekeys

GERMAN = {"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue",
          "ß": "ss"}
NO_DECOMP = {"ø": "o", "Ø": "O", "æ": "ae", "Æ": "Ae", "œ": "oe", "Œ": "Oe",
             "ł": "l", "Ł": "L", "đ": "d", "Đ": "D", "ð": "d", "þ": "th",
             "Þ": "Th", "ı": "i", "ŋ": "ng"}


def key_part(surname):
    """'van Leeuwen' -> 'VanLeeuwen', 'Ismaili Alaoui' -> 'IsmailiAlaoui',
    'Hüttenberger' -> 'Huettenberger', 'Gąsieniec' -> 'Gasieniec',
    'Bousquet-Mélou' -> 'BousquetMelou', 'McConnell' -> 'McConnell'."""
    s = strip_braces(latex_to_unicode(surname))
    s = "".join(GERMAN.get(ch, NO_DECOMP.get(ch, ch)) for ch in s)
    s = fold(s)
    pieces = [p for p in re.split(r"[^A-Za-z0-9]+", s) if p]
    return "".join(p[0].upper() + p[1:] for p in pieces)


def citekey(author_field, year):
    """All surnames (with von part) in CamelCase, then the year."""
    names = split_authors(author_field)
    parts = []
    for a in names:
        if a.strip().lower() == "others":
            continue
        n = parse_name(a)
        parts.append(key_part(" ".join(x for x in (n["von"], n["last"]) if x)))
    return "".join(parts) + re.sub(r"\D", "", year or "")
