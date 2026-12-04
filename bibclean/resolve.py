"""
resolve.py -- from "something that names a paper" to a stub entry.

    stubs(text) -> [Stub]         one per line of text (or per BibTeX entry)

Accepted, one per line:

    arXiv ids and URLs            2301.01234, arXiv:1805.04154v2, arxiv.org/abs/...
    DOIs and DOI URLs             10.4230/LIPIcs.ESA.2018.63, https://doi.org/...,
                                  dl.acm.org/doi/10.1145/..., link.springer.com/...
    dblp record URLs              https://dblp.org/rec/conf/esa/MunroW18
    Semantic Scholar URLs         semanticscholar.org/paper/<40 hex>, CorpusId:123
    other publisher pages         anything with Google-Scholar citation_* meta tags
                                  (LIPIcs, SIAM, OpenReview, ...)
    a title                       anything else with at least two words;
                                  searched on dblp and Crossref
    BibTeX                        pasted entries are taken as they are

A stub is a minimal entry (a DOI, an arXiv id, or title/author/year from a
page). merge.analyze(..., fill=True) turns it into a full entry from the
usual sources; nothing is taken from the page that a curated source has.

Publisher pages are fetched
with a browser-like User-Agent (curl_cffi is used when installed, which gets
past some bot protection); the metadata services go through sources.get().
"""

import html
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from . import bibparse as P
from . import sources as S

BROWSER_UA = "Mozilla/5.0 (X11; Linux x86_64; rv:131.0) Gecko/20100101 Firefox/131.0"
ARXIV_FULL = re.compile(r"(?:arxiv:)?(\d{4}\.\d{4,5}|[a-z\-]+(?:\.[A-Z]{2})?/\d{7})(v\d+)?", re.I)
S2_RE = re.compile(r"semanticscholar\.org/(?:paper/)?(?:[^/?#]+/)?([0-9a-f]{40})|(CorpusId:\d+)", re.I)
DOI_RE = re.compile(r"10\.\d{4,9}/[^\s?#\"<>]+")
DBLP_RE = re.compile(r"dblp\.(?:org|uni-trier\.de|dagstuhl\.de)/rec/((?:conf|journals|books|phd|series|reference|tr)/[^\s?#]+)")


@dataclass
class Stub:
    arg: str                       # what the user wrote
    fields: list = field(default_factory=list)   # [(name, plain value)]
    how: str = ""                  # how it was understood, for the UI
    error: str = ""                # non-empty: nothing usable
    raw: str = ""                  # pasted BibTeX: the entry text as is
    type: str = "misc"

    @property
    def ok(self):
        return not self.error

    def text(self, key):
        """The stub as BibTeX."""
        if self.raw:
            return self.raw
        return P.format_entry(self.type, key, [(k, P.brace(v)) for k, v in self.fields])


# ------------------------------------------------------------------ fetching

def fetch_page(url, timeout=40):
    """A publisher page as text, or None. Not cached: pages change, and one
    request per added paper is cheap."""
    try:
        from curl_cffi import requests as cffi
        r = cffi.get(url, impersonate="chrome", timeout=timeout)
        return r.text if r.status_code == 200 else None
    except ImportError:
        pass
    except Exception:
        return None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA, "Accept": "text/html,*/*"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read(3_000_000).decode("utf-8", "replace")
    except Exception:
        return None


def meta_tags(page, name):
    out = []
    for m in re.finditer(r"<meta\s+([^>]*)>", page, re.I):
        a = m.group(1)
        if re.search(rf'(?:name|property)\s*=\s*["\']{re.escape(name)}["\']', a, re.I):
            c = re.search(r'content\s*=\s*"([^"]*)"|content\s*=\s*\'([^\']*)\'', a, re.I)
            if c:
                out.append(html.unescape(c.group(1) if c.group(1) is not None else c.group(2)).strip())
    return out


# ------------------------------------------------------------------ one line

def clean_doi(d):
    d = re.sub(r"\{\\_\}|\\_", "_", urllib.parse.unquote(d)).strip().rstrip(".,;)")   # \_ copied from a .bib
    d = re.sub(r"\.pdf$|/pdf$|/full$|/abstract$|/epdf$", "", d, flags=re.I)
    return d


def _doi_stub(arg, doi, how):
    if S.is_arxiv_doi(doi):
        return Stub(arg, [("eprint", S.arxiv_id(doi))], "arXiv DOI")
    return Stub(arg, [("doi", doi)], how)


def _from_names(arg, title, authors, year, url, how):
    f = [("title", title)]
    if authors:
        f.append(("author", " and ".join(authors)))
    if year:
        f.append(("year", year))
    if url:
        f.append(("url", url))
    return Stub(arg, f, how)


def _from_dblp(arg, rec_id):
    uri = "https://dblp.org/rec/" + re.sub(r"\.(html|bib|xml|rdf|nt)$", "", rec_id)
    r = S.dblp_record(uri)
    if not r:
        return Stub(arg, error="dblp has no such record (or its SPARQL endpoint did not answer)")
    if r.get("arxiv"):
        return Stub(arg, [("eprint", r["arxiv"])], "dblp CoRR record")
    if r.get("doi"):
        return _doi_stub(arg, r["doi"], "DOI from the dblp record")
    return _from_names(arg, r["title"], [a.get("name", "") for a in r["authors"]], r.get("year"),
                       None, "dblp record without DOI")


def _from_s2(arg, pid):
    r = S.s2_paper(pid)
    if not r:
        return Stub(arg, error="Semantic Scholar did not answer (rate limit?); try the DOI or arXiv id")
    if r.get("doi") and not S.is_arxiv_doi(r["doi"]):
        return _doi_stub(arg, r["doi"], "DOI from Semantic Scholar")
    if r.get("arxiv"):
        return Stub(arg, [("eprint", r["arxiv"])], "arXiv id from Semantic Scholar")
    return _from_names(arg, r["title"], [a.get("name", "") for a in r["authors"]], r.get("year"),
                       None, "Semantic Scholar record without DOI")


def _from_page(arg, url):
    page = fetch_page(url)
    if page is None:
        return Stub(arg, error="could not fetch the page (blocked?); try the DOI instead")
    doi = meta_tags(page, "citation_doi") or meta_tags(page, "dc.identifier.doi") \
        or [d for d in meta_tags(page, "dc.identifier") if DOI_RE.fullmatch(d.replace("doi:", ""))]
    if doi:
        return _doi_stub(arg, clean_doi(doi[0].replace("doi:", "")), "DOI from the page's meta tags")
    arx = meta_tags(page, "citation_arxiv_id")
    if arx:
        return Stub(arg, [("eprint", S.arxiv_id(arx[0]) or arx[0])], "arXiv id from the page's meta tags")
    title = meta_tags(page, "citation_title")
    if not title:
        return Stub(arg, error="no citation metadata on this page; try the DOI, or the title")
    date = meta_tags(page, "citation_publication_date") or meta_tags(page, "citation_date") \
        or meta_tags(page, "citation_online_date")
    year = re.search(r"\d{4}", date[0]).group() if date and re.search(r"\d{4}", date[0]) else None
    return _from_names(arg, title[0], meta_tags(page, "citation_author"), year, url,
                       "title and authors from the page's meta tags")


def stub(arg):
    """One line -> Stub. Uses the network for everything but plain ids."""
    arg = arg.strip()
    low = arg.lower()
    if m := S2_RE.search(arg):
        return _from_s2(arg, m.group(1) or m.group(2))
    if m := DBLP_RE.search(arg):
        return _from_dblp(arg, m.group(1))
    if "arxiv.org" in low or ARXIV_FULL.fullmatch(arg):
        aid = S.arxiv_id(arg)
        if aid:
            return Stub(arg, [("eprint", aid)], "arXiv id")
    if m := DOI_RE.search(urllib.parse.unquote(arg)):
        doi = clean_doi(m.group())
        if S.is_arxiv_doi(doi):
            return _doi_stub(arg, doi, "")
        if S.doi_csl(doi) or S.dblp_uri_for_doi(doi):
            return _doi_stub(arg, doi, "DOI")
        if not low.startswith("http"):
            return Stub(arg, error=f"doi.org does not know {doi}")
    if low.startswith(("http://", "https://")):
        return _from_page(arg, arg)
    if low.startswith("www."):
        return _from_page(arg, "https://" + arg)
    if len(re.findall(r"[^\W\d_]+", arg)) >= 2:
        return Stub(arg, [("title", arg.strip(" .\"'“”"))], "taken as a title; searching dblp and Crossref")
    return Stub(arg, error="not a DOI, arXiv id, URL or title")


def stubs(text):
    """Several lines, or pasted BibTeX -> [Stub]."""
    if re.search(r"@\s*[A-Za-z]+\s*[{(]", text):
        out = []
        for c in P.parse(text):
            if isinstance(c, P.Entry):
                out.append(Stub(c.key, raw=c.raw, how="BibTeX", type=c.type))
            elif isinstance(c, P.Raw) and c.kind == "junk":
                out.append(Stub(c.raw.strip()[:60], error=f"BibTeX does not parse: {getattr(c, 'error', '')}"))
        return out
    seen, out = set(), []
    for line in text.splitlines():
        line = line.strip().strip(",;")
        if not line or line.startswith(("#", "%")) or line in seen:
            continue
        seen.add(line)
        try:
            out.append(stub(line))
        except Exception as e:                    # never lose the other lines
            out.append(Stub(line, error=f"{type(e).__name__}: {e}"))
    return out
