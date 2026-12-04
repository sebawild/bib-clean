"""
bibtex_safe.py -- the things plain BibTeX gets wrong if you do not help it.

Four separate problems, four separate functions, so you can decide about each:

  authors()     ' and ' between every author.  BibTeX reads a comma as the
                Last, First separator, so 'A, B and C' is ONE author called
                'A' with given names 'B and C'.
  ascii()       LaTeX escapes for non-ASCII.  biber is fine with UTF-8;
                bibtex/bibtex8 are not, and your existing .bib is pure ASCII
                apart from one curly apostrophe, so ASCII is the house style.
  protect()     braces around words a title-lowercasing style would ruin.
  eprint()      arXiv fields, in a form that does not invent metadata.

Nothing here is applied to the .tex output -- LaTeX wants the UTF-8.
"""

import re
import unicodedata

# --------------------------------------------------------------- authors

def authors(plain):
    """'A, B, and C' -> 'A and B and C'.

    Only safe because author-plain is written First-Last throughout. A name
    given as 'Last, First' would be destroyed; flagged by check_authors().
    """
    s = re.sub(r",?\s+and\s+", "|", plain)
    s = s.replace(",", "|")
    parts = [p.strip() for p in s.split("|")]
    return " and ".join(p for p in parts if p)


def check_authors(plain, slug, report):
    n_and = len(re.findall(r"\band\b", plain))
    if re.search(r"\band\s+and\b", plain):
        report.append(f"{slug}: doubled 'and' in author-plain")
    if n_and > 1:
        report.append(f"{slug}: {n_and} occurrences of 'and' -- check none is "
                      f"part of a name: {plain!r}")
    for part in authors(plain).split(" and "):
        if len(part.split()) == 1 and part not in ("Namrata",):
            report.append(f"{slug}: single-word author {part!r} -- mononym, or "
                          f"a name that got split?")


# ------------------------------------------------------------------ ascii

# Only the characters that actually occur in these files, plus the obvious
# neighbours. Deliberately explicit rather than a clever decomposition:
# 'ß' and 'ø' have no combining form, and 'ą' needs \k, not an accent.
UNI = {
    "ä": r'\"{a}', "ö": r'\"{o}', "ü": r'\"{u}', "Ä": r'\"{A}',
    "Ö": r'\"{O}', "Ü": r'\"{U}', "ß": r"\ss{}",
    "á": r"\'{a}", "é": r"\'{e}", "í": r"\'{i}", "ó": r"\'{o}",
    "ú": r"\'{u}", "ý": r"\'{y}", "ć": r"\'{c}", "ń": r"\'{n}",
    "Á": r"\'{A}", "É": r"\'{E}", "Í": r"\'{I}", "Ó": r"\'{O}",
    "à": r"\`{a}", "è": r"\`{e}", "ì": r"\`{i}", "ò": r"\`{o}", "ù": r"\`{u}",
    "â": r"\^{a}", "ê": r"\^{e}", "î": r"\^{i}", "ô": r"\^{o}", "û": r"\^{u}",
    "ã": r"\~{a}", "ñ": r"\~{n}", "õ": r"\~{o}",
    "ø": r"\o{}", "Ø": r"\O{}", "å": r"\aa{}", "Å": r"\AA{}",
    "æ": r"\ae{}", "Æ": r"\AE{}",
    "ą": r"\k{a}", "ę": r"\k{e}", "ł": r"\l{}", "Ł": r"\L{}",
    "ż": r"\.{z}", "ź": r"\'{z}", "š": r"\v{s}", "č": r"\v{c}",
    "ř": r"\v{r}", "ž": r"\v{z}", "ě": r"\v{e}",
    "ő": r"\H{o}", "ű": r"\H{u}", "ç": r"\c{c}", "Ç": r"\c{C}",
    # punctuation
    "–": "--", "—": "---", "’": "'", "‘": "`", "“": "``", "”": "''",
    "…": r"\ldots{}", "\u00a0": "~", "\u2212": "-",
}

TEX_SPECIAL = {"&": r"\&", "%": r"\%", "#": r"\#", "_": r"\_"}
# '$' is not here on purpose: it delimits math, handled in ascii().


def ascii(s, report=None, where="", specials=True):
    """Non-ASCII -> LaTeX escapes; & % # _ escaped. Leaves \\ and {} alone.

    Text inside $...$ is copied unchanged (fixes the old behavior of turning
    $O(m)$ into \\$O(m)\\$). An already-escaped special (\\&) is not escaped
    again. specials=False only replaces non-ASCII characters -- the mode for
    values that are LaTeX already, e.g. taken from an existing .bib file.
    """
    out = []
    in_math = False
    for i, ch in enumerate(s):
        prev = s[i - 1] if i else ""
        if ch == "$" and prev != "\\":
            in_math = not in_math
            out.append(ch)
        elif in_math:
            out.append(ch)
        elif ch in UNI:
            out.append(UNI[ch])
        elif ch in TEX_SPECIAL:
            out.append(TEX_SPECIAL[ch] if specials and prev != "\\" else ch)
        elif ord(ch) > 127:
            if report is not None:
                name = unicodedata.name(ch, "?")
                report.append(f"{where}: no escape for {ch!r} ({name}) -- "
                              f"add it to UNI in bibtex_safe.py")
            out.append(ch)                       # pass through, flagged
        else:
            out.append(ch)
    if in_math and report is not None:
        report.append(f"{where}: unbalanced $ in {s!r}")
    return "".join(out)


# ---------------------------------------------------------------- protect

# Words a lowercasing style must not touch. Anything with a capital that is
# not the first letter (PowerSort, JAguc, MaLiJAn), or all-caps (ESA, RNA).
# Hyphenated words are judged part by part (see protect): B-Trees -> {B}-Trees,
# RNA-RNA -> {RNA}-{RNA}, Euler-Tour -> {Euler}-Tour, but Dual-Pivot and
# Nearly-Optimal stay unbraced, so a sentence-case style prints "dual-pivot".
NEEDS_BRACES = re.compile(r"""
      [a-z] [A-Z]                        # internal capital: PowerSort
    | [A-Z]{2}                           # two caps running: ESA, BSTs, JAguc
""", re.X)

# Proper nouns a lowercasing style would ruin but the regex cannot detect,
# because they look like ordinary capitalized words. Extend as needed --
# protect() reports every capitalized word it did NOT brace, so the list
# grows from the report rather than from guesswork.
PROPER = {
    "Hierholzer", "Eulerian", "Java", "Python", "Timsort", "Powersort",
    "Quicksort", "Quickselect", "Quickheapsort", "Yaroslavskiy", "Barab\u00e1si",
    "Albert", "Earley", "Huffman", "Fibonacci", "Dagstuhl", "Springer",
    "German", "American", "Latin", "Scandinavian", "Canadian", "European",
    "Funnelselect", "Jumplists", "Sesquickselect", "Pinwheel", "Earley-style",
    "Yaroslavskiy's", "WebGraph", "Erd\u0151s", "R\u00e9nyi", "Boolean",
    "Markov", "Bernoulli", "Poisson", "Gaussian", "Dirichlet", "Lipschitz",
    "Cayley", "Catalan", "Turing", "Kolmogorov", "Shannon", "Lempel", "Ziv",
    "Burrows", "Wheeler", "Sch\u00fctzenberger", "Hamiltonian", "Steiner",
    "Euler", "Pareto", "Nash",
}

STOPWORDS = {
    "a", "an", "and", "the", "of", "for", "in", "on", "to", "with", "from",
    "by", "at", "is", "as", "or", "via", "over", "under", "beyond", "into",
    "new", "fast", "simple", "optimal", "practical", "efficient", "towards",
    "analysis", "average", "case", "space", "time", "trees", "graphs", "data",
    "structures", "algorithms", "algorithm", "sorting", "searching", "how",
    "why", "what", "when", "you", "can", "cut", "times", "given", "sticks",
}

WORD = re.compile(r"[A-Za-z][A-Za-z0-9'\u2019-]*")


def protect(title, report=None, where=""):
    """Brace the words a title-lowercasing bibliography style would destroy.

    Skips anything already inside braces or math, so it is idempotent and
    safe to run over a hand-written cv.title_tex override.
    """
    if "{" in re.sub(r"\$[^$]*\$", "", title):     # braces in math are math
        if report is not None:
            report.append(f"{where}: title contains braces (outside math): your "
                          f"protection is used as written, no automatic braces")
        return title

    unbraced = []

    def one(w, first):
        if NEEDS_BRACES.search(w) or w in PROPER or (len(w) == 1 and w.isupper() and not first):
            return "{%s}" % w
        if not first and w[:1].isupper() and w.lower() not in STOPWORDS:
            unbraced.append(w)
        return w

    def repl(m):
        w = m.group(0)
        if w in PROPER or "-" not in w.strip("-"):
            return one(w, m.start() == 0)
        parts = w.split("-")
        # a single capital letter in a compound is a name: B-Trees, k-d, R-Tree
        return "-".join(one(p, m.start() == 0 and i == 0 and len(p) > 1) if p else p
                        for i, p in enumerate(parts))

    # protect words outside $...$ only
    parts = re.split(r"(\$[^$]*\$)", title)
    out = "".join(p if p.startswith("$") else WORD.sub(repl, p) for p in parts)
    if report is not None and unbraced:
        report.append(f"{where}: capitalized but NOT braced: {unbraced} -- "
                      f"add any proper nouns to PROPER in bibtex_safe.py")

    if report is not None and re.search(r"\b[A-Z]\s*\(", re.sub(r"\$[^$]*\$", "", title)):
        report.append(f"{where}: looks like unmarked math in the title "
                      f"({title!r}) -- should O(m) be $O(m)$?")
    return out


# ----------------------------------------------------------------- eprint

def eprint_fields(arxiv, primary_class=None):
    """arXiv fields for biblatex.

    biblatex wants eprint / eprinttype / eprintclass. The
    archivePrefix / primaryClass quartet is the REVTeX convention; your
    existing .bib uses it, and hardcodes primaryClass = {cs.DS} on every
    entry including the bioinformatics one. primary_class is therefore
    optional here and omitted unless you supply it per paper.
    """
    if not arxiv:
        return []
    f = [("eprint", arxiv), ("eprinttype", "arxiv")]
    if primary_class:
        f.append(("eprintclass", primary_class))
    return f
