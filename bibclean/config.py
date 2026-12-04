"""
config.py -- the one place for personal settings.

    ~/.config/bibclean/config.json        (or $BIBCLEAN_CONFIG)

All keys are optional:

    mailto       contact address sent to Crossref / OpenAlex / arXiv (their
                 "polite pool"); $BIBCLEAN_MAILTO overrides it
    hide_urls    regular expressions: a url matching one of them is moved to
                 urlHidden (e.g. your own publication pages, when you prefer
                 archived sources)
    housestyle   path of another housestyle.json (default: the one in the
                 package directory)
    style        BibTeX style for previews and checks (default: alphaurl)
    port         default port of the UI (default: 8765)
    cache        lookup cache directory (default: ~/.cache/bibclean;
                 $BIBCLEAN_CACHE overrides it)
    underscores  "plain" (default) or "escaped": how to write _ in DOIs and URLs
                 when a file does not settle it itself (see README)
    remember     false: do not keep <name>.bibclean.json next to the file
                 (reviewed entries and the review in progress)
"""

import json
import os
import pathlib

HERE = pathlib.Path(__file__).resolve().parent
PATH = pathlib.Path(os.environ.get("BIBCLEAN_CONFIG",
                                   pathlib.Path.home() / ".config" / "bibclean" / "config.json"))
DEFAULTS = dict(mailto="", hide_urls=[], housestyle=None, style="alphaurl",
                port=8765, cache=None, remember=True, underscores="plain")
RETIRED = {"in_place"}             # accepted and ignored: Save always writes the opened file
_conf = None


def load(reload=False):
    global _conf
    if _conf is None or reload:
        c = dict(DEFAULTS)
        if PATH.exists():
            try:
                d = json.loads(PATH.read_text(encoding="utf-8"))
            except ValueError as e:
                raise SystemExit(f"{PATH}: not valid JSON ({e})")
            for k in RETIRED & set(d):
                d.pop(k)
            unknown = set(d) - set(DEFAULTS)
            if unknown:
                raise SystemExit(f"{PATH}: unknown key(s) {', '.join(sorted(unknown))}; "
                                 f"known: {', '.join(DEFAULTS)}")
            c.update(d)
        if os.environ.get("BIBCLEAN_MAILTO"):
            c["mailto"] = os.environ["BIBCLEAN_MAILTO"]
        if os.environ.get("BIBCLEAN_CACHE"):
            c["cache"] = os.environ["BIBCLEAN_CACHE"]
        _conf = c
    return _conf


def get(key):
    return load()[key]


def house_path():
    p = get("housestyle")
    return pathlib.Path(p).expanduser() if p else HERE / "housestyle.json"


def house(hide_urls=None):
    """The house style as configured. hide_urls adds to the configured list."""
    from . import merge
    return merge.House(house_path(), hide_urls=list(get("hide_urls")) + list(hide_urls or []))
