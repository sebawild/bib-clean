"""
texcheck.py -- ask real BibTeX what it makes of an entry.

No LaTeX run is needed: a hand-written .aux with \\citation{*} is enough for
bibtex to produce the .bbl and the warnings. The .bbl is then flattened to
readable text for the UI, so you see the reference the way alphaurl prints
it, including the [ABC19] label.
"""

import os
import pathlib
import re
import shutil
import subprocess
import tempfile

from . import config
from .texutil import latex_to_unicode

HERE = pathlib.Path(__file__).resolve().parent


def find_bst(style=None):
    """kpsewhich first; else a copy in the package or the config directory."""
    style = style or config.get("style")
    try:
        p = subprocess.run(["kpsewhich", style + ".bst"], capture_output=True,
                           text=True, timeout=10).stdout.strip()
        if p:
            return str(pathlib.Path(p).resolve())   # kpsewhich may answer ./x.bst
    except (OSError, subprocess.TimeoutExpired):
        pass
    for d in (HERE, HERE.parent, config.PATH.parent):
        if (d / (style + ".bst")).exists():
            return str(d / (style + ".bst"))
    return None


def available(style=None):
    return shutil.which("bibtex") is not None and find_bst(style) is not None


def run(bibtext, style=None, keys=("*",)):
    """-> dict(ok, items=[{key,label,text,latex}], warnings=[...], errors=[...])"""
    style = style or config.get("style")
    bst = find_bst(style)
    if not shutil.which("bibtex") or not bst:
        # not an error in the bibliography: callers save anyway and say it was not checked
        return dict(ok=True, available=False, items=[], warnings=[], errors=[],
                    missing=f"bibtex or {style}.bst not found (Ubuntu: apt install "
                            f"texlive-bibtex-extra, or put {style}.bst into ~/.config/bibclean)")
    with tempfile.TemporaryDirectory(prefix="bibclean-") as d:
        dp = pathlib.Path(d)
        (dp / "x.bib").write_text(bibtext, encoding="utf-8")
        cites = "".join(f"\\citation{{{k}}}\n" for k in keys)
        (dp / "x.aux").write_text(f"\\relax\n{cites}\\bibstyle{{{pathlib.Path(bst).stem}}}\n"
                                  f"\\bibdata{{x}}\n", encoding="utf-8")
        env = dict(os.environ, BSTINPUTS=str(pathlib.Path(bst).parent) + ":",
                   openout_any="p")
        try:
            subprocess.run(["bibtex", "-terse", "x"], cwd=d, capture_output=True,
                           timeout=30, env=env)
        except subprocess.TimeoutExpired:
            return dict(ok=False, available=True, items=[], warnings=[], errors=["bibtex timed out"])
        blg = (dp / "x.blg").read_text(encoding="utf-8", errors="replace") if (dp / "x.blg").exists() else ""
        bbl = (dp / "x.bbl").read_text(encoding="utf-8", errors="replace") if (dp / "x.bbl").exists() else ""
    warnings = [re.sub(r"\s+", " ", w).strip() for w in re.findall(r"^Warning--(.*)$", blg, re.M)]
    errors = []
    for m in re.finditer(r"^(.*?)---line (\d+) of file x\.bib\n((?: : .*\n)*)", blg, re.M):
        errors.append(f"{m.group(1).strip()} (line {m.group(2)})")
    if "I couldn't open" in blg or ("error message" in blg and not errors):
        errors.append(blg.strip().splitlines()[-1] if blg.strip() else "bibtex failed")
    return dict(ok=not errors, available=True, items=parse_bbl(bbl), warnings=warnings, errors=errors)


def parse_bbl(bbl):
    items = []
    for m in re.finditer(r"\\bibitem\[([^\]]*)\]\{([^}]*)\}(.*?)(?=\\bibitem|\\end\{thebibliography\})",
                         bbl, re.S):
        label, key, body = m.group(1), m.group(2), m.group(3)
        items.append(dict(key=key, label=flatten(label), text=flatten(body), latex=body.strip()))
    return items


def flatten(s):
    """LaTeX from a .bbl -> readable plain text (good enough for a preview)."""
    s = re.sub(r"%\n\s*", "", s)                     # bibtex line continuations
    s = s.replace("\\newblock", " ")
    s = re.sub(r"\\url\s*\{([^}]*)\}", r"\1", s)
    s = re.sub(r"\\href\s*\{[^}]*\}\s*\{((?:[^{}]|\{[^{}]*\})*)\}", r"\1", s)
    s = re.sub(r"\\(?:em|it|bf|sc|tt)\b\s*", "", s)
    s = re.sub(r"\\(?:emph|textit|textbf|textsc|texttt|mbox|url|path)\s*\{", "{", s)
    s = re.sub(r"\\(?:penalty|urlprefix|doiprefix|eprintprefix|pubmedprefix)\d*\s*", "", s)
    s = latex_to_unicode(s)
    s = re.sub(r"\\[a-zA-Z@]+\s*", "", s)               # any command left
    s = s.replace("{", "").replace("}", "").replace("\u00a0", " ")
    return re.sub(r"\s+", " ", s).strip()
