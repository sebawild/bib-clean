"""
versions.py -- the other published version of a paper.

In theoretical computer science a paper typically appears at a conference
and later, as the full version, in a journal. Both should be cited. This
module looks for the counterpart of an entry:

    find(doi, title, authors, typ, house, arxiv=None) -> dict(
        markers    = [dict(source, url, text)]
        candidates = [dict(doi, uri, title, year, type, venue, role,
                           evidence, why, score)],
        notes      = [str])

Roles (of the candidate, relative to the entry): 'conf' = conference paper,
'full' = full paper (journal), None = cannot tell.

Evidence, strongest first:

    stated    a sentence on the publisher's page or in the arXiv comment
              says so ("A preliminary version of this paper appeared at
              STOC 2020") AND it fits the candidate (venue or year)
    same      same authors and (near) identical title, the other kind of
              venue
    similar   overlapping authors and a similar title: have a look

No registry records the conference/journal relation (Crossref's relations
were empty for every pair tried in Dec 2026), so 'stated' rests on text.
Only 'stated' is called clear by the UI; everything is the user's decision.

Records in the bib file (lower-case field names, value = citekey):

    conferencepaper = {MunroWild2018}     on the journal entry
    fullpaper       = {MunroWild2021}     on the conference entry
    preprint        = {MunroWild2018a}    on either, for a separate preprint entry
"""

import hashlib
import json
import re
import time
from difflib import SequenceMatcher

from . import resolve
from . import sources as S
from .texutil import author_key, latex_to_unicode, norm_doi, norm_text, split_authors, strip_braces

ROLE_FIELD = {"conf": "conferencepaper", "full": "fullpaper", "pre": "preprint"}
FIELD_ROLE = {v: k for k, v in ROLE_FIELD.items()}
ROLE_LABEL = {"conf": "conference paper", "full": "full paper", "pre": "preprint"}

MARKER = re.compile(
    r"(preliminary|extended|conference|earlier|shorter|abridged|previous)\s+(version|abstract)s?\b"
    r"|(full|journal|extended|long|complete)\s+version\b"
    r"|appeared\s+in\s+(the\s+)?proc"
    r"|(was|were|been)\s+presented\s+at"
    r"|(extended|improved)\s+(and\s+\w+\s+)?version\s+of", re.I)
SELF = re.compile(r"\b(this|our|the present)\s+(paper|article|work|manuscript|research)\b|\bof our\b"
                  r"|^\W*an?\s+(preliminary|extended|earlier|conference|shorter|full)", re.I)
RELATED = re.compile(r"Related Versions?\s+(.{10,600}?)\s+(Subject Classification|Keywords|Acknowledg|Funding|Supplementary)")
BOILERPLATE = re.compile(r"cookie|javascript|subscribe|institutional|full version of this (site|page)|"
                         r"download|pdf version|mobile version|printable version", re.I)


def role_of_type(typ):
    t = (typ or "").lower()
    return {"article": "full", "inproceedings": "conf", "incollection": "conf",
            "conference": "conf"}.get(t)


# -------------------------------------------------------------------- markers

def _page_text(url):
    """Visible text of a publisher page; cached on disk for a month (success only)."""
    h = hashlib.sha1(url.encode()).hexdigest()
    cf = S.CACHE / "pages" / h[:2] / (h + ".json")
    if cf.exists() and not S.REFRESH:
        c = json.loads(cf.read_text(encoding="utf-8"))
        if time.time() - c["t"] < 30 * 86400:
            return c["text"]
    page = resolve.fetch_page(url)
    if page is None or len(page) < 5000:          # blocked, or a script-only shell
        return None
    page = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1>", " ", page)
    import html
    text = html.unescape(re.sub(r"<[^>]+>", " ", page))
    text = re.sub(r"\s+", " ", text)
    cf.parent.mkdir(parents=True, exist_ok=True)
    cf.write_text(json.dumps({"url": url, "t": time.time(), "text": text}), encoding="utf-8")
    return text


def sentences(text, limit=4):
    """Sentences that talk about another version."""
    out, seen = [], set()
    for m in MARKER.finditer(text or ""):
        a = max(text.rfind(". ", 0, m.start()), text.rfind("  ", 0, m.start()), m.start() - 300) + 1
        b = text.find(". ", m.end())
        b = min(b + 1 if b >= 0 else len(text), m.end() + 400)
        s = text[a:b].strip(" .")
        key = norm_text(s)[:80]
        if len(s) < 25 or key in seen or BOILERPLATE.search(s) or not SELF.search(s):
            continue                                # (reference lists also say "extended abstract")
        seen.add(key)
        out.append(s + ".")
        if len(out) >= limit:
            break
    return out


def markers(doi=None, arxiv=None):
    """-> ([dict(source, url, text)], [notes])"""
    out, notes = [], []
    if doi:
        url = f"https://doi.org/{doi}"
        text = _page_text(url)
        if text is None:
            notes.append("The publisher's page could not be read (blocked, or it needs a browser), "
                         "so a note about an earlier version there was not seen.")
        else:
            out += [dict(source="publisher page", url=url, text=s) for s in sentences(text)]
            m = RELATED.search(text)                # Dagstuhl (DROPS) lists them explicitly
            if m:
                out.append(dict(source="publisher page, Related Versions", url=url, text=m.group(1)))
    if arxiv:
        a = S.arxiv_record(arxiv)
        for field in ("comment", "journal_ref"):
            v = (a or {}).get(field)
            if v and (field == "journal_ref" or MARKER.search(v)):
                out.append(dict(source="arXiv " + field.replace("_", " "), url=f"https://arxiv.org/abs/{arxiv}", text=v))
    return out, notes


def fits(marker_text, cand, house):
    """Does a sentence about another version name this candidate? -> reason or None"""
    t = marker_text
    years = set(re.findall(r"\b(?:19|20)\d\d\b", t)) | {("19" if int(y) > 50 else "20") + y
                                                        for y in re.findall(r"['’](\d\d)\b", t)}
    vid = cand.get("venue_id")
    venue_hit = None
    if vid:
        if house.resolve(t, "conf") == vid or house.resolve(t, "journal") == vid:
            venue_hit = house.venue_name(vid) or vid
        else:
            acr = vid.rsplit("/", 1)[-1]
            if len(acr) >= 3 and re.search(rf"\b{re.escape(acr)}\b", t, re.I):
                venue_hit = acr.upper()
    if not venue_hit and cand.get("venue"):
        v = norm_text(re.sub(r"\b(19|20)\d\d\b", "", cand["venue"]))
        if len(v) >= 12 and v in norm_text(t):
            venue_hit = cand["venue"]
    year_hit = cand.get("year") in years or (cand.get("event_year") in years)
    if venue_hit and (year_hit or not years):
        return f"names {venue_hit}" + (f" {cand['year']}" if year_hit else "")
    if venue_hit:
        return None                                # right venue, another year: another paper
    if year_hit and cand.get("title_sim", 0) >= 0.9:
        return f"names {cand['year']}, and the title matches"
    return None


# ----------------------------------------------------------------- candidates

def _tokens(s):
    return [w for w in norm_text(s).split() if len(w) > 2 or w.isdigit()]


def title_score(a, b):
    """1.0 for identical titles; high when one title contains the other
    ("Pivot Sampling in ..." vs "Analysis of Pivot Sampling in ...: A Holistic ...")."""
    na, nb = norm_text(a), norm_text(b)
    if not na or not nb:
        return 0.0
    r = SequenceMatcher(None, na, nb).ratio()
    ta, tb = set(_tokens(a)), set(_tokens(b))
    short, long = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    contain = len(short & long) / len(short) if len(short) >= 3 else 0.0
    return max(r, 0.9 * contain)


def _surnames(authors):
    return [author_key(a)[0] for a in split_authors(authors or "") if author_key(a)[0] != "others"]


def find(doi, title, authors, typ, house, arxiv=None):
    title = latex_to_unicode(strip_braces(title or ""))
    mine = set(_surnames(authors))
    my_role = role_of_type(typ)
    notes, cands = [], {}

    def add(c, shared=None, n_other=None):
        key = norm_doi(c["doi"]) if c.get("doi") else c.get("uri")
        if not key or (doi and c.get("doi") and norm_doi(c["doi"]) == norm_doi(doi)):
            return
        if S.is_arxiv_doi(c.get("doi") or "") or c.get("venue_id") == "journals/corr":
            return                                  # preprints are the eprint field's business
        if c.get("doi") and c["doi"] == c["doi"].upper():
            c = dict(c, doi=c["doi"].lower())       # dblp shouts; the registrar's spelling comes with the lookup
        ts = title_score(title, c["title"])
        if shared is None:                          # Crossref: compare surnames
            theirs = set()
            for a in c.get("authors") or []:
                nm = norm_text(a.get("family") or a.get("name") or "")
                if nm:
                    theirs.add(nm.split()[-1])
            shared, n_other = len(mine & theirs), len(theirs)
        if (ts < 0.55 or shared < min(2, len(mine) or 1, n_other or 1)) and not c.get("named"):
            return
        e = cands.setdefault(key, dict(c, found=[]))
        e.update(title_sim=round(ts, 2), shared=shared, n_authors=n_other)
        for k in ("uri", "venue_id", "venue"):
            e[k] = e.get(k) or c.get(k)

    uri = S.dblp_uri_for_doi(doi) if doi else None
    if uri:
        for c in S.dblp_coauthored(uri) or []:
            add(dict(c, venue=house.venue_name(c["venue_id"]) if c.get("venue_id") else None),
                c["shared"], c["authors"])
            k = norm_doi(c["doi"]) if c.get("doi") else c["uri"]
            if k in cands:
                cands[k]["found"].append("dblp")
    else:
        notes.append("This paper is not on dblp (by DOI), so only Crossref was searched for the other version.")
    first = split_authors(authors or "")
    fa = latex_to_unicode(strip_braces(first[0].split(",")[0] if "," in first[0] else first[0].split()[-1])) if first else None
    for c in S.crossref_search(title, fa, rows=10) or []:
        typ_c = S.CSLTYPE.get(c.get("type") or "")
        add(dict(doi=c["doi"], uri=None, title=c["title"], year=c["year"], type=typ_c,
                 venue=c.get("venue"), venue_id=None, authors=c["authors"]))
        k = norm_doi(c["doi"])
        if k in cands:
            cands[k]["found"].append("Crossref")
            cands[k]["type"] = cands[k].get("type") or typ_c

    marks, mnotes = markers(doi, arxiv)
    notes += mnotes
    for m in marks:                                 # a DOI inside the note is the other version
        for d in resolve.DOI_RE.findall(m["text"]):
            d = resolve.clean_doi(d)
            if S.is_arxiv_doi(d) or (doi and norm_doi(d) == norm_doi(doi)):
                continue
            r = S.doi_csl(d)
            if r:
                add(dict(doi=d, uri=None, title=r["title"], year=r["year"], type=r["type"], venue=r.get("venue"),
                         venue_id=None, authors=r["authors"], named=m["source"]))
                if norm_doi(d) in cands:
                    cands[norm_doi(d)].update(named=m["source"], found=cands[norm_doi(d)]["found"] + ["doi.org"])
    out = []
    for c in cands.values():
        role = role_of_type(c.get("type"))
        if role == my_role:
            role = None                             # two journal papers, or two conference papers
        same_authors = c["shared"] == len(mine) == c["n_authors"]
        subset = c["shared"] == min(len(mine), c["n_authors"])
        said = next((f"{m['source']}: {r}" for m in marks for r in [fits(m["text"], c, house)] if r), None)
        if c.get("named"):
            ev, why = "stated", f"{c['named']} gives this DOI"
        elif said and (role or my_role is None):
            ev, why = "stated", said
        elif c["title_sim"] >= 0.9 and (same_authors or subset) and role:
            ev = "same"
            why = ("same authors" if same_authors else "authors of one are among the other's") + \
                  (", same title" if c["title_sim"] >= 0.97 else ", nearly the same title")
        elif c["title_sim"] >= 0.7 and (c["shared"] >= 2 or (subset and c["title_sim"] >= 0.8)):
            ev = "similar"
            why = f"{c['shared']} author(s) in common, title {int(100 * c['title_sim'])}% similar"
        else:
            continue
        if ev == "similar" and role is None:
            continue                                # same kind of venue and only similar: other work
        score = {"stated": 3, "same": 2, "similar": 1}[ev] + c["title_sim"]
        out.append(dict(doi=c.get("doi"), uri=c.get("uri"), title=c["title"], year=c.get("year"),
                        type=c.get("type"), venue=c.get("venue"), role=role, evidence=ev, why=why,
                        score=round(score, 2), found=sorted(set(c["found"]))))
    out.sort(key=lambda c: -c["score"])
    # the entry is a conference paper: the note is on the journal version's page
    if my_role == "conf" and not any(c["evidence"] == "stated" for c in out):
        me = dict(venue_id=None, venue=None, year=None, title_sim=1.0)
        r = S.dblp_record(uri) if uri else None
        if r:
            me.update(venue_id=r.get("venue_id"), venue=r.get("venue"), year=r.get("year"),
                      event_year=r.get("event_year"))
        for c in [c for c in out if c["role"] == "full" and c["doi"]][:3]:
            ms, _ = markers(c["doi"])
            for m in ms:
                r2 = fits(m["text"], me, house)
                if r2:
                    c.update(evidence="stated", why=f"its {m['source']} {r2}", score=3 + c["score"] % 1)
                    marks.append(dict(m, source=f"{m['source']} of {c['doi']}"))
                    break
        out.sort(key=lambda c: -c["score"])
    telling = [m for m in marks if re.sub(r"https?://arxiv\.org/\S+|\([^)]*\)", "", m["text"]).strip()
               and not m["source"].startswith("arXiv journal")]
    if telling and not any(c["evidence"] == "stated" for c in out):
        notes.append("Another version is mentioned (see the quote), but no record that fits it was found. "
                     "Add it by hand (+), then link the two.")
    return dict(markers=marks, candidates=out[:8], notes=notes)
