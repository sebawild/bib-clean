"""
server.py -- the local web UI: one collection of entries, cleaned entry by entry.

The collection starts from a .bib file (or empty) and grows by joining further
files and by adding papers from links. The browser holds the decisions; the
server holds the entries, runs the lookups and writes the result.

Binds to 127.0.0.1 only. Standard library only.

Used as a library by other tools that keep bibliographic data elsewhere
(the entries are generated from their data, and Save writes back into it):

    from bibclean import server
    server.load(text, name, path)        # the collection
    server.SAVE_HOOK = fn                # fn(bib, sed) -> [messages]
    server.SESSION["save_label"] = "..." # label of the save button
    server.SESSION["embedded"] = True    # no Add / Join in the UI
    server.serve_forever(port)
"""

import datetime
import errno
import hashlib
import json
import os
import pathlib
import re
import sys
import threading
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import bibparse as P
from . import config, dedupe, resolve, versions
from . import merge as M
from . import sources as S
from . import texcheck as T
from .texutil import citekey, underscore_counts, underscores

HERE = pathlib.Path(__file__).resolve().parent
HOUSE = None                         # set by house(); reloadable from the UI
HIDE_URLS = []                       # extra hide_urls of the embedding tool
LOCK = threading.Lock()
SAVE_HOOK = None                     # embedding tools: fn(bib, sed) -> [str]


def _fresh():
    return dict(name=None, path=None, out=None, chunks=[], entries=[], meta=[],
                results={}, notes=[], disk=None, n_new=0, loaded=False,
                save_label=None, embedded=False,
                extras=[], memory=None, resumed=None)


BACKED_UP = {}                       # file -> its backup from before the first save of this run
KEEP_BACKUPS = 20                    # per file, in <cache>/backups/
RECHECK = False                      # --recheck: look reviewed entries up again
RESUME = True                        # --no-resume: ignore a review in progress


# ------------------------------------------------------------------ memory
# <name>.bibclean.json next to a .bib file remembers, for that file:
#   reviewed  {fingerprint of an entry's text: {key, date, verdict, seen}}
#             entries the user decided on. They are not flagged again while
#             their text is unchanged. 'seen' is the fingerprint of what the
#             sources proposed then, so a later re-check can stay quiet
#             unless the sources say something new.
#   not_dup   [[fingerprint, fingerprint]]: pairs declared different papers
#   session   the review in progress (the browser's decisions, joined files
#             and added papers), valid while the file's text is unchanged

def fp(text):
    return hashlib.sha1(re.sub(r"\s+", " ", text).strip().encode()).hexdigest()[:16]


def sidecar(path):
    p = pathlib.Path(path)
    return p.with_name(p.stem + ".bibclean.json")


def _memory_for(path):
    """-> (file, dict) or (None, empty) when nothing is to be remembered."""
    empty = dict(version=1, reviewed={}, not_dup=[], session=None)
    if not path or SAVE_HOOK or SESSION.get("embedded") or not config.get("remember"):
        return None, empty
    f = sidecar(path)
    if pathlib.Path(path).is_dir():
        return None, empty
    if f.exists():
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            return f, {**empty, **d}
        except ValueError:
            print(f"note: {f} is not valid JSON; ignored", file=sys.stderr)
    return f, empty


def _write_memory(f, d):
    if f is None:
        return
    tmp = f.with_name(f.name + ".tmp")
    tmp.write_text(json.dumps(d, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, f)


def store_state(state):
    """The browser's decisions (None: forget them)."""
    m = SESSION.get("memory")
    if not m or m[0] is None:
        return False
    f, d = m
    with LOCK:
        if state is None:
            d["session"] = None
            SESSION["extras"] = []
        else:
            d["session"] = dict(source=fp(SESSION["disk"] or ""), saved=datetime.datetime.now().isoformat(timespec="seconds"),
                                extras=SESSION["extras"], n_new=SESSION["n_new"], state=state)
        _write_memory(f, d)
    return True


def _resumable(d):
    """The review in progress, if it belongs to the file as it is now."""
    s = d.get("session")
    if s and s.get("state") and s.get("source") == fp(SESSION["disk"] or ""):
        return dict(saved=s.get("saved"), state=s["state"])
    return None


def _proposal_fp(r):
    p = r.get("proposal") or {}
    return fp(json.dumps([p.get("type"), p.get("fields")], sort_keys=True))


SESSION = _fresh()


def house():
    global HOUSE
    if HOUSE is None:
        HOUSE = config.house(HIDE_URLS)
    return HOUSE


# ------------------------------------------------------------- the collection

def load(text, name=None, path=None, out=None, exists=True):
    """Start a collection from text. path: where it came from (None: pasted);
    out: where Save writes (None: download only); exists=False: path is a
    file that is still to be created."""
    keep = {k: SESSION[k] for k in ("save_label", "embedded")}
    with LOCK:
        SESSION.clear()
        SESSION.update(_fresh(), **keep)
        SESSION.update(name=name, path=path, out=out, disk=text if path and exists else None, loaded=True)
    _append(text, name or "pasted")
    SESSION["memory"] = _memory_for(path)
    _settle_underscores()
    s = SESSION["memory"][1].get("session")
    if s and RESUME and s.get("source") == fp(text if exists else ""):
        for x in s.get("extras") or []:          # same order, so the entry numbers are the same
            ids = _append(x["text"], x["origin"], new=x.get("new", False), record=True)
            if x.get("how") and ids:
                SESSION["meta"][ids[0]]["how"] = x["how"]
        SESSION["n_new"] = s.get("n_new", 0)
    elif s:
        SESSION["memory"][1]["session"] = None    # not continued: do not offer it to the browser either
        SESSION["notes"].append("The saved review of this file was not continued: " + (
            "--no-resume." if not RESUME else "the file has changed since. Entries you had decided on and saved are still remembered."))
    return info()


def _append(text, origin, new=False, record=False):
    """Parse text and add its chunks to the collection. -> indices of the new entries.
    record: remember it as part of the review in progress (joined / added)."""
    chunks = P.parse(text)
    if record:
        SESSION["extras"].append(dict(text=text, origin=origin, new=new))
    with LOCK:
        if SESSION["chunks"] and chunks:
            tail = "".join(c.raw for c in SESSION["chunks"][-2:])
            sep = "" if tail.endswith("\n\n") else "\n" if tail.endswith("\n") else "\n\n"
            if sep:
                SESSION["chunks"].append(P.Raw(sep, "text"))
        first = len(SESSION["entries"])
        for c in chunks:
            SESSION["chunks"].append(c)
            if isinstance(c, P.Entry):
                SESSION["entries"].append(c)
                SESSION["meta"].append(dict(origin=origin, new=new, sig=dedupe.signature(c)))
        return list(range(first, len(SESSION["entries"])))


def info():
    """Everything the UI needs to list the collection."""
    seen_raw, seen_key, out = {}, {}, []
    mem = (SESSION.get("memory") or (None, {}))
    reviewed = mem[1].get("reviewed") or {}
    by_fp = {}
    for i, e in enumerate(SESSION["entries"]):
        by_fp.setdefault(fp(e.raw), i)
    not_dup = [sorted([by_fp[a], by_fp[b]]) for a, b in mem[1].get("not_dup") or [] if a in by_fp and b in by_fp]
    by_key = {}
    for i, e in enumerate(SESSION["entries"]):
        by_key.setdefault(e.key, i)
    for i, e in enumerate(SESSION["entries"]):
        m = SESSION["meta"][i]
        links = []                                # conferencepaper / fullpaper / preprint = {key, key}
        for f in e.fields:
            if f.key in versions.FIELD_ROLE:
                for k in (x.strip() for x in f.text.split(",")):
                    if k:
                        links.append(dict(role=versions.FIELD_ROLE[f.key], key=k, idx=by_key.get(k)))
        norm = re.sub(r"\s+", " ", e.raw).strip().lower()
        dup = seen_raw.get(norm)
        same_key = seen_key.get(e.key)
        seen_raw.setdefault(norm, i)
        seen_key.setdefault(e.key, i)
        rv = reviewed.get(fp(e.raw)) if not m["new"] else None
        out.append(dict(idx=i, key=e.key, type=e.type, raw=e.raw, origin=m["origin"], reviewed=rv,
                        new=m["new"], how=m.get("how", ""), sig=m["sig"], links=links,
                        dup_of=dup, same_key_as=same_key if dup is None else None))
    chunks = SESSION["chunks"]
    junk = [dict(text=c.raw[:200], error=getattr(c, "error", ""))
            for c in chunks if isinstance(c, P.Raw) and c.kind == "junk"]
    n_strings = sum(1 for c in chunks if isinstance(c, P.Raw) and c.kind in ("string", "preamble"))
    return dict(loaded=SESSION["loaded"], name=SESSION["name"], path=SESSION["path"],
                entries=out, junk=junk, n_strings=n_strings, notes=SESSION["notes"],
                save=_save_info(), save_label=SESSION["save_label"], recheck=RECHECK,
                underscores=dict(SESSION.get("underscores") or {}, counts=underscore_counts(_us_values()),
                                 why=M.UNDERSCORE_WHY),
                memory=str(mem[0]) if mem[0] else None, not_dup=not_dup, resumed=_resumable(mem[1]),
                embedded=SESSION["embedded"], **_status())


def join(text, name):
    """Add a second file to the collection."""
    old = P.strings(SESSION["chunks"])
    ids = _append(text, name or "joined", record=True)
    clash = [k for k, v in P.strings(P.parse(text)).items() if k in old and old[k] != v]
    notes = []
    if clash:
        notes.append(f"{name} defines @string {', '.join(sorted(clash))} differently than the collection so far. "
                     f"In file order every entry sees the definition above it; with \"Sort entries\" all "
                     f"entries get the last one.")
    SESSION["notes"] += notes
    return dict(info(), added=ids, report=[dict(arg=name, how=f"{len(ids)} entries", idx=None, error="")]
                + [dict(arg=name, how="", idx=None, error=n) for n in notes])


def add(text):
    """Add papers from links / ids / titles / pasted BibTeX (resolve.py)."""
    report, ids = [], []
    for st in resolve.stubs(text):
        if not st.ok:
            report.append(dict(arg=st.arg, how="", idx=None, error=st.error))
            continue
        if st.raw:
            new = _append(st.raw, "added", record=True)
        else:
            with LOCK:
                SESSION["n_new"] += 1
                key = f"NEW{SESSION['n_new']}"
            new = _append(st.text(key), "added", new=True, record=True)
            SESSION["meta"][new[0]]["how"] = st.how
            SESSION["extras"][-1]["how"] = st.how
        ids += new
        report.append(dict(arg=st.arg, how=st.how, idx=new[0], error=""))
    SESSION["loaded"] = True
    return dict(info(), added=ids, report=report)


# ------------------------------------------------------------ underscores
# How _ is written in DOIs and URLs is a property of the file: styles that
# print them with \href / \url / \path (alphaurl, plainurl, natbib's) want a
# plain _, styles that print the DOI as text want \_. Decided, in this order:
# the user's switch (remembered in the sidecar), the file's own consistent
# spelling, the config's `underscores`.

def _us_values():
    return [f.text for e in SESSION["entries"] for f in e.fields if f.key in M.UNDERSCORE_FIELDS]


def _settle_underscores():
    counts = underscore_counts(_us_values())
    chosen = (SESSION.get("memory") or (None, {}))[1].get("underscores")
    if chosen in ("plain", "escaped"):
        mode, source = chosen, "chosen"
    elif counts["escaped"] and not counts["plain"]:
        mode, source = "escaped", "file"
    elif counts["plain"] and not counts["escaped"]:
        mode, source = "plain", "file"
    else:
        mode, source = config.get("underscores"), "mixed" if counts["plain"] and counts["escaped"] else "default"
    SESSION["underscores"] = dict(mode=mode, source=source, counts=counts)


def set_underscores(mode):
    if mode not in ("plain", "escaped"):
        raise ValueError(f"underscores: 'plain' or 'escaped', not {mode!r}")
    SESSION["underscores"].update(mode=mode, source="chosen")
    m = SESSION.get("memory")
    if m and m[0] is not None:
        m[1]["underscores"] = mode
        _write_memory(*m)
    return SESSION["underscores"]


def _apply_underscores(text, mode):
    """The entry text with the DOI / URL fields spelled as `mode` says; the
    rest of the text is left exactly as it is."""
    e = next((c for c in P.parse(text or "") if isinstance(c, P.Entry)), None)
    if e is None:
        return text
    for f in e.fields:
        if f.key in M.UNDERSCORE_FIELDS:
            new = underscores(f.raw, mode)
            if new != f.raw:
                text = re.sub(r"(\b" + re.escape(f.name) + r"\s*=\s*)" + re.escape(f.raw),
                              lambda m: m.group(1) + new, text, count=1)
    return text


def analyze(idx, choice=None):
    e = SESSION["entries"][idx]
    r = M.analyze(e, house(), choice=choice, idx=idx, fill=SESSION["meta"][idx]["new"],
                  underscores=SESSION.get("underscores", {}).get("mode", "plain"))
    r["proposal_fp"] = _proposal_fp(r)
    with LOCK:
        SESSION["results"][idx] = r
    return r


def duplicates(found=None, excluded=(), not_dup=()):
    """Duplicate groups. found: {idx: {doi, arxiv, preprint}} from the lookups,
    overriding what the entries themselves say."""
    sigs = {}
    gone = set(excluded)
    for i, m in enumerate(SESSION["meta"]):
        if i in gone:
            continue
        s = dict(m["sig"])
        f = (found or {}).get(str(i)) or (found or {}).get(i)
        if f:
            if f.get("doi"):
                s["doi"] = f["doi"].lower()
            if f.get("arxiv"):
                s["arxiv"] = S.arxiv_id(f["arxiv"]) or f["arxiv"]
            if "preprint" in f:
                s["preprint"] = bool(f["preprint"])
            if f.get("title"):
                from .texutil import norm_text
                s["title"] = norm_text(f["title"])
        sigs[i] = s
    return dedupe.groups(sigs, [tuple(p) for p in not_dup])


def _macros():
    return "\n".join(c.raw for c in SESSION["chunks"]
                     if isinstance(c, P.Raw) and c.kind in ("string", "preamble"))


def entry_text(d):
    return P.format_entry(d["type"], d["key"], [tuple(f) for f in d["fields"]])


def render(items):
    """items: {name: {type,key,fields} | {raw}} -> {name: texcheck result}"""
    out = {}
    for name, d in items.items():
        text = d["raw"] if "raw" in d else entry_text(d)
        out[name] = T.run(_macros() + "\n" + text)
        out[name]["bibtex"] = text
    return out


def export(decisions, sort=False):
    """decisions: {idx: {"mode": "original"|"final"|"drop", "entry": {...}, "into": idx}}

    'into' on a dropped entry: it was merged into that entry, so its key is
    renamed to the surviving one in the sed script."""
    texts, renames, final_key = {}, [], {}
    dec = {}
    for i, e in enumerate(SESSION["entries"]):
        d = decisions.get(str(i)) or decisions.get(i) or {"mode": "original"}
        if d["mode"] == "original" and SESSION["meta"][i]["new"]:
            d = {"mode": "drop"}                 # a stub is not an entry
        dec[i] = d
        if d["mode"] == "drop":
            texts[i] = None
        elif d["mode"] == "final":
            texts[i] = entry_text(d["entry"])
            final_key[i] = d["entry"]["key"]
            if d["entry"]["key"] != e.key and not SESSION["meta"][i]["new"]:
                renames.append((e.key, d["entry"]["key"]))
        else:
            texts[i] = _with_fields(e, d.get("extra") or {})
            final_key[i] = e.key
            nk = d.get("rekey")                  # renamed, but otherwise kept as it is
            if nk and nk != e.key and texts[i]:
                texts[i] = re.sub(r"^(\s*@\s*\w+\s*[{(]\s*)" + re.escape(e.key) + r"(\s*,)",
                                  lambda m: m.group(1) + nk + m.group(2), texts[i], count=1)
                final_key[i] = nk
                renames.append((e.key, nk))
    mode = SESSION.get("underscores", {}).get("mode", "plain")
    n_us = 0
    for i in texts:                                  # the setting is for the whole file
        if texts[i] is not None:
            new = _apply_underscores(texts[i], mode)
            if new != texts[i]:
                n_us += 1
                texts[i] = new
    for i, d in dec.items():
        into = d.get("into")
        if d["mode"] == "drop" and into is not None and int(into) in final_key:
            renames.append((SESSION["entries"][i].key, final_key[int(into)]))
    out, k = [], 0
    if not sort:
        dropped = False                  # swallow the blank lines a dropped entry leaves
        for c in SESSION["chunks"]:
            if isinstance(c, P.Entry):
                txt = texts[k]
                k += 1
                if txt is None:
                    dropped = True
                    continue
                out.append(txt)
            elif dropped and not c.raw.strip() and (not out or "".join(out[-2:]).endswith("\n\n")):
                continue
            else:
                out.append(c.raw)
            dropped = False
        bib = "".join(out)
        if bib and not bib.endswith("\n"):
            bib += "\n"
    else:
        head = [c.raw.strip() for c in SESSION["chunks"]
                if isinstance(c, P.Raw) and c.kind in ("preamble", "string", "comment")]
        keyed = []
        for i, e in enumerate(SESSION["entries"]):
            if texts[i] is not None:
                m = re.match(r"@\w+\s*[{(]\s*([^,\s]+)", texts[i])
                keyed.append(((m.group(1) if m else e.key).lower(), i, texts[i].strip()))
        keyed.sort()
        bib = "\n\n".join(head + [t for _, _, t in keyed]) + "\n"
    renames = _dedupe_renames(renames)
    sed = _sed(renames)
    SESSION["last_export"] = dict(bib=bib, texts=texts, explicit={i: bool(d.get("explicit")) for i, d in dec.items()},
                                  not_dup=[])
    chk = T.run(bib)
    return dict(bib=bib, renames=renames, sed=sed, underscores=dict(mode=mode, entries=n_us),
                check=dict(ok=chk["ok"], warnings=chk["warnings"], errors=chk["errors"],
                           n=len(chk["items"]), available=chk.get("available", True),
                           missing=chk.get("missing")))


def _with_fields(e, extra):
    """The entry's own text with fields set (value) or removed (None): how an
    entry that is otherwise kept as it is gets its links to other versions."""
    have = {f.key: f for f in e.fields}
    todo = {k: v for k, v in extra.items()
            if (v is None and k in have) or (v is not None and (k not in have or have[k].text != v))}
    if not todo:
        return e.raw
    if all(v is not None and k not in have for k, v in todo.items()):
        body = e.raw.rstrip()
        close, body = body[-1], body[:-1].rstrip().rstrip(",")
        m = re.search(r"\n([ \t]+)\S[^\n]*$", body)
        ind = m.group(1) if m else "  "
        return body + "".join(f",\n{ind}{k} = {{{v}}}" for k, v in todo.items()) + "\n" + close
    fields = [(f.name, f.raw) for f in e.fields if todo.get(f.key, "") is not None and f.key not in todo]
    fields += [(k, P.brace(v)) for k, v in todo.items() if v is not None]
    return P.format_entry(e.type, e.key, fields)


def _dedupe_renames(rn):
    seen, out = set(), []
    for a, b in rn:
        if (a, b) not in seen and a != b:
            seen.add((a, b))
            out.append([a, b])
    return out


def _sed(renames):
    """sed script for \\cite-like commands in .tex files."""
    if not renames:
        return ""
    targets = {}
    for a, b in renames:
        targets.setdefault(a, set()).add(b)
    lines = ["# bibclean key renames -- review, then:  sed -i -E -f renames.sed *.tex",
             "# Only keys inside \\cite...{...} braces are touched."]
    done = set()
    for a, b in renames:
        if len(targets[a]) > 1:
            if a not in done:
                lines.append(f"# AMBIGUOUS: {a} was the key of several entries; not renamed")
            done.add(a)
            continue
        ea = re.escape(a).replace("/", "\\/")
        # key as a whole item inside the braces of any \cite variant
        lines.append(r"s/(\\[A-Za-z]*cite[A-Za-z*]*(\[[^]]*\])*\{([^}]*,)?[[:space:]]*)"
                     + ea + r"([[:space:]]*[,}])/\1" + b + r"\4/g")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------- saving

def _save_info():
    """Where Save writes, for the UI: dict(path, label, in_place) or None."""
    if SAVE_HOOK:
        return dict(path=SESSION["path"], label=SESSION["save_label"] or "Save", in_place=False)
    out = SESSION.get("out")
    if not out:
        return None
    o = pathlib.Path(out)
    in_place = bool(SESSION["path"]) and o == pathlib.Path(SESSION["path"])
    return dict(path=str(o), label=f"Save {o.name}", in_place=in_place, name=o.name,
                sed=o.with_name(o.stem + ".renames.sed").name)


def _backup(path, text):
    """The file as it was before the first save of this run, kept out of the
    user's folder (which is usually under version control): <cache>/backups/,
    the last KEEP_BACKUPS per file."""
    d = S.CACHE / "backups" / (pathlib.Path(path).stem + "-" + hashlib.sha1(str(path).encode()).hexdigest()[:8])
    d.mkdir(parents=True, exist_ok=True)
    f = d / (datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S") + "_" + pathlib.Path(path).name)
    f.write_text(text, encoding="utf-8")
    old = sorted(d.glob("*_" + pathlib.Path(path).name))
    for x in old[:-KEEP_BACKUPS]:
        x.unlink()
    return f


def _remember_saved(out, bib, not_dup):
    """After writing `out`: the entries the user decided on count as reviewed."""
    ex = SESSION.get("last_export")
    f, d = _memory_for(str(out))
    if f is None or not ex or ex["bib"] != bib:
        return
    old = (SESSION.get("memory") or (None, {}))[1].get("reviewed") or {}
    today = datetime.date.today().isoformat()
    written = {fp(e.raw) for e in (c for c in P.parse(bib) if isinstance(c, P.Entry))}
    reviewed = {k: v for k, v in {**d.get("reviewed", {}), **old}.items() if k in written}
    fps = {}
    for i, text in ex["texts"].items():
        if text is None:
            continue
        e = next((c for c in P.parse(text) if isinstance(c, P.Entry)), None)
        if e is None:
            continue
        k = fps[i] = fp(e.raw)
        was_fp = fp(SESSION["entries"][i].raw)
        if not ex["explicit"].get(i) and was_fp in old and k != was_fp:
            reviewed[k] = old[was_fp]              # only re-spelled (underscores, links): still reviewed
        if ex["explicit"].get(i):
            was = old.get(fp(SESSION["entries"][i].raw)) or {}
            r = SESSION["results"].get(i)
            unchanged = e.raw == SESSION["entries"][i].raw
            reviewed[k] = dict(key=e.key, date=today, verdict="kept" if unchanged else "accepted")
            seen = _proposal_fp(r) if (r and unchanged) else was.get("seen") if unchanged else None
            if seen:
                reviewed[k]["seen"] = seen
    pairs = {tuple(sorted((fps[a], fps[b]))) for a, b in not_dup if a in fps and b in fps}
    pairs |= {tuple(p) for p in d.get("not_dup", []) if p[0] in written and p[1] in written}
    d.update(reviewed=reviewed, not_dup=sorted(pairs))
    if str(out) == str(SESSION.get("path") or ""):
        d["session"] = None                       # the review went into the file
    else:
        d.setdefault("session", None)
    _write_memory(f, d)


def save(bib, sed, not_dup=None):
    if SAVE_HOOK:
        return dict(written=SAVE_HOOK(bib, sed))
    si = _save_info()
    if not si:
        raise ValueError("No file to save to: the collection was pasted or uploaded. Use Download.")
    out = pathlib.Path(si["path"])
    written = []
    if si["in_place"] and out.exists():
        now = out.read_text(encoding="utf-8")
        if SESSION["disk"] is not None and now != SESSION["disk"]:
            raise ValueError(f"{out.name} changed on disk since it was opened; not overwritten. "
                             f"Download the result, or restart bibclean on the new file.")
        if SESSION["disk"] is None:
            raise ValueError(f"{out.name} did not exist when bibclean started but does now; not overwritten.")
        if str(out) not in BACKED_UP:          # the file as it was before this run, not before the latest save
            BACKED_UP[str(out)] = str(_backup(out, now))
    out.write_text(bib, encoding="utf-8")
    written.insert(0, str(out))
    if sed:
        s = out.with_name(out.stem + ".renames.sed")
        if s.exists():                         # renames of earlier saves may not have been applied yet
            old = s.read_text(encoding="utf-8")
            new = [l for l in sed.splitlines() if l not in old.splitlines()]
            if new:
                s.write_text(old.rstrip("\n") + f"\n# {datetime.date.today().isoformat()}\n" + "\n".join(new) + "\n", encoding="utf-8")
        else:
            s.write_text(sed, encoding="utf-8")
        written.append(str(s))
    _remember_saved(out, bib, not_dup or [])
    res = dict(written=written, backup=BACKED_UP.get(str(out)))
    if si["in_place"]:                    # the saved file is the collection now
        ex = SESSION.get("last_export") or {}
        old_fp = {}
        if ex.get("bib") == bib:
            for i, text in ex["texts"].items():
                e = next((c for c in P.parse(text or "") if isinstance(c, P.Entry)), None)
                if e is not None:
                    old_fp[i] = fp(e.raw)
        res["session"] = load(bib, SESSION["name"], SESSION["path"], SESSION["out"])
        where = {}                            # old entry number -> new one, for the browser
        for j, e in enumerate(SESSION["entries"]):
            where.setdefault(fp(e.raw), []).append(j)
        res["map"] = {i: where[k].pop(0) for i, k in sorted(old_fp.items()) if where.get(k)}
    return res


# --------------------------------------------------------------------- HTTP

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path in ("/", "/index.html") or self.path.startswith("/?"):
            return self._send(200, (HERE / "ui.html").read_bytes(), "text/html")
        if self.path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        if self.path == "/api/session":
            return self._send(200, info())
        self._send(404, {"error": "not found"})

    def do_POST(self):
        global HOUSE
        try:
            n = int(self.headers.get("Content-Length", 0))
            req = json.loads(self.rfile.read(n) or b"{}")
            p = self.path
            if p == "/api/load":
                return self._send(200, load(req["text"], req.get("name")))
            if p == "/api/join":
                return self._send(200, join(req["text"], req.get("name")))
            if p == "/api/add":
                return self._send(200, add(req["text"]))
            if p == "/api/analyze":
                return self._send(200, analyze(int(req["idx"]), req.get("choice")))
            if p == "/api/dups":
                return self._send(200, {"groups": duplicates(req.get("found"), req.get("excluded") or (),
                                                             req.get("not_dup") or ())})
            if p == "/api/versions":
                return self._send(200, versions.find(req.get("doi"), req.get("title", ""), req.get("author", ""),
                                                     req.get("type", ""), house(), req.get("arxiv")))
            if p == "/api/underscores":
                return self._send(200, set_underscores(req.get("mode")))
            if p == "/api/key":
                a, y = req.get("author", ""), req.get("year", "")
                strip = lambda v: v[1:-1] if v.startswith("{") and v.endswith("}") else v
                return self._send(200, {"key": citekey(strip(a.strip()), strip(y.strip()))})
            if p == "/api/render":
                return self._send(200, render(req["items"]))
            if p == "/api/export":
                return self._send(200, export(req["decisions"], bool(req.get("sort"))))
            if p == "/api/save":
                return self._send(200, save(req["bib"], req.get("sed", ""), req.get("not_dup")))
            if p == "/api/state":
                ok = store_state(req.get("state"))
                if req.get("state") is None and req.get("reset") and SESSION["path"]:
                    load(SESSION["disk"] or "", SESSION["name"], SESSION["path"], SESSION["out"],
                         exists=SESSION["disk"] is not None)       # back to the file as it is on disk
                return self._send(200, {"ok": ok})
            if p == "/api/seen":                  # a re-check found nothing new: remember that
                m = SESSION.get("memory")
                rv = m and m[1]["reviewed"].get(fp(SESSION["entries"][int(req["idx"])].raw))
                if rv is not None and m[0] is not None:
                    rv["seen"] = req["seen"]
                    rv["checked"] = datetime.date.today().isoformat()
                    _write_memory(*m)
                return self._send(200, {"ok": rv is not None})
            if p == "/api/house/reload":
                HOUSE = None
                house()
                return self._send(200, {"ok": True})
            self._send(404, {"error": "not found"})
        except Exception as e:
            traceback.print_exc()
            self._send(500, {"error": f"{type(e).__name__}: {e}"})


def _status():
    return dict(bibtex=T.available(), bst=T.find_bst(), style=config.get("style"),
                cache=str(S.CACHE), house=str(config.house_path()), mailto=bool(S.MAILTO))


def bind(port, tries=20):
    """HTTP server on `port`, or on the next free one if it is taken (e.g. by
    another bibclean session that is still running)."""
    for p in range(port, port + tries):
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", p), Handler)
        except OSError as e:
            if e.errno != errno.EADDRINUSE:
                raise
            continue
        if p != port:
            print(f"note: port {port} is in use (another bibclean still running?) -- using {p}",
                  file=sys.stderr)
        return srv
    sys.exit(f"ports {port}-{port + tries - 1} are all in use; pass --port")


def serve_forever(port=None, browser=True):
    if not T.available():
        print(f"note: bibtex/{config.get('style')}.bst not found -- previews disabled "
              "(apt install texlive-bibtex-extra)", file=sys.stderr)
    if not S.MAILTO:
        print(f"note: no contact address set (mailto in {config.PATH}); Crossref and OpenAlex "
              "answer slower and less reliably without one", file=sys.stderr)
    srv = bind(port or config.get("port"))
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    print(f"bibclean running at {url}  (Ctrl-C to stop)")
    if browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
