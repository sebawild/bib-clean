#!/usr/bin/env python3
"""Offline checks, no network:  python3 tests/test_offline.py [some.bib ...]

Files given on the command line are checked for a byte-exact parse/write
round trip and run through the duplicate finder."""
import os
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("BIBCLEAN_CONFIG", str(ROOT / "tests" / "no-such-config.json"))
os.environ["BIBCLEAN_CACHE"] = tempfile.mkdtemp(prefix="bibclean-test-cache-")   # backups go here, not into ~/.cache

from bibclean import bibparse as P          # noqa: E402
from bibclean import bibtex_safe as B       # noqa: E402
from bibclean import texutil as T           # noqa: E402
from bibclean import cli, config, dedupe, resolve, server, versions  # noqa: E402
from bibclean import merge as M             # noqa: E402

ok = True


def check(cond, msg):
    global ok
    ok &= bool(cond)
    print(("ok   " if cond else "FAIL ") + msg)


def entries(text):
    return [c for c in P.parse(text) if isinstance(c, P.Entry)]


# ---- parser, normalization, escaping ----------------------------------------
for fn in sys.argv[1:]:
    t = open(fn, encoding="utf-8").read()
    check(P.roundtrip_ok(t), f"{fn}: parse/write round-trips byte for byte")
    es = entries(t)
    g = dedupe.groups({i: dedupe.signature(e) for i, e in enumerate(es)})
    print(f"     {fn}: {len(es)} entries, {len(g)} duplicate group(s) before any lookup")
check(T.citekey(r"Gerth St\o{}lting Brodal and Leszek G\k{a}sieniec and Martin H{\"u}ttenberger", "2025")
      == "BrodalGasieniecHuettenberger2025", "citekey: \\o, \\k, umlaut -> ue")
check(T.citekey("Jan van Leeuwen and Ismaili Alaoui, Ziad", "2019") == "VanLeeuwenIsmailiAlaoui2019",
      "citekey: von part and multi-word surname")
check(T.norm_authors("Boldi,  P. and Vigna, S.") == T.norm_authors("Paolo Boldi and Sebastiano Vigna"),
      "authors: abbreviated == full")
check(T.norm_authors(r"P\u atra\textcommabelow scu, Mihai") == T.norm_authors("Mihai Patrascu"),
      "authors: P\\u atra\\textcommabelow scu decodes")
check(T.norm_text("Yaroslavskiy’s") == T.norm_text("Yaroslavskiy's"), "titles: apostrophes")
check(T.norm_text(r"Random Structures \& Algorithms") == T.norm_text("Random Structures and Algorithms"),
      "venues: & == and")
check(T.norm_text(r"Cycles in \(\mbox{O}(m)\) Time") == T.norm_text("Cycles in $O(m)$ Time"),
      "titles: MathJax == TeX math")
check(B.ascii("in $O(m)$ & Stølting") == r"in $O(m)$ \& St\o{}lting", "bibtex_safe.ascii keeps math")
check(B.protect("Eulerian Cycles in $O(m)$ Time") == "{Eulerian} Cycles in $O(m)$ Time",
      "bibtex_safe.protect skips math")
check(B.protect("Lazy B-Trees and Nearly-Optimal Mergesorts") == "Lazy {B}-Trees and Nearly-Optimal Mergesorts",
      "bibtex_safe.protect: hyphenated words part by part")

# ---- house style, config ----------------------------------------------------
_h0 = config.house()
check(T.norm_doi(r"10.1007/3-540-36136-7\_20") == T.norm_doi(r"https://doi.org/10.1007/3-540-36136-7{\_}20") == "10.1007/3-540-36136-7_20"
      and T.unescape_underscores(r"a\textunderscore{}b \textunderscore c") == "a_b _c",
      "DOIs: \\_, {\\_} and \\textunderscore are read as _ (lookups, duplicates)")
check(resolve.clean_doi(r"10.1007/978-3-540-24838-5\_14") == "10.1007/978-3-540-24838-5_14",
      "Add: a DOI copied from a .bib with \\_ works")
check(M._style_same_group("doi", r"{10.1/x\_y}", r"10.1/x\_y", None, [], _h0, "misc", []) == ("{10.1/x_y}", M.UNDERSCORE_WHY["plain"]),
      "DOIs are written with a plain _ (alphaurl prints them verbatim)")
_e = entries(r"@misc{u, title={Some page}, url={https://example.com/a\_b}}")[0]
_rows = []
_rows = M._cleanup(_e, {f.key: f for f in _e.fields}, _rows, "misc", _h0, [], {"notes": [], "questions": []})
_u = [r for r in _rows if r["out"] == "url"]
check(_u and _u[0]["prop"] == "{https://example.com/a_b}" and _u[0]["kind"] == "style", "URLs are written with a plain _")

h = config.house(["example\\.org"])
check(h.resolve("26th Annual European Symposium on Algorithms (ESA 2018)", "conf") == "conf/esa"
      and h.resolve("Algorithmica", "journal") == "journals/algorithmica", "house: venues resolve")
check(any(p.search("https://www.example.org/x") for p in h.hide_urls) and not config.house().hide_urls,
      "house: hide_urls come from the caller / config, none built in")

# ---- links -> stubs (the parts that need no network) ------------------------
s = resolve.stub("arXiv:1805.04154v3")
check(s.ok and s.fields == [("eprint", "1805.04154")], "resolve: arXiv id with prefix and version")
s = resolve.stub("https://arxiv.org/pdf/cs/0601001v2")
check(s.ok and s.fields == [("eprint", "cs/0601001")], "resolve: old-style arXiv URL")
s = resolve.stub("https://doi.org/10.48550/arXiv.2301.01234")
check(s.ok and s.fields == [("eprint", "2301.01234")], "resolve: arXiv DOI -> eprint")
s = resolve.stub("Nearly-optimal mergesorts")
check(s.ok and s.fields[0][0] == "title", "resolve: two words are a title")
check(not resolve.stub("xyz").ok, "resolve: a single word is refused")
check(resolve.clean_doi("10.1137/1.9781611977073.5.pdf") == "10.1137/1.9781611977073.5"
      and resolve.clean_doi("10.1145/3357713.3384256).") == "10.1145/3357713.3384256", "resolve: DOI clean-up")
page = '<meta name="citation_title" content="A &amp; B"><meta content="10.1/x" name="citation_doi">'
check(resolve.meta_tags(page, "citation_title") == ["A & B"] and resolve.meta_tags(page, "citation_doi") == ["10.1/x"],
      "resolve: meta tags in either attribute order")
st = resolve.stubs("@article{k, title={T}}\n@misc{broken, title={")
check(st[0].raw.startswith("@article{k") and not st[1].ok, "resolve: pasted BibTeX is taken as is; junk reported")

# ---- duplicates -------------------------------------------------------------
BIB = r"""@inproceedings{a, title={Nearly-Optimal Mergesorts: Fast Methods}, author={Munro, J. Ian and Wild, Sebastian}, year=2018}

@inproceedings{b, title={Nearly-optimal mergesorts: fast methods}, author={J. Ian Munro and Sebastian Wild},
  doi={10.4230/LIPIcs.ESA.2018.63}, year={2018}}

@misc{c, title={Nearly-Optimal Mergesorts: Fast Methods}, author={J. Ian Munro and S. Wild}, eprint={1805.04154v2}}

@article{d, title={Nearly-Optimal Mergesorts: Fast Methods}, author={Munro, J. I. and Wild, S.}, doi={10.9999/journal.1}, year={2020}}

@article{e, title={Something Else Entirely}, author={Other, A.}, year={2001}}

@article{f, title={Nearly-Optimal Mergesorts: Fast Methods}, author={Completely, Different}, year={2018}}
"""
es = entries(BIB)
sig = {i: dedupe.signature(e) for i, e in enumerate(es)}
check(sig[1]["doi"] == "10.4230/lipics.esa.2018.63" and sig[2]["arxiv"] == "1805.04154" and sig[2]["preprint"]
      and sig[0]["first"] == sig[1]["first"] == "munro", "dedupe: signatures (DOI lower case, arXiv id without version)")
g = dedupe.groups(sig)
kinds = {(l["a"], l["b"]): l["kind"] for l in g[0]["links"]}
check(len(g) == 1 and g[0]["members"] == [0, 1, 2, 3] and g[0]["kind"] == "title",
      "dedupe: one group by title + first author; other first author and other title stay out")
check(kinds[(0, 1)] == "version" or kinds[(0, 1)] == "title", "dedupe: entry without DOI vs. with DOI is not 'sure'")
check(kinds[(1, 3)] == "title" and "different DOIs" in next(l["why"] for l in g[0]["links"] if (l["a"], l["b"]) == (1, 3)),
      "dedupe: two DOIs with one title are flagged as conference/journal, never as identical")
check(kinds[(1, 2)] == "version", "dedupe: arXiv entry and published entry are versions")
sig2 = {k: dict(v) for k, v in sig.items()}
sig2[0]["doi"] = sig2[1]["doi"]
g2 = dedupe.groups(sig2, not_dup=[(1, 3), (0, 3), (2, 3)])
check({(l["a"], l["b"]): l["kind"] for l in g2[0]["links"]}[(0, 1)] == "id" and 3 not in g2[0]["members"],
      "dedupe: same DOI after lookup is an 'id' link; pairs declared different are left alone")

# ---- the collection: join, export, merge renames, save -----------------------
with tempfile.TemporaryDirectory() as d:
    d = pathlib.Path(d)
    f = d / "refs.bib"
    f.write_text(BIB)
    server.load(BIB, "refs.bib", str(f), str(f))
    r = server.join('@string{x = "Y"}\n@article{g, title={Joined}, journal=x}\n' + es[4].raw + "\n", "more.bib")
    info = server.info()
    check(r["added"] == [6, 7] and info["entries"][6]["origin"] == "more.bib" and info["entries"][7]["dup_of"] == 4,
          "collection: join appends, remembers the origin, spots exact copies")
    dec = {str(i): {"mode": "original"} for i in range(8)}
    dec["0"] = {"mode": "drop", "into": 1}
    dec["2"] = {"mode": "drop", "into": 1}
    dec["1"] = {"mode": "final", "entry": {"type": "inproceedings", "key": "MunroWild2018",
                                           "fields": [["title", "{T}"], ["note", "{from a}"]]}}
    dec["7"] = {"mode": "drop"}
    ex = server.export(dec)
    check(ex["renames"] == [["b", "MunroWild2018"], ["a", "MunroWild2018"], ["c", "MunroWild2018"]],
          "export: merged entries' keys are renamed to the surviving key")
    check("@misc{c," not in ex["bib"] and ex["bib"].startswith("@inproceedings{MunroWild2018,")
          and "\n\n\n" not in ex["bib"] and es[3].raw in ex["bib"] and ex["bib"].count("Something Else") == 1,
          "export: dropped entries leave no holes; untouched entries are verbatim")
    check(server.export(dec, sort=True)["bib"].startswith('@string{x = "Y"}'), "export: sorted output starts with the macros")
    ex = server.export(dec)                      # (a save always follows the export it writes)
    out = server.save(ex["bib"], ex["sed"])
    check(f.read_text() == ex["bib"] and pathlib.Path(out["backup"]).read_text() == BIB and (d / "refs.renames.sed").exists()
          and not (d / "refs.bib.bak").exists() and "session" in out and len(out["session"]["entries"]) == 5,
          "save: the opened file is written, its backup goes to the cache (not next to it), the saved file becomes the collection")
    check(out["map"] == {1: 0, 3: 1, 4: 2, 5: 3, 6: 4}, "save in place: old entry numbers map to the new ones")
    f.write_text(f.read_text() + "% edited elsewhere\n")
    try:
        server.save("x", "")
        check(False, "save in place: refuses when the file changed on disk")
    except ValueError:
        check(f.read_text().endswith("% edited elsewhere\n"), "save in place: refuses when the file changed on disk")
    server.load(f.read_text(), "refs.bib", str(f), str(f))
    ex2 = server.export({"0": {"mode": "original", "rekey": "Renamed2018"}, "1": {"mode": "original"}})
    out2 = server.save(ex2["bib"], ex2["sed"])
    check(ex2["bib"].startswith("@inproceedings{Renamed2018,") and ex2["renames"] == [["MunroWild2018", "Renamed2018"]]
          and "Renamed2018" in (d / "refs.renames.sed").read_text() and out2["backup"] == out["backup"],
          "rename without accepting: the key changes in the file and goes into renames.sed; one backup per run")
    server.load(BIB, "refs.bib", str(f), str(d / "other.bib"))
    server.save("@misc{k, title={T}}\n", "")
    check((d / "other.bib").exists() and "Renamed2018" in f.read_text(), "-o: writes there, the opened file is not touched")
    import shutil as _sh
    _w = _sh.which
    _sh.which = lambda name: None                 # bibtex not installed
    try:
        chk = server.export({"0": {"mode": "original"}})["check"]
    finally:
        _sh.which = _w
    check(chk["available"] is False and chk["errors"] == [] and chk["ok"],
          "no bibtex installed: the result is 'not checked', not an error (Save still works)")
    server.load("", "new.bib", None, str(d / "new.bib"))
    server.SESSION["n_new"] = 0
    server._append(resolve.stub("2301.01234").text("NEW1"), "added", new=True)
    ex = server.export({"0": {"mode": "original"}})
    check(ex["bib"].strip() == "", "export: a stub that was not looked up is never written")
# ---- versions (conference paper / full paper) --------------------------------
V = versions
check(V.title_score("Pivot Sampling in Dual-Pivot Quicksort",
                    "Analysis of Pivot Sampling in Dual-Pivot Quicksort: A Holistic Analysis of Yaroslavskiy's Partitioning Scheme") >= 0.9
      and V.title_score("Reducing path TSP to TSP", "Reducing Path {TSP} to {TSP}") == 1.0
      and V.title_score("Lazy Search Trees", "Nearly-Optimal Mergesorts") < 0.5,
      "versions: a title contained in the other counts as nearly the same")
PAGE = ("Abstract We study things. Introduction In this paper we do more. "
        "A preliminary version of this work appeared in the proceedings of the 28th Annual European Symposium "
        "on Algorithms (ESA, 2020). References 1. Doe, J.: An extended abstract on trees. In: SODA (2001). "
        "Download PDF version of the full version of this site.")
ss = V.sentences(PAGE)
check(len(ss) == 1 and ss[0].startswith("A preliminary version") and ss[0].endswith("(ESA, 2020)."),
      "versions: the note about an earlier version is found; reference lists and site boilerplate are not")
check(V.fits(ss[0], dict(venue_id="conf/esa", year="2020", title_sim=1.0), h)
      and not V.fits(ss[0], dict(venue_id="conf/esa", year="2019", title_sim=1.0), h)
      and not V.fits(ss[0], dict(venue_id="conf/soda", year="2021", title_sim=0.7), h),
      "versions: a note fits a candidate by venue and year, not another year of the same venue")
check(V.fits("extended version of our article at the AofA'14 conference", dict(venue_id=None, venue=None, year="2014", title_sim=0.95), h),
      "versions: two-digit years; year plus matching title is enough without a known venue")
check(V.RELATED.search("URN: x Related Versions https://arxiv.org/abs/1805.04154 (extended version) Subject Classification ACM").group(1)
      .startswith("https://arxiv.org"), "versions: Dagstuhl's Related Versions block")
check(V.role_of_type("Article") == "full" and V.role_of_type("inproceedings") == "conf" and V.role_of_type("misc") is None,
      "versions: roles from entry types")
LB = "@article{j, title={T},\n  year=2022\n}\n\n@inproceedings{c, title={T}, fullpaper = {j}}\n"
server.load(LB, "l.bib")
inf = server.info()["entries"]
check(inf[1]["links"] == [dict(role="full", key="j", idx=0)] and inf[0]["links"] == [],
      "versions: links recorded in the file are read back")
ex = server.export({"0": {"mode": "original", "extra": {"conferencepaper": "c"}},
                    "1": {"mode": "original", "extra": {"fullpaper": "j"}}})
check("@article{j, title={T},\n  year=2022,\n  conferencepaper = {c}\n}" in ex["bib"]
      and "@inproceedings{c, title={T}, fullpaper = {j}}" in ex["bib"],
      "versions: a link is appended to an entry kept as original; an unchanged one stays verbatim")
ex = server.export({"0": {"mode": "original"}, "1": {"mode": "original", "extra": {"fullpaper": None}}})
check("fullpaper" not in ex["bib"], "versions: unlinking removes the field")

# ---- memory: <name>.bibclean.json ---------------------------------------------
with tempfile.TemporaryDirectory() as d:
    d = pathlib.Path(d)
    f = d / "m.bib"
    MB = "@article{a, title={A}, year=2001}\n\n@article{b, title={B}, year=2002}\n\n@article{c, title={C}, year=2003}\n"
    f.write_text(MB)
    server.load(MB, "m.bib", str(f), str(f))
    server.join("@article{j, title={Joined}}\n", "more.bib")
    check(server.store_state({"entries": {"1": {"decision": "final"}}, "links": [], "notDup": []})
          and (d / "m.bibclean.json").exists(), "memory: the review in progress is written next to the file")
    inf = server.load(MB, "m.bib", str(f), str(f))
    check(len(inf["entries"]) == 4 and inf["entries"][3]["origin"] == "more.bib"
          and inf["resumed"]["state"]["entries"]["1"]["decision"] == "final",
          "memory: a restart continues the review, joined files included, same entry numbers")
    ex = server.export({"0": {"mode": "original", "explicit": True},
                        "1": {"mode": "final", "explicit": True, "entry": {"type": "article", "key": "B2002", "fields": [["title", "{B}"], ["year", "{2002}"]]}},
                        "2": {"mode": "original"}, "3": {"mode": "drop"}})
    out = server.save(ex["bib"], ex["sed"], not_dup=[[0, 2]])
    es2 = out["session"]["entries"]
    check([bool(e["reviewed"]) for e in es2] == [True, True, False] and es2[0]["reviewed"]["verdict"] == "kept"
          and es2[1]["reviewed"]["verdict"] == "accepted" and out["session"]["resumed"] is None,
          "memory: after saving, entries you decided on are reviewed; undecided ones are not; the session is closed")
    check(out["session"]["not_dup"] == [[0, 2]], "memory: 'different papers' survives the save, by content")
    f.write_text(f.read_text().replace("title={A}", "title={A, edited by hand}"))
    inf = server.load(f.read_text(), "m.bib", str(f), str(f))
    check([bool(e["reviewed"]) for e in inf["entries"]] == [False, True, False],
          "memory: an entry edited by hand is not 'reviewed' any more")
    server.store_state({"entries": {"2": {"decision": "drop"}}, "links": [], "notDup": []})
    f.write_text(f.read_text() + "% changed\n")
    inf = server.load(f.read_text(), "m.bib", str(f), str(f))
    check(inf["resumed"] is None and any("not continued" in n for n in inf["notes"]) and inf["entries"][1]["reviewed"],
          "memory: a review in progress is dropped when the file changed; reviewed entries stay")

# ---- underscores in DOIs / URLs: a setting of the file ---------------------------
with tempfile.TemporaryDirectory() as d:
    d = pathlib.Path(d)
    f = d / "u.bib"
    UB = ("@article{a,\n  title = {A},\n  doi = {10.1007/x\\_1}\n}\n\n"
          "@article{b,\n    title={B},  doi = \"10.1007/y\\_2\",\n    url = {https://ex.org/p\\_q}\n}\n")
    f.write_text(UB)
    inf = server.load(UB, "u.bib", str(f), str(f))
    check(inf["underscores"]["mode"] == "escaped" and inf["underscores"]["source"] == "file",
          "underscores: a file that writes \\_ throughout keeps \\_")
    ex = server.export({"0": {"mode": "original"}, "1": {"mode": "original"}})
    check(ex["bib"] == UB and ex["underscores"]["entries"] == 0, "underscores: ... and a save leaves it as it is")
    server.set_underscores("plain")
    ex = server.export({"0": {"mode": "original"}, "1": {"mode": "original"}})
    check(ex["bib"] == UB.replace("\\_", "_") and ex["underscores"]["entries"] == 2,
          "underscores: switched to _, every entry is re-spelled at the save, nothing else changes")
    server.save(ex["bib"], ex["sed"])
    inf = server.load(f.read_text(), "u.bib", str(f), str(f))
    check(inf["underscores"]["mode"] == "plain" and inf["underscores"]["source"] == "chosen",
          "underscores: the switch is remembered for the file")
    mixed = "@misc{m, doi={10.1/a\\_b}}\n\n@misc{n, doi={10.1/c_d}}\n"
    g = d / "m.bib"; g.write_text(mixed)
    inf = server.load(mixed, "m.bib", str(g), str(g))
    check(inf["underscores"]["source"] == "mixed" and inf["underscores"]["mode"] == "plain",
          "underscores: a file that mixes both gets the config's default (plain)")
rows = [dict(out="doi", orig="{10.1/a\\_b}", prop="{10.1/a_b}", kind="style", reason=M.UNDERSCORE_WHY["plain"]),
        dict(out="url", orig="{https://x.org/a_b}", prop="{https://x.org/a_b}", kind="same", reason=""),
        dict(out="doi", orig=None, prop="{10.1/n_m}", kind="added", reason="added from dblp")]
M.underscore_mode(rows, "escaped")
check([(r["prop"], r["kind"]) for r in rows] == [("{10.1/a\\_b}", "same"), ("{https://x.org/a\\_b}", "style"), ("{10.1/n\\_m}", "added")]
      and rows[1]["reason"] == M.UNDERSCORE_WHY["escaped"] and rows[2]["reason"] == "added from dblp",
      "underscores: rows follow the setting; only a re-spelled file value is a change")

check(cli.free_key("Wild2018", {"wild2018"}) == "Wild2018b" and cli.free_key("Wild2018", set()) == "Wild2018",
      "cli add: colliding key gets the next free letter")

sys.exit(0 if ok else 1)
