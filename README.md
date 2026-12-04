# bibclean

**Clean up the bibliography, not just the `.bib`.**

bibclean checks every entry of a BibTeX file against dblp, doi.org (Crossref
/ DataCite), OpenAlex, Semantic Scholar and arXiv, and proposes a corrected
entry with the evidence behind every field. You review the proposals in a
diff UI in the browser, entry by entry, with one key (or button) per
decision. Nothing changes unless you accept it; where the sources disagree,
your value stays; citekeys are never renamed behind your back.

- **The content is the point.** Wrong years, mangled author lists, missing
  DOIs and page numbers, arXiv entries of papers long since published,
  duplicates under different keys. Formatting is fixed along the way.
- **You stay in control.** Every change shows which sources back it and how
  strongly. Decisions are remembered, so the same entry is not flagged twice.
- **It knows how theoretical computer science publishes.** dblp is the most
  trusted source; conference paper and journal version are linked rather
  than merged; arXiv versions are replaced by the published paper only when
  the link between them is formal. See [Made for TCS](#made-for-theoretical-computer-science).

Local tool: a small Python server on 127.0.0.1 plus one HTML page. Standard
library only, no account, nothing leaves your machine except the lookups.

    bibclean.py refs.bib                 clean refs.bib
    bibclean.py refs.bib more.bib        ... with more.bib joined in
    bibclean.py refs.bib --add LINK      ... and a paper added (repeatable)
    bibclean.py                          empty collection; add, paste or drop in the UI
    bibclean.py new.bib                  empty collection that is saved as new.bib
    bibclean.py refs.bib --recheck       also look up entries you reviewed before
    bibclean.py add LINK...              no UI: print the entries for these papers
    bibclean.py add LINK... --to refs.bib    ... or append them to refs.bib

Written for `alphaurl` and plain BibTeX; the previews and the final check
run real `bibtex` with the style you configure.

## Setup

    git clone https://github.com/sebawild/bib-clean
    ./bib-clean/bibclean.py refs.bib

Optional:

- `pip install -e bib-clean` puts a `bibclean` command on the path and makes
  the package importable for your own tools.
- Previews need `bibtex` and `alphaurl.bst`: `apt install texlive-bibtex-extra`,
  or put `alphaurl.bst` into `~/.config/bibclean/`.
- `pip install curl_cffi` makes requests to publisher pages look like a real
  browser, which gets past some bot protection (only used for links that are
  neither a DOI nor an arXiv id).
- Copy `config.example.json` to `~/.config/bibclean/config.json` and set at
  least `mailto` (see Settings).

## The review screen

The list on the left has one line per entry; the color says what the lookup
found (green: fields to add, red: your file is outvoted, ochre: sources
disagree, dark red: a question for you).

For the selected entry, each row is a field:

| Column | Shows |
|---|---|
| **now** | the value as a save will write it if you accept the entry, plain |
| **your file, with what changes** | the value in your file, with the difference to *now* marked (red struck out: goes; green: comes). `=` means no change |
| tag | *style*, *added*, *changed*, *disputed*, ... (see "Cleaning" below), and small buttons for the field: `mine`, `edit`, `drop`, `undo` |
| **votes** | one segment per source, as wide as its weight; filled segments back the value shown under *now* |

Above the table: buttons for the entry (`Accept`, `Keep as it is`, `Remove`,
previous / next), the DOI and, where the paper has one, a link to its arXiv
version. Everything has a key as well; `?` lists them.

## Saving

`Save` (key `s`, or Ctrl+S) writes the opened file directly, so it always
reflects what you have saved:

- entries you accepted, as shown; entries you removed or merged, gone;
- citekeys you renamed (see Citekeys), whether or not you accepted the
  entry otherwise; the renames also go into `refs.renames.sed`;
- everything else exactly as it was, byte for byte.

Save as often as you like; the review goes on where you were, and edits or
answers on entries you have not accepted yet stay in the review.

bibclean assumes your `.bib` is under version control: `git diff` shows what
a save changed, and `git checkout` undoes it. As a safety net it also copies
the file as it was before the first save of a run to
`~/.cache/bibclean/backups/` (the last 20 per file), never into your folder.
A save is refused if something else changed the file since bibclean read it.

Before anything is written, the result is run through `bibtex`; if that
reports errors, nothing is saved and you see them. Without `bibtex` installed
the save goes through and says that it was not checked.

`-o out.bib` writes there instead and leaves the opened file alone; a file
that does not exist yet (`bibclean.py new.bib`) is created at the first save.
Pasted or dropped files have no place to be saved; `Export…` offers a
download. `bibclean.py add ... --to refs.bib` only ever appends.
`Export…` (key `E`) is the long form of saving: sort the entries, write the
proposal also for entries you have not looked at, download.

## Citekeys

bibclean does not rename citekeys on its own. A bibliography usually belongs
to a project whose `.tex` files cite those keys, and bibclean does not edit
`.tex` files, so a renamed key is a broken citation until you follow up.

Keys change in exactly two cases, both by your explicit action:

- **You rename them.** `Keys…` (key `K`) lists every entry whose key differs
  from the pattern (surnames of all authors plus year, `MunroWild2018`;
  ä → ae; a/b/c for collisions) and lets you tick the ones to rename; the
  `Rename…` button on an entry does it for one.
- **You merge duplicates.** The merged entries are gone, and with them
  their keys.

In both cases the next save writes the new keys into `refs.bib`, appends
the renames to `refs.renames.sed` next to it, and tells you which keys
changed. A rename does not need the entry to be accepted: the entry is
otherwise written as it was. Applying the renames to your sources is your
step:

    sed -i -E -f refs.renames.sed *.tex

Papers you add get a key by the pattern, since nothing cites them yet.

## Remembering what you decided

Next to `refs.bib`, bibclean keeps `refs.bibclean.json` (set `"remember":
false` in the config to switch it off). It holds three things:

- **The review in progress.** Decisions, edited fields, answers, merges,
  links, joined files and added papers are saved as you go. Reloading the
  page or restarting bibclean continues where you were, as long as the
  `.bib` file itself has not changed. `--no-resume`, or the button in the
  `?` dialog, starts over.
- **Reviewed entries.** When you save, every entry you accepted or kept is
  remembered by a fingerprint of its text. The next time the file is opened,
  those entries are marked ✓✓, left alone and not looked up. An entry you
  have edited by hand since is checked again.
- **Different papers.** Pairs you declared not to be duplicates (`D`).

`c` checks one reviewed entry again; `--recheck` does so for all. A re-check
stays quiet if the proposal is the one you already saw; it flags the entry
only if the sources now say something else.

The file is plain JSON and can be committed along with the `.bib`. It is
written next to the file that Save writes. Pasted or dropped files have no
place for it, so their review lives in the browser tab only.

## Adding papers

`Add…` in the UI (key `+`), `--add LINK` on the command line, or
`bibclean.py add LINK...` without the UI. One per line:

| You give | Example |
|---|---|
| DOI or any link that contains one | `10.4230/LIPIcs.ESA.2018.63`, `https://doi.org/...`, `https://dl.acm.org/doi/10.1145/...`, `https://link.springer.com/article/10.1007/...`, `https://drops.dagstuhl.de/entities/document/10.4230/...` |
| arXiv id or link | `1805.04154`, `arXiv:1805.04154v2`, `https://arxiv.org/abs/1805.04154` |
| dblp record | `https://dblp.org/rec/conf/esa/MunroW18` |
| Semantic Scholar | `https://www.semanticscholar.org/paper/.../<40 hex digits>`, `CorpusId:123` |
| another publisher page | anything that carries `citation_*` meta tags (SIAM, OpenReview, ...) |
| a title | at least two words; searched on dblp and Crossref. Give the full title: short or generic ones are often not found |
| BibTeX | pasted entries are taken as they are and cleaned like any other |

The link only identifies the paper. The entry itself is built from the usual
sources with the usual rules, and you review it like every other entry (it is
marked `+` in the list). Two things follow from the rules below:

- An arXiv id whose published version is **formally** linked becomes the
  published entry with the arXiv id as `eprint`; you can switch back. If the
  link is informal, you are asked.
- A title that matches several publications (conference and journal version)
  becomes a question.

A paper that is already in the collection is added anyway and flagged as a
duplicate, so you see it and decide. `bibclean.py add --to` skips it instead
(`--force` to add it regardless) and never asks: open questions are printed
and the conservative default is taken.

## Joining files

`bibclean.py refs.bib more.bib ...` or `Join…` in the UI. The entries of the
other file are appended, with their `@string` and `@preamble` blocks. Exact
copies are removed, other duplicates flagged (next section). The detail view
says which file an entry came from. If both files define the same `@string`
differently, you are told: in file order every entry sees the definition
above it, but with "Sort entries" all entries would get the last one.

## Duplicates

Entries are grouped when they share

- a DOI or an arXiv id, as written or as found by the lookup ("Duplicate"), or
- title and first author ("Possible duplicate"): typically an arXiv version
  next to the published one, or conference and journal version.

Exact copies (same text up to whitespace) are removed automatically; `r`
keeps one. Everything else is your decision, because citing two versions can
be deliberate. In the group's box, or by key:

| Key | |
|---|---|
| `m` | keep this entry and merge the others of its group into it: they leave the file, fields this entry lacks are taken over from them (shown as *merged*; `u` on the field undoes one), and their keys go into `renames.sed`, pointing to this entry's key (see Citekeys) |
| `x` | remove this entry (press again to take it back; on a merged entry this undoes the merge) |
| `D` | these are different papers: stop flagging them |
| `M` | for every group with the same DOI / arXiv id: merge into the first entry of the group |

The filter "Duplicates" lists what is left; the Export dialog reminds you.
Merging an arXiv entry into its published version keeps the arXiv id as
`eprint` of the published entry.

## Conference paper and full paper

A paper that appeared at a conference and later in a journal should be cited
in both versions. bibclean records which entries belong together, in the
file itself, as fields that BibTeX styles ignore (value: the other entry's
citekey; several keys are separated by commas):

| On the entry of the | Field | Points to |
|---|---|---|
| full paper (journal) | `conferencepaper = {MunroWild2018}` | the conference paper |
| conference paper | `fullpaper = {MunroWild2021}` | the full paper |
| either | `preprint = {MunroWild2018a}` | a separate preprint entry (arXiv, HAL, ...), if you keep one |

The fields follow key renames, are written to both entries, and are read
back when the file is opened again. They are also written into entries you
have not decided on, which stay unchanged otherwise.

**Linking entries you already have.** Conference and journal version usually
show up as "Possible duplicate" (same title, different DOIs). `l` keeps both
and links them. Roles come from the entry types (`@inproceedings` is the
conference paper, `@article` the full paper); for two entries of the same
type the earlier year is taken as the conference paper, and `swap` in the
"Versions" box turns it round. `unlink` there removes a link.

**Searching for the other version.** `v` on an entry (`V`: all conference
and journal entries without a link). The box then shows what was found:

| Evidence | Means |
|---|---|
| *stated* | the publisher's page or the arXiv comment of one version says so ("A preliminary version of this paper appeared at ESA 2020"; Dagstuhl's "Related Versions"), and the venue and year fit the candidate. The sentence is quoted. If that candidate is already in the collection, the two are linked right away |
| *same title + authors* | same authors, (nearly) the same title, the other kind of venue. Usually right, but not stated anywhere: you confirm |
| *similar* | authors in common and a similar title (retitled journal versions look like this): have a look |

`Add it and link` fetches a candidate that is not in the collection and links
it; `Link with #n` links one that is. If a note names an earlier version but
no record fits (the venue is on neither dblp nor Crossref), you are told;
add that paper by hand (`+`) and link the two with `l`.

Where the sentences come from: Springer and Dagstuhl pages are readable.
ACM, SIAM and Elsevier pages were blocked in testing, so for those only
title and authors decide (installing `curl_cffi` may help). No registry
records the conference/journal relation itself.

## Made for theoretical computer science

The rules follow how the field publishes:

- **dblp first.** dblp is curated and nearly complete for TCS, so it has the
  highest weight (3, against 2 for the DOI registries and 1 for your file).
- **Conference paper and full paper** are two publications. They are linked,
  not merged, and bibclean looks for the counterpart (previous section).
- **Preprints.** An arXiv-only entry becomes the published paper only when
  the link is formal; the arXiv id stays as `eprint`. Citing the arXiv
  version can be deliberate, so otherwise you are asked.
- **Proceedings.** Venue names come from a table keyed by dblp stream
  (`ESA`, not "26th Annual European Symposium on Algorithms (ESA 2018)");
  LIPIcs and LNCS volumes go to `series` / `volume`; LIPIcs article numbers
  are kept as pages (`63:1--63:16`).
- **Authors are listed alphabetically** in TCS, so no author is "first".
  Citekeys use all surnames (`MunroWild2018`), and duplicates are matched on
  the whole author list where possible.
- **A warning-free bibliography.** LIPIcs asks for BibTeX without warnings
  or errors on the cited entries; every export is run through real `bibtex`
  and the result is shown.

Not yet covered (ideas): other preprint servers (ECCC, IACR ePrint, HAL) as
first-class identifiers; proceedings that are published as journal issues
(PACMPL, some TOG and LMCS special issues); "to appear" entries that have
appeared since.

## How it compares

Most BibTeX tools fall into one of three groups. None of them is wrong for
its job; bibclean does a different one. (From their documentation, December
2026; not benchmarked against each other.)

| | What it does | Online lookup | You decide per field | Duplicates | Versions |
|---|---|---|---|---|---|
| **Formatters**: [bibtex-tidy](https://github.com/FlamingTempura/bibtex-tidy), BibTool | consistent layout, field order, sorting, removing fields | no | – | textual (same key, DOI or title) | – |
| **Batch fixers**: [betterbib](https://pypi.org/project/betterbib/), [bibtex-autocomplete](https://github.com/dlesbre/bibtex-autocomplete), [rebiber](https://github.com/yuchenlin/rebiber), [FixBib](https://pypi.org/project/fixbib/), [bibtex-updater](https://pypi.org/project/bibtex-updater/) | look entries up and rewrite the file in one run; some add only missing fields, some replace whole entries with the official record | yes | no: thresholds, flags and a report or dry run | some | preprint → published, by title match |
| **Verifiers**: [BibTeX Verifier](https://merfanian.github.io/Bibtex-Verifier/), [RefChecker](https://github.com/markrussinovich/refchecker) and other hallucination checkers | tell you which references do not exist or do not match the databases | yes | report only, or apply a suggested fix | flagged | – |
| **bibclean** | proposes a corrected entry from several sources that vote, shows the evidence per field, and applies what you accept | yes | yes, with one key per field or entry | found by DOI, arXiv id and title; merged with key renames | preprint → published only on a formal link; conference ↔ journal linked |

Where the others are the better choice: for a formatting pass in CI or a
pre-commit hook, use a formatter. For a file of a thousand entries that
nobody will read one by one, a batch fixer is faster. For checking a
submission for invented references, a verifier is built for it. bibclean is
for the bibliography you put your name on: it is interactive by design,
takes a few seconds per entry on the first run, and is young.

## Cleaning: what the proposal does

Per field, the sources vote with weights (dblp 3, Crossref/DataCite 2,
arXiv 1.5, your file 1, OpenAlex 1, Semantic Scholar 0.5).

| Tag | Meaning |
|---|---|
| *style* | your value agrees with the sources; only formatting changes (venue name from `housestyle.json`, `--` in page ranges, LaTeX escapes for non-ASCII, brace-protected capitals in titles, plain `_` in DOIs and URLs; see below) |
| *added* | the field was missing and has weight ≥ 2 behind it |
| *changed* | the sources outvote your value: at least twice its weight and 60% of all weight |
| *disputed* | the sources disagree with you, but not that clearly: your value stays |
| *renamed* / *removed* | house rules: `url` → `urlHidden` when a DOI exists (or the URL is the DOI or arXiv link, or matches `hide_urls`), `month` → `monthHidden`, junk fields (ISSN, abstract, keywords, BibDesk and Mendeley fields, ...) dropped, misspelled field names fixed |

- **DOI**: taken from the entry, else searched by title on dblp and Crossref;
  several matches become a question.
- **arXiv vs. published**: an arXiv-only entry is upgraded to the published
  version only through a formal link (DataCite `IsVersionOf`, Crossref
  `has-preprint`, or the arXiv record naming the DOI). Otherwise you are
  asked. An `eprint` on a published entry is added only with formal evidence.
- **Citekeys** are not part of the proposal; see Citekeys above.
- **Underscores in DOIs and URLs** (common in Springer DOIs such as
  `10.1007/3-540-36136-7_20`) are a setting of the whole file, switched with
  the `DOI/URL: _` button in the header. No spelling is right for every style:

  | Write | Right for | Wrong for |
  |---|---|---|
  | `_` | `alphaurl`, `plainurl` (LIPIcs), natbib's styles, the other urlbst styles: they print DOIs and URLs with `\href`, `\path` or `\url` | styles that print the DOI as plain text: LaTeX stops with "Missing $ inserted" |
  | `\_` | styles that print the DOI as plain text | the styles on the left: they print `doi:10.1007/3-540-36136-7\_20`, backslash included |

  When a file is opened, bibclean takes the spelling the file already uses
  consistently, so a consistent file never changes on its own. A file that
  mixes both, or has no underscores yet, gets the config's `underscores`
  (default `_`); the button is then highlighted. Switching re-spells every
  DOI and URL of the file at the next save, entries you have not reviewed
  included, and nothing else in them; your choice is remembered for the file.
  Either way, bibclean reads `\_`, `{\_}` and `\textunderscore` as `_` for
  lookups and duplicates (before, an escaped DOI found nothing).
- **Entry types**: `@online` → `@misc`, `@thesis` → `@phdthesis` /
  `@mastersthesis`.

## Keys

`?` in the app shows all of them.

| | |
|---|---|
| `j` `k` / `n` `N` | next, previous entry / next, previous entry that needs a decision |
| `↑` `↓` | field |
| `0` | keep your value for this field |
| `1`…`9` | take the field from source *n*; in a question: option *n* |
| `e`, `d`, `u` | edit, drop, undo the field |
| `q`, `Esc` | into / out of the open question |
| `a` / `A` | accept this entry / all entries with formatting changes only |
| `r` | keep this entry exactly as in your file |
| `c` | check an entry again that you reviewed earlier (✓✓) |
| `x` | remove the entry from the output |
| `+` | add papers |
| `m` `M` `D` | duplicates, see above |
| `l` | duplicates that are two versions: keep both, link them |
| `v` / `V` | search for the other version of this entry / of all |
| `s` / Ctrl+S | save |
| `K` | rename citekeys |
| `b`, `E` | BibTeX text, Export with options |

## Settings

`~/.config/bibclean/config.json` (or `$BIBCLEAN_CONFIG`); every key is optional.

| Key | |
|---|---|
| `mailto` | contact address sent to Crossref and OpenAlex. With it you are in their "polite pool": faster and more reliable. `--mailto` and `$BIBCLEAN_MAILTO` override it |
| `hide_urls` | regular expressions; a `url` that matches is moved to `urlHidden` (e.g. your own publication pages, when you prefer archived sources) |
| `housestyle` | another `housestyle.json` instead of the one in the package |
| `style` | BibTeX style for previews and checks (default `alphaurl`) |
| `port` | default 8765; the next free port is used if it is taken |
| `remember` | `false`: no `refs.bibclean.json` (reviewed entries, review in progress) |
| `underscores` | `"plain"` (default) or `"escaped"`: how to write `_` in DOIs and URLs in files that do not settle it themselves |
| `cache` | default `~/.cache/bibclean`; `$BIBCLEAN_CACHE` overrides it |

`bibclean/housestyle.json` holds venue names (by dblp stream id), series,
publishers and multi-word surnames. Edit it freely; venues it does not list
get dblp's own stream title.

Lookups are cached in `~/.cache/bibclean/http/`. Definite answers are kept
forever, network errors are not. `--refresh` ignores the cache for one run;
deleting the folder starts fresh.

## Files

| | |
|---|---|
| `bibclean.py` | launcher; same as `python3 -m bibclean` |
| `bibclean/cli.py` | command line: UI start, `add` |
| `bibclean/server.py` | the collection, export, save; HTTP |
| `bibclean/ui.html` | the UI |
| `bibclean/merge.py` | one entry → proposal: identify, resolve version, gather, vote, clean up; `House` |
| `bibclean/sources.py` | fetchers, cache, throttling |
| `bibclean/resolve.py` | link / id / title → stub entry |
| `bibclean/dedupe.py` | which entries are the same paper |
| `bibclean/versions.py` | conference paper ↔ full paper: search and the link fields |
| `bibclean/bibparse.py` | tolerant parser; every byte lands in a chunk |
| `bibclean/texutil.py`, `bibtex_safe.py` | LaTeX ↔ Unicode, name parsing, citekeys; escaping and brace protection |
| `bibclean/texcheck.py` | runs real `bibtex` (no LaTeX run) |
| `bibclean/config.py` | the settings file |
| `tests/test_offline.py` | checks without network: `python3 tests/test_offline.py [some.bib]` |
| `tests/batch_lookup.py` | engine only, text report: `python3 tests/batch_lookup.py refs.bib 0,5,17` |
| `DEVNOTES.md` | decisions, rules in detail, known gaps |

The package can be used on its own: `bibclean.bibparse` (a parser that
never loses text), `bibclean.merge.analyze` (one entry in, a proposal with
evidence out), `bibclean.server` (the review UI over entries you generate
from your own data, with a hook for writing the result back). See
`DEVNOTES.md`.

## Authors and license

Written by Sebastian Wild with Claude (Anthropic).
MIT; see `LICENSE`. The project page is at <https://www.wild-inter.net/bib-clean/>.
