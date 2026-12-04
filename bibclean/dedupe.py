"""
dedupe.py -- which entries are the same paper?

    signature(entry)            what identifies an entry, from its own fields
    groups(sigs, not_dup=())    entries linked by a shared identifier or title

Three kinds of link, from sure to "have a look":

    id        same DOI, or same arXiv id with no conflicting DOI
    version   an arXiv version and a published version of one paper
    title     same title and first author, but nothing formal -- or two
              different DOIs (typically conference and journal version)

Nothing is merged here. Exact copies aside, removing or merging duplicates is
the user's decision in the UI: citing the arXiv version next to the published
one, or conference and journal version, can be deliberate.

Signatures can be refined after the lookup (the DOI that was found, the
eprint that was added); the UI sends those along and asks again.
"""

from . import merge as M
from .texutil import author_key, norm_doi, norm_text, split_authors

MIN_TITLE = 12        # normalized characters; shorter titles are not evidence


def signature(entry):
    """-> dict(doi, arxiv, title, first, year, preprint), all normalized."""
    F = {}
    for f in entry.fields:
        F.setdefault(f.key, f)
    doi, arx, pre = M.file_ids(F)
    title = norm_text(F["title"].text) if "title" in F else ""
    authors = split_authors(F["author"].text) if "author" in F else []
    first = author_key(authors[0])[0] if authors else ""
    year = "".join(c for c in (F["year"].text if "year" in F else "") if c.isdigit())[:4]
    return dict(doi=norm_doi(doi) if doi else None, arxiv=arx, title=title, first=first,
                year=year, preprint=bool(pre))


def _pair(a, b, shared):
    """Kind and wording of the link between two signatures sharing `shared`."""
    da, db = a.get("doi"), b.get("doi")
    if shared == "doi":
        return "id", "same DOI"
    if da and db and da != db:
        return "title", ("same arXiv id" if shared == "arxiv" else "same title") + \
            ", different DOIs (conference and journal version?)"
    if bool(a.get("preprint")) != bool(b.get("preprint")) or bool(da) != bool(db):
        if shared == "arxiv":
            return "version", "arXiv version and published version of the same paper"
        return "version", "same title and first author: preprint and published version?"
    if shared == "arxiv":
        return "id", "same arXiv id"
    return "title", "same title and first author"


def groups(sigs, not_dup=()):
    """sigs: {idx: signature}. not_dup: pairs (i, j) the user declared different.
    -> [dict(members=[idx...], links=[dict(a, b, kind, why)], kind)]
    with kind 'id' if every link is one, else the weakest kind present."""
    skip = {tuple(sorted(p)) for p in not_dup}
    links = {}

    def link(i, j, shared):
        k = (min(i, j), max(i, j))
        if i == j or k in skip or k in links:
            return
        kind, why = _pair(sigs[i], sigs[j], shared)
        links[k] = dict(a=k[0], b=k[1], kind=kind, why=why)

    for name in ("doi", "arxiv"):                 # the surer evidence first
        bucket = {}
        for i, s in sigs.items():
            if s.get(name):
                bucket.setdefault(s[name].lower(), []).append(i)
        for ids in bucket.values():
            for x in range(len(ids)):
                for y in range(x + 1, len(ids)):
                    link(ids[x], ids[y], name)
    bucket = {}
    for i, s in sigs.items():
        if len(s.get("title") or "") >= MIN_TITLE:
            bucket.setdefault(s["title"], []).append(i)
    for ids in bucket.values():
        for x in range(len(ids)):
            for y in range(x + 1, len(ids)):
                fa, fb = sigs[ids[x]].get("first"), sigs[ids[y]].get("first")
                if not fa or not fb or fa == fb:
                    link(ids[x], ids[y], "title")

    parent = {i: i for i in sigs}

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b in links:
        parent[find(a)] = find(b)
    out = {}
    for k, l in sorted(links.items()):
        g = out.setdefault(find(k[0]), dict(members=set(), links=[]))
        g["members"] |= set(k)
        g["links"].append(l)
    res = []
    for g in out.values():
        kinds = {l["kind"] for l in g["links"]}
        kind = "title" if "title" in kinds else "version" if "version" in kinds else "id"
        res.append(dict(members=sorted(g["members"]), links=g["links"], kind=kind))
    return sorted(res, key=lambda g: g["members"][0])
