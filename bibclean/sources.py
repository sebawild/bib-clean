"""
sources.py -- fetch bibliographic metadata, one normalized record per source.

Every fetcher returns plain dicts ("records") in one shape, so the merge step
never needs to know where a value came from beyond rec["source"]:

    source   dblp | crossref | datacite | openalex | s2 | arxiv
    url      human-facing link for the UI
    type     bibtex entry type guess
    title    plain text (may contain $...$ math)
    authors  [{"given", "family"} or {"name"}]
    year, venue, venue_id (dblp stream), volume, number, pages,
    publisher, series, doi, arxiv
    links    [{"arxiv"|"doi": id, "formal": bool, "via": str}]
    preprint True for arXiv/CoRR records

All HTTP goes through get(): cached on disk (default ~/.cache/bibclean),
throttled per host, never raises on HTTP errors (returns None instead).

dblp's own search API and .bib export sit behind a proof-of-work bot wall
since autumn 2026; its SPARQL endpoint does not, so dblp is read via SPARQL.
"""

import hashlib
import json
import os
import pathlib
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from . import config

MAILTO = config.get("mailto")        # contact for the services' polite pools
CACHE = pathlib.Path(config.get("cache") or pathlib.Path.home() / ".cache" / "bibclean")
REFRESH = False                      # set by --refresh: ignore cached responses

MIN_INTERVAL = {                     # seconds between requests, per host
    "export.arxiv.org": 3.0,         # arXiv API terms of use
    "api.semanticscholar.org": 1.1,
    "sparql.dblp.org": 0.2,
    "api.crossref.org": 0.1,
    "api.openalex.org": 0.15,
    "doi.org": 0.1,
    "api.datacite.org": 0.1,
}
_host_lock = {}
_host_last = {}
_glock = threading.Lock()
LOG = []                             # (time, method, url, status, cached)


def user_agent():
    return "bibclean/0.2" + (f" (mailto:{MAILTO})" if MAILTO else "")


def _throttle(host):
    with _glock:
        lock = _host_lock.setdefault(host, threading.Lock())
    with lock:
        wait = _host_last.get(host, 0) + MIN_INTERVAL.get(host, 0.2) - time.time()
        if wait > 0:
            time.sleep(wait)
        _host_last[host] = time.time()


def get(url, accept="application/json", data=None, timeout=30, as_json=True):
    """GET (or POST form data). Returns parsed JSON / text, or None."""
    body = urllib.parse.urlencode(data).encode() if data else None
    h = hashlib.sha1(f"{url}\n{accept}\n{body!r}".encode()).hexdigest()
    cf = CACHE / "http" / h[:2] / (h + ".json")
    if cf.exists() and not REFRESH:
        c = json.loads(cf.read_text(encoding="utf-8"))
        LOG.append((time.time(), "GET", url, c["status"], True))
        return _decode(c["body"], as_json) if c["status"] == 200 else None
    host = urllib.parse.urlparse(url).hostname
    status, text = None, None
    for attempt in range(3):
        _throttle(host)
        req = urllib.request.Request(url, data=body, headers={
            "Accept": accept, "User-Agent": user_agent()})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                status, text = r.status, r.read().decode("utf-8", "replace")
            if "Making sure you&#39;re not a bot" in text[:2000]:
                status = 403                 # Anubis wall: treat as refusal
            break
        except urllib.error.HTTPError as e:
            status = e.code
            if e.code == 429 and attempt < 2:
                time.sleep(3 * (attempt + 1))
                continue
            break
        except Exception as e:               # network trouble: do not cache
            LOG.append((time.time(), "GET", url, f"error {e}", False))
            return None
    LOG.append((time.time(), "GET", url, status, False))
    if status in (200, 404, 400, 410):       # cache definite answers only
        cf.parent.mkdir(parents=True, exist_ok=True)
        cf.write_text(json.dumps({"status": status, "body": text,
                                  "url": url, "t": time.time()}), encoding="utf-8")
    return _decode(text, as_json) if status == 200 else None


def _decode(text, as_json):
    if not as_json:
        return text
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return None


# ------------------------------------------------------------------- ids

ARXIV_NEW = re.compile(r"(\d{4}\.\d{4,5})(v\d+)?")
ARXIV_OLD = re.compile(r"([a-z\-]+(?:\.[A-Z]{2})?/\d{7})(v\d+)?")


def arxiv_id(s):
    """Extract a version-less arXiv id from an eprint / url / journal string."""
    if not s:
        return None
    m = ARXIV_NEW.search(s) or ARXIV_OLD.search(s)
    return m.group(1) if m else None


def is_arxiv_doi(doi):
    return (doi or "").lower().startswith("10.48550/arxiv.")


def doi_of_url(url):
    url = re.sub(r"\{\\_\}|\\_", "_", url or "")         # \_ as written in .bib files
    m = re.search(r"(?:doi\.org/|/doi/(?:abs/|full/|pdf/)?)(10\.\d{4,9}/[^\s?#]+)", url, re.I)
    return m.group(1).rstrip(".") if m else None


# ----------------------------------------------------------------- dblp

DBLP = "https://sparql.dblp.org/sparql"
PFX = ("PREFIX dblp: <https://dblp.org/rdf/schema#>\n"
       "PREFIX ql: <http://qlever.cs.uni-freiburg.de/builtin-functions/>\n")
TYPEMAP = {"Inproceedings": "inproceedings", "Article": "article",
           "Book": "book", "Incollection": "incollection",
           "Phdthesis": "phdthesis", "Mastersthesis": "mastersthesis",
           "Proceedings": "proceedings", "Misc": "misc"}


def sparql(q):
    d = get(DBLP, accept="application/sparql-results+json", data={"query": PFX + q})
    if not d:
        return None
    return [{k: v["value"] for k, v in b.items()} for b in d["results"]["bindings"]]


def _lit(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def dblp_uri_for_doi(doi):
    # dblp stores DOIs upper-cased as https://doi.org/... URIs
    rows = sparql(f"SELECT ?pub WHERE {{ ?pub dblp:doi <https://doi.org/{doi.upper()}> }}")
    return rows[0]["pub"] if rows else None


def dblp_record(uri):
    rows = sparql(f"SELECT ?p ?o WHERE {{ <{uri}> ?p ?o }}")
    if not rows:
        return None
    P = {}
    for r in rows:
        P.setdefault(r["p"].rsplit("#", 1)[-1].rsplit("/", 1)[-1], []).append(r["o"])
    sig = sparql(f"""SELECT ?ord ?name WHERE {{ <{uri}> dblp:hasSignature ?s .
        ?s dblp:signatureOrdinal ?ord ; dblp:signatureDblpName ?name .
        ?s a dblp:AuthorSignature }}""") or []
    sig.sort(key=lambda r: int(r["ord"]))
    one = lambda k: (P.get(k) or [None])[0]
    btype = (one("bibtexType") or "").rsplit("#", 1)[-1]
    streams = [s.split("/streams/", 1)[1] for s in P.get("publishedInStream", [])]
    main = next((s for s in streams if s.startswith(("conf/", "journals/"))), None)
    stitle = None
    if main:
        st = sparql(f"SELECT ?t WHERE {{ <https://dblp.org/streams/{main}> dblp:streamTitle ?t }}")
        stitle = st[0]["t"] if st else None
    rec = dict(source="dblp", url=uri.replace("/rec/", "/rec/") + ".html",
               type=TYPEMAP.get(btype, "misc"),
               title=re.sub(r"\.$", "", one("title") or ""),
               authors=[{"name": re.sub(r"\s+\d{4}$", "", r["name"])} for r in sig],
               year=one("yearOfPublication"), event_year=one("yearOfEvent"),
               venue=stitle or one("publishedIn"), venue_id=main,
               volume=one("publishedInJournalVolume"),
               number=one("publishedInJournalVolumeIssue"),
               pages=one("pagination"),
               doi=(one("doi") or "").replace("https://doi.org/", "") or None,
               links=[], preprint=main == "journals/corr")
    if rec["preprint"] and rec["volume"]:
        rec["arxiv"] = arxiv_id(rec["volume"])
        rec["volume"] = None
    part = one("publishedAsPartOf")
    if part:
        pr = sparql(f"SELECT ?p ?o WHERE {{ <{part}> ?p ?o }}") or []
        PP = {}
        for r in pr:
            PP.setdefault(r["p"].rsplit("#", 1)[-1], []).append(r["o"])
        rec["series"] = (PP.get("publishedInSeries") or [None])[0]
        sv = (PP.get("publishedInSeriesVolume") or [None])[0]
        if sv and rec["type"] == "inproceedings":
            rec["volume"] = sv
        rec["publisher"] = (PP.get("publishedBy") or [None])[0]
        rec["proceedings_title"] = (PP.get("title") or [None])[0]
    return rec


def dblp_by_doi(doi):
    uri = dblp_uri_for_doi(doi)
    return dblp_record(uri) if uri else None


STOP = set("""a an and the of for in on to with from by at is as or via over
under into new its their our are be we how why what when can using based
""".split())


def title_words(title, k=4):
    from .texutil import norm_text
    ws = [w for w in norm_text(title).split() if len(w) >= 3 and w not in STOP]
    ws = sorted(set(ws), key=lambda w: (-len(w), w))
    return ws[:k]


def dblp_search(title, limit=15):
    """Full-text title search. -> [{"uri", "title", "year"}]"""
    words = title_words(title, 5)
    for take in (len(words), 3, 2):
        if take < 1:
            break
        conds = " ".join(f'?text ql:contains-word "{w}" .' for w in words[:take])
        rows = sparql(f"""SELECT ?pub ?title ?year WHERE {{ ?pub dblp:title ?title ;
            dblp:yearOfPublication ?year . ?text ql:contains-entity ?title . {conds} }}
            LIMIT {limit}""")
        if rows:
            return [{"uri": r["pub"], "title": r["title"], "year": r["year"]} for r in rows]
        if rows is None:
            return None
    return []


def dblp_same_title(title):
    """Other dblp records with exactly the same title (e.g. the CoRR twin)."""
    t = title if title.endswith((".", "?", "!")) else title + "."
    rows = sparql(f"SELECT ?pub WHERE {{ ?pub dblp:title {_lit(t)} }}") or []
    return [r["pub"] for r in rows]


def dblp_coauthored(uri, limit=400):
    """Other dblp records that share authors with this one.
    -> [{"uri", "title", "year", "type", "venue_id", "doi", "shared", "authors"}]
    shared = number of authors in common; authors = how many the other record has."""
    rows = sparql(f"""SELECT ?pub ?title ?year ?type ?stream ?doi ?n ?k WHERE {{
      {{ SELECT ?pub (COUNT(DISTINCT ?a) AS ?n) WHERE {{ <{uri}> dblp:authoredBy ?a . ?pub dblp:authoredBy ?a . }} GROUP BY ?pub }}
      FILTER(?pub != <{uri}>)
      ?pub dblp:title ?title ; dblp:yearOfPublication ?year ; dblp:bibtexType ?type ; dblp:numberOfCreators ?k .
      OPTIONAL {{ ?pub dblp:publishedInStream ?stream }} OPTIONAL {{ ?pub dblp:doi ?doi }} }}
      ORDER BY DESC(?n) LIMIT {limit}""")
    if rows is None:
        return None
    out = {}
    for r in rows:
        e = out.setdefault(r["pub"], dict(
            uri=r["pub"], title=re.sub(r"\.$", "", r["title"]), year=r["year"],
            type=TYPEMAP.get(r["type"].rsplit("#", 1)[-1], "misc"), venue_id=None,
            doi=(r.get("doi") or "").replace("https://doi.org/", "") or None,
            shared=int(r["n"]), authors=int(r["k"])))
        st = (r.get("stream") or "").split("/streams/", 1)[-1]
        if st.startswith(("conf/", "journals/")) and not e["venue_id"]:
            e["venue_id"] = st
    return list(out.values())


# ------------------------------------------------- doi.org (Crossref / DataCite)

CSLTYPE = {"journal-article": "article", "paper-conference": "inproceedings",
           "proceedings-article": "inproceedings", "book": "book",
           "chapter": "incollection", "book-chapter": "incollection",
           "thesis": "phdthesis", "dissertation": "phdthesis",
           "posted-content": "misc", "report": "techreport",
           "article": "misc"}


def doi_csl(doi):
    m = get(f"https://doi.org/{urllib.parse.quote(doi, safe='/')}",
            accept="application/vnd.citationstyles.csl+json")
    if not isinstance(m, dict):
        return None
    src = "crossref" if (m.get("source") or "").lower() == "crossref" else "datacite"
    issued = (m.get("published-print") or m.get("issued") or {}).get("date-parts") or [[None]]
    title = m.get("title") or ""
    if isinstance(title, list):
        title = title[0] if title else ""
    cont = m.get("container-title") or ""
    if isinstance(cont, list):
        cont = cont[0] if cont else ""
    typ = CSLTYPE.get(m.get("type") or "", None)
    if src == "datacite" and not typ:
        typ = "inproceedings" if re.search(r"LIPIcs|Proceedings|Conference|Symposium", cont) else None
    rec = dict(source=src, url=f"https://doi.org/{doi}", type=typ,
               title=title,
               authors=[{"given": a.get("given", ""), "family": a.get("family", "")}
                        if a.get("family") else {"name": a.get("literal", "")}
                        for a in m.get("author", [])],
               year=str(issued[0][0]) if issued and issued[0] and issued[0][0] else None,
               venue=cont, volume=m.get("volume"), number=m.get("issue"),
               pages=m.get("page"), publisher=m.get("publisher"),
               doi=m.get("DOI") or doi, links=[], preprint=is_arxiv_doi(doi))
    if src == "datacite" and re.match(r"LIPIcs, Volume", cont or ""):
        rec["series"] = "LIPIcs"
    rel = m.get("relation") or {}
    for kind in ("has-preprint",):
        for r in rel.get(kind, []):
            if r.get("id-type") == "arxiv" or "arxiv" in (r.get("id") or "").lower():
                rec["links"].append({"arxiv": arxiv_id(r["id"]), "formal": True,
                                     "via": f"Crossref relation {kind}"})
            elif r.get("id-type") == "doi" and is_arxiv_doi(r.get("id")):
                rec["links"].append({"arxiv": arxiv_id(r["id"]), "formal": True,
                                     "via": f"Crossref relation {kind}"})
    for r in rel.get("is-preprint-of", []):
        if r.get("id-type") == "doi":
            rec["links"].append({"doi": r["id"], "formal": True,
                                 "via": "Crossref relation is-preprint-of"})
    if src == "datacite":
        rec["links"] += datacite_links(doi)
    if rec["preprint"]:
        rec["arxiv"] = arxiv_id(doi)
    return rec


def doi_bibtex(doi):
    """What doi2bib.org shows (it is a thin proxy for exactly this request)."""
    return get(f"https://doi.org/{urllib.parse.quote(doi, safe='/')}",
               accept="application/x-bibtex", as_json=False)


def datacite_links(doi):
    d = get(f"https://api.datacite.org/dois/{urllib.parse.quote(doi, safe='/')}")
    out = []
    try:
        rel = d["data"]["attributes"].get("relatedIdentifiers") or []
    except (TypeError, KeyError):
        return out
    for r in rel:
        if r.get("relationType") not in ("IsVersionOf", "HasVersion", "IsPreviousVersionOf",
                                         "IsNewVersionOf", "IsIdenticalTo", "IsVariantFormOf"):
            continue
        rid, rtype = r.get("relatedIdentifier", ""), r.get("relatedIdentifierType")
        via = f"DataCite {r['relationType']}"
        if rtype == "arXiv" or is_arxiv_doi(rid):
            out.append({"arxiv": arxiv_id(rid), "formal": True, "via": via})
        elif rtype == "DOI":
            out.append({"doi": rid, "formal": True, "via": via})
    return out


def crossref_search(title, author=None, rows=6):
    q = {"query.bibliographic": title, "rows": rows,
         "select": "DOI,title,author,issued,type,container-title"}
    if MAILTO:
        q["mailto"] = MAILTO
    if author:
        q["query.author"] = author
    d = get("https://api.crossref.org/works?" + urllib.parse.urlencode(q))
    out = []
    for it in ((d or {}).get("message") or {}).get("items", []):
        y = ((it.get("issued") or {}).get("date-parts") or [[None]])[0][0]
        out.append(dict(doi=it.get("DOI"), title=(it.get("title") or [""])[0],
                        year=str(y) if y else None, type=it.get("type"),
                        venue=(it.get("container-title") or [""])[0],
                        authors=[{"given": a.get("given", ""), "family": a.get("family", "")}
                                 for a in it.get("author", [])]))
    return out if d else None


# -------------------------------------------------------------- OpenAlex / S2

def openalex_by_doi(doi):
    d = get(f"https://api.openalex.org/works/doi:{urllib.parse.quote(doi, safe='/')}"
            + (f"?mailto={MAILTO}" if MAILTO else ""))
    if not isinstance(d, dict) or "id" not in d:
        return None
    loc = d.get("primary_location") or {}
    src = loc.get("source") or {}
    b = d.get("biblio") or {}
    pages = "--".join(x for x in (b.get("first_page"), b.get("last_page")) if x) or None
    return dict(source="openalex", url=d["id"], type=None,
                title=d.get("title") or "",
                authors=[{"name": (a.get("author") or {}).get("display_name", "")}
                         for a in d.get("authorships", [])],
                year=str(d["publication_year"]) if d.get("publication_year") else None,
                venue=src.get("display_name"), volume=b.get("volume"),
                number=b.get("issue"), pages=pages, doi=doi, links=[],
                preprint=False)


def s2_paper(pid):
    """pid: 'DOI:10...' or 'ARXIV:1805.04154'."""
    d = get(f"https://api.semanticscholar.org/graph/v1/paper/{urllib.parse.quote(pid, safe=':/')}"
            "?fields=title,year,authors,venue,externalIds,publicationTypes")
    if not isinstance(d, dict) or "title" not in d:
        return None
    ext = d.get("externalIds") or {}
    rec = dict(source="s2", url=f"https://www.semanticscholar.org/paper/{d.get('paperId')}",
               type=None, title=d.get("title") or "",
               authors=[{"name": a.get("name", "")} for a in d.get("authors", [])],
               year=str(d["year"]) if d.get("year") else None,
               venue=d.get("venue"), doi=ext.get("DOI"), arxiv=ext.get("ArXiv"),
               links=[], preprint=False, dblp=ext.get("DBLP"))
    if ext.get("ArXiv"):
        rec["links"].append({"arxiv": ext["ArXiv"], "formal": False,
                             "via": "Semantic Scholar merges both versions"})
    if ext.get("DOI") and not is_arxiv_doi(ext["DOI"]):
        rec["links"].append({"doi": ext["DOI"], "formal": False,
                             "via": "Semantic Scholar merges both versions"})
    return rec


# -------------------------------------------------------------------- arXiv

ATOM = {"a": "http://www.w3.org/2005/Atom", "x": "http://arxiv.org/schemas/atom"}


def arxiv_record(aid):
    xml = get(f"https://export.arxiv.org/api/query?id_list={aid}&max_results=1",
              accept="application/atom+xml", as_json=False)
    if not xml:
        return None
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return None
    e = root.find("a:entry", ATOM)
    if e is None or e.find("a:title", ATOM) is None:
        return None
    t = lambda p: (e.findtext(p, default="", namespaces=ATOM) or "").strip()
    rec = dict(source="arxiv", url=f"https://arxiv.org/abs/{aid}", type="misc",
               title=re.sub(r"\s+", " ", t("a:title")),
               authors=[{"name": re.sub(r"\s+", " ", a.findtext("a:name", "", ATOM).strip())}
                        for a in e.findall("a:author", ATOM)],
               year=t("a:published")[:4] or None, venue=None,
               arxiv=aid, doi=None, links=[], preprint=True,
               journal_ref=t("x:journal_ref") or None,
               comment=re.sub(r"\s+", " ", t("x:comment")) or None,
               primary_class=(e.find("x:primary_category", ATOM).get("term")
                              if e.find("x:primary_category", ATOM) is not None else None))
    if t("x:doi"):
        rec["links"].append({"doi": t("x:doi"), "formal": True,
                             "via": "arXiv record lists this DOI (set by the authors)"})
    return rec
