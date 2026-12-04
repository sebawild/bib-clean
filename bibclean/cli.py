"""
bibclean -- clean a .bib file for alphaurl, entry by entry, with a diff UI.

    bibclean.py refs.bib                 open refs.bib in the UI
    bibclean.py refs.bib more.bib        ... with more.bib joined in
    bibclean.py refs.bib --add 2301.01234 --add 10.4230/LIPIcs.ESA.2018.63
                                         ... and these papers added
    bibclean.py                          empty collection: add, paste or drop in the UI
    bibclean.py new.bib                  empty collection that is saved as new.bib

    bibclean.py add LINK...              no UI: print the entries for these papers
    bibclean.py add LINK... --to refs.bib     ... or append them to refs.bib

LINK is an arXiv id or URL, a DOI or DOI URL, a dblp / Semantic Scholar /
publisher page URL, or a title in quotes.

Save writes refs.bib itself; the file as it was when bibclean started is kept
as refs.bib.bak. --copy writes refs.clean.bib next to it instead and leaves
refs.bib alone. Citekeys are never renamed unless you ask for it.
Your decisions are remembered in refs.bibclean.json: a review continues
where you left it, and entries you decided on are not flagged again
(--recheck looks them up again). `add --to` only ever appends.

Lookups are cached in ~/.cache/bibclean. Settings: ~/.config/bibclean/config.json
(see README.md).
"""

import argparse
import pathlib
import sys

from . import bibparse as P
from . import config, dedupe, resolve
from . import merge as M
from . import sources as S


def _common(ap):
    ap.add_argument("--refresh", action="store_true", help="ignore cached lookups")
    ap.add_argument("--mailto", help="contact address sent to Crossref/OpenAlex (overrides the config)")


def _setup(a):
    S.REFRESH = a.refresh
    if a.mailto:
        S.MAILTO = a.mailto


# ------------------------------------------------------------------------ UI

def cmd_ui(argv):
    ap = argparse.ArgumentParser(prog="bibclean.py", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("bib", nargs="*", help="the file to clean; further files are joined in")
    ap.add_argument("--add", action="append", default=[], metavar="LINK",
                    help="add this paper (repeatable)")
    ap.add_argument("-o", "--out", help="where Save writes (default: the file itself, with a .bak copy)")
    ap.add_argument("--copy", action="store_true", default=None,
                    help="Save writes <name>.clean.bib next to the file and leaves the file alone")
    ap.add_argument("--in-place", action="store_true", help=argparse.SUPPRESS)   # the default now
    ap.add_argument("--recheck", action="store_true",
                    help="look up entries again that you reviewed before (default: they are left alone)")
    ap.add_argument("--no-resume", action="store_true",
                    help="do not continue the saved review of this file; start over")
    ap.add_argument("--port", type=int, help="default: 8765, or the next free one")
    ap.add_argument("--no-browser", action="store_true")
    _common(ap)
    a = ap.parse_args(argv)
    _setup(a)
    from . import server
    server.RECHECK, server.RESUME = a.recheck, not a.no_resume
    if a.bib:
        p = pathlib.Path(a.bib[0]).resolve()
        in_place = False if a.copy else True if a.in_place else config.get("in_place")
        if a.out:
            out = pathlib.Path(a.out).resolve()
        elif in_place or not p.exists():
            out = p
        else:
            out = p.with_name(p.stem + ".clean.bib")
        if p.exists():
            server.load(p.read_text(encoding="utf-8"), p.name, str(p), str(out))
        else:
            print(f"{p.name} does not exist yet: starting an empty collection, saved as {out}",
                  file=sys.stderr)
            server.load("", p.name, str(p), str(out), exists=False)
        for more in a.bib[1:]:
            q = pathlib.Path(more)
            r = server.join(q.read_text(encoding="utf-8"), q.name)
            print(f"joined {q.name}: {len(r['added'])} entries", file=sys.stderr)
    elif a.out:
        server.load("", pathlib.Path(a.out).name, None, str(pathlib.Path(a.out).resolve()))
    if a.add:
        r = server.add("\n".join(a.add))
        for x in r["report"]:
            print(f"{x['arg']}: {x['error'] or x['how']}", file=sys.stderr)
    server.serve_forever(a.port, browser=not a.no_browser)
    return 0


# ----------------------------------------------------------------- add, no UI

def free_key(base, taken):
    """base if free; else base + b, c, ... (the entry that has it is the 'a')."""
    if base.lower() not in taken:
        return base
    for c in "bcdefghijklmnopqrstuvwxyz":
        if (base + c).lower() not in taken:
            return base + c
    raise ValueError(f"no free key for {base}")


def cmd_add(argv):
    ap = argparse.ArgumentParser(prog="bibclean.py add",
                                 description="Look papers up and print their entries (or append them to a file).")
    ap.add_argument("link", nargs="+", help="arXiv id/URL, DOI, dblp/Semantic Scholar/publisher URL, or a title")
    ap.add_argument("--to", metavar="FILE.bib", help="append to this file instead of printing")
    ap.add_argument("--force", action="store_true", help="append even if the paper is already in the file")
    _common(ap)
    a = ap.parse_args(argv)
    _setup(a)
    house = config.house()
    target = pathlib.Path(a.to) if a.to else None
    old_text = target.read_text(encoding="utf-8") if target and target.exists() else ""
    old = [c for c in P.parse(old_text) if isinstance(c, P.Entry)]
    taken = {e.key.lower() for e in old}
    sigs = {i: dedupe.signature(e) for i, e in enumerate(old)}
    n_file, keys = len(old), {}
    out, failed = [], 0
    for st in resolve.stubs("\n".join(a.link)):
        if not st.ok:
            print(f"{st.arg}: {st.error}", file=sys.stderr)
            failed += 1
            continue
        e = next(c for c in P.parse(st.text("NEW")) if isinstance(c, P.Entry))
        fill = not st.raw
        res = M.analyze(e, house, fill=fill)
        prop = res["proposal"]
        tg = res["target"]
        if fill and not (tg.get("doi") or tg.get("uri") or tg.get("arxiv")):
            print(f"{st.arg}: not found ({'; '.join(res['notes']) or 'no unique match'})", file=sys.stderr)
            for q in res["questions"]:
                for o in q["options"][:-1]:
                    print(f"    candidate: {o['label']}", file=sys.stderr)
            failed += 1
            continue
        text = P.format_entry(prop["type"], "X", [tuple(f) for f in prop["fields"]])
        new = next(c for c in P.parse(text) if isinstance(c, P.Entry))
        n = len(sigs)
        twins = [g for g in dedupe.groups({**sigs, n: dedupe.signature(new)}) if n in g["members"]]
        if twins and not a.force:
            l = next(l for l in twins[0]["links"] if n in (l["a"], l["b"]))
            other = old[min(l["a"], l["b"])]
            where = f"{other.key} in {target.name}" if min(l["a"], l["b"]) < n_file else f"{keys[min(l['a'], l['b'])]} above"
            print(f"{st.arg}: skipped, {l['why']} as {where} (--force adds it anyway)", file=sys.stderr)
            continue
        key = free_key(prop["key"], taken)
        taken.add(key.lower())
        sigs[n] = dedupe.signature(new)
        keys[n] = key
        old.append(new)
        out.append(P.format_entry(prop["type"], key, [tuple(f) for f in prop["fields"]]))
        print(f"{st.arg}: {key}" + (f"  [{res['target']['how']}]" if res["target"].get("how") else ""),
              file=sys.stderr)
        for q in res["questions"]:
            if not q.get("auto"):
                print(f"  open question (default taken; use the UI to decide): {q['text']}", file=sys.stderr)
                for o in q["options"]:
                    print(f"    - {o['label']}", file=sys.stderr)
    if out and target:
        sep = "" if not old_text or old_text.endswith("\n\n") else "\n" if old_text.endswith("\n") else "\n\n"
        with open(target, "a", encoding="utf-8") as f:
            f.write(sep + "\n\n".join(out) + "\n")
        print(f"appended {len(out)} entr{'y' if len(out) == 1 else 'ies'} to {target}", file=sys.stderr)
    elif out:
        print("\n\n".join(out))
    return 1 if failed else 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "add":
        return cmd_add(argv[1:])
    return cmd_ui(argv)


if __name__ == "__main__":
    sys.exit(main())
