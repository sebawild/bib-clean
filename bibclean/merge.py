"""
merge.py -- from one parsed entry to a proposal with an explanation.

    analyze(entry, house, choice=None, fill=False) -> dict   (JSON-ready)

Pipeline
    1. identify   DOI / arXiv id from the entry itself
    2. resolve    which version this entry is about; search dblp + Crossref
                  when there is no DOI; ask (questions[]) when ambiguous
    3. gather     records from dblp, doi.org (Crossref/DataCite), OpenAlex,
                  Semantic Scholar, arXiv
    4. vote       per logical field, weighted; the file itself is a voter
    5. cleanup    house rules (urlHidden, monthHidden, junk fields, ...)

Conservatism, concretely
    * A value that agrees with the winning group is never replaced by
      another spelling of the same value -- except for house style
      (venue names, page dashes, ASCII escapes, brace protection), which is
      reported as kind 'style'.
    * The file's value is only overruled when the winner has at least twice
      the file's weight AND at least 60% of all weight. Otherwise the row is
      'disputed' and the original stays.
    * A missing field is only added with weight >= 2 behind it (dblp alone,
      or two other sources).

fill=True is for entries that were just created from a link or a title
(resolve.py): there is no file value to protect, so the sources' values are
taken whatever their weight, and what the stub says is only the fallback.
"""

import json
import re
from difflib import SequenceMatcher

from . import bibtex_safe as B
from . import sources as S
from .bibparse import brace
from .texutil import (author_key, citekey, fold, is_abbreviated, latex_to_unicode, unescape_underscores, underscores,
                     mathjax_to_tex, norm_authors, norm_doi, norm_pages,
                     norm_simple, norm_text, parse_name, split_authors,
                     strip_braces)

WEIGHT = {"file": 1.0, "dblp": 3.0, "crossref": 2.0, "datacite": 2.0,
          "arxiv": 1.5, "openalex": 1.0, "s2": 0.5}
LABEL = {"file": "your file", "dblp": "dblp", "crossref": "Crossref",
         "datacite": "DataCite", "arxiv": "arXiv", "openalex": "OpenAlex",
         "s2": "Semantic Scholar"}
PREF = ["dblp", "datacite", "crossref", "arxiv", "openalex", "s2"]
PREF_DOI = ["crossref", "datacite", "openalex", "s2", "dblp"]

JUNK = {"issn", "collection", "language", "keywords", "abstract", "copyright",
        "bibsource", "biburl", "timestamp", "date-added", "date-modified",
        "file", "owner", "mendeley-groups", "mendeley-tags", "annote",
        "archiveprefix", "primaryclass", "eprinttype", "eprintclass",
        "arxivid", "arxiv", "articleno", "numpages", "location", "urldate"}
JUNK_PREFIX = ("bdsk-url-", "bdsk-file-")
UNDERSCORE_FIELDS = ("doi", "url", "urlhidden")
UNDERSCORE_WHY = {"plain": "_ written plain, as set for this file",
                  "escaped": "_ written as \\_, as set for this file"}
_US_PLAIN = UNDERSCORE_WHY["plain"]
TYPOS = {"volumne": "volume", "editors": "editor", "authors": "author",
         "adress": "address", "booktile": "booktitle", "jounral": "journal",
         "publisehr": "publisher"}
KNOWN = {"address", "author", "booktitle", "chapter", "edition", "editor",
         "howpublished", "institution", "journal", "key", "month", "note",
         "number", "organization", "pages", "publisher", "school", "series",
         "title", "type", "volume", "year", "eprint", "doi", "pubmed", "url",
         "lastchecked", "isbn", "crossref", "urlhidden", "monthhidden",
         "conferencepaper", "fullpaper", "preprint"}      # links between versions (versions.py)

VENUE_FIELD = {"article": "journal", "inproceedings": "booktitle",
               "incollection": "booktitle"}
APPLIES = {   # logical fields that make sense per final type
    "article": {"author", "title", "venue", "year", "volume", "number", "pages", "doi", "eprint"},
    "inproceedings": {"author", "title", "venue", "year", "series", "volume", "pages",
                      "publisher", "doi", "eprint"},
    "incollection": {"author", "title", "venue", "year", "series", "volume", "pages",
                     "publisher", "doi", "eprint"},
    "book": {"author", "title", "year", "series", "volume", "publisher", "doi", "eprint"},
    "phdthesis": {"author", "title", "year", "doi", "eprint"},
    "mastersthesis": {"author", "title", "year", "doi", "eprint"},
    "misc": {"author", "title", "year", "doi", "eprint"},
    "techreport": {"author", "title", "year", "number", "doi", "eprint"},
}
LOGICAL = ["type", "author", "title", "venue", "year", "series", "volume",
           "number", "pages", "publisher", "doi", "eprint"]


# =============================================================== house style

class House:
    def __init__(self, path, hide_urls=()):
        self.path = path
        self.hide_urls = [re.compile(p, re.I) for p in hide_urls]   # url -> urlHidden
        d = json.load(open(path, encoding="utf-8"))
        self.fmt = d.get("format", {})
        self.conf = d.get("conferences", {})
        self.jour = d.get("journals", {})
        self.series = d.get("series", {})
        self.publishers = d.get("publishers", {})
        self.surnames = sorted(d.get("surnames", []), key=len, reverse=True)
        self.acr = {}          # 'ESA' -> conf/esa
        self.core = []         # (core token tuple, id)
        for vid, e in self.conf.items():
            self._index_conf(vid, e["name"], e.get("aliases", []))
        self.jname = {}        # normalized journal name -> id
        for vid, e in self.jour.items():
            for s in [e["name"]] + e.get("aliases", []):
                self.jname[self._jnorm(s)] = vid

    NOISE = set("""proceedings the annual ieee acm siam sigact international
        workshop symposium conference colloquium meeting on of in and for
        nd st th rd first second third fourth fifth sixth seventh eighth ninth
        tenth twentieth thirtieth fortieth fiftieth sixtieth""".split())

    def _tokens(self, s):
        t = norm_text(re.sub(r"\b(19|20)\d\d\b|\b\d+(st|nd|rd|th)\b", " ", s or ""))
        return tuple(w for w in t.split() if w not in self.NOISE and not w.isdigit())

    def _index_conf(self, vid, name, aliases=()):
        m = re.search(r"\(([^()]+)\)\s*$", name)
        if m:
            self.acr[m.group(1).upper()] = vid
        base = re.sub(r"\s*\([^()]*\)\s*$", "", name)
        for s in [base] + list(aliases):
            if re.fullmatch(r"[A-Za-z][A-Za-z/\-]{1,9}", s.strip()) and s.strip() != s.strip().lower():
                self.acr[s.strip().upper()] = vid
            tok = self._tokens(s)
            if len(tok) >= 2:
                self.core.append((tok, vid))

    def learn(self, vid, title):
        """Register a dblp stream seen at run time (not in the table)."""
        if vid and vid.startswith("conf/") and vid not in self.conf and title:
            self.conf[vid] = {"name": title, "learned": True}
            self._index_conf(vid, title)
        if vid and vid.startswith("journals/") and vid not in self.jour and title:
            self.jour[vid] = {"name": re.sub(r"\s*\([A-Za-z]+\)$", "", title), "learned": True}
            self.jname[self._jnorm(title)] = vid

    def _jnorm(self, s):
        s = re.sub(r"\s*\([^()]*\)\s*$", "", s or "")
        return " ".join(w for w in norm_text(s).split() if w != "the")

    def resolve(self, s, kind):
        """Venue string -> stream id, or None if unknown or ambiguous."""
        if not s:
            return None
        if kind == "journal":
            return self.jname.get(self._jnorm(s))
        hits = set()
        for tok in re.findall(r"\b[A-Za-z][A-Za-z]*[A-Z][A-Za-z]*\b", strip_braces(s)):
            if tok.upper() in self.acr and sum(c.isupper() for c in tok) >= 2:
                hits.add(self.acr[tok.upper()])
        toks = self._tokens(s)
        best, blen = None, 0
        for core, vid in self.core:
            n = len(core)
            for i in range(len(toks) - n + 1):
                if toks[i:i + n] == core and n > blen:
                    best, blen = vid, n
        if best:
            hits.add(best)
        return hits.pop() if len(hits) == 1 else None

    def venue_name(self, vid):
        e = self.conf.get(vid) or self.jour.get(vid)
        return e["name"] if e else None

    def booktitle(self, vid, year):
        return self.fmt.get("booktitle", "{name} {year}").format(
            name=self.venue_name(vid), year=year or "").strip()

    def canon_series(self, s):
        n = norm_text(s)
        for canon, als in self.series.items():
            if n in {norm_text(a) for a in als + [canon]}:
                return canon
        return None

    def canon_publisher(self, s):
        """Longest matching prefix wins: 'Springer Vieweg Wiesbaden' is
        Springer Vieweg, not Springer."""
        n = norm_text(latex_to_unicode(s or ""))
        best, blen = None, -1
        for canon, prefixes in self.publishers.items():
            for p in prefixes:
                q = norm_text(p)
                if n.startswith(q) and len(q) > blen:
                    best, blen = canon, len(q)
        return best

    def author_string(self, name):
        """Plain 'Given Family' -> BibTeX form honoring multi-word surnames."""
        name = re.sub(r"\s+", " ", name).strip()
        for sur in self.surnames:
            if name.endswith(" " + sur) or name.endswith(" " + fold(sur)):
                given = name[: -len(sur)].strip()
                return f"{sur}, {given}"
        return name


# ============================================================ value builders

def bib_text(plain):
    """Plain/Unicode text from a registrar -> ASCII LaTeX."""
    return B.ascii(re.sub(r"\s+", " ", mathjax_to_tex(plain or "")).strip())


def bib_title(plain, report=None):
    t = bib_text(plain)
    t = re.sub(r"\.$", "", t)
    return B.protect(t, report, "title")


def bib_authors(rec, house):
    out = []
    for a in rec.get("authors") or []:
        if a.get("family"):
            fam, giv = a["family"].strip(), (a.get("given") or "").strip()
            full = f"{giv} {fam}".strip()
            s = house.author_string(full)
            if s == full and " " in fam:
                s = f"{fam}, {giv}"
        else:
            s = house.author_string(a.get("name", ""))
        if s:
            out.append(bib_text(s))
    return " and ".join(out)


def bib_pages(p):
    if not p:
        return None
    p = latex_to_unicode(strip_braces(p))
    p = re.sub(r"\s*[-–—‐‑−]+\s*", "--", p.strip())
    return p


# ============================================================ identification

def file_ids(fields):
    """-> (doi, arxiv, looks_like_preprint) from the file's own fields."""
    g = lambda k: fields[k].text if k in fields else ""
    doi = norm_doi(g("doi")) or None
    if not doi:
        for k in ("url", "ee", "note", "howpublished"):
            d = S.doi_of_url(g(k))
            if d:
                doi = d.lower()
                break
    arx = None
    for k in ("eprint", "arxivid", "arxiv"):
        arx = arx or S.arxiv_id(g(k))
    for k in ("url", "journal", "howpublished", "note", "volume"):
        v = g(k)
        if not arx and re.search(r"arxiv|corr", v, re.I):
            arx = S.arxiv_id(v)
    if doi and S.is_arxiv_doi(doi):
        arx = arx or S.arxiv_id(doi)
    venue = (g("journal") + " " + g("booktitle")).strip()
    preprint = bool(
        (doi and S.is_arxiv_doi(doi))
        or re.search(r"\barxiv\b|\bcorr\b|preprint", venue + " " + g("howpublished"), re.I)
        or (arx and not venue and not doi))
    if doi and S.is_arxiv_doi(doi):
        doi = None
    return doi, arx, preprint


def title_sim(a, b):
    return SequenceMatcher(None, norm_text(a), norm_text(b)).ratio()


def author_overlap(file_authors, rec_authors):
    fa = {author_key(a)[0] for a in split_authors(file_authors)} - {"others"}
    ra = set()
    for a in rec_authors or []:
        nm = a.get("family") or a.get("name") or ""
        ra.add(norm_text(nm).split()[-1] if norm_text(nm) else "")
    if not fa or not ra:
        return None
    return len(fa & ra) / max(len(fa), len(ra))


# ================================================================== analyze

def analyze(entry, house, choice=None, idx=None, fill=False, underscores="plain"):
    choice = choice or {}
    F = {}
    dup_fields = []
    for f in entry.fields:
        if f.key in F:
            dup_fields.append(f.name)
        else:
            F[f.key] = f
    notes, questions, report = [], [], []
    res = dict(idx=idx, key=entry.key, type=entry.type, notes=notes,
               questions=questions, records=[], doi2bib=None, target={})

    doi_f, arx_f, pre_f = file_ids(F)
    title_f = F["title"].text if "title" in F else ""
    authors_f = F["author"].text if "author" in F else ""
    year_f = F["year"].text if "year" in F else ""
    if dup_fields:
        notes.append(f"Field(s) given twice: {', '.join(dup_fields)}. BibTeX uses the first.")

    # ---------------------------------------------------- 2. resolve version
    target_doi, target_uri, how = None, None, ""
    keep_preprint = bool(choice.get("keep_preprint"))
    if "doi" in choice:                          # user picked a candidate
        target_doi = choice["doi"] or None
        target_uri = choice.get("uri")
        how = "chosen by you"
        if choice.get("preprint"):
            pre_f = True
    elif doi_f:
        target_doi, how = doi_f, "DOI in your entry"
    elif not pre_f and title_f:
        target_doi, target_uri, how = _find_published(title_f, authors_f, year_f, F, house, res, fill)
    if pre_f and arx_f and not target_doi:
        up = _published_versions(arx_f, title_f, authors_f)
        formal = [u for u in up if u["formal"]]
        dois = {norm_doi(u["doi"]) for u in formal}
        if formal and len(dois) == 1 and not keep_preprint:
            target_doi = formal[0]["doi"]
            how = f"published version of arXiv:{arx_f} ({formal[0]['via']})"
            notes.append(f"Upgraded from the arXiv version to the published one: the link is "
                         f"formal ({'; '.join(sorted({u['via'] for u in formal}))}). "
                         f"arXiv stays as eprint.")
            questions.append(dict(id="version", text="This entry was an arXiv preprint; a formally "
                                  "linked published version exists and is now proposed.",
                                  options=[dict(label="Use published version (proposed)", choice={"doi": target_doi}),
                                           dict(label="Keep it as the arXiv version", choice={"keep_preprint": True})],
                                  applied=0, auto=True))
        elif up and not keep_preprint:
            opts = [dict(label=f"Use {u['doi']}" + (f" ({u['venue']} {u['year'] or ''})" if u.get('venue') else ""),
                         choice={"doi": u["doi"]}) for u in up]
            opts.append(dict(label="Keep it as the arXiv version", choice={"keep_preprint": True}))
            questions.append(dict(
                id="version",
                text="A published version seems to exist, but the link is not formal ("
                     + "; ".join(sorted({u["via"] for u in up})) + "). Upgrade?",
                options=opts, applied=len(opts) - 1, auto=False))
    res["target"] = dict(doi=target_doi, uri=target_uri, arxiv=arx_f, how=how,
                         preprint=bool(pre_f and not target_doi))

    # ------------------------------------------------------------ 3. gather
    recs = []
    if target_doi:
        r = S.dblp_by_doi(target_doi) if not target_uri else S.dblp_record(target_uri)
        if r:
            recs.append(r)
        csl = S.doi_csl(target_doi)
        if csl:
            recs.append(csl)
        res["doi2bib"] = S.doi_bibtex(target_doi)
        oa = S.openalex_by_doi(target_doi)
        if oa:
            recs.append(oa)
        s2 = S.s2_paper("DOI:" + target_doi)
        if s2:
            recs.append(s2)
    elif target_uri:
        r = S.dblp_record(target_uri)
        if r:
            recs.append(r)
    elif pre_f and arx_f:
        r = S.arxiv_record(arx_f)
        if r:
            recs.append(r)
        csl = S.doi_csl(f"10.48550/arXiv.{arx_f}")
        if csl:
            csl["type"] = "misc"
            recs.append(csl)
        r = S.dblp_by_doi(f"10.48550/arXiv.{arx_f}")
        if r:
            r["type"] = "misc"
            recs.append(r)
        s2 = S.s2_paper("ARXIV:" + arx_f)
        if s2:
            recs.append(s2)
    for r in recs:
        if r["source"] == "dblp":
            house.learn(r.get("venue_id"), r.get("venue"))
    # sanity: a record whose title does not match the entry is not evidence
    good = []
    for r in recs:
        if title_f and r.get("title") and title_sim(title_f, r["title"]) < 0.6:
            notes.append(f"{LABEL[r['source']]} returned a different title "
                         f"(\u201c{r['title'][:80]}\u201d); ignored.")
            continue
        good.append(r)
    recs = good
    res["records"] = [dict(source=r["source"], label=LABEL[r["source"]], url=r.get("url"),
                           weight=WEIGHT[r["source"]]) for r in recs]

    # eprint evidence for published targets
    eprint_votes = _eprint_votes(recs, target_doi, arx_f, title_f) if target_doi else []

    # ----------------------------------------------------------- 4. vote
    final_type = _vote_type(entry, F, recs, res, pre_f and not target_doi, fill)
    rows = []
    cands_by_field = _candidates(recs, house, final_type, eprint_votes,
                                 preprint=bool(pre_f and not target_doi))
    for lf in LOGICAL[1:]:
        if lf not in APPLIES.get(final_type, APPLIES["misc"]) and lf not in ("venue",):
            continue
        if lf == "venue" and final_type not in VENUE_FIELD:
            continue
        cands = cands_by_field.get(lf, [])
        row = None
        keep_spelling = lf == "doi" and "doi" in F and F["doi"].text != F["doi"].text.lower()
        if fill and lf != "eprint" and not keep_spelling:   # (a DOI typed in mixed case is the best spelling)
            # as if the stub had no value; the stub's own value only if no source has one
            row = _vote(lf, {}, cands, house, final_type, report, min_add=0.0)
            if row["prop"] is None:
                row = None
            else:
                ff = _file_value(lf, F, final_type)[1]
                row["orig_name"] = ff.name if ff is not None else None
        rows.append(row or _vote(lf, F, cands, house, final_type, report))

    if target_doi:
        _eprint_decision(rows, eprint_votes, arx_f, choice, questions)

    # ---------------------------------------------------------- 5. cleanup
    rows = _cleanup(entry, F, rows, final_type, house, report, res)
    underscore_mode(rows, underscores)
    res["rows"] = rows
    res["report"] = report

    # proposal assembly
    prop_fields = [(r["out"], r["prop"]) for r in rows if r["prop"] is not None]
    prop_fields = _order(prop_fields)
    auth = next((r["prop"] for r in rows if r["out"] == "author" and r["prop"]), "")
    yr = next((r["prop"] for r in rows if r["out"] == "year" and r["prop"]), "")
    base = citekey(_inner(auth), _inner(yr)) if auth else entry.key
    res["proposal"] = dict(type=final_type, key=base, fields=prop_fields)
    res["key_base"] = base
    res["status"] = _status(rows, res)
    return res


def _inner(v):
    v = (v or "").strip()
    return v[1:-1] if v.startswith("{") and v.endswith("}") else v


# ------------------------------------------------------- search & versions

def _find_published(title, authors, year, F, house, res, fill=False):
    """No DOI in the file: look for one. Returns (doi, dblp_uri, how)."""
    cands = {}
    hits = S.dblp_search(title) or []
    for h in hits[:10]:
        if title_sim(title, h["title"]) < 0.85:
            continue
        r = S.dblp_record(h["uri"])
        if not r:
            continue
        ov = author_overlap(authors, r["authors"])
        if ov is not None and ov < 0.5 and not (title_sim(title, h["title"]) > 0.97
                                                and year and r.get("year") == year):
            continue
        key = norm_doi(r["doi"]) if r.get("doi") else h["uri"]
        cands.setdefault(key, dict(doi=r.get("doi"), uri=h["uri"], title=r["title"],
                                   year=r.get("year"), venue=r.get("venue"),
                                   venue_id=r.get("venue_id"), preprint=r["preprint"],
                                   found=[]))["found"].append("dblp")
    first = split_authors(authors)
    fa = parse_name(first[0])["last"] if first else None
    for c in S.crossref_search(title, latex_to_unicode(strip_braces(fa)) if fa else None) or []:
        if title_sim(title, c["title"]) < 0.9:
            continue
        ov = author_overlap(authors, c["authors"])
        if ov is not None and ov < 0.5:
            continue
        key = norm_doi(c["doi"])
        e = cands.setdefault(key, dict(doi=c["doi"], uri=None, title=c["title"], year=c["year"],
                                       venue=c["venue"], venue_id=None,
                                       preprint=S.is_arxiv_doi(c["doi"]) or c["type"] == "posted-content",
                                       found=[]))
        e["found"].append("Crossref")
    nodoi = [c for c in cands.values() if not c["doi"] and not c["preprint"]]
    withdoi = [c for c in cands.values() if c["doi"] and not c["preprint"]]
    for c in nodoi:
        same = [d for d in withdoi if d["year"] == c["year"] and title_sim(c["title"], d["title"]) >= 0.95]
        if len(same) == 1:
            same[0]["uri"] = same[0]["uri"] or c["uri"]
            same[0]["found"] += c["found"]
            same[0]["venue"] = same[0]["venue"] or c["venue"]
            cands = {k: v for k, v in cands.items() if v is not c}
    pub = [c for c in cands.values() if not c["preprint"]]
    if not pub:
        if cands:
            res["notes"].append("Only preprint versions found; nothing changed about the version.")
        else:
            res["notes"].append("No DOI found on dblp or Crossref.")
        return None, None, ""
    # narrow by the file's venue and year
    fvenue = (F["journal"].text if "journal" in F else F["booktitle"].text if "booktitle" in F else "")
    kind = "journal" if "journal" in F else "conf"
    fvid = house.resolve(fvenue, kind) if fvenue else None
    narrowed = pub
    if fvid:
        narrowed = [c for c in pub if c["venue_id"] == fvid or house.resolve(c["venue"], kind) == fvid] or pub
    if year and len(narrowed) > 1:
        narrowed = [c for c in narrowed if c["year"] == year] or narrowed
    if len(narrowed) == 1:
        c = narrowed[0]
        strong = len(c["found"]) >= 2 or (year and c["year"] == year) or fvid \
            or (fill and title_sim(title, c["title"]) >= 0.95)   # a new entry: nothing to protect
        if strong:
            how = "found via " + " + ".join(c["found"]) + " title search"
            res["notes"].append(f"DOI found: {c['doi'] or c['uri']} ({how}; "
                                f"title and authors match).")
            return c["doi"], c["uri"] if not c["doi"] else None, how
    opts = [dict(label=f"{c['doi'] or c['uri']}: {c['venue'] or '?'} {c['year'] or ''} "
                       f"[{' + '.join(c['found'])}]",
                 choice={"doi": c["doi"], "uri": c["uri"]}) for c in pub]
    opts.append(dict(label="None of these (leave without DOI)", choice={"doi": ""}))
    res["questions"].append(dict(id="doi", text="Several published versions match this title. "
                                 "Which one does this entry mean?",
                                 options=opts, applied=len(opts) - 1, auto=False))
    return None, None, ""


def _published_versions(aid, title, authors):
    """Published versions of an arXiv paper, each with how we know."""
    out = {}
    def add(doi, formal, via, venue=None, year=None):
        k = norm_doi(doi)
        if S.is_arxiv_doi(k):
            return
        e = out.setdefault(k, dict(doi=doi, formal=False, via=[], venue=venue, year=year))
        e["formal"] |= formal
        e["via"].append(via)
        e["venue"] = e["venue"] or venue
        e["year"] = e["year"] or year
    a = S.arxiv_record(aid)
    for l in (a or {}).get("links", []):
        if l.get("doi"):
            add(l["doi"], True, l["via"])
    csl = S.doi_csl(f"10.48550/arXiv.{aid}")
    for l in (csl or {}).get("links", []):
        if l.get("doi"):
            add(l["doi"], True, l["via"])
    s2 = S.s2_paper("ARXIV:" + aid)
    if s2 and s2.get("doi") and not S.is_arxiv_doi(s2["doi"]):
        add(s2["doi"], False, "Semantic Scholar merges both versions", s2.get("venue"), s2.get("year"))
    if title:
        for uri in S.dblp_same_title(title):
            if "/corr/" in uri:
                continue
            r = S.dblp_record(uri)
            if r and r.get("doi") and (author_overlap(authors, r["authors"]) or 0) >= 0.5:
                add(r["doi"], False, "dblp has a record with the same title and authors",
                    r.get("venue"), r.get("year"))
    for e in out.values():
        e["via"] = "; ".join(sorted(set(e["via"])))
        r = S.dblp_by_doi(e["doi"])          # venue/year for display, from dblp
        if r:
            e["venue"], e["year"] = r.get("venue"), r.get("year")
    return sorted(out.values(), key=lambda e: (not e["formal"], e["doi"]))


def _eprint_votes(recs, doi, arx_f, title):
    """Evidence for an arXiv eprint on a published entry: [(source, id, weight, via)]."""
    votes = []
    for r in recs:
        for l in r.get("links", []):
            if l.get("arxiv"):
                w = 3.0 if l["formal"] else WEIGHT[r["source"]]
                votes.append((r["source"], l["arxiv"], w, l["via"]))
    if title and not any(v[0] == "dblp" for v in votes):
        for uri in S.dblp_same_title(title):
            if "/corr/abs-" in uri:
                aid = uri.rsplit("abs-", 1)[1].replace("-", ".", 1)
                aid = S.arxiv_id(aid) or aid
                votes.append(("dblp", aid, 1.0, "dblp has an arXiv record with the same title"))
                break
    # an arXiv record that lists exactly this DOI is formal evidence too
    for aid in {v[1] for v in votes} | ({arx_f} if arx_f else set()):
        a = S.arxiv_record(aid)
        if a and any(norm_doi(l.get("doi")) == norm_doi(doi) for l in a.get("links", [])):
            votes.append(("arxiv", aid, 3.0, "arXiv record lists this DOI"))
    return votes


def _eprint_decision(rows, votes, arx_f, choice, questions):
    """eprint on a published entry: automatic only with formal evidence.

    Formal = DataCite/Crossref relation or the arXiv record naming this DOI.
    Everything else (dblp same-title record, Semantic Scholar) becomes a
    question; so does a formal link that contradicts the file's eprint.
    """
    row = next((r for r in rows if r["field"] == "eprint"), None)
    if row is None:
        return
    formal = sorted({v[1] for v in votes if v[2] >= 3.0})
    informal = {}
    for src, aid, w, via in votes:
        if aid not in formal:
            informal.setdefault(aid, []).append(via)
    have = S.arxiv_id(_inner(row["orig"])) if row["orig"] else None

    def ask(text, ids, keep_label):
        opts = [dict(label=f"Add eprint {a}" + (f" ({'; '.join(sorted(set(informal[a])))})" if a in informal else " (formal link)"),
                     choice={"eprint": a}) for a in ids]
        opts.append(dict(label=keep_label, choice={"eprint": have or ""}))
        q = dict(id="eprint", text=text, options=opts, applied=len(opts) - 1, auto=False)
        if "eprint" in choice:
            q["applied"] = next((i for i, o in enumerate(opts)
                                 if o["choice"]["eprint"] == (choice["eprint"] or "")), len(opts) - 1)
            q["auto"] = True
        questions.append(q)

    if have:
        others = [a for a in formal if a != have]
        if others:
            ask(f"Your eprint {have} differs from the formally linked arXiv version "
                f"{', '.join(others)}.", others, f"Keep {have}")
            row.update(prop=row["orig"], kind="disputed", reason="formal link names a different arXiv id")
    elif len(formal) == 1:
        pass                                   # the vote already adds it ('added')
    elif len(formal) > 1:
        ask("Several arXiv versions are formally linked to this DOI. Which one?", formal, "No eprint")
        row.update(prop=None, kind="available", reason="several formal candidates")
    elif informal:
        ask("An arXiv version probably exists, but the link is not formal.",
            sorted(informal), "No eprint")
        row.update(prop=None, kind="available", reason="informal evidence only")

    if "eprint" in choice:                     # the user's answer wins
        a = choice["eprint"] or None
        if a == have:
            row.update(prop=row["orig"], kind="same", reason="your choice")
        elif a:
            row.update(prop=brace(a), kind="added" if not have else "changed", reason="your choice")
        else:
            row.update(prop=None, kind="removed" if have else "available", reason="your choice")


# ---------------------------------------------------------------- candidates

def _candidates(recs, house, final_type, eprint_votes, preprint=False):
    """-> {logical field: [(source, raw_value, group_key, detail)]}"""
    out = {k: [] for k in LOGICAL}
    vkind = "journal" if final_type == "article" else "conf"
    for r in recs:
        s = r["source"]
        add = lambda f, v, d=None: v and out[f].append((s, v, None, d))
        add("author", bib_authors(r, house))
        add("title", bib_title(r.get("title")))
        year = r.get("year")
        add("year", year)
        if not r.get("preprint") and not preprint:
            vid = r.get("venue_id") if s == "dblp" else house.resolve(r.get("venue"), vkind)
            if vid and house.venue_name(vid):
                if vkind == "conf":
                    v = house.booktitle(vid, r.get("event_year") or year)
                else:
                    v = house.venue_name(vid)
                add("venue", bib_text(v), vid)
            elif r.get("venue"):
                add("venue", bib_text(r["venue"]), None)
            add("volume", r.get("volume"))
            add("number", r.get("number"))
            add("pages", bib_pages(r.get("pages")))
            ser = r.get("series")
            if ser:
                add("series", house.canon_series(ser) or bib_text(ser))
            pub = r.get("publisher")
            if pub:
                add("publisher", house.canon_publisher(pub) or bib_text(pub))
            if r.get("doi") and not S.is_arxiv_doi(r["doi"]):
                add("doi", r["doi"])
    for src, aid, w, via in eprint_votes:
        out["eprint"].append((src, aid, None, {"weight": w, "via": via}))
    return out


def _key(lf, raw, house, final_type, vid=None):
    if raw is None:
        return None
    v = _inner(raw) if raw.startswith("{") else raw
    if lf == "author":
        return norm_authors(v)
    if lf in ("title",):
        return norm_text(v)
    if lf == "venue":
        kind = "journal" if final_type == "article" else "conf"
        vid = vid or house.resolve(v, kind)
        if vid:
            return "venue:" + vid
        return " ".join(w for w in norm_text(re.sub(r"\b(19|20)\d\d\b", "", v)).split())
    if lf == "pages":
        return norm_pages(v)
    if lf == "doi":
        return norm_doi(v)
    if lf == "eprint":
        return S.arxiv_id(v) or v
    if lf == "year":
        return re.sub(r"\D", "", v)
    if lf == "publisher":
        return house.canon_publisher(v) or norm_text(v)
    if lf == "series":
        return house.canon_series(v) or norm_text(v)
    return norm_simple(latex_to_unicode(v))


def _file_value(lf, F, final_type):
    if lf == "venue":
        for k in ("journal", "booktitle"):
            if k in F:
                return k, F[k]
        return VENUE_FIELD.get(final_type, "journal"), None
    if lf == "eprint":
        for k in ("eprint", "arxivid", "arxiv"):
            if k in F:
                aid = S.arxiv_id(F[k].text)
                return "eprint", F[k] if aid else None
        return "eprint", None
    if lf == "author" and "author" not in F and "authors" in F:
        return "author", F["authors"]
    return lf, F.get(lf)


def _vote(lf, F, cands, house, final_type, report, min_add=2.0):
    out_name = VENUE_FIELD.get(final_type, "journal") if lf == "venue" else lf
    fname, ff = _file_value(lf, F, final_type)
    file_raw = ff.raw if ff is not None else None
    file_text = ff.text if ff is not None else None
    file_raw_cmp = file_text
    groups = {}
    entries = []
    if ff is not None:
        k = _key(lf, file_raw_cmp, house, final_type)
        entries.append(("file", file_raw_cmp, k, WEIGHT["file"], None))
    for src, val, _, detail in cands:
        vid = None
        if lf == "venue" and isinstance(detail, str):
            vid = detail
        k = _key(lf, val, house, final_type, vid)
        w = WEIGHT[src]
        via = None
        if isinstance(detail, dict):
            w, via = detail["weight"], detail["via"]
        entries.append((src, val, k, w, via))
    for src, val, k, w, via in entries:
        if lf == "title" and k not in groups:
            # tolerate tiny differences (punctuation, a dropped 'the')
            near = [gk for gk in groups if SequenceMatcher(None, gk, k).ratio() >= 0.96]
            if near:
                k = near[0]
        g = groups.setdefault(k, dict(key=k, score=0.0, sources=[]))
        if src in [s["source"] for s in g["sources"]]:
            continue                       # one vote per source per group
        g["score"] += w
        g["sources"].append(dict(source=src, label=LABEL[src], value=val, weight=w, via=via))
    total = sum(g["score"] for g in groups.values()) or 1.0
    ranked = sorted(groups.values(), key=lambda g: -g["score"])
    row = dict(field=lf, out=out_name, orig_name=ff.name if ff is not None else None,
               orig=file_raw, prop=file_raw, kind="same", conf=None, reason="",
               groups=[dict(score=g["score"], share=g["score"] / total,
                            sources=g["sources"]) for g in ranked])
    if not ranked:
        return row
    win = ranked[0]
    row["conf"] = win["score"] / total
    file_group = next((g for g in ranked if any(s["source"] == "file" for s in g["sources"])), None)
    others = [s for s in win["sources"] if s["source"] != "file"]
    best = _pick(lf, others) if others else None

    if ff is None:
        if win["score"] >= min_add and best is not None:
            row.update(prop=brace(best), kind="added",
                       reason=f"added from {', '.join(s['label'] for s in others)}")
        elif best is not None:
            row.update(kind="available", reason="only weak support; not added")
        return row
    if file_group is win:
        row["reason"] = "agrees" + (f" with {', '.join(s['label'] for s in others)}" if others else "")
        styled = _style_same_group(lf, file_raw, file_text, best, others, house, final_type, report)
        if styled and styled[0] != file_raw:
            row.update(prop=styled[0], kind="style", reason=styled[1])
        return row
    fscore = file_group["score"] if file_group else 0
    if best is not None and win["score"] >= 2 * fscore and row["conf"] >= 0.6:
        why = f"{', '.join(s['label'] for s in others)} " + (
            "agree on a different value" if len(others) > 1 else "has a different value")
        if lf == "author" and re.search(r"\band\s+others\s*$", file_text or ""):
            why = "your list ends in 'and others'; " + why
        row.update(prop=brace(best), kind="changed", reason=why)
    else:
        row.update(kind="disputed", reason="sources disagree; your value kept")
    return row


def _pick(lf, srcs):
    order = PREF_DOI if lf == "doi" else PREF
    srcs = sorted(srcs, key=lambda s: order.index(s["source"]) if s["source"] in order else 99)
    v = srcs[0]["value"]
    if lf == "doi":
        # registrars disagree on case; DOIs are case-insensitive. Prefer a
        # mixed-case spelling (10.4230/LIPIcs...), else all lower case.
        mixed = [s["value"] for s in srcs if re.search(r"[a-z]", s["value"]) and re.search(r"[A-Z]", s["value"])]
        v = mixed[0] if mixed else v.lower()
    if lf == "author":
        # dblp's names are curated; otherwise the most complete spelling wins
        dblp = [s["value"] for s in srcs if s["source"] == "dblp"]
        v = dblp[0] if dblp else max((s["value"] for s in srcs), key=len)
    return v


def _style_same_group(lf, raw, text, best, others, house, final_type, report):
    """File value agrees with the winner: only house-style changes allowed."""
    if lf == "venue" and best and best.startswith(tuple("ABCDEFGHIJKLMNOPQRSTUVWXYZ{\\")):
        if norm_text(text) != norm_text(best):
            return brace(best), "house style for this venue (housestyle.json)"
        return None
    if lf == "pages":
        p = bib_pages(text)
        if p != text:
            return brace(p), "page range with --"
        return None
    if lf == "author":
        if best:
            fa, ba = split_authors(text), split_authors(best)
            if len(fa) == len(ba):
                merged, expanded = [], []
                for x, y in zip(fa, ba):
                    nx = parse_name(x)
                    if nx["first"] and is_abbreviated(nx["first"]) and not is_abbreviated(parse_name(y)["first"]):
                        merged.append(y)
                        expanded.append(norm_text(y))
                    else:
                        merged.append(re.sub(r"\s+", " ", x).strip())
                new = " and ".join(merged)
                if expanded:
                    return brace(B.ascii(new, specials=False)), "abbreviated first names expanded"
                if new != text:
                    return brace(B.ascii(new, specials=False)), "whitespace"
        a = B.ascii(re.sub(r"\s+", " ", text).strip(), specials=False)
        if a != text:
            return brace(a), "ASCII escapes / whitespace"
        return None
    if lf == "title":
        t = B.ascii(re.sub(r"\s+", " ", text).strip(), specials=False)
        p = B.protect(t, report, "title") if "{" not in t else t
        if p != text:
            why = []
            if p != t:
                why.append("brace-protected capitals")
            if B.ascii(text, specials=False) != text:
                why.append("ASCII escapes")
            if re.sub(r"\s+", " ", text).strip() != text:
                why.append("whitespace")
            return brace(p), ", ".join(why)
        return None
    if lf == "publisher":
        c = house.canon_publisher(text)
        exact = c and norm_text(text) in {norm_text(a) for a in house.publishers.get(c, [])}
        if c and c != text and exact:     # never drop extra info like an address
            return brace(c), "canonical publisher name"
        return None
    if lf == "series":
        c = house.canon_series(text)
        if c and c != text:
            return brace(c), "canonical series name"
        return None
    if lf == "doi":
        d = re.sub(r"^(https?://)?(dx\.)?doi\.org/", "", text.strip(), flags=re.I)
        u = unescape_underscores(d)
        if u != d:
            return brace(u), _US_PLAIN + ("; bare DOI" if d != text.strip() else "")
        if d != text:
            return brace(d), "bare DOI"
        return None
    if lf == "eprint":
        a = S.arxiv_id(text)
        if a and a != text:
            return brace(a), "bare arXiv id"
        return None
    if text is not None and re.search(r"[^\x00-\x7f]", text):
        return brace(B.ascii(text, specials=False)), "ASCII escapes"
    return None


def _vote_type(entry, F, recs, res, preprint, fill=False):
    t = entry.type.lower()
    t_style = {"online": "misc", "electronic": "misc", "www": "misc", "conference": "inproceedings"}.get(t, t)
    if t == "thesis":
        tv = strip_braces(F["type"].text).lower() if "type" in F else ""
        t_style = "mastersthesis" if re.search(r"master|bachelor|diplom", tv) else "phdthesis"
    if preprint:
        final = "misc" if t_style in ("misc", "article", "unpublished") else t_style
    else:
        score = {} if fill else {t_style: WEIGHT["file"]}
        for r in recs:
            if r.get("type"):
                score[r["type"]] = score.get(r["type"], 0) + WEIGHT[r["source"]]
        final = max(score, key=score.get) if score else t_style
        if not fill and final != t_style and score[final] < 2 * WEIGHT["file"]:
            final = t_style
    if fill:
        res["type_row"] = dict(orig=final, prop=final, kind="same", reason="")
        return final
    kind = "same" if final == t else ("style" if final == t_style else "changed")
    res["type_row"] = dict(orig=entry.type, prop=final, kind=kind,
                           reason={"same": "", "style": f"@{t} is not defined in alphaurl",
                                   "changed": "sources agree on a different entry type"}[kind])
    return final


# ------------------------------------------------------------------ cleanup

def _cleanup(entry, F, rows, final_type, house, report, res):
    handled = {r["orig_name"].lower() for r in rows if r.get("orig_name")}
    out = list(rows)
    doi_final = next((r["prop"] for r in rows if r["out"] == "doi" and r["prop"]), None)
    eprint_final = next((r["prop"] for r in rows if r["out"] == "eprint" and r["prop"]), None)
    for f in entry.fields:
        k = f.key
        if k in handled:
            continue
        handled.add(k)
        row = dict(field=k, out=k, orig_name=f.name, orig=f.raw, prop=f.raw,
                   kind="same", conf=None, reason="", groups=[])
        if k in JUNK or k.startswith(JUNK_PREFIX):
            if k in ("arxivid", "arxiv") and not eprint_final and S.arxiv_id(f.text):
                row.update(out="eprint", prop=brace(S.arxiv_id(f.text)), kind="renamed",
                           reason="alphaurl reads arXiv ids from eprint")
            else:
                row.update(prop=None, kind="removed",
                           reason="not used by alphaurl" if k not in ("archiveprefix", "primaryclass",
                                                                      "eprinttype", "eprintclass")
                           else "alphaurl only reads eprint")
        elif k in TYPOS:
            right = TYPOS[k]
            if right in F:
                row.update(kind="disputed", reason=f"misspelled '{right}', which also exists: ignored by BibTeX")
            else:
                v = f.raw
                if k == "editors" and "," in f.text and " and " not in f.text:
                    v = brace(" and ".join(x.strip() for x in f.text.split(",")))
                row.update(out=right, prop=v, kind="renamed",
                           reason=f"misspelled field name; BibTeX silently ignores '{f.name}'")
        elif k == "url":
            u = f.text
            hide = None
            if doi_final:
                hide = "a DOI is present"
            elif any(p.search(u) for p in house.hide_urls):
                hide = "archived source preferred over this page (hide_urls)"
            elif S.doi_of_url(u):
                hide = "the URL is a DOI link"
            elif eprint_final and S.arxiv_id(u) and S.arxiv_id(u) == S.arxiv_id(_inner(eprint_final)):
                hide = "the URL is the arXiv page of the eprint"
            if hide:
                row.update(out="urlHidden", kind="renamed", reason=hide)
            if unescape_underscores(u) != u:
                row["prop"] = brace(unescape_underscores(u))
                if row["kind"] == "same":
                    row.update(kind="style", reason=_US_PLAIN)
                else:
                    row["reason"] += "; " + _US_PLAIN
        elif k == "institution" and final_type in ("phdthesis", "mastersthesis") and "school" not in F:
            row.update(out="school", kind="renamed", reason="theses take 'school' in alphaurl")
        elif k == "month":
            row.update(out="monthHidden", kind="renamed", reason="month entries are hidden by house rule")
        elif k in ("journal", "booktitle") and final_type in ("misc", "phdthesis", "mastersthesis", "book"):
            if re.search(r"arxiv|corr|preprint", f.text, re.I):
                row.update(prop=None, kind="removed", reason="preprint: the eprint field carries this")
        elif k == "volume" and final_type == "misc" and re.search(r"abs/", f.text):
            row.update(prop=None, kind="removed", reason="CoRR volume; the eprint field carries this")
        elif k == "publisher" and final_type == "misc" and norm_text(f.text) == "arxiv":
            row.update(prop=None, kind="removed", reason="preprint: the eprint field carries this")
        elif k not in KNOWN and not k.endswith("hidden"):
            row.update(kind="same", reason="unknown to alphaurl (ignored by BibTeX); kept")
        if row["prop"] is not None and row["prop"] == f.raw and re.search(r"[^\x00-\x7f]", f.text) \
                and k not in ("url", "doi", "eprint"):
            row.update(prop=brace(B.ascii(f.text, specials=False)), kind="style", reason="ASCII escapes")
        out.append(row)
    # field names are written in lower case; silently (visible in the BibTeX diff)
    for r in out:
        if r["out"] and r["out"].lower() == (r["orig_name"] or "").lower() and r["out"] not in ("urlHidden", "monthHidden"):
            r["out"] = r["out"].lower()
    # a journal/booktitle in the file under the wrong name for the final type
    for r in out:
        if r["field"] == "venue" and r["orig_name"] and r["orig_name"].lower() != r["out"]:
            if r["kind"] == "same":
                r["kind"] = "style"
                r["reason"] = f"{r['orig_name']} \u2192 {r['out']} for @{final_type}"
    return out


def _order(fields):
    from .bibparse import ORDER
    pos = {k: i for i, k in enumerate(ORDER)}
    tail = {"urlhidden": 900, "monthhidden": 901}
    return sorted(fields, key=lambda nv: (tail.get(nv[0].lower(), pos.get(nv[0].lower(), 500))))


RANK = {"same": 0, "style": 1, "renamed": 2, "removed": 2, "available": 0, "added": 3,
        "changed": 4, "disputed": 5}


def underscore_mode(rows, mode):
    """Spell the underscores in DOI and URL rows as the file wants them
    (`underscores` setting of the collection), and say so where that changes
    the file's value. The UI does the same when the setting is switched."""
    why = UNDERSCORE_WHY[mode]
    for r in rows:
        if r["out"].lower() not in UNDERSCORE_FIELDS or r["prop"] is None:
            continue
        parts = [p for p in (r.get("reason") or "").split("; ") if p and p not in UNDERSCORE_WHY.values()]
        r["prop"] = underscores(r["prop"], mode)
        orig = r.get("orig")
        if orig is not None and r["prop"] == orig:
            if r["kind"] == "style" and not parts:
                r["kind"], parts = "same", ["agrees"]
        elif orig is not None and underscores(orig, mode) != orig:
            if r["kind"] == "same":
                r["kind"], parts = "style", []
            parts.append(why)
        r["reason"] = "; ".join(parts)
    return rows


def _status(rows, res):
    if any(q for q in res["questions"] if not q.get("auto")):
        return "question"
    worst = max([RANK[r["kind"]] for r in rows] + [RANK.get(res["type_row"]["kind"], 0)])
    if res["key_base"] != res["key"] and worst < 2:
        worst = 2
    return {0: "same", 1: "style", 2: "style", 3: "added", 4: "changed", 5: "disputed"}[min(worst, 5)]
